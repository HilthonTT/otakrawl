"""The scheduler: which request is next, and which are refused."""

from __future__ import annotations

from otakrawl.core import Request


def test_scheduler_serves_the_best_ready_site() -> None:
    from otakrawl.core.scheduler import Scheduler

    sched = Scheduler()
    for url, prio in [("https://a.test/1", 5), ("https://b.test/1", 1), ("https://b.test/2", 0)]:
        sched.enqueue(Request(url, priority=prio))
    waits = {"a.test": 2.0, "b.test": 0.0}

    def wait_for(r: Request) -> float:
        return waits[r.url.split("/")[2]]

    request, wait = sched.next_ready(wait_for)
    assert request is not None and request.url == "https://b.test/1" and wait is None
    waits["b.test"] = 1.0
    assert sched.next_ready(wait_for) == (None, 1.0)  # every site waits: the soonest is given
    assert [r.url for r in sched.pending()] == ["https://a.test/1", "https://b.test/2"]
    assert len(sched) == 2
    assert sched.next_request() is not None and sched.next_request() is not None
    assert sched.next_ready(wait_for) == (None, None) and len(sched) == 0


def test_redirect_hops_are_filtered_but_not_counted_against_max_pages() -> None:
    from otakrawl.core import Scheduler

    scheduler = Scheduler(max_pages=1)
    assert scheduler.enqueue(Request("https://site.example/old"))
    hop = Request("https://site.example/new", meta={"redirect_times": 1})
    assert scheduler.enqueue(hop)  # the page budget is spent, but this is the same page
    assert scheduler.scheduled == 1
    assert not scheduler.enqueue(Request("https://site.example/new", meta={"redirect_times": 1}))
    assert not scheduler.enqueue(Request("https://site.example/other"))


def test_scheduler_scales_with_many_sites() -> None:
    from otakrawl.core.scheduler import Scheduler

    sched = Scheduler()
    for i in range(3000):
        sched.enqueue(Request(f"https://s{i}.test/", priority=i % 7))
    asked = 0

    def wait_for(r: Request) -> float:
        nonlocal asked
        asked += 1
        return 0.0

    served = []
    while (request := sched.next_ready(wait_for)[0]) is not None:
        served.append(request.priority)
    assert len(served) == 3000 and served == sorted(served, reverse=True)
    assert asked == 3000  # once per request, not once per site per request


def test_scheduler_asks_a_waiting_site_again_when_told() -> None:
    from otakrawl.core.scheduler import Scheduler

    sched = Scheduler()
    for i in range(3):
        sched.enqueue(Request(f"https://a.test/{i}"))
    sched.enqueue(Request("https://b.test/1", priority=1))
    waits = {"a.test": 0.0, "b.test": 5.0}

    def wait_for(r: Request) -> float:
        return waits[r.url.split("/")[2]]

    request, _ = sched.next_ready(wait_for)
    assert request is not None and request.url == "https://a.test/0"  # b.test must wait
    waits["b.test"] = 0.0
    request, _ = sched.next_ready(wait_for)
    assert request is not None and request.url == "https://a.test/1"  # b.test is not asked yet
    sched.recheck("https://b.test/anything")  # e.g. a request to b.test just finished
    request, _ = sched.next_ready(wait_for)
    assert request is not None and request.url == "https://b.test/1"


def test_max_depth_none_is_unlimited() -> None:
    from otakrawl.core import Scheduler

    assert Scheduler(max_depth=None).enqueue(Request("https://site.example/", depth=10**6))
    assert not Scheduler(max_depth=3).enqueue(Request("https://site.example/", depth=4))
