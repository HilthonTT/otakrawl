"""What the web API keeps in Postgres: API keys, request counts and recent answers."""

from __future__ import annotations

import asyncio
import json
import ssl
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol, TypeVar
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import asyncpg

from ..exceptions import OtakrawlError

T = TypeVar("T")

SCHEMA = """
CREATE TABLE IF NOT EXISTS api_keys (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    key_hash     bytea NOT NULL UNIQUE,
    created_at   timestamptz NOT NULL DEFAULT now(),
    last_used_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS api_keys_last_used_at ON api_keys (last_used_at);

CREATE TABLE IF NOT EXISTS rate_limits (
    bucket    text PRIMARY KEY,
    hits      integer NOT NULL,
    resets_at timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS rate_limits_resets_at ON rate_limits (resets_at);

CREATE TABLE IF NOT EXISTS lookup_cache (
    lookup     text PRIMARY KEY,
    body       text NOT NULL,
    expires_at timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS lookup_cache_expires_at ON lookup_cache (expires_at);
"""


class StoreUnavailable(OtakrawlError):
    """The database cannot be reached, or refused a query."""


@dataclass(frozen=True)
class ApiKey:
    id: int
    created_at: datetime


class Store(Protocol):
    async def open(self) -> None: ...

    async def close(self) -> None: ...

    async def create_key(self, key_hash: bytes) -> ApiKey: ...

    async def use_key(self, key_hash: bytes, idle_days: int) -> ApiKey | None:
        """The key with this hash, marked as used now; ``None`` if unknown or idle for too long."""
        ...

    async def delete_key(self, key_id: int) -> None: ...

    async def hit(self, bucket: str, window: int, cost: int = 1) -> tuple[int, float]:
        """Count ``cost`` more hits; the total in this window, and the seconds until it ends."""
        ...

    async def cached(self, lookup: str) -> dict[str, Any] | None: ...

    async def cache(self, lookup: str, body: dict[str, Any], seconds: int) -> None: ...

    async def cleanup(self, idle_days: int) -> int:
        """Delete idle keys and expired rows; the number of keys deleted."""
        ...


def _connection(url: str) -> tuple[str, ssl.SSLContext | None]:
    """The URL without its TLS options, and a TLS context that also checks the certificate.

    ``sslmode=require`` alone would accept any server. A URL without it (a local database) gets no TLS.
    """
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query))
    secure = query.pop("sslmode", "disable") not in ("disable", "allow", "prefer")
    query.pop("channel_binding", None)  # not an option asyncpg knows
    plain = urlunsplit(parts._replace(query=urlencode(query)))
    return plain, ssl.create_default_context() if secure else None


class PostgresStore:
    """The :class:`Store` in Postgres. Every statement stands alone, as a transaction pooler needs."""

    def __init__(self, url: str, schema: str | None = None) -> None:
        self._url, self._ssl = _connection(url)
        self._schema = schema
        self._pool: Any = None

    async def open(self) -> None:
        # No connection is made yet, and idle ones are dropped before Neon goes to sleep.
        self._pool = await asyncpg.create_pool(
            self._url,
            ssl=self._ssl,
            min_size=0,
            max_size=5,
            max_inactive_connection_lifetime=30,
            timeout=10,
            command_timeout=10,
            statement_cache_size=0,  # pgbouncer gives each transaction another connection
            setup=self._use_schema if self._schema else None,
        )

    async def _use_schema(self, connection: Any) -> None:
        # Not a connection option: Neon ignores that one without a word.
        await connection.execute(f'SET search_path TO "{self._schema}"')

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None

    async def _query(self, run: Callable[[Any], Awaitable[T]]) -> T:
        """``run(pool)``, once more if the connection had died: Vercel pauses idle functions."""
        if self._pool is None:
            raise StoreUnavailable("the store is not open")
        for last_try in (False, True):
            try:
                return await run(self._pool)
            except (asyncpg.PostgresConnectionError, asyncpg.InterfaceError, ConnectionError) as exc:
                if last_try:
                    raise StoreUnavailable(repr(exc)) from exc
            except (asyncpg.PostgresError, OSError, asyncio.TimeoutError) as exc:
                raise StoreUnavailable(repr(exc)) from exc
        raise AssertionError("not reached")

    async def create_schema(self) -> None:
        await self._query(lambda db: db.execute(SCHEMA))

    async def create_key(self, key_hash: bytes) -> ApiKey:
        sql = "INSERT INTO api_keys (key_hash) VALUES ($1) RETURNING id, created_at"
        return ApiKey(**await self._query(lambda db: db.fetchrow(sql, key_hash)))

    async def use_key(self, key_hash: bytes, idle_days: int) -> ApiKey | None:
        sql = """
            UPDATE api_keys SET last_used_at = now()
            WHERE key_hash = $1 AND last_used_at > now() - make_interval(days => $2)
            RETURNING id, created_at"""
        row = await self._query(lambda db: db.fetchrow(sql, key_hash, idle_days))
        return ApiKey(**row) if row else None

    async def delete_key(self, key_id: int) -> None:
        await self._query(lambda db: db.execute("DELETE FROM api_keys WHERE id = $1", key_id))

    async def hit(self, bucket: str, window: int, cost: int = 1) -> tuple[int, float]:
        # One statement, so that requests served at the same time cannot miss each other's hits.
        sql = """
            INSERT INTO rate_limits AS r (bucket, hits, resets_at)
            VALUES ($1, $2, now() + make_interval(secs => $3))
            ON CONFLICT (bucket) DO UPDATE SET
                hits = CASE WHEN r.resets_at <= now() THEN 0 ELSE r.hits END + excluded.hits,
                resets_at = CASE WHEN r.resets_at <= now() THEN excluded.resets_at ELSE r.resets_at END
            RETURNING hits, extract(epoch FROM resets_at - now())::float8 AS seconds"""
        row = await self._query(lambda db: db.fetchrow(sql, bucket, cost, float(window)))
        return row["hits"], row["seconds"]

    async def cached(self, lookup: str) -> dict[str, Any] | None:
        sql = "SELECT body FROM lookup_cache WHERE lookup = $1 AND expires_at > now()"
        body = await self._query(lambda db: db.fetchval(sql, lookup))
        return json.loads(body) if body else None

    async def cache(self, lookup: str, body: dict[str, Any], seconds: int) -> None:
        # Expired answers go at every write: once a day would let the table grow large.
        await self._query(lambda db: db.execute("DELETE FROM lookup_cache WHERE expires_at <= now()"))
        sql = """
            INSERT INTO lookup_cache (lookup, body, expires_at)
            VALUES ($1, $2, now() + make_interval(secs => $3))
            ON CONFLICT (lookup) DO UPDATE SET body = excluded.body, expires_at = excluded.expires_at"""
        # json escapes NUL, which Postgres text cannot hold.
        await self._query(lambda db: db.execute(sql, lookup, json.dumps(body), float(seconds)))

    async def cleanup(self, idle_days: int) -> int:
        await self._query(lambda db: db.execute("DELETE FROM rate_limits WHERE resets_at <= now()"))
        await self._query(lambda db: db.execute("DELETE FROM lookup_cache WHERE expires_at <= now()"))
        sql = "DELETE FROM api_keys WHERE last_used_at <= now() - make_interval(days => $1)"
        status: str = await self._query(lambda db: db.execute(sql, idle_days))
        return int(status.rsplit(" ", 1)[1])  # "DELETE 3"
