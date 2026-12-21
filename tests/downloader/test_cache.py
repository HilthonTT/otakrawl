"""HttpCacheMiddleware: replaying responses from disk."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from otakrawl.core import Request, Response
from otakrawl.downloader import (
    DefaultHeadersMiddleware,
)

from ..conftest import FakeFetcher, Pages, any_page, run_spider


def test_http_cache_replays_responses(tmp_path: Path) -> None:
    first = FakeFetcher(any_page)
    run_spider(Pages(), first, cache_dir=tmp_path)
    again = FakeFetcher(any_page)
    items, engine = run_spider(Pages(), again, cache_dir=tmp_path)
    assert len(first.requests) == 6
    assert again.requests == []
    assert len(items) == 6 and engine.stats["cached"] == 6


def test_http_cache_keys_vary_by_the_named_headers(tmp_path: Path) -> None:
    from otakrawl.downloader import HttpCacheMiddleware

    en = Request("https://site.example/a", headers={"Accept-Language": "en"})
    ja = Request("https://site.example/a", headers={"accept-language": "ja"})
    plain = HttpCacheMiddleware(tmp_path)
    assert plain.path_for(en) == plain.path_for(ja) == plain.path_for(Request(en.url))  # keys unchanged
    varied = HttpCacheMiddleware(tmp_path, vary=["Accept-Language"])
    assert varied.path_for(en) != varied.path_for(ja)
    assert varied.path_for(en) == varied.path_for(Request(en.url, headers={"ACCEPT-LANGUAGE": "en"}))


def test_http_cache_leaves_logged_in_requests_alone(tmp_path: Path) -> None:
    from otakrawl.downloader import HttpCacheMiddleware

    class LoggedIn(Pages):
        def start_requests(self) -> Any:
            yield Request("https://site.example/9", headers={"Authorization": "Bearer x"})

    run_spider(LoggedIn(), FakeFetcher(any_page), cache_dir=tmp_path / "default")
    assert not list((tmp_path / "default").rglob("*.json"))
    cache = HttpCacheMiddleware(tmp_path / "private", cache_private=True)
    run_spider(LoggedIn(), FakeFetcher(any_page), middlewares=[cache])
    assert len(list((tmp_path / "private").rglob("*.json"))) == 1


def _cached_crawl(tmp: Any, cache: Any, url: str = "https://site.example/") -> Response | None:
    """One request through [cache, default headers] as the engine runs them; returns a cache hit."""

    async def go() -> Response | None:
        headers = DefaultHeadersMiddleware()
        request = Request(url)
        hit = await cache.process_request(request)
        if hit is not None:
            return hit
        await headers.process_request(request)  # fills Accept-Language after the lookup
        response = Response(url, 200, {"Content-Type": "text/html"}, b"page", request)
        await cache.process_response(request, response)
        cache.release(request)
        return None

    return asyncio.run(go())


def test_cache_vary_on_a_default_header_hits(tmp_path: Any) -> None:
    from otakrawl.downloader import HttpCacheMiddleware

    cache = HttpCacheMiddleware(tmp_path, vary=["accept-language"])
    assert _cached_crawl(tmp_path, cache) is None
    hit = _cached_crawl(tmp_path, cache)
    assert hit is not None and hit.body == b"page" and hit.request.meta["cached"] is True
    assert cache._paths == {}


def test_a_failed_cache_write_keeps_the_response(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from otakrawl.downloader import HttpCacheMiddleware

    cache = HttpCacheMiddleware(tmp_path)

    def full(*args: Any) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(cache, "_write", full)
    request = Request("https://site.example/")
    response = Response(request.url, 200, {}, b"page", request)
    assert asyncio.run(cache.process_response(request, response)) is response


def test_concurrent_cache_writes_do_not_collide(tmp_path: Any) -> None:
    from otakrawl.downloader import HttpCacheMiddleware

    cache = HttpCacheMiddleware(tmp_path)
    request = Request("https://site.example/")

    async def go() -> None:
        responses = [Response(request.url, 200, {}, b"page%d" % i, request) for i in range(20)]
        await asyncio.gather(*(cache.process_response(request, r) for r in responses))

    asyncio.run(go())
    files = [p.name for p in tmp_path.rglob("*") if p.is_file()]
    assert files == [cache.path_for(request).name]  # no temporary file left behind


def test_expired_cache_entries_are_deleted(tmp_path: Any) -> None:
    from otakrawl.downloader import HttpCacheMiddleware

    cache = HttpCacheMiddleware(tmp_path, expiration=60)
    request = Request("https://site.example/")
    path = cache.path_for(request)
    HttpCacheMiddleware._write(
        path, {"time": 0, "url": request.url, "status": 200, "headers": {}, "body": ""}
    )
    assert asyncio.run(cache.process_request(request)) is None
    assert not path.exists()


def test_http_cache_keeps_the_content_signal(tmp_path: Path) -> None:
    from otakrawl.downloader import BaseMiddleware

    class Signal(BaseMiddleware):  # what RobotsTxtMiddleware does
        async def process_request(self, request: Request) -> None:
            request.meta["content_signal"] = {"ai-input": "no"}

    class Seen(Pages):
        def parse(self, response: Any) -> Any:
            yield {"signal": response.request.meta.get("content_signal")}

    for _ in range(2):
        items, engine = run_spider(Seen(), FakeFetcher(any_page), cache_dir=tmp_path, middlewares=[Signal()])
        assert items == [{"signal": {"ai-input": "no"}}]
    assert engine.stats["cached"] == 1


def test_http_cache_refetches_entries_saved_without_a_signal(tmp_path: Path) -> None:
    run_spider(Pages(), FakeFetcher(any_page), cache_dir=tmp_path)
    for path in tmp_path.rglob("*.json"):
        entry = json.loads(path.read_text("utf-8"))
        del entry["content_signal"]
        path.write_text(json.dumps(entry), "utf-8")
    again = FakeFetcher(any_page)
    run_spider(Pages(), again, cache_dir=tmp_path)
    assert len(again.requests) == 6


def test_a_retry_is_stored_under_the_key_of_the_first_attempt(tmp_path: Any) -> None:
    from otakrawl.downloader import HttpCacheMiddleware, RetryMiddleware

    cache = HttpCacheMiddleware(tmp_path, vary=["accept-language"])
    url = "https://site.example/"

    async def go() -> None:
        request = Request(url)
        assert await cache.process_request(request) is None
        await DefaultHeadersMiddleware().process_request(request)  # fills Accept-Language
        failed = Response(url, 503, {}, b"", request)
        await cache.process_response(request, failed)
        cache.release(request)
        retry = await RetryMiddleware(backoff=0).process_response(request, failed)
        assert isinstance(retry, Request)
        assert await cache.process_request(retry) is None
        await cache.process_response(retry, Response(url, 200, {"Content-Type": "text/html"}, b"page", retry))
        cache.release(retry)

    asyncio.run(go())
    assert _cached_crawl(tmp_path, cache) is not None  # a fresh run finds it


def test_a_cache_key_in_copied_meta_is_not_reused(tmp_path: Any) -> None:
    from otakrawl.downloader import HttpCacheMiddleware

    cache = HttpCacheMiddleware(tmp_path)
    first = Request("https://site.example/a")
    asyncio.run(cache.process_request(first))
    other = Request("https://site.example/b", meta=dict(first.meta))  # a spider passing meta on
    asyncio.run(cache.process_request(other))
    assert other.meta["cache_key"][1] == cache.path_for(other).stem != first.meta["cache_key"][1]
