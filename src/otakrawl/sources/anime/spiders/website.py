"""Any website with title pages, read from its structured data (or by AI)."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from fnmatch import fnmatchcase
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from ....core.models import Request, Response
from ....core.spider import Spider
from ....parsing.structured import structured_data
from ..records import MediaRecord, from_structured, new_record, normalize_status
from .base import KINDS, SEASONS, _choice

if TYPE_CHECKING:
    from ....ai.extract import AIExtractor

log = logging.getLogger(__name__)

#: Media types worth parsing as pages ("" when the server sends no Content-Type).
_HTML_TYPES = ("", "text/html", "application/xhtml+xml")


def _nullable(schema: dict[str, Any]) -> dict[str, Any]:
    return {"anyOf": [schema, {"type": "null"}]}


#: JSON Schema for AI extraction of one title (strictify() adds strict-mode rules).
MEDIA_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "kind": _nullable({"type": "string", "enum": list(KINDS)}),
        "format": _nullable(
            {
                "type": "string",
                "description": "tv, movie, ova, ona, manga, manhwa, manhua, light_novel, one_shot...",
            }
        ),
        "title": _nullable({"type": "string"}),
        "title_english": _nullable({"type": "string"}),
        "title_native": _nullable({"type": "string", "description": "In the original script, e.g. Japanese"}),
        "alt_titles": {"type": "array", "items": {"type": "string"}},
        "status": _nullable(
            {"type": "string", "enum": ["finished", "releasing", "not_yet_released", "hiatus", "cancelled"]}
        ),
        "episodes": _nullable({"type": "integer"}),
        "chapters": _nullable({"type": "number"}),
        "volumes": _nullable({"type": "integer"}),
        "season": _nullable({"type": "string", "enum": list(SEASONS)}),
        "year": _nullable({"type": "integer"}),
        "score": _nullable({"type": "number", "description": "Rating converted to 0-100"}),
        "genres": {"type": "array", "items": {"type": "string"}},
        "studios": {"type": "array", "items": {"type": "string"}},
        "authors": {"type": "array", "items": {"type": "string"}},
    },
}


class MediaPageSpider(Spider):
    """Crawl an anime/manga website and turn its title pages into records.

    Example::

        MediaPageSpider(["https://site.example/anime/"],
                        follow=["*/anime/*"],          # links worth following
                        items=["*/anime/*/*"],         # pages that describe ONE title
                        ai=AIExtractor(effort="low"))  # optional fallback

    Only links matching ``follow`` are followed (none without it). ``items=None``
    treats every HTML page as a title page. Records come from JSON-LD / OpenGraph
    data. The AI fallback runs only on ``items`` pages without structured data,
    and never when the site's robots.txt sets the content signal ``ai-input=no``.
    """

    name = "media_pages"

    def __init__(
        self,
        start_urls: list[str],
        follow: list[str] | None = None,
        items: list[str] | None = None,
        kind: str | None = None,
        ai: AIExtractor | None = None,
        max_depth: int = 2,
        max_pages: int = 200,
    ) -> None:
        self.start_urls = list(start_urls)
        # Without "www.", so that www.site.example and site.example both stay in scope.
        hosts = (urlsplit(u).hostname for u in self.start_urls)
        self.allowed_domains = sorted({h.removeprefix("www.") for h in hosts if h})
        self.follow = list(follow or [])
        self.items = items
        self.kind = _choice("kind", kind, KINDS) if kind else None
        self.ai = ai
        self.custom_settings = {"max_depth": max_depth, "max_pages": max_pages}

    @staticmethod
    def _matches(url: str, patterns: list[str] | None) -> bool:
        return patterns is None or any(fnmatchcase(url, p) for p in patterns)

    async def parse(self, response: Response) -> AsyncIterator[MediaRecord | Request]:  # type: ignore[override]
        if response.mime_type not in _HTML_TYPES:  # images, PDFs, feeds matched by a pattern
            return
        # Links first: if the AI fallback fails on this page, the crawl still goes on.
        for link in response.selector.links():
            if self.follow and self._matches(link, self.follow):
                yield response.follow(link, callback=self.parse)
        if self._matches(response.url, self.items):
            record = await self._record(response)
            if record is not None:
                yield record

    async def _record(self, response: Response) -> MediaRecord | None:
        record = from_structured(structured_data(response.text), response.url, kind=self.kind)
        if record is None and self.ai is not None:
            record = await self._ai_record(response, self.ai)
        return record

    async def _ai_record(self, response: Response, ai: AIExtractor) -> MediaRecord | None:
        signals = response.request.meta.get("content_signal") or {}
        if signals.get("ai-input") == "no":
            log.info("Skipping AI extraction for %s: site sets ai-input=no", response.url)
            return None
        results = await ai.extract_response(
            response, MEDIA_SCHEMA, prompt="Extract the anime or manga title this page is about."
        )
        found = next((r for r in results if r.get("title")), None)
        if found is None:
            return None
        return new_record(
            "web+ai",
            **{
                **found,
                # The kind the caller asked for wins over the model's guess, as for structured data.
                "kind": self.kind or found.get("kind"),
                "status": normalize_status(found.get("status")),
                "url": response.url,
            },
        )
