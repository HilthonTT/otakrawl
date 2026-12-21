"""RedirectMiddleware: every hop is checked like a link."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest

from otakrawl.core import Request, Response, Spider
from otakrawl.downloader import (
    AutoThrottleMiddleware,
    HttpFetcher,
    RedirectMiddleware,
)
from otakrawl.exceptions import ResponseSkipped


def _redirect(
    status: int, location: str, request: Request | None = None, mw: RedirectMiddleware | None = None
) -> Response | Request:
    request = request or Request("https://site.example/old")
    response = Response(request.url, status, {"Location": location}, b"", request)
    return asyncio.run((mw or RedirectMiddleware()).process_response(request, response))


def test_a_redirect_is_a_new_request_with_its_history() -> None:
    def parse(response: Response) -> None:
        pass

    start = Request("https://site.example/old", callback=parse, depth=2, priority=5, meta={"page": 1})
    hop = _redirect(301, "/new", start)
    assert isinstance(hop, Request)
    assert hop.url == "https://site.example/new"
    assert (hop.callback, hop.depth, hop.priority) == (parse, 2, 5)
    assert hop.meta == {"page": 1, "redirect_times": 1, "redirect_urls": ["https://site.example/old"]}
    again = _redirect(302, "https://site.example/newest", hop)
    assert isinstance(again, Request)
    assert again.meta["redirect_urls"] == ["https://site.example/old", "https://site.example/new"]
    assert start.meta == {"page": 1}  # the original request is left as it was


def test_a_redirect_changes_the_method_as_browsers_do() -> None:
    post = Request.post_json("https://site.example/form", {"q": 1})
    for status, method in ((301, "GET"), (302, "GET"), (303, "GET"), (307, "POST"), (308, "POST")):
        hop = _redirect(status, "/done", post)
        assert isinstance(hop, Request)
        assert hop.method == method, status
        assert (hop.body is None) == (method == "GET")
        assert ("Content-Type" in hop.headers) == (method == "POST")


def test_credentials_stay_with_their_origin() -> None:
    secret = Request("https://site.example/a", headers={"Authorization": "x", "cookie": "y", "Accept": "*/*"})
    same = _redirect(302, "/b", secret)
    other = _redirect(302, "https://cdn.example/b", secret)
    assert isinstance(same, Request) and isinstance(other, Request)
    assert same.headers == secret.headers
    assert other.headers == {"Accept": "*/*"}


def test_a_retried_request_redirects_like_a_new_one() -> None:
    retried = Request(
        "https://site.example/a", dont_filter=True, meta={"retry_times": 1, "cached": True, "keep": 1}
    )
    hop = _redirect(301, "/b", retried)
    assert isinstance(hop, Request)
    assert hop.meta == {"keep": 1, "redirect_times": 1, "redirect_urls": ["https://site.example/a"]}
    assert not hop.dont_filter  # the new URL must pass the duplicate filter
    kept = _redirect(301, "/b", Request("https://site.example/a", dont_filter=True))
    assert isinstance(kept, Request) and kept.dont_filter  # the spider's own choice is kept


def test_what_is_not_redirected_goes_to_the_callback() -> None:
    assert isinstance(_redirect(304, "/b"), Response)
    assert isinstance(_redirect(302, ""), Response)
    assert isinstance(_redirect(302, "ftp://site.example/b"), Response)
    assert isinstance(
        _redirect(302, "/b", Request("https://site.example/a", meta={"dont_redirect": True})), Response
    )


def test_too_many_redirects_are_skipped() -> None:
    deep = Request("https://site.example/a", meta={"redirect_times": 3})
    with pytest.raises(ResponseSkipped) as exc:
        _redirect(302, "/b", deep, RedirectMiddleware(max_redirects=3))
    assert exc.value.reason == "too_many_redirects"


def _serve(monkeypatch: pytest.MonkeyPatch, pages: dict[str, httpx.Response]) -> list[str]:
    """Answer every httpx request in the process from ``pages``; returns the URLs asked for."""
    asked: list[str] = []

    async def handle(self: Any, request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        return pages.get(str(request.url), httpx.Response(404))

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    return asked


def _moved(location: str, status: int = 302) -> httpx.Response:
    return httpx.Response(status, headers={"Location": location})


def _html(body: str) -> httpx.Response:
    return httpx.Response(200, headers={"Content-Type": "text/html"}, text=body)


def test_the_fetcher_leaves_redirects_to_the_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    _serve(
        monkeypatch,
        {"https://site.example/old": _moved("/new", 301), "https://site.example/new": _html("hi")},
    )

    async def fetch(fetcher: HttpFetcher) -> Response:
        try:
            return await fetcher.fetch(Request("https://site.example/old"))
        finally:
            await fetcher.close()

    assert asyncio.run(fetch(HttpFetcher())).status == 301
    followed = asyncio.run(fetch(HttpFetcher(follow_redirects=True)))
    assert (followed.status, followed.url) == (200, "https://site.example/new")


def test_every_redirect_hop_is_checked_like_a_link(monkeypatch: pytest.MonkeyPatch) -> None:
    from otakrawl.core import Engine

    links = ["/old", "/moved-off", "/moved-private", "/loop-a"]
    asked = _serve(
        monkeypatch,
        {
            "https://site.example/robots.txt": httpx.Response(
                200, text="User-agent: *\nDisallow: /private\n"
            ),
            "https://site.example/": _html("".join(f'<a href="{u}">x</a>' for u in links)),
            "https://site.example/old": _moved("/new", 301),
            "https://site.example/new": _html("new"),
            "https://site.example/moved-off": _moved("https://elsewhere.example/x"),
            "https://site.example/moved-private": _moved("/private/x"),
            "https://site.example/loop-a": _moved("/loop-b"),
            "https://site.example/loop-b": _moved("/loop-a"),
        },
    )

    class Site(Spider):
        start_urls = ["https://site.example/"]
        allowed_domains = ["site.example"]

        def parse(self, response: Response) -> Any:
            yield {"url": response.url, "via": response.request.meta.get("redirect_urls")}
            if response.url == self.start_urls[0]:
                for href in response.selector.links():
                    yield response.follow(href)

    engine = Engine(Site(), max_pages=5, progress_interval=None)  # the default middleware stack
    for mw in engine.middlewares:
        if isinstance(mw, AutoThrottleMiddleware):
            mw.start_delay = mw.min_delay = 0.0
    items = asyncio.run(engine.run())

    assert sorted((i["url"], i["via"]) for i in items) == [
        ("https://site.example/", None),
        ("https://site.example/new", ["https://site.example/old"]),
    ]
    assert not [u for u in asked if "elsewhere" in u or "/private" in u]
    assert asked.count("https://site.example/loop-a") == 1
    assert engine.stats["redirects"] == 3  # old -> new, moved-private -> private/x, loop-a -> loop-b
    assert engine.stats["redirects_dropped"] == 2  # off-site, and the way back to loop-a
    assert engine.stats["robots_blocked"] == 1


def test_dont_filter_survives_a_retry_then_a_redirect() -> None:
    from otakrawl.downloader import RetryMiddleware

    async def hop(request: Request) -> Any:
        retry = await RetryMiddleware().process_response(
            request, Response(request.url, 503, {}, b"", request)
        )
        assert isinstance(retry, Request)
        return await RedirectMiddleware().process_response(
            retry, Response(retry.url, 302, {"Location": "/new"}, b"", retry)
        )

    asked = asyncio.run(hop(Request("https://site.example/old", dont_filter=True)))
    plain = asyncio.run(hop(Request("https://site.example/old")))
    assert asked.dont_filter is True and plain.dont_filter is False
    assert "dont_filter_requested" not in asked.meta
