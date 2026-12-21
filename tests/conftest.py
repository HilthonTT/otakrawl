"""Shared test helpers: canned responses instead of the network, and a spider to crawl them."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import Any

import pytest

from otakrawl.core import Engine, Request, Response, Spider
from otakrawl.downloader import BaseFetcher, FetcherRouter

#: (status, content type, body) for one request; a dict or list body is sent as JSON.
Reply = tuple[int, str, Any]


def json_reply(body: Any, status: int = 200) -> Reply:
    return status, "application/json", body


def html_reply(body: str, status: int = 200) -> Reply:
    return status, "text/html; charset=utf-8", body


class FakeFetcher(BaseFetcher):
    """Answers every request with ``handler(request)``, and records what was asked."""

    def __init__(self, handler: Callable[[Request], Reply]) -> None:
        self.handler = handler
        self.requests: list[Request] = []

    @property
    def urls(self) -> list[str]:
        return [r.url for r in self.requests]

    async def fetch(self, request: Request) -> Response:
        self.requests.append(request)
        status, ctype, body = self.handler(request)
        if not isinstance(body, (str, bytes)):
            body = json.dumps(body)
        if isinstance(body, str):
            body = body.encode()
        return Response(request.url, status, {"Content-Type": ctype}, body, request)


def offline(fetcher: BaseFetcher) -> dict[str, Any]:
    """Engine keyword arguments for a crawl that never leaves the process."""
    return {"middlewares": [], "fetcher": FetcherRouter(http=fetcher, auto_escalate=False)}


def run_spider(spider: Spider, fetcher: BaseFetcher, **engine_kwargs: Any) -> tuple[list[Any], Engine]:
    engine = Engine(spider, **{**offline(fetcher), **engine_kwargs})
    items = asyncio.run(engine.run())
    return items, engine


@pytest.fixture(autouse=True)
def _no_network(monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> None:
    """Fail loudly if a test not marked ``network`` (or ``browser``) opens a real HTTP connection."""
    if request.node.get_closest_marker("network") or request.node.get_closest_marker("browser"):
        return
    import httpx

    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("this test tried to use the network; mark it @pytest.mark.network")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", refuse)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", refuse)


def any_page(request: Any) -> Any:
    return html_reply("<p>hi</p>")


class Pages(Spider):
    """Page 0 links to pages 1..5; each page gives one item."""

    name = "pages"
    start_urls = ["https://site.example/0"]

    def parse(self, response: Any) -> Any:
        n = int(response.url.rsplit("/", 1)[1])
        yield {"n": n}
        if n == 0:
            for i in range(1, 6):
                yield response.follow(f"/{i}")
