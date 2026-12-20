"""Searching several sources at once, with one merged record per title."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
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


@dataclass
class LookupResult:
    """What :func:`lookup_sources` found, and how each source did."""

    #: One merged record per title.
    records: list[MediaRecord] = field(default_factory=list)
    #: Source name -> why its results are missing or incomplete; empty when all went well.
    problems: dict[str, str] = field(default_factory=dict)
    #: Source name -> its engine's counters.
    stats: dict[str, dict[str, int]] = field(default_factory=dict)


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
    source is logged and skipped. Use :func:`lookup_sources` to learn which failed.
    """
    return (await lookup_sources(search, kind, sources, pages, **engine_kwargs)).records


async def lookup_sources(
    search: str,
    kind: str = "anime",
    sources: str | Iterable[str] | None = None,
    pages: int = 1,
    **engine_kwargs: Any,
) -> LookupResult:
    """Like :func:`lookup`, but also tells which sources failed, and each one's counters."""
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
    results = await asyncio.gather(*(e.run() for e in engines), return_exceptions=True)
    records: list[MediaRecord] = []
    found = LookupResult()
    for source, engine, result in zip(chosen, engines, results, strict=True):
        found.stats[source] = dict(engine.stats)
        if isinstance(result, BaseException):
            found.problems[source] = repr(result)
            log.warning("Source %s failed: %r", source, result)
            continue
        records += [dict(r) for r in result]
        # The engine logs and counts failed pages instead of raising: report them per source,
        # or a source that failed would look like one that found nothing.
        problems = crawl_problems(engine.stats)
        if problems:
            found.problems[source] = ", ".join(f"{k}: {v}" for k, v in sorted(problems.items()))
            log.warning("Source %s had problems: %s", source, problems)
    found.records = merge_media(records)
    return found
