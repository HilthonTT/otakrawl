"""What the JSON API spiders share: identification, numbered pages and argument checks."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from .... import __version__
from ....core.models import Request, Response
from ....core.spider import Spider
from ....exceptions import SourceError

#: Honest identification (MangaDex forbids spoofed User-Agents). Override it with
#: your own contact details, e.g. "mytool/1.0 (+https://example.org/bot)".
API_USER_AGENT = f"otakrawl/{__version__} (anime-manga metadata crawler; python-httpx)"

KINDS = ("anime", "manga")

SEASONS = ("winter", "spring", "summer", "fall")


def _choice(name: str, value: str, options: tuple[str, ...]) -> str:
    """``value`` lower-cased, or a ValueError naming the options (the APIs' own errors are vaguer)."""
    v = value.strip().lower()
    if v not in options:
        raise ValueError(f"{name} must be one of {', '.join(options)}; got {value!r}")
    return v


def _clamp(value: int, high: int) -> int:
    return max(1, min(value, high))


class ApiSpider(Spider):
    """Base for JSON API spiders: honest UA, one worker, numbered pages.

    Subclasses build the request for page ``n`` in :meth:`_page`, and read one
    decoded page in :meth:`_check` (optional), :meth:`_records` and :meth:`_has_next`.
    """

    user_agent = API_USER_AGENT

    def __init__(self, pages: int) -> None:
        if pages < 1:
            raise ValueError(f"pages must be at least 1, got {pages}")
        self.pages = pages
        # One host per spider: parallel workers would only queue on the throttle.
        # Page n is requested at depth n-1.
        self.custom_settings = {"concurrency": 1, "max_depth": pages - 1}

    def _page(self, n: int) -> Request:
        raise NotImplementedError

    def _check(self, data: dict[str, Any]) -> None:
        """Raise :class:`SourceError` if ``data`` is an error reply that came with status 200."""

    def _records(self, data: dict[str, Any]) -> Iterator[dict[str, Any]]:
        raise NotImplementedError

    def _has_next(self, data: dict[str, Any], n: int) -> bool:
        raise NotImplementedError

    def _get(self, url: str, n: int, accept: str = "application/json") -> Request:
        """A GET request for page ``n``."""
        return Request(url, headers={"Accept": accept}, callback=self.parse, depth=n - 1, meta={"page": n})

    def start_requests(self) -> Iterator[Request]:
        yield self._page(1)

    def _decode(self, response: Response) -> dict[str, Any]:
        """The reply's JSON object, or a :class:`SourceError` that says what is wrong with it."""
        try:
            data = response.json()
        except ValueError as exc:
            raise SourceError(f"{response.url} did not return JSON") from exc
        if not isinstance(data, dict):
            raise SourceError(f"{response.url} returned JSON that is not an object")
        self._check(data)
        return data

    def parse(self, response: Response) -> Iterator[dict[str, Any] | Request]:  # type: ignore[override]
        data = self._decode(response)
        yield from self._records(data)
        n = response.request.meta["page"]
        if n < self.pages and self._has_next(data, n):
            yield self._page(n + 1)
