"""BrowserFetcher, with Playwright faked."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from otakrawl.core import Request, Response
from otakrawl.downloader import (
    RetryMiddleware,
)


class FakePage:
    def __init__(self) -> None:
        self.url = ""
        self.routes: list[str] = []
        self.handler: Any = None
        self.closed = False

    async def route(self, pattern: str, handler: Any) -> None:
        self.routes.append(pattern)
        self.handler = handler

    async def goto(self, url: str, wait_until: str) -> Any:
        self.url = url + "#rendered"

        class Reply:
            status = 201
            headers = {"Content-Type": "text/html; charset=shift_jis", "x-served-by": "edge"}

        return Reply()

    async def wait_for_load_state(self, state: str, timeout: int) -> None:
        raise TimeoutError("still busy")  # live pages never go idle: the fetcher carries on

    async def wait_for_selector(self, selector: str, timeout: int) -> None:
        pass

    async def content(self) -> str:
        return "<html><body><p>ナルト</p></body></html>"

    async def close(self) -> None:
        self.closed = True


def browser_with(page: FakePage, **kwargs: Any) -> Any:
    from otakrawl.downloader import BrowserFetcher

    class Closable:
        def __init__(self) -> None:
            self.closed = False
            self.connected = True

        def is_connected(self) -> bool:
            return self.connected

        async def new_page(self) -> FakePage:
            return page

        async def close(self) -> None:
            self.closed = True

        async def stop(self) -> None:
            self.closed = True

    fetcher = BrowserFetcher(**kwargs)
    fetcher._context, fetcher._browser, fetcher._pw = Closable(), Closable(), Closable()
    return fetcher


def test_browser_fetcher_renders_a_page() -> None:
    page = FakePage()
    fetcher = browser_with(page, wait_selector="p")

    async def go() -> Response:
        response = await fetcher.fetch(Request("https://site.example/", headers={"X-Test": "1"}))
        await fetcher.close()
        return response

    response = asyncio.run(go())
    assert response.status == 201 and response.url == "https://site.example/#rendered"
    assert response.header("content-type") == "text/html; charset=utf-8"  # the DOM, re-encoded
    assert response.header("x-served-by") == "edge"
    assert "ナルト" in response.text
    assert page.routes == ["**/*"] and page.closed
    assert fetcher._context is None and fetcher._pw is None


class FakeRoute:
    """A request of the page, as Playwright's route handler sees it."""

    def __init__(self, url: str, resource_type: str = "script") -> None:
        class Sub:
            pass

        self.request = Sub()
        self.request.url = url  # type: ignore[attr-defined]
        self.request.resource_type = resource_type  # type: ignore[attr-defined]
        self.request.headers = {"user-agent": "Chromium", "accept": "*/*"}  # type: ignore[attr-defined]
        self.outcome: Any = None

    async def abort(self) -> None:
        self.outcome = "aborted"

    async def continue_(self, headers: dict[str, str] | None = None) -> None:
        self.outcome = headers


def test_browser_sends_request_headers_only_to_their_own_origin() -> None:
    page = FakePage()
    fetcher = browser_with(page)
    secret = {"Authorization": "Bearer t", "User-Agent": "Me/1.0"}
    asyncio.run(fetcher.fetch(Request("https://site.example/page", headers=secret)))
    routes = {
        "own": FakeRoute("https://site.example/page", "document"),
        "own_api": FakeRoute("https://site.example/api/x", "fetch"),
        "tracker": FakeRoute("https://tracker.example/t.js"),
        "other_port": FakeRoute("https://site.example:8443/x"),
        "image": FakeRoute("https://site.example/logo.png", "image"),
    }

    async def route_all() -> None:
        for route in routes.values():
            await page.handler(route)

    asyncio.run(route_all())
    expected = {"user-agent": "Me/1.0", "accept": "*/*", "authorization": "Bearer t"}
    assert routes["own"].outcome == expected and routes["own_api"].outcome == expected
    assert routes["tracker"].outcome is None and routes["other_port"].outcome is None  # unchanged
    assert routes["image"].outcome == "aborted"


def test_browser_caps_the_pages_open_at_once() -> None:
    peak = {"now": 0, "max": 0}

    class Slow(FakePage):
        async def goto(self, url: str, wait_until: str) -> Any:
            peak["now"] += 1
            peak["max"] = max(peak["max"], peak["now"])
            await asyncio.sleep(0.01)
            peak["now"] -= 1
            return await super().goto(url, wait_until)

    fetcher = browser_with(Slow(), max_open_pages=2)

    async def go() -> None:
        await asyncio.gather(*(fetcher.fetch(Request(f"https://site.example/{i}")) for i in range(6)))

    asyncio.run(go())
    assert peak["max"] == 2
    with pytest.raises(ValueError):
        browser_with(FakePage(), max_open_pages=0)


class PlaywrightError(Exception):
    """Stands in for playwright's own errors, recognised by their module."""


PlaywrightError.__module__ = "playwright._impl._errors"


class PlaywrightTimeout(PlaywrightError):
    pass


PlaywrightTimeout.__name__ = "TimeoutError"
PlaywrightTimeout.__module__ = PlaywrightError.__module__


