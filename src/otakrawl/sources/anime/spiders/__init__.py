"""Spiders for anime and manga metadata: four JSON APIs, and any website with title pages."""

from .anilist import ANILIST_MEDIA_FIELDS, AniListApiSpider, AniListSpider
from .base import API_USER_AGENT, KINDS, SEASONS, ApiSpider
from .jikan import JikanSpider
from .kitsu import KitsuSpider
from .mangadex import MangaDexSpider
from .search import MANGA_ONLY_SOURCES, SOURCES, LookupResult, lookup, lookup_sources
from .website import MEDIA_SCHEMA, MediaPageSpider

__all__ = [
    "ANILIST_MEDIA_FIELDS",
    "API_USER_AGENT",
    "KINDS",
    "MANGA_ONLY_SOURCES",
    "MEDIA_SCHEMA",
    "SEASONS",
    "SOURCES",
    "AniListApiSpider",
    "AniListSpider",
    "ApiSpider",
    "JikanSpider",
    "KitsuSpider",
    "LookupResult",
    "MangaDexSpider",
    "MediaPageSpider",
    "lookup",
    "lookup_sources",
]
