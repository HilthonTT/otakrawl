"""Create the web API's tables: ``python -m otakrawl.web.migrate``. Safe to run again.

Uses ``DATABASE_URL_UNPOOLED`` if it is set, else ``DATABASE_URL``.
"""

from __future__ import annotations

import asyncio
import os
import sys

from .store import PostgresStore


async def migrate(url: str) -> None:
    store = PostgresStore(url)
    await store.open()
    try:
        await store.create_schema()
    finally:
        await store.close()


if __name__ == "__main__":
    address = os.environ.get("DATABASE_URL_UNPOOLED") or os.environ.get("DATABASE_URL")
    if not address:
        sys.exit("set DATABASE_URL in the environment")
    asyncio.run(migrate(address))
    print("The tables are ready.")
