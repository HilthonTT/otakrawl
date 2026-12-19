"""MyAnimeList, through the Jikan API."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any
from urllib.parse import urlencode

from ....core.models import Request
from ..records import MediaRecord, from_jikan
from .base import KINDS, ApiSpider, _choice, _clamp


class JikanSpider(ApiSpider):
    """MyAnimeList data through Jikan v4. Without ``search``, lists the top titles."""

    name = "jikan"
    BASE = "https://api.jikan.moe/v4"
    allowed_domains = ["api.jikan.moe"]
    # Under 1 request/second; on 429, Retry and AutoThrottle back off further.
    site_delays = {"api.jikan.moe": 1.2}

    def __init__(
        self,
        search: str | None = None,
        kind: str = "anime",
        pages: int = 1,
        limit: int = 25,
        include_adult: bool = False,
    ) -> None:
        super().__init__(pages)
        self.kind = _choice("kind", kind, KINDS)
        self.path = f"/{self.kind}" if search else f"/top/{self.kind}"
        self.params: dict[str, Any] = {"limit": _clamp(limit, 25)}
        if search:
            self.params["q"] = search
        if not include_adult:
            self.params["sfw"] = "true"

    def _page(self, n: int) -> Request:
        return self._get(f"{self.BASE}{self.path}?{urlencode({**self.params, 'page': n})}", n)

    def _records(self, data: dict[str, Any]) -> Iterator[MediaRecord]:
        for d in data.get("data") or []:
            yield from_jikan(d, self.kind)

    def _has_next(self, data: dict[str, Any], n: int) -> bool:
        return bool((data.get("pagination") or {}).get("has_next_page"))
