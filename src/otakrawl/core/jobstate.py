"""Saving a crawl's queue and duplicate filter so it can stop and resume later."""

from __future__ import annotations

import base64
import contextlib
import json
import logging
import sqlite3
import threading
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .models import Request
from .spider import Spider

log = logging.getLogger(__name__)

STATE_VERSION = 2
#: Version of the ``state.json`` that otakrawl 0.1 wrote, which can still be resumed.
_JSON_VERSION = 1
_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID",
    "CREATE TABLE IF NOT EXISTS seen (fingerprint TEXT PRIMARY KEY) WITHOUT ROWID",
    "CREATE TABLE IF NOT EXISTS requests (seq INTEGER PRIMARY KEY, data TEXT NOT NULL)",
)
#: Unsaveable requests named one by one in the log; past this, only their number.
_NAMED_LOSSES = 10


def _method_name(fn: Callable[..., Any] | None, spider: Spider) -> str | None:
    """The name of ``fn``; ``ValueError`` if it is not a method of ``spider``."""
    if fn is None:
        return None
    name = getattr(fn, "__name__", "")
    if getattr(fn, "__self__", None) is not spider or getattr(spider, name, None) is None:
        raise ValueError(name)
    return name


def _jsonable(value: Any) -> Any:
    """``value`` with sets, frozensets and tuples (at any depth) turned into lists."""
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, (set, frozenset)):
        items = [_jsonable(v) for v in value]
        try:
            return sorted(items)  # a stable file for a stable set
        except TypeError:
            return items
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    return value


def _request_data(request: Request, spider: Spider) -> tuple[dict[str, Any] | None, str]:
    """A JSON-ready copy of ``request`` and its JSON text, or ``None`` and why it cannot be saved."""
    try:
        callback = _method_name(request.callback, spider)
    except ValueError:
        return None, f"its callback {request.callback!r} is not a method of the spider"
    try:
        errback = _method_name(request.errback, spider)
    except ValueError:
        return None, f"its errback {request.errback!r} is not a method of the spider"
    data = {
        "url": request.url,
        "callback": callback,
        "errback": errback,
        "method": request.method,
        "headers": request.headers,
        "body": base64.b64encode(request.body).decode("ascii") if request.body is not None else None,
        "meta": _jsonable(request.meta),
        "priority": request.priority,
        "depth": request.depth,
        "dont_filter": request.dont_filter,
        "fetcher": request.fetcher,
    }
    try:
        return data, json.dumps(data)
    except (TypeError, ValueError) as exc:
        return None, f"its meta is not JSON ({exc})"


def request_to_dict(request: Request, spider: Spider) -> dict[str, Any] | None:
    """A JSON-ready copy of ``request``, or ``None`` if it cannot be saved.

    Only callbacks and errbacks that are methods of ``spider`` can be saved
    (by name), and ``meta`` must be JSON-serialisable once sets, frozensets and
    tuples are turned into lists (they come back as lists).
    """
    return _request_data(request, spider)[0]


def _spider_method(spider: Spider, name: str, role: str) -> Callable[..., Any]:
    method = getattr(spider, name, None)
    if not callable(method):
        raise LookupError(f"the {role} {name!r} is not a method of spider {spider.name!r} any more")
    return method


def request_from_dict(data: dict[str, Any], spider: Spider) -> Request:
    """The inverse of :func:`request_to_dict`.

    ``LookupError`` if the spider no longer has the saved callback or errback.
    """
    body = data.get("body")
    callback = data.get("callback")
    errback = data.get("errback")  # absent in states saved before errbacks existed
    return Request(
        url=data["url"],
        callback=_spider_method(spider, callback, "callback") if callback else None,
        errback=_spider_method(spider, errback, "errback") if errback else None,
        method=data.get("method", "GET"),
        headers=dict(data.get("headers") or {}),
        body=base64.b64decode(body) if body is not None else None,
        meta=dict(data.get("meta") or {}),
        priority=int(data.get("priority", 0)),
        depth=int(data.get("depth", 0)),
        dont_filter=bool(data.get("dont_filter", False)),
        fetcher=data.get("fetcher", "http"),
    )


@dataclass
class SavedCrawl:
    """What a job folder holds for an unfinished crawl."""

    requests: list[Request] = field(default_factory=list)
    seen: set[str] = field(default_factory=set)
    scheduled: int = 0
    #: What each pipeline's ``get_state()`` returned, in pipeline order.
    pipelines: list[Any] = field(default_factory=list)
    #: The engine's counters.
    stats: dict[str, int] = field(default_factory=dict)


