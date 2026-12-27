from __future__ import annotations

import asyncio
import importlib.util
import time
from collections.abc import Iterable
from fnmatch import fnmatchcase

import httpx

from ..core.models import Request, Response
from ..exceptions import ResponseSkipped, TransientFetchError
from .base import BaseFetcher

#: Media types worth downloading for parsing: pages, feeds, sitemaps and APIs.
#: Shell-style patterns; a response without a Content-Type is always accepted.
TEXT_TYPES: tuple[str, ...] = (
    "text/*",
    "application/json",
    "application/*+json",
    "application/x-ndjson",
    "application/xml",
    "application/*+xml",
    "application/javascript",
    "application/x-gzip",  # sitemap.xml.gz
    "application/gzip",
)

#: Idle connections kept open for reuse, at most.
MAX_IDLE_CONNECTIONS = 100

#: Default cap on a response body: 16 MiB.
MAX_BODY_SIZE = 16 * 1024 * 1024


def merge_headers(headers: httpx.Headers) -> dict[str, str]:
    """A plain dict of response headers, lower-cased, keeping every value of a repeated one.

    Repeated headers are joined with ``", "`` (RFC 9110, 5.3), except
    ``Set-Cookie``, whose values may contain commas themselves (``Expires=Wed, 21 Oct...``):
    they are joined with a newline, which no header value can contain, so
    ``headers["set-cookie"].split("\\n")`` gives each cookie back.
    """
    merged: dict[str, str] = {}
    for key, value in headers.multi_items():
        key = key.lower()
        if key in merged:
            merged[key] += ("\n" if key == "set-cookie" else ", ") + value
        else:
            merged[key] = value
    return merged


class HttpFetcher(BaseFetcher):
    """Fast fetcher on a pooled :class:`httpx.AsyncClient`; no JavaScript.

    Bodies are streamed, so an unwanted one is dropped before it is downloaded.

    Args:
        timeout: Seconds for connecting and for each read.
        total_timeout: Seconds for the whole fetch, body included, so that a server
            sending a trickle of bytes cannot hold a worker forever; past it the fetch
            raises :class:`~otakrawl.exceptions.TransientFetchError`, which
            :class:`~otakrawl.downloader.middlewares.RetryMiddleware` retries
            (``None`` = no limit).
        http2: Speak HTTP/2 where the server offers it (needs ``otakrawl[http2]``).
        max_body_size: Largest body in bytes; a larger one raises
            :class:`~otakrawl.exceptions.ResponseSkipped` (``None`` = no limit).
        allowed_types: Media types to download, as shell-style patterns; a 2xx response of
            another type raises :class:`~otakrawl.exceptions.ResponseSkipped`. Defaults to
            :data:`TEXT_TYPES`; ``None`` downloads everything (images, archives...).
        follow_redirects: Follow redirects inside the fetch. Off by default: in a crawl,
            :class:`~otakrawl.downloader.middlewares.RedirectMiddleware` follows them one
            hop at a time, so that robots.txt, ``allowed_domains`` and the duplicate
            filter check every hop. Turn it on to use the fetcher on its own.
        proxy: URL of a proxy for every request, such as
            ``"http://user:password@proxy.example:8080"``. A crawl also reads robots.txt
            and renders pages in the browser through it, unless those were given their own
            settings. Without it, the ``HTTP_PROXY`` and ``HTTPS_PROXY`` environment
            variables apply, as httpx reads them. SOCKS needs ``httpx[socks]``.
        max_connections: Connections open at once; a fetch past that waits for one, and fails
            after ``timeout``. ``None`` = no limit: the engine's ``concurrency`` is one.
    """

    def __init__(
        self,
        timeout: float = 30.0,
        http2: bool = False,
        max_body_size: int | None = MAX_BODY_SIZE,
        allowed_types: Iterable[str] | None = TEXT_TYPES,
        follow_redirects: bool = False,
        total_timeout: float | None = 120.0,
        proxy: str | None = None,
        max_connections: int | None = None,
    ) -> None:
        if http2 and importlib.util.find_spec("h2") is None:
            raise ImportError('HttpFetcher(http2=True) needs the h2 package: pip install "otakrawl[http2]"')
        if max_connections is not None and max_connections < 1:
            raise ValueError(f"max_connections must be at least 1, got {max_connections}")
        self.proxy = proxy
        self.client = httpx.AsyncClient(
            timeout=timeout,
            follow_redirects=follow_redirects,
            http2=http2,
            proxy=proxy,
            limits=httpx.Limits(
                max_connections=max_connections,
                max_keepalive_connections=min(max_connections or MAX_IDLE_CONNECTIONS, MAX_IDLE_CONNECTIONS),
            ),
        )
        self.max_body_size = max_body_size
        self.allowed_types = tuple(allowed_types) if allowed_types is not None else None
        self.total_timeout = total_timeout

    def type_allowed(self, mime: str) -> bool:
        """Whether a body of media type ``mime`` (no parameters) is downloaded."""
        if self.allowed_types is None or not mime:
            return True
        return any(fnmatchcase(mime, pattern) for pattern in self.allowed_types)

    async def fetch(self, request: Request) -> Response:
        if self.total_timeout is None:
            return await self._fetch(request)
        try:
            return await asyncio.wait_for(self._fetch(request), self.total_timeout)
        except asyncio.TimeoutError:
            raise TransientFetchError(request.url, f"no complete response within {self.total_timeout:g} s")

    async def _fetch(self, request: Request) -> Response:
        start = time.perf_counter()
        async with self.client.stream(
            request.method, request.url, headers=request.headers, content=request.body
        ) as r:
            mime = r.headers.get("content-type", "").split(";", 1)[0].strip().lower()
            # Redirects and errors are handled by their status, whatever type they claim to have.
            if r.is_success and not self.type_allowed(mime):
                raise ResponseSkipped(request.url, "content_type", mime)
            limit = self.max_body_size
            declared = r.headers.get("content-length", "")
            if limit is not None and declared.isdigit() and int(declared) > limit:
                raise ResponseSkipped(request.url, "too_large", f"{declared} bytes")
            chunks: list[bytes] = []
            size = 0
            async for chunk in r.aiter_bytes():
                size += len(chunk)
                if limit is not None and size > limit:  # Content-Length can be absent or wrong
                    raise ResponseSkipped(request.url, "too_large", f"over {limit} bytes")
                chunks.append(chunk)
        return Response(
            url=str(r.url),
            status=r.status_code,
            headers=merge_headers(r.headers),
            body=b"".join(chunks),
            request=request,
            elapsed=time.perf_counter() - start,
        )

    async def close(self) -> None:
        await self.client.aclose()
