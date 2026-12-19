"""The shared record shape, and the helpers that bring every source's values into it."""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Callable, Iterable
from typing import Any

#: A metadata record: a plain dict with every key in FIELDS present.
MediaRecord = dict[str, Any]

FIELDS = (
    "source",
    "kind",
    "format",
    "title",
    "title_english",
    "title_native",
    "alt_titles",
    "status",
    "episodes",
    "chapters",
    "volumes",
    "season",
    "year",
    "start_date",
    "score",
    "genres",
    "studios",
    "authors",
    "country",
    "is_adult",
    "cover_url",
    "url",
    "ids",
)

_TITLE_FIELDS = ("title", "title_english", "title_native")

#: Every source's status words -> one vocabulary.
STATUS = {
    # AniList (already the target words)
    "finished": "finished",
    "releasing": "releasing",
    "not_yet_released": "not_yet_released",
    "cancelled": "cancelled",
    "hiatus": "hiatus",
    # Jikan / MyAnimeList
    "finished airing": "finished",
    "currently airing": "releasing",
    "not yet aired": "not_yet_released",
    "publishing": "releasing",
    "on hiatus": "hiatus",
    "discontinued": "cancelled",
    "not yet published": "not_yet_released",
    # MangaDex
    "ongoing": "releasing",
    "completed": "finished",
    # Kitsu
    "current": "releasing",
    "upcoming": "not_yet_released",
    "tba": "not_yet_released",
    "unreleased": "not_yet_released",
}


def normalize_title(title: str | None) -> str:
    """Comparison key for titles.

    NFKC folds full-width forms (``ＦＲＩＥＲＥＮ`` -> ``frieren``), apostrophes
    vanish, other punctuation becomes a space. Japanese, Korean and Chinese
    characters are kept (``\\w`` is Unicode-aware).
    """
    t = unicodedata.normalize("NFKC", title or "").casefold()
    t = re.sub(r"['‘’`]", "", t)
    t = re.sub(r"[\W_]+", " ", t)
    return " ".join(t.split())


def name_key(name: str) -> frozenset[str]:
    """Order-insensitive key for people and studios.

    AniList writes "Kanehito Yamada", MangaDex "Yamada Kanehito", MyAnimeList
    "Yamada, Kanehito"; all three give the same key.
    """
    return frozenset(normalize_title(name).split())


#: How duplicates are spotted in each list field.
_LIST_KEYS: dict[str, Callable[[Any], Any]] = {
    "alt_titles": normalize_title,
    "genres": normalize_title,
    "studios": name_key,
    "authors": name_key,
}


def _get(data: Any, *path: str, default: Any = None) -> Any:
    """``data[a][b]...``, or ``default`` where a level is missing, ``None`` or not a dict."""
    for key in path:
        if not isinstance(data, dict):
            return default
        data = data.get(key)
    return default if data is None else data


def _lower(value: str | None) -> str | None:
    return value.strip().lower() or None if value else None


def normalize_status(value: str | None) -> str | None:
    """Any source's status word -> the :data:`STATUS` vocabulary ("Finished Airing" -> "finished")."""
    v = _lower(value)
    return STATUS.get(v, v.replace(" ", "_")) if v else None


def _format(value: str | None) -> str | None:
    """ "Light Novel" / "TV_SHORT" / "One-shot" -> "light_novel" / "tv_short" / "one_shot"."""
    v = _lower(value)
    return re.sub(r"[\s-]+", "_", v) if v else None


def _number(value: Any) -> int | float | None:
    """ "12", "12.5", 12 -> a number; "", None, "?", True, "nan" -> None."""
    if isinstance(value, bool):
        return None
    try:
        n = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(n):
        return None
    return int(n) if n.is_integer() else n


def _unique(values: Iterable[Any], key: Callable[[Any], Any] = normalize_title) -> list[Any]:
    """Drop empties and duplicates (by ``key``), strip strings, keep order.

    A value whose key is empty (a title of only punctuation or emoji) is compared
    as itself, so such values are not all merged into one.
    """
    seen: set[Any] = set()
    out = []
    for v in values:
        if isinstance(v, str):
            v = v.strip()
        if not v:
            continue
        k = key(v) or v
        if k not in seen:
            seen.add(k)
            out.append(v)
    return out


def _date(d: Any) -> str | None:
    """``{"year": 2023, "month": 9, "day": 29}`` -> ``"2023-09-29"`` (partial dates allowed)."""
    parts = []
    for key, width in (("year", 4), ("month", 2), ("day", 2)):
        n = _number(_get(d, key))
        if not isinstance(n, int) or n <= 0:
            break
        parts.append(f"{n:0{width}d}")
    return "-".join(parts) or None


def new_record(source: str, **values: Any) -> MediaRecord:
    """A record with every field present; unknown keys in ``values`` are ignored.

    List fields are never ``None``, ``ids`` is always a dict, and titles already
    in a main title field are left out of ``alt_titles``.
    """
    rec: MediaRecord = dict.fromkeys(FIELDS)
    rec.update({k: v for k, v in values.items() if k in FIELDS})
    rec["source"] = source
    for f, key in _LIST_KEYS.items():
        rec[f] = _unique(rec[f] or [], key=key)
    rec["ids"] = {k: v for k, v in (rec["ids"] or {}).items() if v}
    _drop_main_titles(rec)
    return rec


def _drop_main_titles(rec: MediaRecord) -> None:
    main = {normalize_title(rec[f]) for f in _TITLE_FIELDS if rec[f]}
    rec["alt_titles"] = [t for t in rec["alt_titles"] if normalize_title(t) not in main]
