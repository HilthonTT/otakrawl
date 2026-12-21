"""Joining the records that several sources give for the same work."""

from __future__ import annotations

from typing import Any

from .fields import (
    _LIST_KEYS,
    _TITLE_FIELDS,
    FIELDS,
    MediaRecord,
    _drop_main_titles,
    _unique,
    new_record,
    normalize_title,
)


def _match_keys(r: MediaRecord) -> list[tuple[Any, ...]]:
    """Keys two records about the same work share: an ID, or title + kind + year."""
    # MyAnimeList and Kitsu number anime and manga separately, so their IDs need the kind.
    keys: list[tuple[Any, ...]] = [
        (src, r.get("kind") if src in ("mal", "kitsu") else None, v)
        for src, v in (r.get("ids") or {}).items()
        if v
    ]
    if r.get("year"):
        keys += [
            ("title", r.get("kind"), key, r["year"])
            for key in {normalize_title(r.get(f)) for f in _TITLE_FIELDS}
            if key
        ]
    return keys


def merge_media(records: list[MediaRecord]) -> list[MediaRecord]:
    """Join records about the same work.

    Two records match when they share an ID (AniList / MyAnimeList / MangaDex;
    MangaDex lists the other two), or have the same normalised title, kind **and**
    year; requiring the year keeps remakes such as Hunter x Hunter (1999) and
    (2011) apart. Earlier records win for single values, lists are combined,
    ``is_adult`` is true if any source says so, and every source's score is kept
    under ``"scores"``. Merging already merged records gives the same result.
    """
    parent = list(range(len(records)))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    owner: dict[tuple[Any, ...], int] = {}
    for i, r in enumerate(records):
        for k in _match_keys(r):
            if k in owner:
                parent[root(i)] = root(owner[k])
            else:
                owner[k] = i

    groups: dict[int, list[MediaRecord]] = {}
    for i, r in enumerate(records):
        groups.setdefault(root(i), []).append(r)
    return [_combine(group) for group in groups.values()]


def _combine(group: list[MediaRecord]) -> MediaRecord:
    out = new_record("+".join(_unique((s for r in group for s in r["source"].split("+")), key=str)))
    scores: dict[str, Any] = {}
    for r in group:
        for f in FIELDS:
            value = r.get(f)
            if f == "source":
                continue
            if f == "ids":
                out["ids"] = {**(value or {}), **out["ids"]}
            elif f in _LIST_KEYS:
                out[f] = _unique(out[f] + list(value or []), key=_LIST_KEYS[f])
            elif f == "is_adult":
                out[f] = True if value is True else out[f] if out[f] is not None else value
            elif out[f] is None and value not in (None, ""):
                out[f] = value
        # A merged record carries its sources' scores already.
        own = r.get("scores") or ({r["source"]: r["score"]} if r.get("score") is not None else {})
        for src, s in own.items():
            scores.setdefault(src, s)
    _drop_main_titles(out)
    out["scores"] = scores
    return out
