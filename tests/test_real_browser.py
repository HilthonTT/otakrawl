"""BrowserAgent and BrowserFetcher in a real Chromium, against a server on this machine.

Skipped when Playwright or its Chromium is not installed, unless ``OTAKRAWL_REQUIRE_BROWSER``
is set (CI does): ``pip install -e ".[browser]" && playwright install chromium``.
"""

from __future__ import annotations

import asyncio
import os
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from typing import Any

import pytest

from otakrawl.ai.agent import BrowserAgent
from otakrawl.core import Engine, Request, Response, Spider
from otakrawl.downloader import BrowserFetcher, FetcherRouter, HttpFetcher
from otakrawl.exceptions import SelectorNotFound

pytestmark = pytest.mark.browser

PAGES = {
    "/": """<title>Home</title>
        <a href="/next">Next</a> <a href="/private">Private</a> <a href="{other}/away">Away</a>
        <a href="/hop">Hop</a> <a href="/next" target="_blank">New tab</a>
        <form action="/search"><input name="q" placeholder="Search"></form>""",
    "/next": "<title>Next page</title><p>The answer is 42.</p>",
    "/private": "<p>secret</p>",
    "/away": "<p>elsewhere</p>",
    "/search": "<p>Results</p>",
    "/script": """<div id="app"></div><script src="/app.js"></script><script src="{other}/tracker.js"></script>""",
    "/robots.txt": "User-agent: *\nDisallow: /private",
    "/app.js": "document.getElementById('app').innerHTML = '<p class=late>rendered</p>'",
    "/tracker.js": "",
}
LINKS = {"next": 0, "private": 1, "away": 2, "hop": 3, "new tab": 4, "search": 5}


