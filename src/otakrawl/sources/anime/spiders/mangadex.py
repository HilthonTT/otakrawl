"""MangaDex, through its REST API."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from typing import Any
from urllib.parse import urlencode

from ....core.models import Request
from ....exceptions import SourceError
from ..records import MediaRecord, from_mangadex
from .base import ApiSpider, _clamp


class MangaDexSpider(ApiSpider):
    """Manga metadata from MangaDex. Credit MangaDex wherever you show this data."""

    name = "mangadex"
    BASE = "https://api.mangadex.org"
    allowed_domains = ["api.mangadex.org"]
    # The global limit is about 5 requests/second.
    site_delays = {"api.mangadex.org": 0.25}
    #: The API rejects offset + limit above this.
    MAX_WINDOW = 10_000

    def __init__(
        self,
        search: str | None = None,
        pages: int = 1,
        limit: int = 50,
        content_rating: Iterable[str] = ("safe", "suggestive"),
    ) -> None:
        super().__init__(pages)
        self.limit = _clamp(limit, 100)
        # Pairs, because "includes[]" and "contentRating[]" repeat.
        self.params: list[tuple[str, str]] = [("includes[]", x) for x in ("author", "artist", "cover_art")]
        self.params += [("contentRating[]", c) for c in content_rating]
        self.params.append(("order[relevance]", "desc") if search else ("order[followedCount]", "desc"))
        if search:
            self.params.append(("title", search))

    def _page(self, n: int) -> Request:
        window = [("limit", str(self.limit)), ("offset", str((n - 1) * self.limit))]
        return self._get(f"{self.BASE}/manga?{urlencode([*self.params, *window])}", n)

    def _check(self, data: dict[str, Any]) -> None:
        if data.get("result") == "error":
            raise SourceError(f"MangaDex error: {data.get('errors')}")

    def _records(self, data: dict[str, Any]) -> Iterator[MediaRecord]:
        for d in data.get("data") or []:
            yield from_mangadex(d)

    def _has_next(self, data: dict[str, Any], n: int) -> bool:
        end = n * self.limit  # offset of the next page
        return end < (data.get("total") or 0) and end + self.limit <= self.MAX_WINDOW
