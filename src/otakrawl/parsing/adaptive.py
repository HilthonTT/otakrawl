"""Finding an element again after a redesign: fingerprints, how alike two elements are, and the store."""

from __future__ import annotations

import asyncio
import atexit
import contextlib
import json
import os
import tempfile
import threading
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from lxml.html import HtmlElement

#: Minimum similarity (0..1) for an adaptive match to be accepted.
ADAPTIVE_THRESHOLD = 0.55

#: Stores with unsaved changes, written when the interpreter exits. Strong references:
#: a store nothing else holds any more must still be written, not dropped with its changes.
_DIRTY_STORES: set[AdaptiveStore] = set()


@atexit.register
def _flush_dirty_stores() -> None:
    for store in list(_DIRTY_STORES):
        store.flush()


async def flush_dirty_stores() -> None:
    """Write every store with unsaved changes, off the event loop (the engine's last step)."""
    for store in list(_DIRTY_STORES):
        await store.aflush()


class AdaptiveStore:
    """Element fingerprints in a JSON file, keyed by domain and selector identifier.

    Writes are skipped when nothing changed and are atomic (temp file + rename),
    so a crash cannot leave a corrupt store; a corrupt or missing file loads as empty.

    Outside an event loop each change is written at once. Inside one (a crawl),
    writing the file would block every other request, so changes are kept in
    memory and written by :meth:`flush`: the engine calls it when a crawl ends,
    and it runs at interpreter exit for anything left over.
    """

    def __init__(self, path: str | Path = ".otakrawl_adaptive.json") -> None:
        self.path = Path(path)
        self._lock = threading.Lock()  # guards data, _dirty and _version
        self._write_lock = threading.Lock()  # one file write at a time
        self._dirty = False
        self._version = 0  # bumped by each change
        self._written = 0  # version of the data on disk
        try:
            data = json.loads(self.path.read_text("utf-8"))
        except (FileNotFoundError, ValueError):
            data = None
        self.data: dict[str, dict[str, dict[str, Any]]] = data if isinstance(data, dict) else {}

    def save(self, domain: str, identifier: str, fingerprint: dict[str, Any]) -> None:
        with self._lock:
            bucket = self.data.setdefault(domain, {})
            if bucket.get(identifier) == fingerprint:
                return
            bucket[identifier] = fingerprint
            self._dirty = True
            self._version += 1
        try:
            asyncio.get_running_loop()
        except RuntimeError:  # plain synchronous code: nothing to block
            self.flush()
        else:
            _DIRTY_STORES.add(self)

    def _snapshot(self) -> tuple[int, str] | None:
        """The pending data as JSON text with its version, or None when nothing changed.

        Taken under the lock in the caller's thread, so a write running in a worker
        thread never reads the dict while the event loop changes it.
        """
        with self._lock:
            if not self._dirty:
                return None
            text = json.dumps(self.data, indent=2)
            self._dirty = False
            version = self._version
        _DIRTY_STORES.discard(self)
        return version, text

    def _write(self, version: int, text: str) -> None:
        """Write a snapshot atomically; an older snapshot never replaces a newer one."""
        with self._write_lock:
            if version <= self._written:
                return
            try:
                # A unique temp file per write: two writers never share one.
                fd, tmp = tempfile.mkstemp(prefix=self.path.name + ".", suffix=".tmp", dir=self.path.parent)
                try:
                    with os.fdopen(fd, "w", encoding="utf-8") as fh:
                        fh.write(text)
                    os.replace(tmp, self.path)
                except BaseException:
                    with contextlib.suppress(OSError):
                        os.unlink(tmp)
                    raise
            except BaseException:
                with self._lock:  # keep the changes pending for the next flush
                    self._dirty = True
                _DIRTY_STORES.add(self)
                raise
            self._written = version

    def flush(self) -> None:
        """Write pending changes to disk (does nothing when there are none)."""
        snapshot = self._snapshot()
        if snapshot is not None:
            self._write(*snapshot)

    async def aflush(self) -> None:
        """:meth:`flush` for use inside an event loop: the data is serialized here,
        on the loop, and only the file write runs in a worker thread."""
        snapshot = self._snapshot()
        if snapshot is not None:
            await asyncio.to_thread(self._write, *snapshot)

    def load(self, domain: str, identifier: str) -> dict[str, Any] | None:
        return self.data.get(domain, {}).get(identifier)