class Site:
    """The server: 127.0.0.1 and localhost are two sites to a browser. It also acts as a proxy."""

    def __init__(self) -> None:
        #: (path or, asked as a proxy, whole URL; lower-cased headers) of each request.
        self.requests: list[tuple[str, dict[str, str]]] = []
        #: Seconds /next takes to answer.
        self.delay = 0.0
        site = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                site.requests.append((self.path, {k.lower(): v for k, v in self.headers.items()}))
                path = "/" + self.path.split("://", 1)[-1].partition("/")[2].partition("?")[0]
                if path == "/next":
                    time.sleep(site.delay)
                if path == "/hop":
                    self.send_response(302)
                    self.send_header("Location", "/private")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                text = PAGES.get(path)
                body = (text or "").replace("{other}", site.other).encode()
                kind = {"js": "text/javascript", "txt": "text/plain"}.get(
                    path.rpartition(".")[2], "text/html"
                )
                self.send_response(200 if text is not None else 404)
                self.send_header("Content-Type", f"{kind}; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: Any) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.other = f"http://localhost:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def paths(self) -> list[str]:
        return [path for path, _ in self.requests]

    def headers_of(self, path: str) -> dict[str, str]:
        return next(headers for p, headers in self.requests if p == path)


@pytest.fixture(scope="module")
def _chromium() -> None:
    """Skip these tests (or fail, in CI) when there is no Chromium to run them in."""
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            pw.chromium.launch().close()
    except Exception as exc:
        if os.environ.get("OTAKRAWL_REQUIRE_BROWSER"):
            raise
        pytest.skip(f"no Chromium: {type(exc).__name__}")


@pytest.fixture
def site(_chromium: None) -> Iterator[Site]:
    site = Site()
    yield site
    site.server.shutdown()
    site.server.server_close()


class Script:
    """A client that plays the given tool calls, then says it is done, and keeps what it was sent."""

    def __init__(self, *calls: tuple[str, dict[str, Any]]) -> None:
        self.calls = [*calls, ("done", {"answer": "ok", "success": True})]
        self.seen: list[str] = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    async def _create(self, **kwargs: Any) -> Any:
        self.seen.append(str(kwargs["messages"][-1]["content"]))
        name, args = self.calls.pop(0)
        usage = SimpleNamespace(
            input_tokens=1, output_tokens=1, cache_creation_input_tokens=0, cache_read_input_tokens=0
        )
        block = SimpleNamespace(type="tool_use", id=name, name=name, input=args)
        return SimpleNamespace(stop_reason="tool_use", content=[block], usage=usage)


def click(link: str) -> tuple[str, dict[str, Any]]:
    return "click", {"index": LINKS[link]}


def run_agent(site: Site, *calls: tuple[str, dict[str, Any]], **options: Any) -> list[str]:
    """Play ``calls`` from the home page; returns what the model was shown before each of them."""
    client: Any = Script(*calls)
    result = asyncio.run(BrowserAgent(client=client, **options).run("find it", site.url + "/"))
    assert result == {"answer": "ok", "success": True, "steps": len(calls) + 1}
    return client.seen


def test_the_agent_reads_and_follows_a_link(site: Site) -> None:
    home, after, read = run_agent(site, click("next"), ("read_page", {}))
    assert "Title: Home" in home and "[0] <a> Next -> /next" in home and "<input text> Search" in home
    assert f"URL: {site.url}/next" in after and "Title: Next page" in after
    assert "The answer is 42." in read


def test_the_agent_fills_in_a_form(site: Site) -> None:
    typed = ("type_text", {"index": LINKS["search"], "text": "frieren", "press_enter": True})
    _, after = run_agent(site, typed, use_vision=True)
    assert "/search?q=frieren" in site.paths and "Results" in after


def test_the_agent_follows_a_new_tab(site: Site) -> None:
    site.delay = 0.5  # the tab is known to Playwright only once its page answers
    _, after = run_agent(site, click("new tab"))
    assert "The answer is 42." in after


def test_a_click_cannot_open_a_page_robots_txt_disallows(site: Site) -> None:
    _, after = run_agent(site, click("private"))
    assert "/private" not in site.paths  # never asked for
    assert "robots.txt disallows it" in after and "Title: Home" in after


def test_a_click_cannot_leave_the_allowed_domains(site: Site) -> None:
    _, after = run_agent(site, click("away"), allowed_domains=["127.0.0.1"])
    assert "/away" not in site.paths
    assert "outside the allowed domains" in after


def test_a_page_reached_by_a_redirect_is_not_shown(site: Site) -> None:
    _, after = run_agent(site, click("hop"))
    assert "robots.txt disallows it" in after and "secret" not in after


def test_a_refused_start_page_ends_the_run(site: Site) -> None:
    client: Any = Script()
    result = asyncio.run(BrowserAgent(client=client).run("find it", site.url + "/private"))
    assert result["success"] is False and result["steps"] == 0 and "robots.txt" in result["answer"]
    assert client.seen == [] and "/private" not in site.paths


def fetch(fetcher: BrowserFetcher, request: Request) -> Response:
    async def go() -> Response:
        try:
            return await fetcher.fetch(request)
        finally:
            await fetcher.close()

    return asyncio.run(go())


def test_the_fetcher_renders_scripts_and_keeps_headers_on_the_origin(site: Site) -> None:
    request = Request(site.url + "/script", headers={"Authorization": "Bearer x"})
    response = fetch(BrowserFetcher(wait_selector=".late"), request)
    assert response.status == 200 and response.css(".late").get() == "rendered"
    assert site.headers_of("/script")["authorization"] == "Bearer x"
    assert site.headers_of("/app.js")["authorization"] == "Bearer x"
    assert "authorization" not in site.headers_of("/tracker.js")


def test_a_selector_that_never_appears(site: Site) -> None:
    with pytest.raises(SelectorNotFound):
        fetch(BrowserFetcher(wait_selector=".never", selector_timeout_ms=200), Request(site.url + "/"))


def test_a_crawl_sends_everything_through_the_proxy(site: Site) -> None:
    """robots.txt, the HTTP fetch and the browser: a host that does not exist proves it."""

    class Both(Spider):
        def start_requests(self) -> Iterator[Request]:
            yield Request("http://site.invalid/next")
            yield Request("http://site.invalid/script", fetcher="browser")

        def parse(self, response: Response) -> Any:
            yield {"url": response.url, "late": response.css(".late").get()}

    fetcher = FetcherRouter(http=HttpFetcher(proxy=site.url))
    items = asyncio.run(Engine(Both(), fetcher=fetcher).run())
    assert {i["url"]: i["late"] for i in items} == {
        "http://site.invalid/next": None,
        "http://site.invalid/script": "rendered",
    }
    assert {f"http://site.invalid/{p}" for p in ("robots.txt", "next", "script", "app.js")} <= set(site.paths)
