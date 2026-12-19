"""Kitsu, through its JSON:API."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any
from urllib.parse import urlencode

from ....core.models import Request
from ..records import MediaRecord, from_kitsu
from .base import KINDS, ApiSpider, _choice, _clamp


class KitsuSpider(ApiSpider):
    """Anime and manga from Kitsu. Without ``search``, lists the most popular titles.

    Kitsu records carry the MyAnimeList and AniList IDs of each title, so they
    merge cleanly with the other sources.

    Kitsu documents this API for public use, but kitsu.app's robots.txt disallows
    ``/api/`` for every crawler, so with the default middlewares every request is
    blocked. It runs only in an engine you build with ``obey_robots=False``, a choice
    this library leaves to you; for the same reason it is not one of :data:`SOURCES`.
    """

    name = "kitsu"
    BASE = "https://kitsu.app/api/edge"
    allowed_domains = ["kitsu.app"]
    # No published limit; one request a second is polite.
    site_delays = {"kitsu.app": 1.0}
    #: Kitsu serves JSON:API, and asks clients to say so.
    ACCEPT = "application/vnd.api+json"

    def __init__(
        self,
        search: str | None = None,
        kind: str = "anime",
        pages: int = 1,
        limit: int = 20,
        include_adult: bool = False,
    ) -> None:
        super().__init__(pages)
        self.kind = _choice("kind", kind, KINDS)
        self.limit = _clamp(limit, 20)
        self.include_adult = include_adult
        # A text search sorts by relevance; Kitsu refuses another sort next to it.
        self.params = [
            ("include", "mappings"),
            ("filter[text]", search) if search else ("sort", "popularityRank"),
        ]

    def _page(self, n: int) -> Request:
        window = [("page[limit]", str(self.limit)), ("page[offset]", str((n - 1) * self.limit))]
        return self._get(
            f"{self.BASE}/{self.kind}?{urlencode([*self.params, *window])}", n, accept=self.ACCEPT
        )

    def _records(self, data: dict[str, Any]) -> Iterator[MediaRecord]:
        included = data.get("included") or []
        for d in data.get("data") or []:
            record = from_kitsu(d, included)
            if self.include_adult or not record["is_adult"]:
                yield record

    def _has_next(self, data: dict[str, Any], n: int) -> bool:
        return bool((data.get("links") or {}).get("next"))
