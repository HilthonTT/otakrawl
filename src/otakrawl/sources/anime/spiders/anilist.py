"""AniList, through its GraphQL API."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from ....core.models import Request
from ....exceptions import SourceError
from ..records import MediaRecord, from_anilist
from .base import KINDS, SEASONS, ApiSpider, _choice, _clamp

#: The Media fields every AniList query asks for: enough for :func:`from_anilist`.
ANILIST_MEDIA_FIELDS = """
      id idMal type format status title { romaji english native } synonyms
      episodes chapters volumes season seasonYear startDate { year month day }
      averageScore genres countryOfOrigin isAdult siteUrl coverImage { large }
      studios(isMain: true) { nodes { name } }
      staff(perPage: 6, sort: RELEVANCE) { edges { role node { name { full } } } }"""


class AniListApiSpider(ApiSpider):
    """Base for AniList GraphQL spiders: endpoint, rate limit, POST requests and errors.

    Subclasses set :attr:`QUERY` and :attr:`variables`; ``page`` is added per request.
    """

    ENDPOINT = "https://graphql.anilist.co"
    allowed_domains = ["graphql.anilist.co"]
    # 30 requests/minute -> one every 2 s, plus a margin.
    site_delays = {"graphql.anilist.co": 2.1}
    QUERY = ""

    def __init__(self, pages: int) -> None:
        super().__init__(pages)
        self.variables: dict[str, Any] = {}

    def _variables(self, n: int) -> dict[str, Any]:
        return {**self.variables, "page": n}

    def _page(self, n: int) -> Request:
        body = {"query": self.QUERY, "variables": self._variables(n)}
        # A POST, but only a query: sending it twice after a timeout does no harm.
        meta = {"page": n, "retry_unsafe": True}
        return Request.post_json(self.ENDPOINT, body, callback=self.parse, depth=n - 1, meta=meta)

    def _check(self, data: dict[str, Any]) -> None:
        errors = data.get("errors")
        if errors:
            first = errors[0] if isinstance(errors, list) else errors
            message = first.get("message") if isinstance(first, dict) else first
            raise SourceError(f"AniList error: {message}")

    @staticmethod
    def _page_data(data: dict[str, Any]) -> dict[str, Any]:
        """The ``Page`` object of a paginated query."""
        return (data.get("data") or {}).get("Page") or {}

    def _has_next(self, data: dict[str, Any], n: int) -> bool:
        return bool((self._page_data(data).get("pageInfo") or {}).get("hasNextPage"))


class AniListSpider(AniListApiSpider):
    """Search AniList, or list a season or the most popular titles.

    Examples::

        AniListSpider(search="frieren")
        AniListSpider(kind="manga", search="dungeon meshi")
        AniListSpider(season="fall", year=2023, pages=3)
    """

    name = "anilist"
    QUERY = (
        """
query ($page: Int, $perPage: Int, $type: MediaType, $search: String, $season: MediaSeason,
       $year: Int, $adult: Boolean, $sort: [MediaSort]) {
  Page(page: $page, perPage: $perPage) {
    pageInfo { hasNextPage }
    media(type: $type, search: $search, season: $season, seasonYear: $year,
          isAdult: $adult, sort: $sort) {"""
        + ANILIST_MEDIA_FIELDS
        + """
    }
  }
}"""
    )

    def __init__(
        self,
        search: str | None = None,
        kind: str = "anime",
        season: str | None = None,
        year: int | None = None,
        pages: int = 1,
        per_page: int = 50,
        include_adult: bool = False,
    ) -> None:
        super().__init__(pages)
        self.variables = {
            "type": _choice("kind", kind, KINDS).upper(),
            "perPage": _clamp(per_page, 50),
            "sort": ["SEARCH_MATCH" if search else "POPULARITY_DESC"],
        }
        if search:
            self.variables["search"] = search
        if season:
            self.variables["season"] = _choice("season", season, SEASONS).upper()
        if year:
            self.variables["year"] = year
        if not include_adult:
            self.variables["adult"] = False

    def _records(self, data: dict[str, Any]) -> Iterator[MediaRecord]:
        for m in self._page_data(data).get("media") or []:
            yield from_anilist(m)
