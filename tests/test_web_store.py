"""The web API's store on a real Postgres, in a schema of its own that is dropped afterwards.

Set ``TEST_DATABASE_URL`` to run these: a direct connection, not a pooled one.
"""

from __future__ import annotations

import asyncio
import os
import secrets
from collections.abc import Awaitable, Callable
from typing import Any

import pytest

pytest.importorskip("asyncpg", reason="needs the web extra")

from otakrawl.web.store import PostgresStore, StoreUnavailable

URL = os.environ.get("TEST_DATABASE_URL", "")
needs_postgres = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL is not set")


def with_store(test: Callable[[PostgresStore], Awaitable[None]]) -> None:
    async def go() -> None:
        schema = f"otakrawl_test_{secrets.token_hex(6)}"
        store = PostgresStore(URL, schema)
        await store.open()
        try:
            await execute(store, f"CREATE SCHEMA {schema}")
            await store.create_schema()
            await store.create_schema()  # safe to run again
            where = "SELECT 'api_keys'::regclass::oid = to_regclass($1)::oid"
            assert await store._query(lambda db: db.fetchval(where, f"{schema}.api_keys"))  # not the real one
            await test(store)
        finally:
            await execute(store, f"DROP SCHEMA IF EXISTS {schema} CASCADE")
            await store.close()

    asyncio.run(go())


async def execute(store: PostgresStore, sql: str) -> Any:
    return await store._query(lambda db: db.execute(sql))


@needs_postgres
def test_keys_live_while_they_are_used() -> None:
    async def check(store: PostgresStore) -> None:
        idle, used = await store.create_key(b"idle"), await store.create_key(b"used")
        assert await store.use_key(b"unknown", 30) is None
        await execute(store, "UPDATE api_keys SET last_used_at = now() - interval '29 days'")
        assert await store.use_key(b"used", 30) == used
        await execute(
            store, f"UPDATE api_keys SET last_used_at = now() - interval '31 days' WHERE id = {idle.id}"
        )
        assert await store.use_key(b"idle", 30) is None
        assert await store.cleanup(30) == 1
        assert await store.use_key(b"used", 30) == used
        await store.delete_key(used.id)
        assert await store.use_key(b"used", 30) is None

    with_store(check)


@needs_postgres
def test_hits_at_the_same_time_are_all_counted() -> None:
    async def check(store: PostgresStore) -> None:
        results = await asyncio.gather(*(store.hit("a", 60) for _ in range(20)))
        assert sorted(hits for hits, _ in results) == list(range(1, 21))
        assert all(0 < seconds <= 60 for _, seconds in results)
        assert (await store.hit("b", 60, cost=3))[0] == 3
        await execute(store, "UPDATE rate_limits SET resets_at = now() WHERE bucket = 'a'")
        assert (await store.hit("a", 60))[0] == 1  # a new window

    with_store(check)


@needs_postgres
def test_answers_are_kept_until_they_expire() -> None:
    async def check(store: PostgresStore) -> None:
        body = {"results": [{"title": "葬送のフリーレン \x00"}], "more": False}
        assert await store.cached("x") is None
        await store.cache("x", {}, 60)
        await store.cache("x", body, 60)
        assert await store.cached("x") == body
        await execute(store, "UPDATE lookup_cache SET expires_at = now()")
        assert await store.cached("x") is None
        await store.cache("y", body, 60)  # removes x
        assert await store._query(lambda db: db.fetchval("SELECT count(*) FROM lookup_cache")) == 1

    with_store(check)


def test_an_unreachable_database_is_reported() -> None:
    async def go() -> None:
        store = PostgresStore("postgresql://nobody@127.0.0.1:1/none")
        with pytest.raises(StoreUnavailable):
            await store.cached("x")  # not open yet
        await store.open()
        try:
            with pytest.raises(StoreUnavailable):
                await store.cached("x")
        finally:
            await store.close()

    asyncio.run(go())
