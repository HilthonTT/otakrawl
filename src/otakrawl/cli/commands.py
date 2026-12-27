"""What each command does: parsed arguments in, an :class:`Outcome` out."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from ..core.engine import Engine
from ..core.models import Response
from ..core.spider import Spider
from ..mapper import map_site
from ..parsing.markdown import to_markdown
from ..pipelines.json_lines import json_line
from ..sources.anime.spiders import AniListSpider, lookup_sources
from ..sources.anime.spiders.search import crawl_problems
from ..sources.anime.tracking import (
    AiringScheduleSpider,
    AniListUserListSpider,
    MangaDexChapterSpider,
    UserAiringSpider,
)

EXIT_OK, EXIT_EMPTY, EXIT_USAGE, EXIT_PARTIAL, EXIT_INTERRUPTED = 0, 1, 2, 3, 130


@dataclass
class Outcome:
    """What a command produced: ``text`` for the output, ``error`` for stderr."""

    text: str = ""
    error: str | None = None
    code: int = EXIT_OK

    @classmethod
    def failed(cls, error: str) -> Outcome:
        return cls(error=error, code=EXIT_EMPTY)


class _PageSpider(Spider):
    """Fetch exactly one URL through the normal middleware stack."""

    name = "page"

    def __init__(self, url: str, only_main: bool) -> None:
        self.start_urls = [url]
        self.only_main = only_main

    def parse(self, response: Response) -> dict[str, Any]:  # type: ignore[override]
        return {"url": response.url, "markdown": to_markdown(response.text, response.url, self.only_main)}


def _jsonl(records: Iterable[dict[str, Any]]) -> str:
    return "".join(json_line(r) for r in records)


def _why_empty(stats: Counter[str]) -> str:
    """Engine stats -> a short reason a crawl produced nothing."""
    if stats["robots_unreachable"]:
        return "the site's robots.txt could not be read, so nothing may be fetched yet"
    if stats["robots_blocked"]:
        return "robots.txt disallows it"
    skipped = sorted(k.removeprefix("skipped_") for k in stats if k.startswith("skipped_"))
    if skipped:
        return "the response was skipped (" + ", ".join(s.replace("_", " ") for s in skipped) + ")"
    statuses = sorted(k.removeprefix("status_") for k in stats if k.startswith("status_"))
    if statuses:
        return "the server answered HTTP " + ", ".join(statuses)
    if stats["errors"]:
        return "network or parse error (run with -v for details)"
    if stats["pages"]:
        return "the source answered, but had no matches"
    return "no response"


def engine_kwargs(args: argparse.Namespace) -> dict[str, Any]:
    """Engine options shared by every crawling command."""
    return {"cache_dir": args.cache} if getattr(args, "cache", None) else {}


def _print_stats(args: argparse.Namespace, engine: Engine) -> None:
    """With --stats, the engine's counters as one JSON object on stderr."""
    if getattr(args, "stats", False):
        print(json.dumps(dict(sorted(engine.stats.items()))), file=sys.stderr)


def cmd_markdown(args: argparse.Namespace) -> Outcome:
    spider = _PageSpider(args.url, only_main=not args.full_page)
    engine = Engine(spider, max_depth=0, concurrency=1, **engine_kwargs(args))
    items = asyncio.run(engine.run())
    _print_stats(args, engine)
    if not items:
        return Outcome.failed(f"could not fetch {args.url}: {_why_empty(engine.stats)}")
    return Outcome(items[0]["markdown"])


def cmd_map(args: argparse.Namespace) -> Outcome:
    # map_site runs no Engine: say so rather than ignore the option.
    unsupported = [flag for flag, value in (("--cache", args.cache), ("--stats", args.stats)) if value]
    if unsupported:
        raise ValueError(f"map does not support {' or '.join(unsupported)}")
    urls = asyncio.run(map_site(args.url, include=args.include, exclude=args.exclude, limit=args.limit))
    if not urls:
        return Outcome.failed(f"no URLs found for {args.url}")
    return Outcome("".join(u + "\n" for u in urls))


def cmd_anime_lookup(args: argparse.Namespace) -> Outcome:
    found = asyncio.run(
        lookup_sources(
            args.query, kind=args.kind, sources=args.source, pages=args.pages, **engine_kwargs(args)
        )
    )
    if args.stats:  # one engine per source, so counters per source
        print(json.dumps(found.stats, sort_keys=True), file=sys.stderr)
    problems = "; ".join(f"{source}: {why}" for source, why in found.problems.items())
    if not found.records:
        return Outcome.failed(f"nothing found for {args.query!r}" + (f" ({problems})" if problems else ""))
    if problems:
        return Outcome(_jsonl(found.records), f"results are incomplete ({problems})", EXIT_PARTIAL)
    return Outcome(_jsonl(found.records))


def _crawl(args: argparse.Namespace, spider: Spider, nothing: str, hint_404: str = "") -> Outcome:
    """Run one spider; its items as JSON Lines, or why there were none."""
    engine = Engine(spider, **engine_kwargs(args))
    items = asyncio.run(engine.run())
    _print_stats(args, engine)
    if items:
        problems = crawl_problems(engine.stats)
        if problems:
            counts = ", ".join(f"{k}: {v}" for k, v in sorted(problems.items()))
            return Outcome(_jsonl(items), f"results are incomplete ({counts})", EXIT_PARTIAL)
        return Outcome(_jsonl(items))
    reason = _why_empty(engine.stats)
    if hint_404 and engine.stats["status_404"]:
        reason += f" ({hint_404})"
    return Outcome.failed(f"{nothing}: {reason}" if engine.stats else nothing)


def cmd_anime_season(args: argparse.Namespace) -> Outcome:
    spider = AniListSpider(season=args.season, year=args.year, pages=args.pages)
    return _crawl(args, spider, f"no titles for {args.season} {args.year}")


def cmd_anime_airing(args: argparse.Namespace) -> Outcome:
    if args.user is not None:
        return _crawl(
            args,
            UserAiringSpider(args.user, days=args.days, include_adult=args.include_adult),
            f"nothing {args.user} is watching airs in the next {args.days:g} days",
            "unknown user, or a private list",
        )
    spider = AiringScheduleSpider(days=args.days, include_adult=args.include_adult)
    return _crawl(args, spider, f"nothing airing in the next {args.days:g} days")


def cmd_anime_list(args: argparse.Namespace) -> Outcome:
    spider = AniListUserListSpider(args.user, kind=args.kind, statuses=args.status)
    return _crawl(
        args, spider, f"no {args.kind} list entries for {args.user}", "unknown user, or a private list"
    )


def cmd_manga_chapters(args: argparse.Namespace) -> Outcome:
    spider = MangaDexChapterSpider(
        args.manga, languages=args.lang or ["en"], pages=args.pages, newest_first=not args.oldest_first
    )
    return _crawl(args, spider, f"no chapters for {args.manga}")


def cmd_mcp(args: argparse.Namespace) -> Outcome:
    # stdout carries the protocol, so there is no result to write or count.
    options = (("--output", args.output), ("--cache", args.cache), ("--stats", args.stats))
    unsupported = [flag for flag, value in options if value]
    if unsupported:
        raise ValueError(f"mcp does not support {' or '.join(unsupported)}")
    try:
        from ..mcp_server import server  # deferred: an optional extra
    except ImportError as exc:
        raise ValueError(
            f'the MCP server needs Python 3.11 or later and: pip install "otakrawl[mcp]" ({exc})'
        ) from exc
    server.run()  # until the assistant closes stdin
    return Outcome()