def element_tag(el: HtmlElement) -> str:
    """The element's tag as text ('' for comments and processing instructions)."""
    return el.tag if isinstance(el.tag, str) else ""


def _shape(el: HtmlElement) -> dict[str, Any]:
    """Every fingerprint feature except the text, which is the costly one to compute."""
    parent = el.getparent()
    return {
        "tag": element_tag(el),
        "attrs": dict(el.attrib),
        "path": [element_tag(a) for a in reversed(list(el.iterancestors()))],
        "parent_tag": element_tag(parent) if parent is not None else "",
        # A comment's tag is a function: it is not an element, and not JSON either.
        "siblings": [s.tag for s in parent if isinstance(s.tag, str)] if parent is not None else [],
    }


def _text(el: HtmlElement) -> str:
    return (el.text_content() or "").strip()[:200]


def fingerprint(el: HtmlElement) -> dict[str, Any]:
    """Describe an element with features that tend to survive redesigns."""
    return {**_shape(el), "text": _text(el)}


# Weight of each fuzzy-compared feature; tag (2) and parent tag (0.5) are exact matches.
_FUZZY_WEIGHTS = (("attrs", 2.0), ("path", 1.5), ("siblings", 1.0))

_TEXT_WEIGHT = 3.0


def _matcher(a: object, b: object) -> SequenceMatcher[str]:
    return SequenceMatcher(None, str(a), str(b))


def _comparable(fp: dict[str, Any], cand: dict[str, Any], key: str) -> tuple[object, object]:
    if key == "attrs":
        return sorted(fp["attrs"].items()), sorted(cand["attrs"].items())
    return fp[key], cand[key]


def similarity(
    fp: dict[str, Any], el: HtmlElement, ignore_text: bool = False, floor: float | None = None
) -> float:
    """Score 0..1 of how much ``el`` resembles fingerprint ``fp``.

    Weights: tag 2, text 3, attributes 2, DOM path 1.5, parent 0.5, siblings 1.
    ``ignore_text`` drops the text term (sibling list items differ in content by design).

    With ``floor``, an element that provably cannot score above it returns 0.0
    early: cheap upper bounds (:meth:`SequenceMatcher.quick_ratio`) are checked
    before the exact comparisons, and the element's text is read last.
    """
    if not isinstance(el.tag, str):  # comments, processing instructions
        return 0.0
    total = 7.0 if ignore_text else 10.0
    cand = _shape(el)
    exact = (2.0 if fp["tag"] == cand["tag"] else 0.0) + (
        0.5 if fp["parent_tag"] == cand["parent_tag"] else 0.0
    )
    matchers = [(w, _matcher(*_comparable(fp, cand, k))) for k, w in _FUZZY_WEIGHTS]
    text_bound = 0.0 if ignore_text else _TEXT_WEIGHT

    if floor is not None:
        limit = floor * total
        if exact + sum(w * m.real_quick_ratio() for w, m in matchers) + text_bound <= limit:
            return 0.0
        if exact + sum(w * m.quick_ratio() for w, m in matchers) + text_bound <= limit:
            return 0.0
    score = exact + sum(w * m.ratio() for w, m in matchers)
    if floor is not None and score + text_bound <= floor * total:
        return 0.0
    if not ignore_text:
        score += _TEXT_WEIGHT * _matcher(fp["text"], _text(el)).ratio()
    return score / total
