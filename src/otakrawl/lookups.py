"""The lookups that the MCP server and the web API share: a few short results, or why there are none.

The spiders give everything a source has. A caller here wants the first ``limit`` records without
the bulky fields, soon, and an exception it can turn into its own kind of error.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from contextlib import aclosing
from dataclasses import dataclass
from typing import Any, Literal

from .core.engine import Engine
from .core.spider import Spider
from .exceptions import OtakrawlError
from .sources.anime import (
    AiringScheduleSpider,
    AniListSpider,
    AniListUserListSpider,
    LookupResult,
    MangaDexChapterSpider,
    MediaRecord,
    UserAiringSpider,
    lookup_sources,
    merge_media,
)
from .sources.anime.spiders.search import crawl_problems

Kind = Literal["anime", "manga"]
Season = Literal["winter", "spring", "summer", "fall"]
Status = Literal["current", "planning", "completed", "dropped", "paused", "repeating"]

#: A MangaDex translation language: "en", "pt-br", "zh-hk"...
LANGUAGE_PATTERN = r"^[A-Za-z]{2,3}(-[A-Za-z]{2,4})?$"

#: What is given of each title. The rest (cover, synonyms...) is bulky and rarely asked for.
BRIEF = (
    "kind",
    "title",
    "title_english",
    "format",
    "status",
    "episodes",
    "chapters",
    "season",
    "year",
    "score",
    "genres",
    "studios",
    "authors",
    "url",
    "ids",
)

#: Seconds a lookup may take in all.
TIMEOUT = 30.0
#: Seconds the other sources of a search get once one has found something: a source that is down
#: must not hold up every search.
GRACE = 8.0

_NO_LIST = "AniList has no such user, or their list is private"


class SourceFailed(OtakrawlError):
    """A source gave no results because something went wrong."""


class SourceTimeout(SourceFailed):
    """No source answered in time."""


class NotFound(SourceFailed):
    """The source does not know the user or title that was asked for."""


@dataclass
class Results:
    """The records of one lookup, shortened."""

    results: list[dict[str, Any]]
    #: Whether there are more than were asked for.
    more: bool
    #: Why records may be missing: the reason, or one per source.
    incomplete: str | dict[str, str] | None = None

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"results": self.results, "more": self.more}
        if self.incomplete:
            out["incomplete"] = self.incomplete
        return out


def _filled(record: dict[str, Any]) -> dict[str, Any]:
    """``record`` without its empty fields; 0 and False are kept."""
    return {k: v for k, v in record.items() if v is not None and v != [] and v != {}}


def _brief(media: MediaRecord) -> dict[str, Any]:
    return _filled({k: media.get(k) for k in BRIEF})


def _with_media(record: dict[str, Any]) -> dict[str, Any]:
    """An airing slot or list entry, with its title shortened."""
    return {**_filled(record), "media": _brief(record["media"])}


def _problems(stats: Mapping[str, int]) -> str:
    skipped = {k: v for k, v in stats.items() if v and k.startswith("skipped_")}
    return ", ".join(f"{k}: {v}" for k, v in sorted({**crawl_problems(stats), **skipped}.items()))


async def _collect(
    spider: Spider,
    limit: int,
    shorten: Callable[[dict[str, Any]], dict[str, Any]],
    not_found: str = "the source does not know it",
) -> Results:
    """The first ``limit`` records of ``spider``, which stops as soon as it has given one more.

    Counting records, not pages: a page can hold fewer than it should once adult titles are left out.
    """
    engine = Engine(spider)
    items: list[dict[str, Any]] = []

    async def read() -> None:
        async with aclosing(engine.stream(buffer=1)) as stream:
            async for item in stream:
                items.append(item)
                if len(items) > limit:
                    return

    try:
        await asyncio.wait_for(read(), TIMEOUT)
        problems = _problems(engine.stats)
    except asyncio.TimeoutError as exc:  # the built-in TimeoutError only from Python 3.11
        problems = f"no full answer within {TIMEOUT:g} seconds"
        if not items:
            raise SourceTimeout(f"The source did not answer within {TIMEOUT:g} seconds") from exc
    if problems and not items:
        if engine.stats["status_404"]:
            raise NotFound(not_found)
        raise SourceFailed(f"The source gave no results ({problems})")
    return Results([shorten(i) for i in items[:limit]], len(items) > limit, problems or None)


async def _search(query: str, kind: Kind, sources: list[str]) -> dict[str, LookupResult]:
    """What each source found. One that is too slow has a problem instead of records.

    ``SourceTimeout`` if all of them are.
    """
    loop = asyncio.get_running_loop()
    tasks = {s: asyncio.create_task(lookup_sources(query, kind=kind, sources=s)) for s in sources}
    pending = set(tasks.values())
    started = loop.time()
    deadline = started + TIMEOUT
    try:
        while pending:
            wait = max(0.0, deadline - loop.time())
            done, pending = await asyncio.wait(pending, timeout=wait, return_when=asyncio.FIRST_COMPLETED)
            if not done:
                break
            if any(t.result().records for t in done):
                deadline = min(deadline, loop.time() + GRACE)
    finally:
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
    late = f"no answer within {loop.time() - started:.0f} seconds"
    if len(pending) == len(tasks):
        raise SourceTimeout(f"No source answered within {TIMEOUT:g} seconds")
    return {s: LookupResult(problems={s: late}) if t in pending else t.result() for s, t in tasks.items()}


async def find_titles(query: str, kind: Kind = "anime", limit: int = 5) -> Results:
    """Search every source for a title; one merged record per work."""
    sources = ["anilist", "jikan"] + (["mangadex"] if kind == "manga" else [])
    found = (await _search(query, kind, sources)).values()
    records = merge_media([r for f in found for r in f.records])
    problems = {source: why for f in found for source, why in f.problems.items()}
    if problems and not records:
        reasons = "; ".join(f"{source}: {why}" for source, why in problems.items())
        raise SourceFailed(f"No results, and some sources failed ({reasons})")
    return Results([_brief(r) for r in records[:limit]], len(records) > limit, problems or None)


async def season_anime(season: Season, year: int, limit: int = 20) -> Results:
    """The anime of one season, most popular first."""
    return await _collect(AniListSpider(season=season, year=year, pages=20), limit, _brief)


async def airing_episodes(days: float = 7, user: str | None = None, limit: int = 25) -> Results:
    """Episodes airing soon, soonest first; with ``user``, only of the shows they are watching."""
    spider = AiringScheduleSpider(days=days) if user is None else UserAiringSpider(user, days=days)
    return await _collect(spider, limit, _with_media, _NO_LIST)


async def user_list(user: str, kind: Kind = "anime", status: Status = "current", limit: int = 50) -> Results:
    """A user's public AniList list."""
    return await _collect(AniListUserListSpider(user, kind, [status]), limit, _with_media, _NO_LIST)


async def manga_chapters(manga: str, language: str = "en", limit: int = 20) -> Results:
    """The newest chapters of a manga. ``ValueError`` if ``manga`` is not a MangaDex ID or URL."""
    # MangaDex answers 400 to "PT-BR".
    spider = MangaDexChapterSpider(manga, languages=[language.lower()], pages=1, limit=limit + 1)
    return await _collect(spider, limit, _filled, "MangaDex has no such manga")
