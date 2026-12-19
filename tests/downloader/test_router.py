"""FetcherRouter: when a page is fetched again in the browser."""

from __future__ import annotations

import asyncio

import pytest

from otakrawl.core import Request, Response
from otakrawl.downloader import (
    FetcherRouter,
)

from ..conftest import FakeFetcher


def _escalations(content_type: str, status: int = 403, body: str = "x" * 5000) -> int:
    browser = FakeFetcher(lambda r: (200, "text/html", "<p>rendered</p>"))
    blocked = FakeFetcher(lambda r: (status, content_type, body))
    asyncio.run(FetcherRouter(http=blocked, browser=browser).fetch(Request("https://api.example/x")))
    return len(browser.requests)


def test_json_errors_are_not_sent_to_the_browser() -> None:
    assert _escalations("application/json") == 0
    assert _escalations("application/json", 503) == 0


def test_blocked_html_is_escalated() -> None:
    assert _escalations("text/html; charset=utf-8") == 1


def test_an_overloaded_server_is_not_escalated_but_a_challenge_is() -> None:
    # A plain 503 is a busy server: Retry tries again later, a browser would only add load.
    assert _escalations("text/html", 503) == 0
    challenge = "<title>Just a moment...</title><script src='/cdn-cgi/challenge-platform/x.js'></script>"
    assert _escalations("text/html", 503, challenge) == 1


@pytest.mark.parametrize("status", [301, 302, 307, 404])
def test_redirects_and_error_pages_with_scripts_are_not_escalated(status: int) -> None:
    # Chromium would follow the redirect itself, past robots.txt and allowed_domains.
    assert _escalations("text/html", status, "<script>location='https://elsewhere.example/'</script>") == 0
    assert _escalations("text/html", 200, "<script>render()</script>") == 1  # an empty JS shell


class FailingBrowser(FakeFetcher):
    async def fetch(self, request: Request) -> Response:
        self.requests.append(request)
        raise RuntimeError("the browser was blocked too")


@pytest.mark.parametrize("browser_fails", ["raises", "blocked"])
def test_an_origin_the_browser_cannot_pass_stops_being_escalated(browser_fails: str) -> None:
    blocked = FakeFetcher(lambda r: (403, "text/html", "x" * 5000))
    browser = (
        FailingBrowser(lambda r: (200, "text/html", ""))
        if browser_fails == "raises"
        else FakeFetcher(lambda r: (403, "text/html", "x" * 5000))
    )
    router = FetcherRouter(http=blocked, browser=browser, max_failed_escalations=2)

    async def go(*urls: str) -> None:
        for url in urls:
            await router.fetch(Request(url))

    asyncio.run(go(*(f"https://wall.example/{i}" for i in range(5))))
    assert len(browser.requests) == 2  # then the HTTP answer is kept, without a render
    assert len(blocked.requests) == 5
    assert not router.escalates_to("https://wall.example/next")
    assert router.escalates_to("https://other.example/")  # counted per origin
    asyncio.run(go("https://other.example/"))
    assert len(browser.requests) == 3


def test_a_successful_escalation_resets_the_count() -> None:
    outcomes = iter([RuntimeError("flaky"), None, RuntimeError("flaky"), RuntimeError("flaky")])

    class Flaky(FakeFetcher):
        async def fetch(self, request: Request) -> Response:
            error = next(outcomes)
            if error is not None:
                raise error
            return await super().fetch(request)

    blocked = FakeFetcher(lambda r: (403, "text/html", "x" * 5000))
    browser = Flaky(lambda r: (200, "text/html", "<p>rendered</p>" * 300))
    router = FetcherRouter(http=blocked, browser=browser, max_failed_escalations=2)

    async def go() -> list[Response]:
        return [await router.fetch(Request(f"https://site.example/{i}")) for i in range(4)]

    responses = asyncio.run(go())
    assert [r.status for r in responses] == [403, 200, 403, 403]
    assert not router.escalates_to("https://site.example/")  # two failures after the success
    assert FetcherRouter(http=blocked, browser=browser, max_failed_escalations=None).escalates_to(
        "https://a.example/"
    )
    with pytest.raises(ValueError):
        FetcherRouter(http=blocked, max_failed_escalations=0)
