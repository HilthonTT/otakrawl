from __future__ import annotations

import asyncio
import logging
import sys
import time
from collections import Counter
from collections.abc import AsyncGenerator, Awaitable, Callable
from pathlib import Path
from typing import Any

from ..downloader.fetcher import FetcherRouter
from ..downloader.middlewares import BaseMiddleware, HttpCacheMiddleware
from ..downloader.middlewares.chain import MiddlewareChain, default_middlewares
from ..exceptions import ResponseSkipped
from ..pipelines import Pipeline
from ..pipelines.runner import PipelineRunner
from .jobstate import JobState, Snapshot
from .models import Item, Request
from .outputs import iterate_outputs
from .scheduler import Scheduler
from .spider import Spider

log = logging.getLogger(__name__)

_ADAPTIVE_MODULE = __name__.rsplit(".", 2)[0] + ".parsing.adaptive"


class Engine:
    """Runs one spider to completion.

    Args:
        spider: The spider to run. Its ``custom_settings`` override ``concurrency``,
            ``max_depth`` and ``max_pages`` below; other keys there are ignored, with a warning.
        concurrency: Number of requests in flight at once.
        max_depth: Maximum link depth from the start requests (``None`` = unlimited).
        max_pages: Page budget (``None`` = unlimited).
        middlewares: Replaces the default stack. The default is
            ``[HttpCache (if cache_dir), RobotsTxt (if obey_robots), DefaultHeaders, Redirect,
            Retry, AutoThrottle]``. AutoThrottle is last so that, in reverse order, it sees
            every response (429s included) before Retry or Redirect turns it into a new
            request. The fetcher does not follow redirects, so a stack without a
            :class:`~otakrawl.downloader.middlewares.RedirectMiddleware` hands ``3xx``
            responses to the callbacks.
        pipelines: Item pipelines, run in order.
        fetcher: Download router; defaults to HTTP with browser escalation.
        obey_robots: Check robots.txt before every request.
        keep_items: Collect items for :meth:`run` to return. Turn it off for large
            crawls whose items a pipeline already writes out, to keep memory flat.
        job_dir: Folder that makes the crawl resumable. If the crawl stops early
            (Ctrl+C, cancellation, an error), its queue, duplicate filter and
            stats are saved there (and every ``checkpoint_interval`` while it runs); the
            next run with the same folder continues from that point instead of
            the start requests. A finished crawl clears it. Requests whose
            callback is not a method of the spider, or whose ``meta`` is not JSON
            (sets and tuples are saved as lists), cannot be saved. Pages that were being
            processed when the crawl stopped are fetched again on resume, so
            their items may come twice (a ``DedupePipeline`` removes them).
            Pipelines are told they are resumed (``JsonLinesPipeline``
            appends) and get their saved state back (``DedupePipeline``
            remembers what it saw).
        cache_dir: Keep responses in this folder and replay them on later runs
            (:class:`~otakrawl.downloader.middlewares.HttpCacheMiddleware`, 24 h).
            Added in front of ``middlewares`` when those are given too.
        progress_interval: Seconds between two INFO log lines on the crawl's
            progress (pages, rate, items, queue); ``None`` for none. The same
            numbers are available any time from :meth:`progress`.
        checkpoint_interval: With a ``job_dir``, seconds between two saves of the
            crawl's state while it runs (``None`` for none), so that even a crawl
            killed outright (power cut, ``kill -9``) resumes from its last
            checkpoint. Pipelines are flushed first (:meth:`Pipeline.checkpoint`),
            and requests in flight are saved as still to do.

    An engine runs one crawl: create a new one to crawl again.
    """

    #: The settings a spider's ``custom_settings`` may override.
    SETTINGS = frozenset({"concurrency", "max_depth", "max_pages"})

    def __init__(
        self,
        spider: Spider,
        *,
        concurrency: int = 8,
        max_depth: int | None = 3,
        max_pages: int | None = None,
        middlewares: list[BaseMiddleware] | None = None,
        pipelines: list[Pipeline] | None = None,
        fetcher: FetcherRouter | None = None,
        obey_robots: bool = True,
        keep_items: bool = True,
        job_dir: str | Path | None = None,
        cache_dir: str | Path | None = None,
        progress_interval: float | None = 60.0,
        checkpoint_interval: float | None = 60.0,
    ) -> None:
        self.spider = spider
        unknown = sorted(set(spider.custom_settings) - self.SETTINGS)
        if unknown:
            log.warning(
                "%s: custom_settings %s are not engine settings and are ignored (known: %s)",
                spider.name,
                ", ".join(map(repr, unknown)),
                ", ".join(sorted(self.SETTINGS)),
            )
        settings = {
            "concurrency": concurrency,
            "max_depth": max_depth,
            "max_pages": max_pages,
            **spider.custom_settings,
        }
        self.concurrency: int = settings["concurrency"]
        if self.concurrency < 1:
            # Zero workers would "finish" at once and silently return no items.
            raise ValueError(f"concurrency must be at least 1, got {self.concurrency}")
        self.scheduler = Scheduler(
            max_depth=settings["max_depth"],
            allowed_domains=spider.allowed_domains,
            max_pages=settings["max_pages"],
        )
        self.fetcher = fetcher or FetcherRouter()
        if middlewares is None:
            middlewares = default_middlewares(
                spider.user_agent,
                spider.rotate_user_agents,
                spider.site_delays,
                obey_robots,
                proxy=getattr(self.fetcher, "proxy", None),
            )
        else:
            middlewares = list(middlewares)
        if cache_dir is not None:
            # First: a cached page needs no robots check, headers, retry or throttling.
            middlewares.insert(0, HttpCacheMiddleware(cache_dir))
        self.middlewares = middlewares
        self.pipelines = pipelines or []
        self.keep_items = keep_items
        self.progress_interval = progress_interval
        self.checkpoint_interval = checkpoint_interval
        self.job = JobState(job_dir, spider) if job_dir is not None else None
        if self.job is not None:
            self.scheduler.dupes.journal = []
        self._checkpointing = asyncio.Lock()
        self.stats: Counter[str] = Counter()
        self.items: list[Item] = []
        self._cond: asyncio.Condition | None = None
        self._active = 0
        self._in_flight: dict[int, Request] = {}
        self._delayed: dict[asyncio.Task[None], Request] = {}
        self._item_sink: Callable[[Item], Awaitable[None]] | None = None
        self._ran = False
        self._chain = MiddlewareChain(self.middlewares)
        self._runner = PipelineRunner(self.pipelines, self.stats)

    def _check_unused(self) -> None:
        if self._ran:
            raise RuntimeError("This Engine has already run a crawl; create a new Engine to crawl again")

    @property
    def _wake(self) -> asyncio.Condition:
        if self._cond is None:
            raise RuntimeError("the engine is not running")
        return self._cond

    async def run(self) -> list[Item]:
        """Run the crawl and return every item that survived the pipelines.

        The list is empty with ``keep_items=False``. An engine runs once:
        ``RuntimeError`` the second time.
        """
        self._check_unused()
        self._ran = True
        self._cond = asyncio.Condition()
        # The lists may have been replaced since the engine was built.
        self._chain.middlewares, self._runner.pipelines = self.middlewares, self.pipelines
        started = finished = False
        background: list[asyncio.Task[None]] = []
        try:
            # Before the pipelines open: they need to know whether to continue their output.
            resumed = self._resume()
            await self._runner.open()
            if not resumed:
                for req in self.spider.start_requests():
                    self._schedule(req)
            started = True
            if self.progress_interval:
                background.append(asyncio.create_task(self._report(self.progress_interval)))
            if self.job is not None and self.checkpoint_interval:
                background.append(asyncio.create_task(self._checkpoints(self.checkpoint_interval)))
            workers = [asyncio.create_task(self._worker()) for _ in range(self.concurrency)]
            try:
                await asyncio.gather(*workers)
            finally:
                for w in workers:
                    w.cancel()
                # Let them unwind (middlewares released) before anything is closed under them.
                await asyncio.gather(*workers, return_exceptions=True)
            finished = True
        finally:
            # First: no progress line or checkpoint once the crawl is over.
            for task in background:
                task.cancel()
            await asyncio.gather(*background, return_exceptions=True)
            await self._shutdown(started, finished)
        log.info("Finished %s:%s", self.spider.name, dict(self.stats))
        return self.items

    async def stream(self, buffer: int = 100) -> AsyncGenerator[Item, None]:
        """Run the crawl and yield each item as soon as it leaves the pipelines.

        Items are not collected (as with ``keep_items=False``). At most ``buffer``
        items wait for the consumer: when it falls behind, the crawl pauses until
        it catches up, so memory stays flat however slow the consumer is.
        Stopping the iteration early cancels the crawl, which saves its state if
        a ``job_dir`` is set. Errors of the crawl are raised at the end of the
        iteration.
        """
        if buffer < 1:
            raise ValueError(f"buffer must be at least 1, got {buffer}")
        self._check_unused()
        # The queue itself is unbounded so that the end-of-crawl marker always fits;
        # the semaphore bounds the items in it.
        queue: asyncio.Queue[Item | None] = asyncio.Queue()
        room = asyncio.Semaphore(buffer)

        async def sink(item: Item) -> None:
            await room.acquire()  # a worker waits here while the consumer is behind
            queue.put_nowait(item)

        keep, self.keep_items = self.keep_items, False
        self._item_sink = sink
        task = asyncio.create_task(self.run())
        task.add_done_callback(lambda _: queue.put_nowait(None))
        try:
            while (item := await queue.get()) is not None:
                room.release()
                yield item
            await task  # re-raise what stopped the crawl, if anything
        finally:
            self.keep_items, self._item_sink = keep, None
            if not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

    def _resume(self) -> bool:
        """Load the saved state of an interrupted crawl; ``False`` if there is none.

        Marks every pipeline as resumed and gives each its saved state back.
        """
        if self.job is None:
            return False
        saved = self.job.load()
        if saved is None:
            return False
        self.scheduler.restore(saved.requests, saved.seen, saved.scheduled)
        self._runner.restore(saved.pipelines)
        self.stats.update(saved.stats)  # the counters cover the whole crawl, not this run only
        self.stats["resumed"] = len(saved.requests)
        log.info("Resuming %s with %d queued request(s)", self.spider.name, len(saved.requests))
        return True

    async def _shutdown(self, started: bool, finished: bool) -> None:
        """Save or clear the job state, then close everything, even if one step fails.

        A crawl that failed before it started leaves any saved state as it was.
        """
        # Requests waiting to be retried are lost when their timers are cancelled: take them first.
        delayed = list(self._delayed.values())
        timers = list(self._delayed)
        for task in timers:
            task.cancel()
        await asyncio.gather(*timers, return_exceptions=True)
        self._delayed.clear()

        error: BaseException | None = None

        def failed(what: str, exc: Exception) -> None:
            nonlocal error
            log.exception("%s failed", what)
            error = error or exc

        if self.job is not None and started:
            try:
                if finished:
                    self.job.clear()
                else:
                    snapshot = self._snapshot(self.job, delayed)
                    self.job.write(snapshot)
                    log.info("Saved %d request(s) to %s to resume later", len(snapshot.rows), self.job.path)
            except Exception as exc:
                failed("Saving the job state", exc)
        for p in self._runner.opened:
            try:
                await p.close()
            except Exception as exc:
                failed(f"Closing pipeline {p!r}", exc)
        for mw in self.middlewares:
            try:
                await mw.close()
            except Exception as exc:
                failed(f"Closing middleware {mw!r}", exc)
        try:
            await self.fetcher.close()
        except Exception as exc:
            failed("Closing the fetcher", exc)
        adaptive = sys.modules.get(_ADAPTIVE_MODULE)  # only if some page was parsed
        if adaptive is not None:
            try:
                await adaptive.flush_dirty_stores()
            except Exception as exc:
                failed("Saving adaptive-selector fingerprints", exc)
        if error is not None:
            raise error

    def _pending_requests(self, delayed: list[Request] | None = None) -> list[Request]:
        """Every request not done yet: in flight, waiting to be retried, queued; each once."""
        if delayed is None:
            delayed = list(self._delayed.values())
        everything = [*self._in_flight.values(), *delayed, *self.scheduler.pending()]
        # A retry whose timer just fired is queued and not yet forgotten by its timer.
        return list({id(r): r for r in everything}.values())

    def _snapshot(self, job: JobState, delayed: list[Request] | None = None) -> Snapshot:
        """The crawl as it stands, for the job to write; no ``await``, so it is consistent."""
        if delayed is None:
            delayed = list(self._delayed.values())
        dupes = self.scheduler.dupes
        return job.snapshot(
            self._pending_requests(delayed),
            dupes.seen,
            self.scheduler.scheduled,
            self._runner.states(),
            self.stats,
            new_seen=dupes.take_journal(),
            # Middlewares write in the meta of requests that left the queue.
            changed=[*self._in_flight.values(), *delayed],
        )

    async def _checkpoints(self, interval: float) -> None:
        """Save the crawl's state every ``interval`` seconds until cancelled."""
        while True:
            await asyncio.sleep(interval)
            try:
                await self.checkpoint()
            except Exception:
                self.stats["checkpoint_errors"] += 1
                log.exception("Saving a checkpoint to %s failed", self.job.path if self.job else None)

    async def checkpoint(self) -> int:
        """Save the crawl's state now, so a crash resumes from here; return the requests saved.

        Items being processed are let through the pipelines first and new ones
        wait meanwhile, so the pipelines' saved state (what ``DedupePipeline``
        saw) matches what they wrote out (``JsonLinesPipeline`` flushes in
        :meth:`Pipeline.checkpoint`). Requests in flight are saved as still to
        do: their pages are fetched again on resume. ``0`` without a ``job_dir``.
        Only what changed since the last checkpoint is written, in a worker thread,
        so the crawl goes on meanwhile.
        """
        if self.job is None:
            return 0
        async with self._checkpointing:
            async with self._runner.paused():
                for p in self.pipelines:
                    await p.checkpoint()
                snapshot = self._snapshot(self.job)
            await asyncio.to_thread(self.job.write, snapshot)
        self.stats["checkpoints"] += 1
        log.debug("Checkpoint: saved %d request(s) to %s", len(snapshot.rows), self.job.path)
        return len(snapshot.rows)

    def progress(self) -> dict[str, int]:
        """Where the crawl stands now: pages, items, queued, in flight, retries waiting, errors."""
        return {
            "pages": self.stats["pages"],
            "items": self.stats["items"],
            "queued": len(self.scheduler),
            "in_flight": len(self._in_flight),
            "retries_waiting": len(self._delayed),
            "errors": self.stats["errors"],
        }

    async def _report(self, interval: float) -> None:
        """Log one progress line every ``interval`` seconds until cancelled."""
        last_pages, last_time = self.stats["pages"], time.monotonic()  # not 0 in a resumed crawl
        while True:
            await asyncio.sleep(interval)
            now, p = time.monotonic(), self.progress()
            per_minute = (p["pages"] - last_pages) / max(now - last_time, 1e-9) * 60
            last_pages, last_time = p["pages"], now
            log.info(
                "%s: %d pages (%.0f/min), %d items, %d queued, %d in flight, %d errors",
                self.spider.name,
                p["pages"],
                per_minute,
                p["items"],
                p["queued"],
                p["in_flight"],
                p["errors"],
            )

    async def _worker(self) -> None:
        wake = self._wake
        while True:
            async with wake:
                while True:
                    # A site that must wait (AutoThrottle) is skipped for one that need not,
                    # so a slow site never ties up every worker while others sit idle.
                    request, wait = self.scheduler.next_ready(self._chain.ready_in)
                    if request is not None:
                        break
                    if wait is None:
                        # Queue empty, nobody busy, no retry pending: nothing can add work any more.
                        if self._active == 0 and not self._delayed:
                            wake.notify_all()
                            return
                        await wake.wait()
                    else:
                        try:
                            await asyncio.wait_for(wake.wait(), wait)
                        except asyncio.TimeoutError:
                            pass  # the soonest site may be contacted now
                self._chain.claim(request)
                self._active += 1
                self._in_flight[id(request)] = request
            try:
                await self._process(request)
            except ResponseSkipped as exc:
                self.stats[f"skipped_{exc.reason}"] += 1
                log.info("%s", exc)
            except Exception as exc:  # one bad page must not stop the crawl
                self.stats["errors"] += 1
                log.warning("Error on %s: %r", request.url, exc)
            finally:
                self._chain.release(request)
                # The site's wait may be shorter now that this request is done: ask again.
                self.scheduler.recheck(request.url)
            # Not reached on cancellation: the request stays in flight, and is saved with the job.
            self._in_flight.pop(id(request), None)
            self._active -= 1
            async with wake:
                wake.notify_all()

    async def _process(self, request: Request) -> None:
        response, ran = await self._chain.process_request(request)
        if response is None:
            try:
                response = await self.fetcher.fetch(request)
            except Exception as exc:
                retry = await self._chain.process_exception(request, exc)
                if retry is not None:
                    await self._reschedule(retry, reason=repr(exc))
                    return
                if request.errback is None or isinstance(exc, ResponseSkipped):
                    raise
                self.stats["errors"] += 1  # the failed fetch; an errback that fails is not another
                try:
                    await self._run_callback(request.errback, exc)
                except Exception as errback_exc:
                    log.warning("Errback for %s failed: %r", request.url, errback_exc)
                return
            self.stats["pages"] += 1
        elif request.meta.get("cached"):
            self.stats["cached"] += 1
        response, follow_up = await self._chain.process_response(request, response, ran)
        if follow_up is not None:
            if (follow_up.meta.get("redirect_times") or 0) > (request.meta.get("redirect_times") or 0):
                await self._follow_redirect(request, follow_up, response.status)
            else:
                await self._reschedule(follow_up, reason=f"status {response.status}")
            return
        # A robots.txt block is otakrawl's own answer, not the site's: never a page to parse.
        blocked = request.meta.get("robots_blocked") or request.meta.get("robots_unreachable")
        handled = (
            frozenset()
            if blocked
            # A list once a saved job is resumed: JSON has no sets.
            else self.spider.handle_statuses | set(request.meta.get("handle_statuses") or ())
        )
        if response.status >= 400 and response.status not in handled:
            if request.meta.get("robots_unreachable"):
                key = "robots_unreachable"
            elif request.meta.get("robots_blocked"):
                key = "robots_blocked"
            else:
                key = f"status_{response.status}"
            self.stats[key] += 1
            if request.errback is not None:
                await self._run_callback(request.errback, response)
            return
        await self._run_callback(request.callback or self.spider.parse, response)

    async def _run_callback(self, callback: Callable[..., Any], arg: Any) -> None:
        """Run a callback or errback and handle everything it yields or returns."""
        async for output in iterate_outputs(callback(arg)):
            await self._handle_output(output)

    def _schedule(self, request: Request) -> bool:
        """Hand a request to the scheduler; count it if its URL is malformed."""
        invalid = self.scheduler.invalid_urls
        queued = self.scheduler.enqueue(request)
        if self.scheduler.invalid_urls != invalid:
            self.stats["invalid_urls"] += 1
        return queued

    async def _enqueue(self, request: Request) -> bool:
        """Queue a request and wake an idle worker."""
        if not self._schedule(request):
            return False
        async with self._wake:
            self._wake.notify()
        return True

    async def _follow_redirect(self, request: Request, target: Request, status: int) -> None:
        """Queue the next hop of a redirect; the scheduler checks it like any new request."""
        if await self._enqueue(target):
            self.stats["redirects"] += 1
            log.debug("Redirected (%d) %s -> %s", status, request.url, target.url)
        else:
            # Off-site, too deep or already crawled: the page is not fetched (again).
            self.stats["redirects_dropped"] += 1
            log.info(
                "Not following redirect from %s to %s: off-site, too deep or a duplicate",
                request.url,
                target.url,
            )

    async def _reschedule(self, request: Request, reason: str) -> None:
        """Queue a retry, after ``meta["retry_delay"]`` seconds if the retry middleware set one."""
        delay = float(request.meta.pop("retry_delay", 0) or 0)
        if delay <= 0:
            await self._enqueue_retry(request, reason)
            return
        task = asyncio.create_task(self._enqueue_later(request, delay, reason))
        self._delayed[task] = request

    async def _enqueue_later(self, request: Request, delay: float, reason: str) -> None:
        try:
            await asyncio.sleep(delay)
            await self._enqueue_retry(request, reason)
        finally:
            task = asyncio.current_task()
            if task is not None:
                self._delayed.pop(task, None)
            # Idle workers re-check: this may have been the last thing they were waiting for.
            async with self._wake:
                self._wake.notify_all()

    async def _enqueue_retry(self, request: Request, reason: str) -> None:
        if await self._enqueue(request):
            self.stats["retries"] += 1
            log.debug("Retrying %s (%s)", request.url, reason)
        else:
            self.stats["retries_dropped"] += 1
            log.warning("Could not re-schedule %s (%s)", request.url, reason)

    async def _handle_output(self, output: Any) -> None:
        if isinstance(output, Request):
            if await self._enqueue(output):
                self.stats["scheduled"] += 1
            return
        if isinstance(output, (list, tuple)):  # an async generator may yield a list too
            for x in output:
                if x is not None:
                    await self._handle_output(x)
            return
        if not isinstance(output, dict):
            # Skip it rather than fail: the rest of the page's output is still good.
            self.stats["invalid_output"] += 1
            log.warning("Ignoring callback output of type %s: %.80r", type(output).__name__, output)
            return
        item = output if isinstance(output, Item) else Item(output)
        processed_item = await self._runner.run(item)
        if processed_item is None:
            return
        item = processed_item
        if self.keep_items:
            self.items.append(item)
        if self._item_sink is not None:
            await self._item_sink(item)
        self.stats["items"] += 1


def crawl(spider: Spider, **engine_kwargs: Any) -> list[Item]:
    """Run a spider synchronously and return its items.

    Uses :func:`asyncio.run`, so it cannot be called from a running event loop
    (e.g. Jupyter); there, use ``await Engine(spider).run()``.
    """
    return asyncio.run(Engine(spider, **engine_kwargs).run())
