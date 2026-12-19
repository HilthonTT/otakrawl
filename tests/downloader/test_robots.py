"""robots.txt: matching its rules, and what happens when it cannot be read."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest

from otakrawl.core import Request, Response, Spider
from otakrawl.downloader import (
    AutoThrottleMiddleware,
    RobotsTxtMiddleware,
)
from otakrawl.downloader.middlewares import DEFAULT_USER_AGENT, robots

from ..conftest import FakeFetcher

ROBOTS = """User-agent: *
Content-Signal: ai-train=no, search=yes
Disallow: /private

User-agent: MyBot
Content-Signal: ai-train=yes
Disallow:
"""


def test_content_signals_follow_the_matching_group() -> None:
    _, own = RobotsTxtMiddleware.normalize(ROBOTS, "MyBot/1.0 (+https://me.example)")
    _, other = RobotsTxtMiddleware.normalize(ROBOTS, "OtherBot")
    assert own == {"ai-train": "yes"}
    assert other == {"ai-train": "no", "search": "yes"}


def test_engine_obeys_robots_rules_for_its_own_name() -> None:
    from otakrawl.core import Engine, Spider

    agent = Engine(Spider()).middlewares[0]
    assert isinstance(agent, RobotsTxtMiddleware)
    assert agent.agent == DEFAULT_USER_AGENT
    _, signals = RobotsTxtMiddleware.normalize(
        "User-agent: otakrawl\nContent-Signal: ai-train=no\n", agent.agent
    )
    assert signals == {"ai-train": "no"}


def _robots(monkeypatch: pytest.MonkeyPatch, answer: Any) -> list[httpx.Request]:
    """Serve robots.txt with ``answer(request)``; returns the requests made."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        result: httpx.Response = answer(request)
        return result

    real = httpx.AsyncClient
    monkeypatch.setattr(
        robots.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw)
    )
    return seen


def _ask(mw: RobotsTxtMiddleware, *urls: str) -> list[Response | None]:
    async def go() -> list[Response | None]:
        try:
            return [await mw.process_request(Request(u)) for u in urls]
        finally:
            await mw.close()

    return asyncio.run(go())


@pytest.mark.parametrize("status", [500, 503, 429])
def test_robots_server_errors_disallow_everything(monkeypatch: pytest.MonkeyPatch, status: int) -> None:
    _robots(monkeypatch, lambda r: httpx.Response(status))
    [blocked] = _ask(RobotsTxtMiddleware(robots_retries=0), "https://site.example/page")
    assert blocked is not None and blocked.status == 403
    assert blocked.request.meta["robots_unreachable"] is True


