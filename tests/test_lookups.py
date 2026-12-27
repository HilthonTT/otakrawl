"""The lookups behind the MCP server and the web API, on canned replies."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Coroutine
from typing import Any

import pytest

from otakrawl import lookups
from otakrawl.core import Engine, Request
from otakrawl.lookups import NotFound, Results, SourceFailed, SourceTimeout
from otakrawl.sources.anime import LookupResult
from otakrawl.sources.anime.records import new_record

from .conftest import FakeFetcher, Reply, json_reply, offline

MANGA_ID = "a1c7c817-4e59-43b7-9365-09675a149a6f"


def serve(monkeypatch: pytest.MonkeyPatch, handler: Callable[[Request], Reply]) -> FakeFetcher:
    fetcher = FakeFetcher(handler)
    monkeypatch.setattr(lookups, "Engine", lambda spider: Engine(spider, **offline(fetcher)))
    return fetcher


def media(n: int, adult: bool = False) -> dict[str, Any]:
    return {"id": n, "type": "ANIME", "title": {"romaji": f"Show {n}"}, "isAdult": adult, "episodes": 0}


def schedule(request: Request) -> Reply:
    """Three pages of 50 slots; every tenth title is for adults."""
    page = json.loads(request.body or b"")["variables"]["page"]
    first = (page - 1) * 50
    slots = [
        {"airingAt": 1_800_000_000 + n, "episode": 1, "media": media(n, adult=n % 10 == 0)}
        for n in range(first + 1, first + 51)
    ]
    body = {"pageInfo": {"hasNextPage": page < 3}, "airingSchedules": slots}
    return json_reply({"data": {"Page": body}})


def test_adult_titles_left_out_do_not_hide_that_there_is_more(monkeypatch: pytest.MonkeyPatch) -> None:
    fetcher = serve(monkeypatch, schedule)
    found = asyncio.run(lookups.airing_episodes(limit=49))  # page 1 has only 45 of them
    assert (len(found.results), found.more, found.incomplete) == (49, True, None)
    assert len(fetcher.requests) == 2  # and the third page is never asked for


def test_every_record_is_given_when_the_limit_is_high_enough(monkeypatch: pytest.MonkeyPatch) -> None:
    serve(monkeypatch, schedule)
    found = asyncio.run(lookups.airing_episodes(limit=135))
    assert (len(found.results), found.more) == (135, False)


def test_records_are_short_but_keep_zeros(monkeypatch: pytest.MonkeyPatch) -> None:
    serve(monkeypatch, schedule)
    record = asyncio.run(lookups.airing_episodes(limit=1)).results[0]
    assert record["media"] == {"kind": "anime", "title": "Show 1", "episodes": 0, "ids": {"anilist": 1}}


@pytest.mark.parametrize(
    "lookup",
    [
        lambda: lookups.user_list("nobody"),
        lambda: lookups.airing_episodes(user="nobody"),
        lambda: lookups.manga_chapters(MANGA_ID),
    ],
)
def test_a_404_is_not_found(
    lookup: Callable[[], Coroutine[Any, Any, Results]], monkeypatch: pytest.MonkeyPatch
) -> None:
    serve(monkeypatch, lambda r: json_reply({}, 404))
    with pytest.raises(NotFound):
        asyncio.run(lookup())


def test_any_other_failure_says_what_went_wrong(monkeypatch: pytest.MonkeyPatch) -> None:
    serve(monkeypatch, lambda r: json_reply({}, 500))
    with pytest.raises(SourceFailed, match="status_500: 1") as exc:
        asyncio.run(lookups.season_anime("fall", 2023))
    assert not isinstance(exc.value, NotFound)


def test_nothing_found_is_not_a_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    serve(monkeypatch, lambda r: json_reply({"data": {"Page": {"media": []}}}))
    assert asyncio.run(lookups.season_anime("fall", 2099)).as_dict() == {"results": [], "more": False}


def test_a_failure_on_a_later_page_keeps_the_first(monkeypatch: pytest.MonkeyPatch) -> None:
    def second_page_fails(request: Request) -> Reply:
        page = json.loads(request.body or b"")["variables"]["page"]
        return schedule(request) if page == 1 else json_reply({}, 500)

    serve(monkeypatch, second_page_fails)
    found = asyncio.run(lookups.airing_episodes(limit=60))
    assert (len(found.results), found.more, found.incomplete) == (45, False, "status_500: 1")


def test_a_source_that_never_answers_times_out(monkeypatch: pytest.MonkeyPatch) -> None:
    class Stuck(FakeFetcher):
        async def fetch(self, request: Request) -> Any:
            await asyncio.sleep(60)

    fetcher = Stuck(lambda r: json_reply({}))
    monkeypatch.setattr(lookups, "Engine", lambda spider: Engine(spider, **offline(fetcher)))
    monkeypatch.setattr(lookups, "TIMEOUT", 0.05)
    with pytest.raises(SourceTimeout):
        asyncio.run(lookups.season_anime("fall", 2023))


def test_language_is_lower_cased(monkeypatch: pytest.MonkeyPatch) -> None:
    fetcher = serve(monkeypatch, lambda r: json_reply({"result": "ok", "data": []}))
    asyncio.run(lookups.manga_chapters(MANGA_ID, "PT-BR"))
    assert "translatedLanguage%5B%5D=pt-br" in fetcher.urls[0]


# --- searching ------------------------------------------------------------------------------


def search_with(monkeypatch: pytest.MonkeyPatch, answers: dict[str, LookupResult | None]) -> None:
    """``None`` is a source that never answers."""

    async def fake(query: str, kind: str, sources: str) -> LookupResult:
        answer = answers[sources]
        if answer is None:
            await asyncio.sleep(60)
            raise AssertionError("not reached")
        return answer

    monkeypatch.setattr(lookups, "lookup_sources", fake)


def found(source: str) -> LookupResult:
    return LookupResult(records=[new_record(source, kind="anime", title="Frieren", year=2023)])


def test_a_dead_source_does_not_hold_up_a_search(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lookups, "GRACE", 0.05)  # TIMEOUT stays at 30 seconds
    search_with(monkeypatch, {"anilist": found("anilist"), "jikan": None})

    async def go() -> Results:
        return await asyncio.wait_for(lookups.find_titles("frieren"), 5)

    result = asyncio.run(go())
    assert [r["title"] for r in result.results] == ["Frieren"]
    assert isinstance(result.incomplete, dict) and "no answer" in result.incomplete["jikan"]


def test_an_empty_answer_does_not_cut_the_others_short(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lookups, "GRACE", 0.0)
    monkeypatch.setattr(lookups, "TIMEOUT", 0.2)
    search_with(monkeypatch, {"anilist": LookupResult(), "jikan": None})
    with pytest.raises(SourceFailed, match="jikan"):
        asyncio.run(lookups.find_titles("frieren"))


def test_a_search_no_source_answers_times_out(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lookups, "TIMEOUT", 0.05)
    search_with(monkeypatch, {"anilist": None, "jikan": None})
    with pytest.raises(SourceTimeout, match="No source"):
        asyncio.run(lookups.find_titles("frieren"))


def test_manga_is_searched_on_mangadex_too(monkeypatch: pytest.MonkeyPatch) -> None:
    empty = LookupResult()
    search_with(monkeypatch, {"anilist": empty, "jikan": empty, "mangadex": found("mangadex")})
    assert len(asyncio.run(lookups.find_titles("frieren", "manga")).results) == 1
