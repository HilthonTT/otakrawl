"""AutoThrottleMiddleware: delays, backing off and Retry-After."""

from __future__ import annotations

import asyncio
import random

import pytest

from otakrawl.core import Request, Response
from otakrawl.downloader import (
    AutoThrottleMiddleware,
)


def test_throttle_jitter_never_undercuts_site_delays() -> None:
    async def smallest_gap() -> float:
        random.seed(1)
        mw = AutoThrottleMiddleware(start_delay=1.0, site_delays={"api.jikan.moe": 1.2})
        mw._delay["api.jikan.moe"] = 1.0  # adapted below the published limit
        loop = asyncio.get_running_loop()
        gaps = []
        for _ in range(200):
            mw._next_time.pop("api.jikan.moe", None)
            before = loop.time()
            await mw.process_request(Request("https://api.jikan.moe/v4/anime/1"))
            gaps.append(mw._next_time["api.jikan.moe"] - before)
        return min(gaps)

    assert asyncio.run(smallest_gap()) >= 1.2 - 1e-6


def test_throttle_never_goes_faster_than_robots_crawl_delay() -> None:
    mw = AutoThrottleMiddleware(start_delay=0.1, min_delay=0.1, max_delay=1.0)

    async def go() -> tuple[float, float, float]:
        request = Request("https://slow.example/a", meta={"crawl_delay": 5.0})
        await mw.process_request(request)
        slot = mw.next_slot_in("https://slow.example/b")
        # Fast answers and 429s move the adaptive delay, never below the floor.
        fast = Response("https://slow.example/a", 200, {}, b"", request, elapsed=0.01)
        await mw.process_response(request, fast)
        after_fast = mw.delay_for("https://slow.example/b")
        # robots.txt read again without a Crawl-delay: the floor goes.
        await mw.process_request(Request("https://slow.example/c", meta={"crawl_delay": None}))
        return slot, after_fast, mw.floor_for("https://slow.example/d")

    slot, after_fast, lifted = asyncio.run(go())
    assert slot >= 5.0 - 0.1  # the jitter never undercuts the site's delay
    assert after_fast == 5.0
    assert lifted == 0.0
    assert mw.delay_for("https://other.example/") == 0.1  # other hosts are not slowed


def test_retry_after_reads_seconds_and_dates() -> None:
    from datetime import datetime, timedelta, timezone
    from email.utils import format_datetime

    from otakrawl.downloader.middlewares.throttle import retry_after_seconds

    assert retry_after_seconds({"Retry-After": "120"}) == 120.0
    assert retry_after_seconds({"retry-after": "Wed, 21 Oct 2015 07:28:00 GMT"}) == 0.0  # past
    soon = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=60), usegmt=True)
    assert 50 < (retry_after_seconds({"Retry-After": soon}) or 0) <= 60
    assert retry_after_seconds({"Retry-After": "soon"}) is None
    assert retry_after_seconds({}) is None


def test_429_doubles_the_delay_and_retry_after_holds_the_host() -> None:
    async def go() -> tuple[float, float, float]:
        mw = AutoThrottleMiddleware(start_delay=1.0, max_delay=3.0)
        req = Request("https://a.test/")
        await mw.process_response(req, Response(req.url, 429, {}, b"", req))
        first = mw.delay_for(req.url)
        await mw.process_response(req, Response(req.url, 503, {"Retry-After": "10"}, b"", req))
        return first, mw.delay_for(req.url), mw.next_slot_in(req.url)

    first, second, wait = asyncio.run(go())
    assert (first, second) == (2.0, 3.0)  # doubled, then capped at max_delay
    assert wait > 9


def test_only_a_success_lowers_the_delay() -> None:
    async def go() -> tuple[float, float, float]:
        mw = AutoThrottleMiddleware(start_delay=2.0, min_delay=0.25)
        req = Request("https://a.test/")
        await mw.process_response(req, Response(req.url, 404, {}, b"", req, elapsed=0.1))
        after_404 = mw.delay_for(req.url)
        await mw.process_response(req, Response(req.url, 200, {}, b"", req, elapsed=0.1))
        after_200 = mw.delay_for(req.url)
        await mw.process_response(req, Response(req.url, 500, {}, b"", req, elapsed=9.0))
        return after_404, after_200, mw.delay_for(req.url)

    after_404, after_200, after_slow_500 = asyncio.run(go())
    assert after_404 == 2.0  # a fast error says nothing about the server's load
    assert after_200 == pytest.approx(1.05)  # halfway toward the latency
    assert after_slow_500 > after_200  # a slow answer may raise it, whatever its status


def test_throttle_tells_the_engine_how_long_to_wait() -> None:
    async def go() -> tuple[float, float, float]:
        mw = AutoThrottleMiddleware(start_delay=1.0)
        a, b = Request("https://a.test/1"), Request("https://a.test/2")
        fresh = mw.ready_in(a)
        mw.claim(a)
        behind_claim = mw.ready_in(b)  # a is about to take the next slot
        await mw.process_request(a)
        mw.release(a)
        return fresh, behind_claim, mw.ready_in(b)

    fresh, behind_claim, after = asyncio.run(go())
    assert fresh <= 0 and behind_claim >= 1.0 and 0.5 < after <= 1.2


def test_throttle_forgets_idle_hosts_in_a_broad_crawl() -> None:
    async def go() -> AutoThrottleMiddleware:
        mw = AutoThrottleMiddleware(start_delay=0.0, min_delay=0.0, max_hosts=5)
        for i in range(50):
            await mw.process_request(Request(f"https://h{i}.example/"))
        return mw

    mw = asyncio.run(go())
    assert len(mw._next_time) <= 6 and len(mw._locks) <= 6
