"""HttpFetcher: limits, deadline and headers."""

from __future__ import annotations

import asyncio
import importlib.util
from typing import Any

import httpx
import pytest

from otakrawl.core import Request, Response, Spider
from otakrawl.downloader import (
    HttpFetcher,
    RetryMiddleware,
)
from otakrawl.exceptions import ResponseSkipped

from ..conftest import FakeFetcher, run_spider


class OneUrl(Spider):
    start_urls = ["https://site.example/"]


def _fetch(fetcher: HttpFetcher, response: httpx.Response) -> Response:
    async def go() -> Response:
        fetcher.client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: response))
        try:
            return await fetcher.fetch(Request("https://site.example/file"))
        finally:
            await fetcher.close()

    return asyncio.run(go())


def test_fetcher_skips_binary_types() -> None:
    zipped = httpx.Response(200, headers={"Content-Type": "application/zip"}, content=b"PK")
    with pytest.raises(ResponseSkipped) as exc:
        _fetch(HttpFetcher(), zipped)
    assert exc.value.reason == "content_type"
    assert _fetch(HttpFetcher(allowed_types=None), zipped).body == b"PK"


@pytest.mark.parametrize("status", [302, 503])
def test_redirects_and_errors_are_kept_whatever_their_type(status: int) -> None:
    headers = {"Content-Type": "application/octet-stream", "Location": "/b"}
    assert _fetch(HttpFetcher(), httpx.Response(status, headers=headers)).status == status


def test_fetcher_refuses_oversized_bodies() -> None:
    declared = httpx.Response(200, headers={"Content-Type": "text/html"}, content=b"x" * 100)
    with pytest.raises(ResponseSkipped, match="100 bytes"):
        _fetch(HttpFetcher(max_body_size=10), declared)

    async def chunks() -> Any:
        for _ in range(10):
            yield b"x" * 10

    undeclared = httpx.Response(200, headers={"Content-Type": "text/html"}, content=chunks())
    with pytest.raises(ResponseSkipped) as exc:
        _fetch(HttpFetcher(max_body_size=50), undeclared)
    assert exc.value.reason == "too_large"


def test_skipped_responses_are_counted_not_errors() -> None:
    class Skips(FakeFetcher):
        async def fetch(self, request: Request) -> Response:
            raise ResponseSkipped(request.url, "too_large")

    _, engine = run_spider(OneUrl(), Skips(lambda r: (200, "text/html", "")))
    assert engine.stats["skipped_too_large"] == 1
    assert engine.stats["errors"] == 0


@pytest.mark.skipif(importlib.util.find_spec("h2") is not None, reason="h2 is installed")
def test_http2_without_h2_explains_the_extra() -> None:
    with pytest.raises(ImportError, match=r"otakrawl\[http2\]"):
        HttpFetcher(http2=True)


def test_a_trickling_server_hits_the_total_timeout() -> None:
    from otakrawl.exceptions import TransientFetchError

    async def trickle() -> Any:
        while True:
            await asyncio.sleep(0.01)  # each read is quick: only the total deadline helps
            yield b"x"

    slow = httpx.Response(200, headers={"Content-Type": "text/html"}, content=trickle())
    with pytest.raises(TransientFetchError) as exc:
        _fetch(HttpFetcher(total_timeout=0.1), slow)
    assert asyncio.run(RetryMiddleware().process_exception(Request("https://site.example/"), exc.value))


def test_repeated_set_cookie_headers_stay_apart() -> None:
    cookies = [("Set-Cookie", "a=1; Expires=Wed, 21 Oct 2037 07:28:00 GMT"), ("Set-Cookie", "b=2")]
    reply = httpx.Response(200, headers=[*cookies, ("Vary", "Accept"), ("Vary", "Cookie")], content=b"")
    headers = _fetch(HttpFetcher(), reply).headers
    assert headers["set-cookie"].split("\n") == [v for _, v in cookies]
    assert headers["vary"] == "Accept, Cookie"


def test_a_proxy_is_shared_with_robots_txt_and_the_browser() -> None:
    from otakrawl.core import Engine
    from otakrawl.downloader import BrowserFetcher, FetcherRouter, RobotsTxtMiddleware

    proxy = "http://me:p%40ss@proxy.example:8080"
    router = FetcherRouter(http=HttpFetcher(proxy=proxy))
    robots = Engine(OneUrl(), fetcher=router).middlewares[0]
    assert isinstance(robots, RobotsTxtMiddleware) and robots.proxy == proxy
    assert isinstance(router.browser, BrowserFetcher)
    assert router.browser._proxy_settings == {
        "server": "http://proxy.example:8080",
        "username": "me",
        "password": "p@ss",
    }
    assert FetcherRouter().proxy is None


def test_bad_connection_settings_are_refused() -> None:
    from otakrawl.downloader import BrowserFetcher

    with pytest.raises(ValueError, match="max_connections"):
        HttpFetcher(max_connections=0)
    with pytest.raises(ValueError, match="proxy must be a URL"):
        BrowserFetcher(proxy="proxy.example:8080")
