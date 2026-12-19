"""The engine: outputs, retries, streaming, errbacks and shutdown."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx
import pytest

from otakrawl.core import Engine, Item, Request, Spider
from otakrawl.downloader import FetcherRouter

from ..conftest import FakeFetcher, Pages, any_page, html_reply, offline, run_spider


class OutputSpider(Spider):
    start_urls = ["https://site.example/"]

    async def parse(self, response: Any) -> Any:
        yield [{"a": 1}, Item(b=2)]  # a list yielded from an async generator
        yield "oops"  # not an item: skipped, the rest still counts
        yield 42
        yield {"c": 3}


class StringSpider(Spider):
    start_urls = ["https://site.example/"]

    def parse(self, response: Any) -> Any:
        return "not an item"


def test_engine_keeps_items_around_bad_outputs() -> None:
    items, engine = run_spider(OutputSpider(), FakeFetcher(any_page))
    assert [dict(i) for i in items] == [{"a": 1}, {"b": 2}, {"c": 3}]
    assert engine.stats["invalid_output"] == 2
    assert engine.stats["errors"] == 0


def test_a_returned_string_is_one_bad_output() -> None:
    _, engine = run_spider(StringSpider(), FakeFetcher(any_page))
    assert engine.stats["invalid_output"] == 1


def test_engine_follows_requests_to_max_depth() -> None:
    class Chain(Spider):
        start_urls = ["https://site.example/0"]

        def parse(self, response: Any) -> Any:
            n = int(response.url.rsplit("/", 1)[1])
            yield {"n": n}
            yield response.follow(f"/{n + 1}")

    items, _ = run_spider(Chain(), FakeFetcher(any_page), max_depth=2)
    assert sorted(i["n"] for i in items) == [0, 1, 2]


def test_middlewares_are_closed_even_when_one_fails() -> None:
    from otakrawl.downloader import BaseMiddleware

    closed: list[str] = []

    class Closes(BaseMiddleware):
        def __init__(self, name: str, fail: bool = False) -> None:
            self.name, self.fail = name, fail

        async def close(self) -> None:
            closed.append(self.name)
            if self.fail:
                raise OSError("cannot close")

    with pytest.raises(OSError):
        run_spider(OutputSpider(), FakeFetcher(any_page), middlewares=[Closes("a", fail=True), Closes("b")])
    assert closed == ["a", "b"]


def test_retries_wait_for_their_backoff() -> None:
    from otakrawl.downloader import RetryMiddleware

    calls: list[float] = []

    def flaky(request: Any) -> Any:
        calls.append(time.perf_counter())
        return html_reply("busy", 503) if len(calls) == 1 else html_reply("ok")

    spider = Pages()
    spider.start_urls = ["https://site.example/9"]
    fetcher = FakeFetcher(flaky)
    items, engine = run_spider(spider, fetcher, middlewares=[RetryMiddleware(backoff=0.2)])
    assert [i["n"] for i in items] == [9]
    assert engine.stats["retries"] == 1
    assert calls[1] - calls[0] >= 0.2 * 0.75  # backoff with -25% jitter at most


def test_keep_items_off_still_counts_and_pipelines_run() -> None:
    items, engine = run_spider(Pages(), FakeFetcher(any_page), keep_items=False)
    assert items == []
    assert engine.stats["items"] == 6


def test_stream_yields_every_item() -> None:
    async def collect() -> list[int]:
        engine = Engine(Pages(), **offline(FakeFetcher(any_page)))
        return [item["n"] async for item in engine.stream()]

    assert sorted(asyncio.run(collect())) == [0, 1, 2, 3, 4, 5]


def test_stream_pauses_the_crawl_while_the_consumer_is_behind() -> None:
    class Many(Spider):
        start_urls = ["https://site.example/"]

        def parse(self, response: Any) -> Any:
            for n in range(50):
                yield {"n": n}

    async def consume() -> tuple[list[int], int]:
        engine = Engine(Many(), **offline(FakeFetcher(any_page)))
        seen: list[int] = []
        most_ahead = 0
        async for item in engine.stream(buffer=3):
            seen.append(item["n"])
            await asyncio.sleep(0)  # let the crawl run as far as it may
            await asyncio.sleep(0)
            # Items that left the pipelines but were not consumed yet: the buffer at most,
            # plus the one a worker holds while it waits for room.
            most_ahead = max(most_ahead, engine.stats["items"] - len(seen))
        return seen, most_ahead

    seen, most_ahead = asyncio.run(consume())
    assert seen == list(range(50))
    assert most_ahead <= 3


def test_stream_needs_room_for_one_item() -> None:
    async def go() -> None:
        async for _ in Engine(Pages(), **offline(FakeFetcher(any_page))).stream(buffer=0):
            pass

    with pytest.raises(ValueError, match="buffer"):
        asyncio.run(go())


def test_a_slow_site_does_not_hold_up_another() -> None:
    from otakrawl.downloader import AutoThrottleMiddleware

    class TwoSites(Spider):
        name = "two"

        def start_requests(self) -> Any:
            for i in range(6):
                yield Request(f"https://slow.test/{i}")
            yield Request("https://fast.test/0")

        def parse(self, response: Any) -> Any:
            yield {"url": response.url}

    fetcher = FakeFetcher(any_page)
    throttle = AutoThrottleMiddleware(start_delay=0.1, min_delay=0.1, max_delay=0.1)
    run_spider(TwoSites(), fetcher, concurrency=2, middlewares=[throttle])
    # Before, both workers queued behind slow.test and fast.test came last.
    assert fetcher.urls.index("https://fast.test/0") == 1
    assert not throttle._claims and not throttle._claimed  # every claim was released


def test_a_handled_404_reaches_the_callback() -> None:
    class Lenient(Pages):
        handle_statuses = frozenset({404})

    items, _ = run_spider(Lenient(), FakeFetcher(lambda r: html_reply("gone", 404)))
    assert len(items) == 6


def test_errback_gets_the_last_failed_response() -> None:
    from otakrawl.downloader import RetryMiddleware

    seen: list[int] = []

    class Failing(Spider):
        name = "failing"

        def start_requests(self) -> Any:
            yield Request("https://site.example/x", errback=self.failed)

        def failed(self, failure: Any) -> Any:
            seen.append(failure.status)
            yield {"failed": True}

    fetcher = FakeFetcher(lambda r: html_reply("down", 500))
    items, engine = run_spider(Failing(), fetcher, middlewares=[RetryMiddleware(backoff=0)])
    assert seen == [500] and items == [{"failed": True}]
    assert engine.stats["retries"] == 2


def test_errback_gets_a_failed_fetch() -> None:
    errors: list[Exception] = []

    def refuse(request: Any) -> Any:
        raise httpx.ConnectError("refused")

    class Failing(Spider):
        name = "failing"

        def start_requests(self) -> Any:
            yield Request("https://site.example/x", errback=self.failed)

        def failed(self, failure: Any) -> None:
            errors.append(failure)

    _, engine = run_spider(Failing(), FakeFetcher(refuse))
    assert len(errors) == 1 and isinstance(errors[0], httpx.ConnectError)
    assert engine.stats["errors"] == 1


def test_a_robots_block_is_never_handed_to_the_callback() -> None:
    from otakrawl.core import Response
    from otakrawl.downloader import BaseMiddleware

    class Blocks(BaseMiddleware):
        async def process_request(self, request: Request) -> Response | None:
            request.meta["robots_blocked"] = True
            return Response(request.url, 403, {}, b"", request)

    class Lenient(Pages):
        handle_statuses = frozenset({403})

    failures: list[Any] = []
    spider = Lenient()
    spider.start_requests = lambda: iter([Request("https://site.example/0", errback=failures.append)])  # type: ignore[method-assign]
    items, engine = run_spider(spider, FakeFetcher(any_page), middlewares=[Blocks()])
    assert items == [] and engine.stats["robots_blocked"] == 1
    assert [f.status for f in failures] == [403]


def test_progress_is_logged_while_the_crawl_runs(caplog: pytest.LogCaptureFixture) -> None:
    import logging

    class Slow(FakeFetcher):
        async def fetch(self, request: Any) -> Any:
            await asyncio.sleep(0.03)
            return await super().fetch(request)

    with caplog.at_level(logging.INFO, logger="otakrawl.core.engine"):
        _, engine = run_spider(Pages(), Slow(any_page), concurrency=1, progress_interval=0.05)
    lines = [r.getMessage() for r in caplog.records]
    finished = next(i for i, line in enumerate(lines) if line.startswith("Finished"))
    progress = [i for i, line in enumerate(lines) if "/min)" in line]
    assert progress and max(progress) < finished
    assert engine.progress() == {
        "pages": 6,
        "items": 6,
        "queued": 0,
        "in_flight": 0,
        "retries_waiting": 0,
        "errors": 0,
    }


def test_default_parse_handles_html_json_and_other_types() -> None:
    pages = {
        "https://site.example/": html_reply(
            "<title>Home</title><main><h1>Hi</h1><a href='/api'>api</a> <a href='/logo.png'>logo</a></main>"
        ),
        "https://site.example/api": (200, "application/json", {"ok": True}),
        "https://site.example/logo.png": (200, "image/png", b"\x89PNG"),
    }

    class Site(Spider):
        name = "site"
        start_urls = ["https://site.example/"]

    items, _ = run_spider(Site(), FakeFetcher(lambda r: pages[r.url]), max_depth=1)
    by_url = {i["url"]: i for i in items}
    assert by_url["https://site.example/"]["title"] == "Home"
    assert by_url["https://site.example/"]["markdown"].startswith("# Hi")
    assert by_url["https://site.example/api"]["data"] == {"ok": True}
    assert by_url["https://site.example/logo.png"]["content_type"] == "image/png"


def test_default_parse_keeps_broken_json_as_its_type() -> None:
    class Api(Spider):
        name = "api"
        start_urls = ["https://site.example/api"]

    items, _ = run_spider(Api(), FakeFetcher(lambda r: (200, "application/json", "{not json")))
    assert items == [{"url": "https://site.example/api", "status": 200, "content_type": "application/json"}]


def test_workers_have_stopped_before_anything_is_closed() -> None:
    from otakrawl.downloader import BaseMiddleware

    events: list[str] = []
    stuck = asyncio.Event()

    class Records(BaseMiddleware):
        def release(self, request: Request) -> None:
            events.append("release")

        async def close(self) -> None:
            events.append("close")

    class Hangs(FakeFetcher):
        async def fetch(self, request: Any) -> Any:
            stuck.set()
            await asyncio.Event().wait()

    async def go() -> None:
        engine = Engine(Pages(), middlewares=[Records()], fetcher=FetcherRouter(http=Hangs(any_page)))
        task = asyncio.create_task(engine.run())
        await stuck.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(go())
    assert events == ["release", "close"]


def test_unknown_custom_settings_are_named(caplog: pytest.LogCaptureFixture) -> None:
    class Typo(Pages):
        custom_settings = {"max_pages": 1, "concurency": 2}

    with caplog.at_level("WARNING", logger="otakrawl.core.engine"):
        items, _ = run_spider(Typo(), FakeFetcher(any_page))
    assert len(items) == 1  # the known one still applies
    assert any("'concurency'" in r.getMessage() for r in caplog.records)


def test_an_engine_runs_once() -> None:
    engine = Engine(Pages(), **offline(FakeFetcher(any_page)))
    assert len(asyncio.run(engine.run())) == 6
    with pytest.raises(RuntimeError, match="new Engine"):
        asyncio.run(engine.run())

    async def stream_again() -> None:
        async for _ in engine.stream():
            pass

    with pytest.raises(RuntimeError, match="new Engine"):
        asyncio.run(stream_again())


def test_a_failing_errback_is_one_error() -> None:
    def refuse(request: Any) -> Any:
        raise httpx.ConnectError("refused")

    class Failing(Spider):
        name = "failing"

        def start_requests(self) -> Any:
            yield Request("https://site.example/x", errback=self.failed)

        def failed(self, failure: Any) -> None:
            raise RuntimeError("errback bug")

    _, engine = run_spider(Failing(), FakeFetcher(refuse))
    assert engine.stats["errors"] == 1


def test_malformed_links_are_refused_not_fatal() -> None:
    from otakrawl.core import Response

    page = Request("https://site.example/")
    with pytest.raises(ValueError, match=r"http://\[oops/"):
        page.follow("http://[oops/")
    response = Response(page.url, 200, {"Content-Type": "text/html"}, b"<p>hi</p>", page)
    with pytest.raises(ValueError, match=r"\[oops"):
        response.follow("http://[oops/")

    class Sloppy(Spider):
        start_urls = ["https://site.example/0"]

        def parse(self, response: Any) -> Any:
            yield Request("http://[oops/")  # built by hand, never followed
            yield {"ok": True}
            yield Request("https://site.example:bad/")

    items, engine = run_spider(Sloppy(), FakeFetcher(any_page))
    assert items == [{"ok": True}]
    assert engine.stats["invalid_urls"] == 2 and engine.stats["errors"] == 0
