"""The web API's routes."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Path, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from starlette.types import ASGIApp

from .. import __version__, lookups
from ..lookups import Kind, Results, Season, Status
from . import swagger
from .errors import ApiError, add_handlers
from .security import (
    DAY,
    MINUTE,
    NEW_KEYS_LIMIT,
    SecurityHeaders,
    client_bucket,
    hash_key,
    limit,
    new_key,
    require_key,
    same_secret,
)
from .settings import Settings
from .store import ApiKey, PostgresStore, Store

#: Seconds an answer is kept and given again. An incomplete one is asked for anew sooner.
CACHE_SECONDS = 600
INCOMPLETE_CACHE_SECONDS = 60
#: Lookups a minute for each key that are not in the cache.
FETCH_LIMIT = 10
#: Requests a minute to each source, for all callers together: AniList allows 30 from one address.
SOURCE_LIMITS = {"anilist": 25, "mangadex": 100}

UserName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,40}$")]
Limit = Annotated[int, Field(ge=1, le=50, description="Most results to return.")]


# --- what goes in and out -------------------------------------------------------------------


class Params(BaseModel):
    model_config = ConfigDict(extra="forbid")  # a misspelt parameter is an error, not ignored


class TitleParams(Params):
    query: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=100, pattern=r"^[^\x00-\x1f\x7f]+$"
        ),
        Field(description="Title, in any language."),
    ]
    kind: Kind = "anime"
    limit: Limit = 5


class SeasonParams(Params):
    limit: Limit = 20


class AiringParams(Params):
    days: Annotated[float, Field(gt=0, le=31, description="How far ahead to look.")] = 7.0
    user: Annotated[
        UserName | None, Field(description="Only what this AniList user is watching (public lists).")
    ] = None
    limit: Limit = 25


class ListParams(Params):
    kind: Kind = "anime"
    status: Status = "current"
    limit: Limit = 50


class ChapterParams(Params):
    language: Annotated[
        str, Field(pattern=lookups.LANGUAGE_PATTERN, description="Translation language, e.g. en or pt-br.")
    ] = "en"
    limit: Limit = 20


class ErrorBody(BaseModel):
    code: str
    message: str
    details: list[dict[str, str]] | None = None


class ErrorReply(BaseModel):
    error: ErrorBody


class LookupReply(BaseModel):
    results: list[dict[str, Any]]
    more: bool = Field(description="Whether there are more results than were asked for.")
    incomplete: str | dict[str, str] | None = Field(None, description="Why results may be missing.")


class KeyInfo(BaseModel):
    created_at: datetime
    deleted_after_idle_days: int


class NewKey(KeyInfo):
    key: str = Field(description="Shown only this once: keep it.")


def _errors(descriptions: dict[int, str]) -> dict[int | str, dict[str, Any]]:
    return {status: {"model": ErrorReply, "description": text} for status, text in descriptions.items()}


_UNAVAILABLE = {429: "Too many requests: see Retry-After", 503: "Unavailable: see Retry-After"}
_KEY_ERRORS = {401: "No valid API key", **_UNAVAILABLE}
_LOOKUP_ERRORS = {
    **_KEY_ERRORS,
    422: "Invalid parameters",
    502: "The source failed",
    504: "The source took too long",
}
_NOT_FOUND = _errors({404: "Unknown user or title, or a private list"})

# --- keys -----------------------------------------------------------------------------------

Key = Annotated[ApiKey, Depends(require_key)]
keys = APIRouter(prefix="/v1/keys", tags=["API keys"])


@keys.post("", status_code=201, responses=_errors(_UNAVAILABLE))
async def create_key(request: Request) -> NewKey:
    """Get a free API key. It is deleted once it has not been used for a while."""
    store: Store = request.app.state.store
    settings: Settings = request.app.state.settings
    message = f"You can create {NEW_KEYS_LIMIT} keys a day."
    await limit(store, client_bucket(request, settings), NEW_KEYS_LIMIT, DAY, message)
    key = new_key()
    created = await store.create_key(hash_key(key))
    return NewKey(key=key, created_at=created.created_at, deleted_after_idle_days=settings.key_idle_days)


@keys.get("/current", responses=_errors(_KEY_ERRORS))
async def show_key(request: Request, key: Key) -> KeyInfo:
    """Check the key you send. This counts as using it."""
    idle_days = request.app.state.settings.key_idle_days
    return KeyInfo(created_at=key.created_at, deleted_after_idle_days=idle_days)


@keys.delete("/current", status_code=204, responses=_errors(_KEY_ERRORS))
async def delete_key(request: Request, key: Key) -> None:
    """Delete the key you send, at once."""
    await request.app.state.store.delete_key(key.id)


# --- lookups --------------------------------------------------------------------------------

api = APIRouter(prefix="/v1", tags=["Lookups"], responses=_errors(_LOOKUP_ERRORS))


async def _answer(
    request: Request,
    key: ApiKey,
    source: str,
    cost: int,
    lookup: Callable[..., Awaitable[Results]],
    *args: Any,
) -> LookupReply:
    """The cached answer to ``lookup(*args)``, or a new one if the key and the source have room for it.

    ``cost`` is the number of requests it makes to ``source``.
    """
    store: Store = request.app.state.store
    name = hashlib.sha256(json.dumps([lookup.__name__, *args]).encode()).hexdigest()
    if (body := await store.cached(name)) is not None:
        return LookupReply(**body)
    message = f"This key may make {FETCH_LIMIT} new lookups a minute; repeated ones are not counted."
    await limit(store, f"fetch:{key.id}", FETCH_LIMIT, MINUTE, message)
    hits, seconds = await store.hit(f"source:{source}", MINUTE, cost)
    if hits > SOURCE_LIMITS[source]:
        headers = {"Retry-After": str(max(1, math.ceil(seconds)))}
        raise ApiError(503, "source_busy", f"Too many people are using {source}. Try again soon.", headers)
    body = (await lookup(*args)).as_dict()
    await store.cache(name, body, INCOMPLETE_CACHE_SECONDS if "incomplete" in body else CACHE_SECONDS)
    return LookupReply(**body)


@api.get("/titles", response_model_exclude_none=True)
async def find_titles(request: Request, key: Key, params: Annotated[TitleParams, Query()]) -> LookupReply:
    """Search anime or manga by title, on AniList and MyAnimeList (and MangaDex for manga) at once."""
    return await _answer(
        request, key, "anilist", 1, lookups.find_titles, params.query, params.kind, params.limit
    )


@api.get("/seasons/{year}/{season}", response_model_exclude_none=True)
async def season_anime(
    request: Request,
    key: Key,
    year: Annotated[int, Path(ge=1940, le=2100)],
    season: Season,
    params: Annotated[SeasonParams, Query()],
) -> LookupReply:
    """The anime of one season, most popular first."""
    cost = params.limit // 50 + 1  # pages of 50, and one record more to know whether there is more
    return await _answer(request, key, "anilist", cost, lookups.season_anime, season, year, params.limit)


@api.get("/airing", response_model_exclude_none=True, responses=_NOT_FOUND)
async def airing_episodes(
    request: Request, key: Key, params: Annotated[AiringParams, Query()]
) -> LookupReply:
    """Episodes airing soon, soonest first. Times are in UTC."""
    cost = params.limit // 50 + (2 if params.user else 1)
    return await _answer(
        request, key, "anilist", cost, lookups.airing_episodes, params.days, params.user, params.limit
    )


@api.get("/users/{user}/list", response_model_exclude_none=True, responses=_NOT_FOUND)
async def user_list(
    request: Request, key: Key, user: Annotated[UserName, Path()], params: Annotated[ListParams, Query()]
) -> LookupReply:
    """What someone is watching or reading, from their public AniList list."""
    return await _answer(
        request, key, "anilist", 1, lookups.user_list, user, params.kind, params.status, params.limit
    )


@api.get("/manga/{manga_id}/chapters", response_model_exclude_none=True, responses=_NOT_FOUND)
async def manga_chapters(
    request: Request, key: Key, manga_id: UUID, params: Annotated[ChapterParams, Query()]
) -> LookupReply:
    """The newest chapters on MangaDex. `ids.mangadex` of a manga from `/v1/titles` is its ID."""
    language = params.language.lower()
    return await _answer(
        request, key, "mangadex", 1, lookups.manga_chapters, str(manga_id), language, params.limit
    )


# --- the rest -------------------------------------------------------------------------------

pages = APIRouter(include_in_schema=False)


@pages.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@pages.get("/docs", response_class=HTMLResponse)
async def docs() -> HTMLResponse:
    return HTMLResponse(swagger.PAGE, headers={"Content-Security-Policy": swagger.CONTENT_SECURITY_POLICY})


@pages.get("/internal/cleanup")
async def cleanup(request: Request) -> dict[str, int]:
    """Delete idle keys. Vercel calls this every day, with CRON_SECRET as the bearer token."""
    settings: Settings = request.app.state.settings
    if not same_secret(request.headers.get("authorization", ""), f"Bearer {settings.cron_secret}"):
        raise ApiError(401, "unauthorized", "Not allowed.", {"WWW-Authenticate": "Bearer"})
    return {"deleted_keys": await request.app.state.store.cleanup(settings.key_idle_days)}


class _App(FastAPI):
    def build_middleware_stack(self) -> ASGIApp:
        # Outside everything, so that the reply to an unexpected error has the headers too.
        return SecurityHeaders(super().build_middleware_stack())


def create_app(settings: Settings, store: Store | None = None) -> FastAPI:
    db: Store = store if store is not None else PostgresStore(settings.database_url)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        await db.open()
        try:
            yield
        finally:
            await db.close()

    app = _App(
        title="otakrawl API",
        version=__version__,
        description=(
            "Anime and manga data from AniList, MyAnimeList and MangaDex. Get a free key from "
            "`POST /v1/keys`, then choose **Authorize** and paste it. Credit MangaDex when you show its "
            "chapters."
        ),
        docs_url=None,  # served by docs() above
        redoc_url=None,
        lifespan=lifespan,
    )
    app.state.settings, app.state.store = settings, db
    add_handlers(app)
    # Keys travel in a header the page sets itself, never in a cookie: no credentials to allow.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins,
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["Authorization"],
        expose_headers=["RateLimit-Limit", "RateLimit-Remaining", "RateLimit-Reset", "Retry-After"],
    )
    for router in (keys, api, pages):
        app.include_router(router)
    return app
