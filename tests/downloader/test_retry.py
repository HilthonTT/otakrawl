"""RetryMiddleware: backoff, and what is safe to send again."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest

from otakrawl.core import Request
from otakrawl.downloader import (
    RetryMiddleware,
)


def test_retry_backoff_grows_and_is_capped() -> None:
    mw = RetryMiddleware(max_retries=10, backoff=1.0, max_backoff=4.0)
    request = Request("https://site.example/")
    delays = []
    for _ in range(4):
        retry = mw._retry(request)
        assert retry is not None
        delays.append(retry.meta["retry_delay"])
        request = retry
    assert 0.75 <= delays[0] <= 1.25 and 1.5 <= delays[1] <= 2.5
    assert all(d <= 4.0 * 1.25 for d in delays)


def _retried(exc: Exception, method: str = "GET", **meta: Any) -> bool:
    request = Request("https://site.example/", method=method, meta=meta)
    return asyncio.run(RetryMiddleware().process_exception(request, exc)) is not None


def test_errors_of_the_request_itself_are_not_retried() -> None:
    assert not _retried(httpx.UnsupportedProtocol("Request URL has an unsupported protocol 'ftp://'"))
    assert not _retried(httpx.LocalProtocolError("Illegal header value"))
    assert not _retried(httpx.InvalidURL("bad"))
    assert _retried(httpx.ReadTimeout("slow")) and _retried(httpx.RemoteProtocolError("dropped"))


@pytest.mark.parametrize("method", ["POST", "PATCH"])
def test_unsafe_methods_are_retried_only_when_not_sent(method: str) -> None:
    assert _retried(httpx.ConnectError("refused"), method)
    assert _retried(httpx.ConnectTimeout("no answer"), method)
    assert not _retried(httpx.ReadTimeout("slow"), method)  # the server may have acted on it
    assert not _retried(httpx.RemoteProtocolError("dropped"), method)
    assert _retried(httpx.ReadTimeout("slow"), method, retry_unsafe=True)
    assert _retried(httpx.ReadTimeout("slow"), "PUT")  # idempotent