@dataclass
class Snapshot:
    """What changed since the last save, ready to be written from any thread."""

    generation: int
    full: bool
    insert: list[tuple[int, str]]
    delete: list[tuple[int]]
    seen: list[str]
    seen_count: int
    meta: dict[str, str]
    #: Each request of the crawl by id, with its row (``None`` if it cannot be saved).
    rows: dict[int, tuple[Request, int | None]]


class JobState:
    """A crawl's state in ``directory/state.db``, an SQLite file.

    Written when a crawl stops before its end (interrupted, cancelled, failed)
    and at each checkpoint while it runs; deleted when a crawl finishes, so the
    next run starts afresh.

    A save writes only what changed since the one before, in one transaction, so
    a crash leaves the last complete state. :meth:`snapshot` collects the changes
    and must run where the crawl does (the event loop); :meth:`write` does the slow
    part and may run in a worker thread. A ``state.json`` of otakrawl 0.1 is read,
    and replaced at the first save.
    """

    def __init__(self, directory: str | Path, spider: Spider) -> None:
        self.directory = Path(directory)
        self.spider = spider
        self.path = self.directory / "state.db"
        self.json_path = self.directory / "state.json"
        self._lock = threading.Lock()  # one write at a time, and what follows
        # Bumped by each write: a snapshot taken before another write is out of date.
        self._generation = 0
        # Whether the fields below describe the file; if not, the next save rewrites it all.
        self._tracked = False
        self._rows: dict[int, tuple[Request, int | None]] = {}
        self._seen_count = 0
        self._next_seq = 1

    def load(self) -> SavedCrawl | None:
        """The saved crawl, or ``None`` when there is none to resume."""
        try:
            # A file left empty by a crash before its first save holds nothing.
            in_db = self.path.stat().st_size > 0
        except FileNotFoundError:
            in_db = False
        path = self.path if in_db else self.json_path
        try:
            data = self._read_db() if in_db else self._read_json()
        except ValueError as exc:
            raise ValueError(f"{path} is damaged ({exc}); delete it to start over") from exc
        if data is None:
            return None
        if data["version"] != (STATE_VERSION if in_db else _JSON_VERSION):
            raise ValueError(f"{path} was written by another version of otakrawl; delete it to start over")
        if data["spider"] != self.spider.name:
            raise ValueError(
                f"{path} belongs to spider {data['spider']!r}, not {self.spider.name!r}; use another job_dir"
            )
        try:
            requests = [request_from_dict(r, self.spider) for r in data["requests"]]
        except LookupError as exc:
            raise ValueError(
                f"{path} cannot be resumed: {exc} (the spider changed since it was saved); "
                "delete it to start over"
            ) from exc
        saved = SavedCrawl(
            requests=requests,
            seen=set(data["seen"]),
            scheduled=int(data["scheduled"]),
            pipelines=list(data.get("pipelines") or []),
            stats=dict(data.get("stats") or {}),
        )
        if in_db:
            with self._lock:
                seqs = data["seqs"]
                self._rows = {id(r): (r, seq) for r, seq in zip(requests, seqs, strict=True)}
                self._seen_count = len(saved.seen)
                self._next_seq = max(seqs, default=0) + 1
                self._tracked = True
        return saved

    def _read_json(self) -> dict[str, Any] | None:
        try:
            data = json.loads(self.json_path.read_text("utf-8"))
        except FileNotFoundError:
            return None
        return {"version": None, "spider": None, **data}

    def _read_db(self) -> dict[str, Any]:
        try:
            with contextlib.closing(sqlite3.connect(self.path)) as db:
                data = {key: json.loads(value) for key, value in db.execute("SELECT key, value FROM meta")}
                rows = db.execute("SELECT seq, data FROM requests ORDER BY seq").fetchall()
                seen = [fp for (fp,) in db.execute("SELECT fingerprint FROM seen")]
        except sqlite3.DatabaseError as exc:
            # Locked or unreadable is not damaged: deleting the file would be the wrong advice.
            if isinstance(exc, sqlite3.OperationalError) and "no such table" not in str(exc):
                raise
            raise ValueError(str(exc)) from exc
        return {
            "version": None,
            "spider": None,
            "scheduled": 0,
            **data,
            "requests": [json.loads(text) for _, text in rows],
            "seqs": [seq for seq, _ in rows],
            "seen": seen,
        }

    def snapshot(
        self,
        requests: list[Request],
        seen: set[str],
        scheduled: int,
        pipelines: list[Any] | None = None,
        stats: Mapping[str, int] | None = None,
        *,
        new_seen: list[str] | None = None,
        changed: Iterable[Request] = (),
    ) -> Snapshot:
        """Collect what a save must write.

        ``pipelines`` holds each pipeline's state; one that is not JSON is saved as ``None``.
        ``new_seen`` names the fingerprints added to ``seen`` since the last snapshot, which
        spares comparing all of them, and ``changed`` the requests that may differ from
        what was saved of them (the others are taken to be as they were).
        """
        with self._lock:
            full = not self._tracked
            old = {} if full else self._rows
            next_seq = 1 if full else self._next_seq
            refresh = {id(r) for r in changed}
            rows: dict[int, tuple[Request, int | None]] = {}
            insert: list[tuple[int, str]] = []
            lost = 0
            for request in requests:
                key = id(request)
                known = old.get(key)
                if known is not None and (known[1] is None or key not in refresh):
                    rows[key] = known
                    continue
                data, text = _request_data(request, self.spider)
                if data is None:
                    rows[key] = (request, None)
                    lost += 1
                    if lost <= _NAMED_LOSSES:
                        log.warning("Cannot save %s to resume later: %s; it is lost", request.url, text)
                    continue
                if known is not None and known[1] is not None:
                    seq = known[1]
                else:
                    seq, next_seq = next_seq, next_seq + 1
                rows[key] = (request, seq)
                insert.append((seq, text))
            if lost > _NAMED_LOSSES:
                log.warning("%d request(s) in all could not be saved and are lost", lost)
            kept = {seq for _, seq in rows.values()}
            delete = [(seq,) for _, seq in old.values() if seq is not None and seq not in kept]
            # Trust new_seen only if it accounts for every fingerprint.
            complete = not full and new_seen is not None and self._seen_count + len(new_seen) == len(seen)
            self._next_seq = next_seq
            return Snapshot(
                generation=self._generation,
                full=full,
                insert=insert,
                delete=delete,
                seen=list(new_seen) if complete and new_seen is not None else list(seen),
                seen_count=len(seen),
                meta={
                    "version": json.dumps(STATE_VERSION),
                    "spider": json.dumps(self.spider.name),
                    "scheduled": json.dumps(scheduled),
                    "pipelines": f"[{', '.join(_pipeline_texts(pipelines or []))}]",
                    "stats": json.dumps(
                        {k: v for k, v in (stats or {}).items() if isinstance(v, (int, float))}
                    ),
                },
                rows=rows,
            )

    def write(self, snapshot: Snapshot) -> bool:
        """Write a snapshot in one transaction; ``False`` if a later write made it out of date."""
        with self._lock:
            if snapshot.generation != self._generation:
                return False
            self._generation += 1
            self._tracked = False  # until it is known to have worked
            self.directory.mkdir(parents=True, exist_ok=True)
            with contextlib.closing(sqlite3.connect(self.path, isolation_level=None)) as db:
                db.execute("BEGIN IMMEDIATE")  # closing without COMMIT rolls back
                for statement in _SCHEMA:
                    db.execute(statement)
                if snapshot.full:
                    for table in ("meta", "seen", "requests"):
                        db.execute(f"DELETE FROM {table}")
                db.executemany("DELETE FROM requests WHERE seq = ?", snapshot.delete)
                db.executemany("INSERT OR REPLACE INTO requests VALUES (?, ?)", snapshot.insert)
                db.executemany("INSERT OR IGNORE INTO seen VALUES (?)", ((fp,) for fp in snapshot.seen))
                db.executemany("INSERT OR REPLACE INTO meta VALUES (?, ?)", snapshot.meta.items())
                db.execute("COMMIT")
            self._rows, self._seen_count = snapshot.rows, snapshot.seen_count
            self._tracked = True
            self.json_path.unlink(missing_ok=True)  # its content is in the database now
            return True

    def save(
        self,
        requests: list[Request],
        seen: set[str],
        scheduled: int,
        pipelines: list[Any] | None = None,
        stats: Mapping[str, int] | None = None,
    ) -> int:
        """Write the whole state at once; return how many requests could not be saved."""
        snapshot = self.snapshot(requests, seen, scheduled, pipelines, stats, changed=requests)
        self.write(snapshot)
        return sum(seq is None for _, seq in snapshot.rows.values())

    def clear(self) -> None:
        """Forget the saved state: the crawl is complete."""
        with self._lock:
            self._generation += 1  # a snapshot not written yet must not bring the file back
            self._tracked = False
            self._rows = {}
            for path in (self.path, self.path.with_name(self.path.name + "-journal"), self.json_path):
                path.unlink(missing_ok=True)


def _pipeline_texts(states: list[Any]) -> list[str]:
    """Each pipeline's state as JSON; ``null`` for one that cannot be."""
    texts = []
    for i, state in enumerate(states):
        try:
            texts.append(json.dumps(state))
        except (TypeError, ValueError):
            log.warning("The state of pipeline %d is not JSON; it is not saved", i)
            texts.append("null")
    return texts
