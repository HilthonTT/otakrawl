"""What the web API reads from the environment."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlsplit

#: The documentation site, whose playground calls the API from the browser.
DEFAULT_ORIGINS = "https://hilthontt.github.io"


def _origins(value: str) -> tuple[str, ...]:
    origins = tuple(o.strip().rstrip("/") for o in value.split(",") if o.strip())
    for origin in origins:
        parts = urlsplit(origin)
        # "*" is refused too: a site must be named to be let in.
        if parts.scheme not in ("http", "https") or not parts.netloc or parts.path:
            raise ValueError(f"ALLOWED_ORIGINS: not an origin such as https://example.com: {origin!r}")
    return origins


@dataclass(frozen=True)
class Settings:
    #: Postgres connection string; Neon's pooled one is best.
    database_url: str
    #: Lets the daily cleanup in, and keys the hashes of IP addresses.
    cron_secret: str
    #: Sites whose pages may call the API from a browser.
    allowed_origins: tuple[str, ...] = ()
    #: Days without a request after which a key is deleted.
    key_idle_days: int = 30
    #: Whether Vercel is in front, so that its client address header can be trusted.
    on_vercel: bool = False

    def __post_init__(self) -> None:
        if len(self.cron_secret) < 16:
            raise ValueError("CRON_SECRET must have at least 16 characters")
        if self.key_idle_days < 1:
            raise ValueError("KEY_IDLE_DAYS must be at least 1")

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> Settings:
        missing = [name for name in ("DATABASE_URL", "CRON_SECRET") if not env.get(name)]
        if missing:
            raise ValueError(f"set {' and '.join(missing)} in the environment")
        return cls(
            database_url=env["DATABASE_URL"],
            cron_secret=env["CRON_SECRET"],
            allowed_origins=_origins(env.get("ALLOWED_ORIGINS", DEFAULT_ORIGINS)),
            key_idle_days=int(env.get("KEY_IDLE_DAYS") or 30),
            on_vercel=env.get("VERCEL") == "1",
        )