@pytest.mark.parametrize(
    ("error", "transient"),
    [
        (PlaywrightTimeout("Timeout 30000ms exceeded"), True),
        (PlaywrightError("page.goto: net::ERR_CONNECTION_RESET at https://x"), True),
        (PlaywrightError("page.goto: net::ERR_ABORTED at https://x"), False),
        (PlaywrightError("Target page, context or browser has been closed"), False),
        (KeyError("a bug of ours"), False),
    ],
)
def test_browser_timeouts_and_network_errors_are_retried(error: Exception, transient: bool) -> None:
    from otakrawl.exceptions import TransientFetchError

    class Failing(FakePage):
        async def goto(self, url: str, wait_until: str) -> Any:
            raise error

    page = Failing()
    with pytest.raises(Exception) as caught:
        asyncio.run(browser_with(page).fetch(Request("https://site.example/")))
    assert page.closed
    assert isinstance(caught.value, TransientFetchError) is transient
    if transient:
        assert caught.value.__cause__ is error
        retry = asyncio.run(
            RetryMiddleware().process_exception(Request("https://site.example/"), caught.value)
        )
        assert retry is not None and retry.meta["retry_times"] == 1
    else:
        assert caught.value is error


def test_a_missing_wait_selector_is_not_retried() -> None:
    from otakrawl.exceptions import SelectorNotFound

    class NoSuchElement(FakePage):
        async def wait_for_selector(self, selector: str, timeout: int) -> None:
            self.waited = timeout
            raise PlaywrightTimeout(f"Timeout {timeout}ms exceeded")

    page = NoSuchElement()
    fetcher = browser_with(page, wait_selector=".chapter", selector_timeout_ms=500)
    with pytest.raises(SelectorNotFound) as caught:
        asyncio.run(fetcher.fetch(Request("https://site.example/")))
    assert caught.value.selector == ".chapter" and isinstance(caught.value.__cause__, PlaywrightTimeout)
    assert page.waited == 500 and page.closed
    assert (
        asyncio.run(RetryMiddleware().process_exception(Request("https://site.example/"), caught.value))
        is None
    )


def test_a_crash_while_rendering_is_retried() -> None:
    from otakrawl.exceptions import TransientFetchError

    page = FakePage()
    fetcher = browser_with(page)

    class Crashing(FakePage):
        async def goto(self, url: str, wait_until: str) -> Any:
            fetcher._browser.connected = False
            raise PlaywrightError("Target page, context or browser has been closed")

        async def close(self) -> None:
            raise PlaywrightError("Target closed")  # the page went with the browser

    fetcher._context.new_page = lambda: _ready(Crashing())
    with pytest.raises(TransientFetchError, match="disconnected"):
        asyncio.run(fetcher.fetch(Request("https://site.example/")))


async def _ready(value: Any) -> Any:
    return value


def test_a_disconnected_browser_is_relaunched() -> None:
    page = FakePage()
    fetcher = browser_with(page)
    dead_browser, dead_context = fetcher._browser, fetcher._context
    dead_browser.connected = False
    launches = []

    async def start() -> None:
        launches.append(1)
        fresh = browser_with(page)
        fetcher._pw, fetcher._browser, fetcher._context = fresh._pw, fresh._browser, fresh._context

    fetcher._start = start
    response = asyncio.run(fetcher.fetch(Request("https://site.example/")))
    assert response.status == 201 and launches == [1]
    assert dead_browser.closed and dead_context.closed  # the old process is let go
    asyncio.run(fetcher.fetch(Request("https://site.example/2")))
    assert launches == [1]  # a live browser is kept


def test_a_fetch_waiting_for_a_page_survives_a_crash() -> None:
    page = FakePage()
    fetcher = browser_with(page, max_open_pages=1)

    async def start() -> None:
        fresh = browser_with(page)
        fetcher._pw, fetcher._browser, fetcher._context = fresh._pw, fresh._browser, fresh._context

    fetcher._start = start

    async def go() -> Response:
        async with fetcher._pages:  # the only page is taken
            waiting = asyncio.create_task(fetcher.fetch(Request("https://site.example/")))
            await asyncio.sleep(0.01)
            await fetcher.close()  # what another fetch does with a crashed browser
        return await waiting

    assert asyncio.run(go()).status == 201


def test_browser_fetcher_refuses_post_and_reports_close_errors() -> None:
    fetcher = browser_with(FakePage())
    with pytest.raises(ValueError, match="only supports GET"):
        asyncio.run(fetcher.fetch(Request("https://site.example/", method="POST")))

    class Broken:
        async def close(self) -> None:
            raise RuntimeError("gone")

    fetcher._context = Broken()
    with pytest.raises(RuntimeError, match="gone"):
        asyncio.run(fetcher.close())
    assert fetcher._browser is None  # every part was still let go


def test_browser_fetcher_without_playwright(monkeypatch: pytest.MonkeyPatch) -> None:
    import sys

    from otakrawl.downloader import BrowserFetcher

    monkeypatch.setitem(sys.modules, "playwright.async_api", None)
    with pytest.raises(ImportError, match="otakrawl\\[browser\\]"):
        asyncio.run(BrowserFetcher().fetch(Request("https://site.example/")))


def test_browser_gives_the_requests_accept_to_the_page_only() -> None:
    page = FakePage()
    fetcher = browser_with(page)
    asyncio.run(fetcher.fetch(Request("https://site.example/page", headers={"Accept": "text/html"})))
    own, api = (
        FakeRoute("https://site.example/page", "document"),
        FakeRoute("https://site.example/api", "fetch"),
    )

    async def route_both() -> None:
        await page.handler(own)
        await page.handler(api)

    asyncio.run(route_both())
    assert own.outcome["accept"] == "text/html" and api.outcome["accept"] == "*/*"
