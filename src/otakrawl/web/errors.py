"""Every error as ``{"error": {"code", "message"}}`` with the right status, and nothing internal in it."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from ..lookups import NotFound, SourceFailed, SourceTimeout
from .store import StoreUnavailable

log = logging.getLogger(__name__)

_CODES = {404: "not_found", 405: "method_not_allowed"}


class ApiError(Exception):
    def __init__(
        self, status: int, code: str, message: str, headers: Mapping[str, str] | None = None
    ) -> None:
        super().__init__(message)
        self.status, self.code, self.message, self.headers = status, code, message, headers


def _reply(
    status: int, code: str, message: str, headers: Mapping[str, str] | None = None, **more: Any
) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message, **more}}, status, headers)


async def _api_error(request: Request, exc: ApiError) -> JSONResponse:
    return _reply(exc.status, exc.code, exc.message, exc.headers)


async def _http_error(request: Request, exc: HTTPException) -> JSONResponse:
    return _reply(exc.status_code, _CODES.get(exc.status_code, "http_error"), str(exc.detail), exc.headers)


async def _invalid(request: Request, exc: RequestValidationError) -> JSONResponse:
    # Without the rejected input, which FastAPI's own reply repeats.
    details = [{"field": ".".join(map(str, e["loc"][1:])), "message": e["msg"]} for e in exc.errors()]
    return _reply(422, "invalid_request", "The request has invalid parameters.", details=details)


async def _source_failed(request: Request, exc: SourceFailed) -> JSONResponse:
    if isinstance(exc, NotFound):
        return _reply(404, "not_found", f"{exc}.")
    if isinstance(exc, SourceTimeout):
        return _reply(504, "source_timeout", f"{exc}.")
    return _reply(502, "source_failed", f"{exc}.")


async def _store_unavailable(request: Request, exc: StoreUnavailable) -> JSONResponse:
    log.error("The database failed: %s", exc)
    return _reply(503, "unavailable", "The API is unavailable. Try again soon.", {"Retry-After": "10"})


async def _unexpected(request: Request, exc: Exception) -> JSONResponse:
    return _reply(500, "internal_error", "Something went wrong.")  # Starlette logs the traceback


def add_handlers(app: FastAPI) -> None:
    handlers: dict[type[Exception], Any] = {
        ApiError: _api_error,
        HTTPException: _http_error,
        RequestValidationError: _invalid,
        SourceFailed: _source_failed,
        StoreUnavailable: _store_unavailable,
        Exception: _unexpected,
    }
    for kind, handler in handlers.items():
        app.add_exception_handler(kind, handler)
