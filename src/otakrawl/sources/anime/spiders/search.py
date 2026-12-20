"""Searching several sources at once, with one merged record per title."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from ....core.engine import Engine
from ....core.spider import Spider
from ..records import MediaRecord, merge_media
from .anilist import AniListSpider
from .base import KINDS, _choice
from .jikan import JikanSpider
from .mangadex import MangaDexSpider

log = logging.getLogger(__name__)

#: Source name -> factory(search, kind, pages).
SOURCES: dict[str, Callable[[str, str, int], Spider]] = {
    "anilist": lambda search, kind, pages: AniListSpider(search=search, kind=kind, pages=pages),
    "jikan": lambda search, kind, pages: JikanSpider(search=search, kind=kind, pages=pages),
    "mangadex": lambda search, kind, pages: MangaDexSpider(search=search, pages=pages),
}

#: Sources that list manga only.
MANGA_ONLY_SOURCES = frozenset({"mangadex"})

#: Engine stats that mean a source did not answer as it should.
_PROBLEM_STATS = ("errors", "retries_dropped", "robots_blocked", "robots_unreachable", "invalid_output")


def crawl_problems(stats: Mapping[str, int]) -> dict[str, int]:
    """The counters in an engine's ``stats`` that mean some pages gave no results."""
    return {k: v for k, v in stats.items() if v and (k in _PROBLEM_STATS or k.startswith("status_"))}


async def _run_source(source: str, engine: Engine) -> list[MediaRecord]:
    items = await engine.run()
    # The engine logs and counts failed pages instead of raising: report them per source,
    # or a source that failed would look like one that found nothing.
    problems = crawl_problems(engine.stats)
    if problems:
        log.warning("Source %s had problems: %s", source, problems)
    return [dict(r) for r in items]


async def lookup(
    search: str,
    kind: str = "anime",
    sources: str | Iterable[str] | None = None,
    pages: int = 1,
    **engine_kwargs: Any,
) -> list[MediaRecord]:
    """Search several sources in parallel and return merged records.

    Default sources are AniList and Jikan, plus MangaDex for manga. Each source
    runs in its own engine, so their rate limits never interfere; a failing
    source is logged and skipped.
    """
    kind = _choice("kind", kind, KINDS)
    if sources is None:
        sources = ("anilist", "jikan") + (("mangadex",) if kind == "manga" else ())
    elif isinstance(sources, str):  # one source, not its letters
        sources = (sources,)
    chosen = list(dict.fromkeys(sources))  # each source once, in the given order
    unknown = set(chosen) - set(SOURCES)
    if unknown:
        raise ValueError(f"Unknown source(s): {', '.join(sorted(unknown))}; choose from {', '.join(SOURCES)}")
    manga_only = MANGA_ONLY_SOURCES.intersection(chosen)
    if kind != "manga" and manga_only:
        raise ValueError(f"{', '.join(sorted(manga_only))} only lists manga; use kind='manga' or drop it")

    # Engines are built before anything runs: a bad engine_kwargs fails the whole call at once.
    engines = [Engine(SOURCES[s](search, kind, pages), **engine_kwargs) for s in chosen]
    runs = [_run_source(s, e) for s, e in zip(chosen, engines, strict=True)]
    results = await asyncio.gather(*runs, return_exceptions=True)
    records: list[MediaRecord] = []
    for source, result in zip(chosen, results, strict=True):
        if isinstance(result, BaseException):
            log.warning("Source %s failed: %r", source, result)
        else:
            records += result
    return merge_media(records)
