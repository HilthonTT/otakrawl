"""Joining the records that several sources give for the same work."""

from __future__ import annotations

from collections.abc import Callable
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

#: Whose IDs a set of records carries: (site, kind) -> the IDs.
_Ids = dict[tuple[str, Any], set[str]]

#: The site whose ID a source gives first hand, where it is not named like the source.
_OWN_SITE = {"jikan": "mal"}


def _ids(r: MediaRecord) -> _Ids:
    """The IDs of a record, its links to other sites included."""
    # MyAnimeList and Kitsu number anime and manga separately, so their IDs need the kind.
    return {
        (site, r.get("kind") if site in ("mal", "kitsu") else None): {str(v)}
        for site, v in (r.get("ids") or {}).items()
        if v
    }


def _own_ids(r: MediaRecord) -> _Ids:
    """The IDs that come from the sites themselves, not from another site's links."""
    own = {_OWN_SITE.get(s, s) for s in (r.get("source") or "").split("+")}
    return {key: ids for key, ids in _ids(r).items() if key[0] in own}


def _id_keys(r: MediaRecord) -> list[tuple[Any, ...]]:
    return [(*key, v) for key, ids in _ids(r).items() for v in ids]


def _title_keys(r: MediaRecord) -> list[tuple[Any, ...]]:
    if not r.get("year"):
        return []
    titles = {normalize_title(r.get(f)) for f in _TITLE_FIELDS}
    return [(r.get("kind"), title, r["year"]) for title in titles if title]


def _clash(a: _Ids, b: _Ids) -> bool:
    """Whether some site has both, under different IDs: then they are two works."""
    return any(key in b and ids.isdisjoint(b[key]) for key, ids in a.items())


def merge_media(records: list[MediaRecord]) -> list[MediaRecord]:
    """Join records about the same work.

    Two records match when they share an ID (AniList / MyAnimeList / MangaDex;
    MangaDex lists the other two), or have the same normalised title, kind **and**
    year; requiring the year keeps remakes such as Hunter x Hunter (1999) and
    (2011) apart. Records with different IDs on one site stay apart too: a manga and
    its light novel often share a title. Earlier records win for single values, lists
    are combined, ``is_adult`` is true if any source says so, and every source's score
    is kept under ``"scores"``. Merging already merged records gives the same result.
    """
    parent = list(range(len(records)))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def join_all(keys: Callable[[MediaRecord], list[tuple[Any, ...]]], ids: list[_Ids]) -> None:
        """Join the groups that share a key, unless their ``ids`` clash."""
        owners: dict[tuple[Any, ...], list[int]] = {}
        for i, r in enumerate(records):
            for key in keys(r):
                for other in owners.setdefault(key, []):
                    a, b = root(i), root(other)
                    if a != b and not _clash(ids[a], ids[b]):
                        parent[a] = b
                        for site, values in ids[a].items():
                            ids[b][site] = ids[b].get(site, set()) | values
                owners[key].append(i)

    # IDs first: they are certain, and tell which records a title may not join. A shared ID
    # is outweighed only by two IDs given first hand, as links between sites can be wrong.
    join_all(_id_keys, [_own_ids(r) for r in records])
    known: list[_Ids] = [{} for _ in records]
    for i, r in enumerate(records):
        for site, values in _ids(r).items():
            known[root(i)][site] = known[root(i)].get(site, set()) | values
    join_all(_title_keys, known)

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