def test_robots_network_error_disallows_everything(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    _robots(monkeypatch, refuse)
    [blocked] = _ask(RobotsTxtMiddleware(robots_retries=0), "https://site.example/page")
    assert blocked is not None and blocked.request.meta["robots_unreachable"] is True


@pytest.mark.parametrize("status", [401, 403, 404, 410])
def test_robots_client_errors_allow_everything(monkeypatch: pytest.MonkeyPatch, status: int) -> None:
    _robots(monkeypatch, lambda r: httpx.Response(status))
    assert _ask(RobotsTxtMiddleware(), "https://site.example/page") == [None]


def test_unreachable_robots_is_asked_again_later(monkeypatch: pytest.MonkeyPatch) -> None:
    answers = iter([httpx.Response(503), httpx.Response(200, text="User-agent: *\nDisallow:\n")])
    seen = _robots(monkeypatch, lambda r: next(answers))
    mw = RobotsTxtMiddleware(unreachable_retry=0, robots_retries=0)
    first, second = _ask(mw, "https://site.example/a", "https://site.example/b")
    assert first is not None and second is None
    assert len(seen) == 2


def test_robots_is_fetched_once_with_a_real_user_agent(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _robots(monkeypatch, lambda r: httpx.Response(200, text="User-agent: *\nDisallow: /x\n"))
    results = _ask(
        RobotsTxtMiddleware(), "https://site.example/a", "https://site.example/x", "https://site.example/b"
    )
    assert [r is None for r in results] == [True, False, True]
    assert len(seen) == 1
    assert seen[0].headers["user-agent"] == DEFAULT_USER_AGENT


def test_robots_crawl_delay_reaches_the_request(monkeypatch: pytest.MonkeyPatch) -> None:
    rules = "User-agent: *\nCrawl-delay: 5\nRequest-rate: 1/8\n\nUser-agent: fastbot\nDisallow:\n"
    _robots(monkeypatch, lambda r: httpx.Response(200, text=rules))
    requests = [Request("https://slow.example/a"), Request("https://slow.example/b")]

    async def go() -> None:
        for mw, request in zip(
            (RobotsTxtMiddleware(), RobotsTxtMiddleware("fastbot")), requests, strict=True
        ):
            try:
                assert await mw.process_request(request) is None
            finally:
                await mw.close()

    asyncio.run(go())
    assert requests[0].meta["crawl_delay"] == 8.0  # the larger of 5 s and 1 request per 8 s
    assert requests[1].meta["crawl_delay"] is None  # its own group asks for no delay


def test_engine_spaces_requests_by_crawl_delay(monkeypatch: pytest.MonkeyPatch) -> None:
    _robots(monkeypatch, lambda r: httpx.Response(200, text="User-agent: *\nCrawl-delay: 1\n"))
    times: list[float] = []

    def stamp(request: Request) -> Any:
        times.append(asyncio.get_running_loop().time())
        return 200, "application/json", {}

    class Two(Spider):
        start_urls = ["https://slow.example/1", "https://slow.example/2"]

    from otakrawl.core import Engine
    from otakrawl.downloader import FetcherRouter

    engine = Engine(Two(), concurrency=2, fetcher=FetcherRouter(FakeFetcher(stamp), auto_escalate=False))
    throttle = engine.middlewares[-1]
    assert isinstance(throttle, AutoThrottleMiddleware)
    throttle.start_delay = throttle.min_delay = 0.0
    asyncio.run(engine.run())
    assert len(times) == 2 and times[1] - times[0] >= 1.0 * 0.99


def test_robots_txt_is_read_again_after_max_age(monkeypatch: pytest.MonkeyPatch) -> None:
    answers = iter(
        [
            httpx.Response(200, text="User-agent: *\nDisallow:\n"),
            httpx.Response(200, text="User-agent: *\nDisallow: /\n"),
        ]
    )
    seen = _robots(monkeypatch, lambda r: next(answers))
    first, second = _ask(RobotsTxtMiddleware(max_age=0), "https://site.example/a", "https://site.example/b")
    assert first is None and second is not None  # the site changed its rules meanwhile
    assert second.request.meta.get("robots_unreachable") is None
    assert len(seen) == 2


def test_robots_failure_holds_requests_back_and_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    answers: Any = iter(
        [
            httpx.Response(503),
            httpx.ReadTimeout("slow"),
            httpx.Response(200, text="User-agent: *\nDisallow: /x\n"),
        ]
    )

    def answer(request: httpx.Request) -> httpx.Response:
        a = next(answers)
        if isinstance(a, Exception):
            raise a
        return a

    seen = _robots(monkeypatch, answer)
    mw = RobotsTxtMiddleware(robots_retry_delay=0.05)

    async def go() -> tuple[list[Response | None], float, float]:
        try:
            first = asyncio.create_task(mw.process_request(Request("https://site.example/a")))
            await asyncio.sleep(0.01)  # robots.txt failed once: the site's requests wait
            held, other = (
                mw.ready_in(Request("https://site.example/b")),
                mw.ready_in(Request("https://else.example/")),
            )
            results = [await first, await mw.process_request(Request("https://site.example/x"))]
            return results, held, other
        finally:
            await mw.close()

    (first, blocked), held, other = asyncio.run(go())
    assert held > 0 and other == 0.0  # the engine serves other sites meanwhile
    assert first is None  # not a fake 403: the page is fetched once robots.txt could be read
    assert blocked is not None and not blocked.request.meta.get("robots_unreachable")
    assert len(seen) == 3


def test_robots_failure_gives_up_after_its_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _robots(monkeypatch, lambda r: httpx.Response(500))
    [blocked] = _ask(
        RobotsTxtMiddleware(robots_retries=2, robots_retry_delay=0.001), "https://site.example/a"
    )
    assert blocked is not None and blocked.request.meta["robots_unreachable"] is True
    assert len(seen) == 3  # the first try and two retries, then RFC 9309: disallow all


def test_robots_keeps_rules_it_read_while_a_refresh_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    answers = iter([httpx.Response(200, text="User-agent: *\nDisallow: /x\n"), httpx.Response(503)])
    _robots(monkeypatch, lambda r: next(answers))
    mw = RobotsTxtMiddleware(max_age=0, robots_retry_delay=60)
    a, x = _ask(mw, "https://site.example/a", "https://site.example/x")
    assert a is None and x is not None and not x.request.meta.get("robots_unreachable")


ROBOTS_WILDCARDS = """User-agent: *
Disallow: /*.php$
Disallow: /search*q=
Disallow: /private/
Allow: /private/public
Disallow: /fish
Allow: /fish*.html
Allow: /page
Disallow: /*.gif$
"""


@pytest.mark.parametrize(
    ("path", "allowed"),
    [
        ("/index.php", False),
        ("/index.php?x=1", True),  # "$": the URL ends there
        ("/a/b.php", False),
        ("/search?q=naruto", False),
        ("/search/all?lang=en&q=x", False),
        ("/search?lang=en", True),
        ("/private/x", False),
        ("/private/public/y", True),  # longest match wins, whatever the order
        ("/fish/salmon.html", True),
        ("/fish/salmon.htm", False),
        ("/page", True),
        ("/robots.txt", True),
        ("/%7Eme", True),
        ("/caf%C3%A9.gif", False),  # escaped and unescaped paths compare equal
        ("/café.gif", False),
    ],
)
def test_robots_wildcards_and_longest_match(path: str, allowed: bool) -> None:
    from otakrawl.downloader.middlewares.robots import RobotRules

    rules = RobotRules.parse(ROBOTS_WILDCARDS)
    assert rules.can_fetch("otakrawl", "https://site.example" + path) is allowed


def test_robots_rules_pick_the_agents_group_and_ignore_empty_rules() -> None:
    from otakrawl.downloader.middlewares.robots import RobotRules

    rules = RobotRules.parse("User-agent: *\nDisallow: /\n\nUser-agent: mybot\nDisallow:\nCrawl-delay: 2\n")
    assert not rules.can_fetch("Other/1.0", "https://s.example/a")
    assert rules.can_fetch("MyBot/1.0", "https://s.example/a")
    assert rules.crawl_delay("MyBot/1.0") == 2.0 and rules.crawl_delay("Other") is None
    assert RobotRules.parse("").can_fetch("x", "https://s.example/a")
    # Many wildcards: plain string searches, not a backtracking regular expression.
    slow = RobotRules.parse("User-agent: *\nDisallow: /" + "*a" * 200 + "b\n")
    assert slow.can_fetch("x", "https://s.example/" + "a" * 5000)


def test_robots_reads_only_the_first_500_kib(monkeypatch: pytest.MonkeyPatch) -> None:
    filler = "# " + "x" * 1000 + "\n"
    rules = "User-agent: *\nDisallow: /early\n" + filler * 600 + "Disallow: /late\n"
    _robots(monkeypatch, lambda r: httpx.Response(200, text=rules))
    early, late = _ask(RobotsTxtMiddleware(), "https://site.example/early", "https://site.example/late")
    assert early is not None and late is None  # past 500 KiB: not read


def test_robots_remembers_a_bounded_number_of_sites(monkeypatch: pytest.MonkeyPatch) -> None:
    _robots(monkeypatch, lambda r: httpx.Response(404))
    mw = RobotsTxtMiddleware(max_sites=3)
    assert _ask(mw, *(f"https://s{i}.example/" for i in range(10))) == [None] * 10
    assert list(mw._sites) == ["https://s7.example", "https://s8.example", "https://s9.example"]
