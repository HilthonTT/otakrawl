"""Resumable crawls: saved jobs and checkpoints."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from otakrawl.core import Engine, Request

from ..conftest import FakeFetcher, Pages, any_page, html_reply, offline, run_spider


def test_an_interrupted_crawl_resumes_where_it_stopped(tmp_path: Path) -> None:
    job = tmp_path / "job"
    stuck = asyncio.Event()

    class Hangs(FakeFetcher):
        async def fetch(self, request: Any) -> Any:
            if request.url.endswith("/3"):
                stuck.set()
                await asyncio.Event().wait()  # never answers: the crawl is cancelled here
            return await super().fetch(request)

    async def interrupted() -> list[str]:
        fetcher = Hangs(any_page)
        task = asyncio.create_task(Engine(Pages(), concurrency=1, job_dir=job, **offline(fetcher)).run())
        await stuck.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return fetcher.urls

    first = asyncio.run(interrupted())
    assert (job / "state.db").exists()

    fetcher = FakeFetcher(any_page)
    items, engine = run_spider(Pages(), fetcher, job_dir=job)
    done_before = {u for u in first if not u.endswith("/3")}
    assert not done_before & set(fetcher.urls)  # nothing fetched twice...
    assert {int(u.rsplit("/", 1)[1]) for u in first} | {i["n"] for i in items} == set(range(6))
    assert engine.stats["resumed"] > 0
    assert engine.stats["pages"] == 6 and engine.stats["items"] == 6  # both runs together
    assert not list(job.iterdir())  # ...and a finished crawl clears its state


def test_a_resumed_crawl_continues_its_output_and_dedupe_state(tmp_path: Path) -> None:
    from otakrawl.pipelines import DedupePipeline, JsonLinesPipeline

    job, out = tmp_path / "job", tmp_path / "out.jsonl"
    stuck = asyncio.Event()

    class Hangs(FakeFetcher):
        async def fetch(self, request: Any) -> Any:
            if request.url.endswith("/3"):
                stuck.set()
                await asyncio.Event().wait()
            return await super().fetch(request)

    def pipelines() -> list[Any]:
        return [DedupePipeline(keys=["n"]), JsonLinesPipeline(out)]

    async def interrupted() -> DedupePipeline:
        pipes = pipelines()
        engine = Engine(Pages(), concurrency=1, job_dir=job, pipelines=pipes, **offline(Hangs(any_page)))
        task = asyncio.create_task(engine.run())
        await stuck.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return pipes[0]

    before = asyncio.run(interrupted()).seen
    assert before and out.read_text("utf-8")
    pipes = pipelines()
    run_spider(Pages(), FakeFetcher(any_page), job_dir=job, pipelines=pipes)
    assert pipes[0].resumed and before <= pipes[0].seen  # what it saw before the stop came back
    lines = [json.loads(line)["n"] for line in out.read_text("utf-8").splitlines()]
    assert sorted(lines) == [0, 1, 2, 3, 4, 5]  # the first run's lines were kept, none twice


def test_a_new_crawl_starts_its_output_afresh(tmp_path: Path) -> None:
    from otakrawl.pipelines import JsonLinesPipeline

    out = tmp_path / "out.jsonl"
    out.write_text('{"old": 1}\n', "utf-8")
    run_spider(Pages(), FakeFetcher(any_page), job_dir=tmp_path / "job", pipelines=[JsonLinesPipeline(out)])
    assert len(out.read_text("utf-8").splitlines()) == 6


def test_a_crawl_that_cannot_start_keeps_the_saved_state(tmp_path: Path) -> None:
    from otakrawl.pipelines import Pipeline

    class Broken(Pipeline):
        async def open(self) -> None:
            raise OSError("disk full")

    from otakrawl.core.jobstate import JobState

    JobState(tmp_path, Pages()).save([Request("https://site.test/a")], {"x"}, 1)
    saved = (tmp_path / "state.db").read_bytes()
    with pytest.raises(OSError):
        run_spider(Pages(), FakeFetcher(any_page), job_dir=tmp_path, pipelines=[Broken()])
    assert (tmp_path / "state.db").read_bytes() == saved


@pytest.mark.parametrize("name", ["state.db", "state.json"])
def test_a_damaged_job_state_says_so(tmp_path: Path, name: str) -> None:
    (tmp_path / name).write_text("{neither JSON nor a database", "utf-8")
    with pytest.raises(ValueError, match="damaged"):
        run_spider(Pages(), FakeFetcher(any_page), job_dir=tmp_path)


def test_a_job_folder_belongs_to_one_spider(tmp_path: Path) -> None:
    from otakrawl.core.jobstate import JobState

    JobState(tmp_path, Pages()).save([], set(), 0)
    other = Pages()
    other.name = "other"
    with pytest.raises(ValueError, match="belongs to spider"):
        run_spider(other, FakeFetcher(any_page), job_dir=tmp_path)


def test_an_errback_survives_a_saved_job(tmp_path: Path) -> None:
    from otakrawl.core.jobstate import JobState

    class WithErrback(Pages):
        def failed(self, failure: Any) -> None:
            pass

    spider = WithErrback()
    state = JobState(tmp_path, spider)
    state.save([Request("https://site.example/1", callback=spider.parse, errback=spider.failed)], set(), 1)
    saved = state.load()
    assert saved is not None and saved.requests[0].errback == spider.failed


def test_meta_sets_survive_a_saved_job(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    from otakrawl.core.jobstate import JobState

    meta = {"handle_statuses": frozenset({404, 410}), "pair": (1, 2), "nested": {"s": {"b", "a"}}}
    state = JobState(tmp_path, Pages())
    with caplog.at_level("WARNING"):
        lost = state.save(
            [
                Request("https://site.example/1", meta=meta),
                Request("https://site.example/x", meta={"o": object()}),
            ],
            set(),
            2,
        )
    assert lost == 1
    assert any(
        "https://site.example/x" in r.getMessage() and "meta" in r.getMessage() for r in caplog.records
    )
    saved = state.load()
    assert saved is not None and len(saved.requests) == 1
    assert saved.requests[0].meta == {
        "handle_statuses": [404, 410],
        "pair": [1, 2],
        "nested": {"s": ["a", "b"]},
    }

    # Resumed, the list still lets the 404 through to the callback.
    items, _ = run_spider(Pages(), FakeFetcher(lambda r: html_reply("gone", 404)), job_dir=tmp_path)
    assert [i["n"] for i in items] == [1]


def test_a_saved_job_with_a_vanished_callback_says_what_to_do(tmp_path: Path) -> None:
    from otakrawl.core.jobstate import JobState

    class Old(Pages):
        def parse_detail(self, response: Any) -> Any:
            yield {}

    old = Old()
    JobState(tmp_path, old).save([Request("https://site.example/1", callback=old.parse_detail)], set(), 1)
    with pytest.raises(ValueError, match=r"state\.db.*parse_detail.*delete it"):
        run_spider(Pages(), FakeFetcher(any_page), job_dir=tmp_path)


def test_a_killed_crawl_resumes_from_its_last_checkpoint(tmp_path: Path) -> None:
    from otakrawl.pipelines import DedupePipeline, JsonLinesPipeline

    job, out = tmp_path / "job", tmp_path / "out.jsonl"
    stuck = asyncio.Event()

    class Hangs(FakeFetcher):
        async def fetch(self, request: Any) -> Any:
            if request.url.endswith("/3"):
                stuck.set()
                await asyncio.Event().wait()
            return await super().fetch(request)

    def pipelines() -> list[Any]:
        # Batches far larger than the crawl, and no timed flush: only checkpoints write.
        return [DedupePipeline(keys=["n"]), JsonLinesPipeline(out, flush_every=1000, flush_interval=3600)]

    async def killed() -> tuple[bytes, str]:
        engine = Engine(
            Pages(),
            concurrency=1,
            job_dir=job,
            pipelines=pipelines(),
            checkpoint_interval=0.02,
            **offline(Hangs(any_page)),
        )
        task = asyncio.create_task(engine.run())
        await stuck.wait()

        async def saved(count: int) -> None:
            while engine.stats["checkpoints"] < count:
                await asyncio.sleep(0.01)

        # Two more, however slow the disk: the first may have begun before the crawl got stuck.
        await asyncio.wait_for(saved(engine.stats["checkpoints"] + 2), 30)
        async with engine._checkpointing:  # not while the next one is being written
            # What a kill -9 now would leave on disk.
            on_disk = (job / "state.db").read_bytes(), out.read_text("utf-8")
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return on_disk

    state, lines = asyncio.run(killed())
    assert sorted(json.loads(line)["n"] for line in lines.splitlines()) == [0, 1, 2]
    assert b"https://site.example/3" in state  # in flight when saved: not lost
    (job / "state.db").write_bytes(state)
    out.write_text(lines + '{"n": 9', "utf-8")  # and a line cut off by the kill
    run_spider(Pages(), FakeFetcher(any_page), job_dir=job, pipelines=pipelines())
    written = out.read_text("utf-8").splitlines()
    assert written[3] == '{"n": 9'
    assert sorted(json.loads(line)["n"] for line in written[:3] + written[4:]) == [0, 1, 2, 3, 4, 5]


# --- what a save writes ---------------------------------------------------------------------


def _job(path: Path) -> Any:
    from otakrawl.core.jobstate import JobState

    return JobState(path, Pages())


def test_a_checkpoint_writes_only_what_changed(tmp_path: Path) -> None:
    job = _job(tmp_path)
    a, b, c = (Request(f"https://site.example/{x}") for x in "abc")
    job.save([a, b], {"a", "b"}, 2)
    a.meta["tried"] = 1  # in flight now: middlewares wrote in its meta
    snapshot = job.snapshot([a, c], {"a", "b", "c"}, 3, new_seen=["c"], changed=[a])
    assert not snapshot.full and snapshot.seen == ["c"]
    assert [seq for seq, _ in snapshot.insert] == [1, 3] and snapshot.delete == [(2,)]
    assert job.write(snapshot)
    saved = _job(tmp_path).load()
    assert [r.url for r in saved.requests] == [a.url, c.url] and saved.requests[0].meta == {"tried": 1}
    assert saved.seen == {"a", "b", "c"} and saved.scheduled == 3


def test_a_resumed_job_goes_on_writing_only_changes(tmp_path: Path) -> None:
    _job(tmp_path).save([Request("https://site.example/a"), Request("https://site.example/b")], {"a", "b"}, 2)
    job = _job(tmp_path)
    saved = job.load()
    snapshot = job.snapshot(saved.requests[1:], saved.seen, 2, new_seen=[])
    assert (snapshot.full, snapshot.insert, snapshot.delete, snapshot.seen) == (False, [], [(1,)], [])


def test_fingerprints_added_behind_the_journal_are_saved_too(tmp_path: Path) -> None:
    job = _job(tmp_path)
    job.save([], {"a"}, 1)
    job.write(job.snapshot([], {"a", "b", "c"}, 1, new_seen=["b"]))
    assert _job(tmp_path).load().seen == {"a", "b", "c"}


def test_a_failed_write_is_made_good_by_the_next(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import sqlite3

    from otakrawl.core import jobstate

    job = _job(tmp_path)
    kept, new = Request("https://site.example/a"), Request("https://site.example/b")
    job.save([kept], {"a"}, 1)

    def full_disk(*args: Any, **kwargs: Any) -> Any:
        raise sqlite3.OperationalError("database or disk is full")

    with monkeypatch.context() as patch:
        patch.setattr(jobstate.sqlite3, "connect", full_disk)
        with pytest.raises(sqlite3.OperationalError):
            job.write(job.snapshot([kept, new], {"a", "b"}, 2, new_seen=["b"]))
    assert [r.url for r in _job(tmp_path).load().requests] == [kept.url]  # as before the failure
    job.write(job.snapshot([kept, new], {"a", "b"}, 2, new_seen=[]))
    saved = _job(tmp_path).load()
    assert [r.url for r in saved.requests] == [kept.url, new.url] and saved.seen == {"a", "b"}


def test_an_outdated_snapshot_is_not_written(tmp_path: Path) -> None:
    """A checkpoint cancelled before its thread began must not undo the final save, nor a clear."""
    job = _job(tmp_path)
    late = job.snapshot([Request("https://site.example/old")], {"old"}, 1)
    job.save([Request("https://site.example/new")], {"new"}, 1)
    assert job.write(late) is False
    assert _job(tmp_path).load().seen == {"new"}
    late = job.snapshot([], {"old"}, 1)
    job.clear()
    assert job.write(late) is False and not list(tmp_path.iterdir())


def test_a_job_saved_by_an_earlier_version_resumes(tmp_path: Path) -> None:
    request = {"url": "https://site.example/4", "callback": "parse"}
    old = {"version": 1, "spider": "pages", "scheduled": 6, "seen": ["x"], "requests": [request]}
    (tmp_path / "state.json").write_text(json.dumps(old), "utf-8")
    job = _job(tmp_path)
    saved = job.load()
    assert saved.seen == {"x"} and saved.scheduled == 6
    job.save(saved.requests, saved.seen, saved.scheduled)
    assert [p.name for p in tmp_path.iterdir()] == ["state.db"]  # replaced
    items, _ = run_spider(Pages(), FakeFetcher(any_page), job_dir=tmp_path)
    assert [i["n"] for i in items] == [4]
