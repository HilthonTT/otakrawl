"""Command-line interface: ``otakrawl <command> ...`` (or ``python -m otakrawl``).

Commands:
    markdown URL                     Fetch one page (robots.txt respected) and print it as Markdown.
    map URL                          List a site's URLs from its sitemaps and start page.
    anime lookup QUERY               Search anime/manga sources and print merged records (JSON Lines).
    anime season SEASON YEAR         List an anime season from AniList (JSON Lines).
    anime airing [--days N]          Episodes airing in the next N days, soonest first (JSON Lines).
    anime list USER                  A user's public AniList anime or manga list (JSON Lines).
    manga chapters ID_OR_URL         A manga's chapters on MangaDex, newest first (JSON Lines).
    mcp                              Serve the lookups to an AI assistant (MCP on stdin and stdout).

Options such as -o may come before or after the command.

Exit codes: 0 success, 1 nothing found or the fetch (or writing the output) failed, 2 bad arguments,
3 partial results (some pages failed), 130 interrupted.
"""

from .app import main
from .commands import EXIT_EMPTY, EXIT_INTERRUPTED, EXIT_OK, EXIT_PARTIAL, EXIT_USAGE
from .parser import build_parser

__all__ = [
    "EXIT_EMPTY",
    "EXIT_INTERRUPTED",
    "EXIT_OK",
    "EXIT_PARTIAL",
    "EXIT_USAGE",
    "build_parser",
    "main",
]
