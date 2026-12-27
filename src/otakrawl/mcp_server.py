"""An MCP server: otakrawl's anime and manga lookups as tools for Claude and other assistants.

Start it with ``otakrawl mcp``. It speaks the Model Context Protocol on stdin and stdout, and
needs the ``mcp`` extra (Python 3.11 or later). Every tool only reads public data.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Annotated, Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from . import __version__, lookups
from .lookups import Kind, Results, Season, SourceFailed, Status
from .sources.anime.tracking import mangadex_id

Limit = Annotated[int, Field(ge=1, le=100, description="Most results to return.")]
User = Annotated[str, Field(pattern=r"\S", description="AniList username; the list must be public.")]

#: Seconds between two tool calls' crawls: AniList allows 30 requests a minute.
CALL_GAP = 2.1

READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=True)

server = MCPServer(
    "otakrawl",
    version=__version__,
    instructions=(
        "Anime and manga data from AniList, MyAnimeList and MangaDex. Times are in UTC: convert them "
        "for the user. Scores are out of 100. Credit MangaDex when you show its chapters."
    ),
)

_turn_lock = asyncio.Lock()
_next_turn = 0.0


@asynccontextmanager
async def _turn() -> AsyncIterator[None]:
    """One lookup at a time, spaced out.

    Each Engine paces only its own requests, and an assistant may call several tools at once.
    """
    global _next_turn
    async with _turn_lock:
        loop = asyncio.get_running_loop()
        await asyncio.sleep(max(0.0, _next_turn - loop.time()))
        try:
            yield
        finally:
            _next_turn = loop.time() + CALL_GAP


async def _run(lookup: Callable[[], Awaitable[Results]]) -> dict[str, Any]:
    """Do a lookup in its turn; a failure becomes an error the model can read."""
    async with _turn():
        try:
            return (await lookup()).as_dict()
        except SourceFailed as exc:
            raise ToolError(f"{exc}.") from exc


@server.tool(title="Find anime or manga", annotations=READ_ONLY)
async def find_titles(
    query: Annotated[str, Field(pattern=r"\S", description="Title, in any language.")],
    kind: Kind = "anime",
    limit: Limit = 5,
) -> dict[str, Any]:
    """Search anime or manga by title. Gives score, status, genres and the title's ID on each site.

    For manga, `ids.mangadex` is what manga_chapters needs.
    """
    return await _run(lambda: lookups.find_titles(query, kind, limit))


@server.tool(title="List an anime season", annotations=READ_ONLY)
async def season_anime(
    season: Season, year: Annotated[int, Field(ge=1940, le=2100)], limit: Limit = 20
) -> dict[str, Any]:
    """The anime of one season, most popular first."""
    return await _run(lambda: lookups.season_anime(season, year, limit))


@server.tool(title="Upcoming episodes", annotations=READ_ONLY)
async def airing_episodes(
    days: Annotated[float, Field(gt=0, le=31, description="How far ahead to look.")] = 7,
    user: User | None = None,
    limit: Limit = 25,
) -> dict[str, Any]:
    """Episodes airing soon, soonest first. With `user`, only shows that person is watching.

    `progress` is the number of episodes the user has seen.
    """
    return await _run(lambda: lookups.airing_episodes(days, user, limit))


@server.tool(title="A user's list", annotations=READ_ONLY)
async def user_list(
    user: User, kind: Kind = "anime", status: Status = "current", limit: Limit = 50
) -> dict[str, Any]:
    """What someone is watching or reading on AniList, with their progress and score.

    Use status "planning" for their backlog and "completed" for what they have finished.
    """
    return await _run(lambda: lookups.user_list(user, kind, status, limit))


@server.tool(title="Manga chapters", annotations=READ_ONLY)
async def manga_chapters(
    manga: Annotated[str, Field(description="MangaDex ID or title URL, not a name.")],
    language: Annotated[
        str, Field(pattern=lookups.LANGUAGE_PATTERN, description="Translation language, e.g. en or pt-br.")
    ] = "en",
    limit: Limit = 20,
) -> dict[str, Any]:
    """The newest chapters of a manga on MangaDex. Find its ID with find_titles first."""
    try:
        manga_id = mangadex_id(manga)  # before waiting for a turn
    except ValueError as exc:
        raise ToolError(f"{exc}. Use ids.mangadex from find_titles.") from exc
    return await _run(lambda: lookups.manga_chapters(manga_id, language, limit))
