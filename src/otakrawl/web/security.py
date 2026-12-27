"""API keys, rate limits and response headers."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import math
import re
import secrets
from typing import Annotated

from fastapi import Depends, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .errors import ApiError
from .settings import Settings
from .store import ApiKey, Store

MINUTE, DAY = 60, 86400
#: Requests a minute for each key.
KEY_LIMIT = 30
#: New keys a day for each address.
NEW_KEYS_LIMIT = 3

_KEY = re.compile(r"otk_[A-Za-z0-9_-]{43}")
_bearer = HTTPBearer(auto_error=False, description="Your API key, from `POST /v1/keys`.")


def new_key() -> str:
    return "otk_" + secrets.token_urlsafe(32)


def hash_key(key: str) -> bytes:
    """Only this is stored. A key is 256 random bits, so a plain fast hash cannot be reversed."""
    return hashlib.sha256(key.encode()).digest()


def same_secret(given: str, expected: str) -> bool:
    return hmac.compare_digest(given.encode(), expected.encode())


def _limit_headers(allowed: int, left: int, wait: int) -> dict[str, str]:
    return {
        "RateLimit-Limit": str(allowed),
        "RateLimit-Remaining": str(left),
        "RateLimit-Reset": str(wait),
    }


async def limit(store: Store, bucket: str, allowed: int, window: int, message: str) -> dict[str, str]:
    """Count a hit against a limit; the headers that tell the caller where they stand, or a 429."""
    hits, seconds = await store.hit(bucket, window)
    wait = max(1, math.ceil(seconds))
    headers = _limit_headers(allowed, max(0, allowed - hits), wait)
    if hits > allowed:
        raise ApiError(429, "rate_limited", message, {**headers, "Retry-After": str(wait)})
    return headers


async def require_key(
    request: Request,
    response: Response,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> ApiKey:
    """The caller's key, counted against its rate limit; 401 without a valid one."""
    store: Store = request.app.state.store
    settings: Settings = request.app.state.settings
    key = None
    # A malformed key costs no query.
    if credentials and _KEY.fullmatch(credentials.credentials):
        key = await store.use_key(hash_key(credentials.credentials), settings.key_idle_days)
    if key is None:
        raise ApiError(
            401,
            "invalid_key",
            "Send a valid API key as 'Authorization: Bearer <key>'. POST /v1/keys gives you a free one.",
            {"WWW-Authenticate": "Bearer"},
        )
    message = f"This key may make {KEY_LIMIT} requests a minute."
    response.headers.update(await limit(store, f"key:{key.id}", KEY_LIMIT, MINUTE, message))
    return key


def client_bucket(request: Request, settings: Settings) -> str:
    """The rate-limit bucket of the caller's address, which is stored only as a keyed hash."""
    address = request.client.host if request.client else ""
    if settings.on_vercel:  # it sets this header itself; anywhere else a caller could make it up
        address = request.headers.get("x-real-ip", address)
    try:
        ip = ipaddress.ip_address(address)
        if isinstance(ip, ipaddress.IPv6Address):
            if ip.ipv4_mapped is not None:  # ::ffff:1.2.3.4, how a dual-stack socket writes IPv4
                address = str(ip.ipv4_mapped)
            else:  # one customer has at least a whole /64
                address = str(ipaddress.IPv6Network((int(ip), 64), strict=False))
    except ValueError:
        pass
    digest = hmac.new(settings.cron_secret.encode(), f"ip:{address}".encode(), hashlib.sha256)
    return f"new-keys:{digest.hexdigest()}"


class SecurityHeaders:
    """Headers for every response: never sniffed, framed, cached on the way or run as a page."""

    DEFAULTS = {
        "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "no-referrer",
        "Strict-Transport-Security": "max-age=31536000",
        "Cache-Control": "no-store",
    }

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in self.DEFAULTS.items():
                    headers.setdefault(name, value)
            await send(message)

        await self.app(scope, receive, send_with_headers)
