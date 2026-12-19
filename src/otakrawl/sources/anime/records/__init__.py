"""One record shape for anime and manga metadata from AniList, Jikan, Kitsu, MangaDex and web pages."""

from .converters import (
    COMIC_BY_COUNTRY,
    COUNTRY_BY_LANG,
    from_anilist,
    from_jikan,
    from_kitsu,
    from_mangadex,
    from_structured,
)
from .fields import FIELDS, STATUS, MediaRecord, name_key, new_record, normalize_status, normalize_title
from .merge import merge_media

__all__ = [
    "COMIC_BY_COUNTRY",
    "COUNTRY_BY_LANG",
    "FIELDS",
    "STATUS",
    "MediaRecord",
    "from_anilist",
    "from_jikan",
    "from_kitsu",
    "from_mangadex",
    "from_structured",
    "merge_media",
    "name_key",
    "new_record",
    "normalize_status",
    "normalize_title",
]
