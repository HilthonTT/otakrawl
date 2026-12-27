"""The command line's arguments and their checks."""

from __future__ import annotations

import argparse
import re
from typing import Any
from urllib.parse import urlsplit

from .. import __version__
from ..sources.anime.spiders import KINDS, SEASONS, SOURCES
from ..sources.anime.tracking import LIST_STATUSES
from . import commands

PROG = "otakrawl"


def _positive_number(value: str) -> float:
    try:
        n = float(value)
    except ValueError:
        n = 0
    if not 0 < n < float("inf"):  # also refuses nan
        raise argparse.ArgumentTypeError(f"must be a number above 0, got {value!r}")
    return n


def _positive_int(value: str) -> int:
    try:
        n = int(value)
    except ValueError:
        n = 0
    if n < 1:
        raise argparse.ArgumentTypeError(f"must be a whole number of at least 1, got {value!r}")
    return n


def _web_url(value: str) -> str:
    """An http(s) URL; ``https://`` is assumed when the scheme is left out."""
    url = value.strip()
    if not re.match(r"[a-z][a-z0-9+.-]*://", url, re.IGNORECASE):  # not the one in "?next=http://..."
        url = "https://" + url.removeprefix("//")
    try:
        parts = urlsplit(url)
        _ = parts.port  # a port that is not a number raises
        valid = parts.scheme in ("http", "https") and bool(parts.hostname)
    except ValueError:
        valid = False
    if not valid or any(c.isspace() for c in url):
        raise argparse.ArgumentTypeError(f"must be an http(s) URL, got {value!r}")
    return url


def _add_common_options(parser: argparse.ArgumentParser, *, command: bool, engine: bool = True) -> None:
    """The options accepted both before and after the command.

    On a ``command``'s own parser they have no default, which would overwrite a value
    given before the command. ``engine=False`` leaves out those that need an Engine.
    """

    def default(value: Any) -> Any:
        return argparse.SUPPRESS if command else value

    parser.add_argument(
        "-v", "--verbose", action="count", default=default(0), help="-v: info, -vv: debug logging"
    )
    parser.add_argument(
        "-o", "--output", default=default(None), help="write to this file instead of stdout (UTF-8)"
    )
    if not engine:
        return
    parser.add_argument(
        "--cache",
        metavar="DIR",
        default=default(None),
        help="keep responses in DIR for 24 hours and replay them instead of fetching (not for map or mcp)",
    )
    parser.add_argument(
        "--stats",
        action="store_true",
        default=default(False),
        help="print the crawl's counters as JSON to stderr at the end (not for map or mcp)",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=PROG, description="Async web crawling toolkit.")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    _add_common_options(parser, command=False)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("markdown", help="print one page as Markdown")
    p.add_argument("url", type=_web_url)
    p.add_argument("--full-page", action="store_true", help="keep navigation, header and footer")
    _add_common_options(p, command=True)
    p.set_defaults(func=commands.cmd_markdown)

    p = sub.add_parser("map", help="list a site's URLs")
    p.add_argument("url", type=_web_url)
    p.add_argument("--include", action="append", help="keep URLs matching this pattern (repeatable)")
    p.add_argument("--exclude", action="append", help="drop URLs matching this pattern (repeatable)")
    p.add_argument("--limit", type=_positive_int, default=5000)
    _add_common_options(p, command=True, engine=False)
    p.set_defaults(func=commands.cmd_map)

    p = sub.add_parser("mcp", help="serve the anime and manga lookups to an AI assistant (MCP on stdio)")
    _add_common_options(p, command=True)
    p.set_defaults(func=commands.cmd_mcp)

    anime = sub.add_parser("anime", help="anime/manga metadata").add_subparsers(
        dest="anime_command", required=True
    )
    p = anime.add_parser("lookup", help="search sources and merge the results")
    p.add_argument("query")
    p.add_argument("--kind", choices=KINDS, default="anime")
    p.add_argument(
        "--source", action="append", choices=tuple(SOURCES), help="limit to this source (repeatable)"
    )
    p.add_argument("--pages", type=_positive_int, default=1)
    _add_common_options(p, command=True)
    p.set_defaults(func=commands.cmd_anime_lookup)

    p = anime.add_parser("season", help="list an anime season from AniList")
    p.add_argument("season", choices=SEASONS)
    p.add_argument("year", type=_positive_int)
    p.add_argument("--pages", type=_positive_int, default=1)
    _add_common_options(p, command=True)
    p.set_defaults(func=commands.cmd_anime_season)

    p = anime.add_parser("airing", help="episodes airing soon, from AniList")
    p.add_argument("--days", type=_positive_number, default=7, help="how far ahead to look (default 7)")
    p.add_argument("--user", help="only titles this AniList user is watching (needs a public list)")
    p.add_argument("--include-adult", action="store_true")
    _add_common_options(p, command=True)
    p.set_defaults(func=commands.cmd_anime_airing)

    p = anime.add_parser("list", help="a user's public AniList list")
    p.add_argument("user")
    p.add_argument("--kind", choices=KINDS, default="anime")
    p.add_argument("--status", action="append", choices=LIST_STATUSES, help="only this status (repeatable)")
    _add_common_options(p, command=True)
    p.set_defaults(func=commands.cmd_anime_list)

    manga = sub.add_parser("manga", help="manga releases").add_subparsers(dest="manga_command", required=True)
    p = manga.add_parser("chapters", help="a manga's chapters on MangaDex")
    p.add_argument("manga", help="MangaDex manga ID or title URL")
    p.add_argument("--lang", action="append", help="translation language, e.g. en (repeatable; default en)")
    p.add_argument("--oldest-first", action="store_true")
    p.add_argument("--pages", type=_positive_int, default=5, help="pages of 100 chapters (default 5)")
    _add_common_options(p, command=True)
    p.set_defaults(func=commands.cmd_manga_chapters)
    return parser
