"""Keep up with anime and manga: the airing schedule, new manga chapters, and users' public lists.

These spiders give their own record shapes (an airing slot, a chapter, a list entry)
rather than :data:`~otakrawl.sources.anime.records.FIELDS` records; the first and last
embed the title as a full media record under ``"media"``.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlencode

from ...core.models import Request, Response
from .records import from_anilist
from .records.fields import _date, _get, _number
from .spiders import ANILIST_MEDIA_FIELDS, KINDS, AniListApiSpider, ApiSpider, MangaDexSpider
from .spiders.base import _choice, _clamp

#: AniList list statuses, lower-cased.
LIST_STATUSES = ("current", "planning", "completed", "dropped", "paused", "repeating")
#: Every MangaDex content rating: a chapter feed is for one title the caller chose.
_ALL_RATINGS = ("safe", "suggestive", "erotica", "pornographic")
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)


def _iso(timestamp: Any) -> str | None:
    """Unix seconds -> ISO 8601 in UTC."""
    if not isinstance(timestamp, int) or isinstance(timestamp, bool):
        return None
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat()


# --- airing schedule -------------------------------------------------------------------


def airing_from_anilist(slot: dict[str, Any]) -> dict[str, Any]:
    """An AniList ``AiringSchedule`` -> ``{episode, airing_at, media}``."""
    return {
        "source": "anilist",
        "episode": slot.get("episode"),
        "airing_at": _iso(slot.get("airingAt")),
        "media": from_anilist(slot.get("media") or {}),
    }


class AiringScheduleSpider(AniListApiSpider):
    """Episodes airing in a time window, soonest first (AniList).

    Example::

        AiringScheduleSpider(days=7)                       # the coming week
        AiringScheduleSpider(start=datetime(2026, 1, 5, tzinfo=timezone.utc), days=1)
    """

    name = "anilist_airing"
    QUERY = (
        """
query ($page: Int, $from: Int, $to: Int, $ids: [Int]) {
  Page(page: $page, perPage: 50) {
    pageInfo { hasNextPage }
    airingSchedules(airingAt_greater: $from, airingAt_lesser: $to, mediaId_in: $ids, sort: TIME) {
      airingAt episode
      media {"""
        + ANILIST_MEDIA_FIELDS
        + """
      }
    }
  }
}"""
    )

    def __init__(
        self,
        days: float = 7,
        start: datetime | None = None,
        include_adult: bool = False,
        pages: int = 20,
    ) -> None:
        super().__init__(pages)
        if days <= 0:
            raise ValueError(f"days must be more than 0, got {days}")
        begin = start or datetime.now(timezone.utc)
        if begin.tzinfo is None:
            raise ValueError("start needs a time zone, e.g. datetime(..., tzinfo=timezone.utc)")
        try:
            end = begin + timedelta(days=days)
        except OverflowError as exc:
            raise ValueError(f"days is too large: {days:g}") from exc
        self.include_adult = include_adult
        self.variables = {"from": int(begin.timestamp()), "to": int(end.timestamp())}

    def _records(self, data: dict[str, Any]) -> Iterator[dict[str, Any]]:
        for slot in self._page_data(data).get("airingSchedules") or []:
            record = airing_from_anilist(slot)
            if self.include_adult or not record["media"]["is_adult"]:
                yield record


# --- public user lists -----------------------------------------------------------------


def list_entry_from_anilist(entry: dict[str, Any], user: str) -> dict[str, Any]:
    """An AniList ``MediaList`` entry -> the user's status, progress and score, plus the title."""
    score = _number(entry.get("score"))
    return {
        "source": "anilist",
        "user": user,
        "status": (entry.get("status") or "").lower() or None,
        # AniList stores "no score" as 0.
        "score": score or None,
        "progress": entry.get("progress"),
        "progress_volumes": entry.get("progressVolumes"),
        "repeat": entry.get("repeat"),
        "started": _date(entry.get("startedAt")),
        "completed": _date(entry.get("completedAt")),
        "updated_at": _iso(entry.get("updatedAt")),
        "media": from_anilist(entry.get("media") or {}),
    }


class AniListUserListSpider(AniListApiSpider):
    """A user's public anime or manga list on AniList: one record per entry.

    An entry that is also in a custom list is given once; one the user hides from the
    status lists is taken from its custom list. A private list or an unknown user
    makes AniList answer HTTP 404.
    """

    name = "anilist_list"
    QUERY = (
        """
query ($user: String, $type: MediaType) {
  MediaListCollection(userName: $user, type: $type) {
    lists {
      isCustomList
      entries {
        status score(format: POINT_100) progress progressVolumes repeat updatedAt
        startedAt { year month day } completedAt { year month day }
        media {"""
        + ANILIST_MEDIA_FIELDS
        + """
        }
      }
    }
  }
}"""
    )

    def __init__(self, user: str, kind: str = "anime", statuses: Iterable[str] | None = None) -> None:
        super().__init__(pages=1)  # the whole collection comes in one reply
        if not user.strip():
            raise ValueError("user must not be empty")
        self.user = user.strip()
        self.statuses = {_choice("status", s, LIST_STATUSES) for s in statuses} if statuses else None
        self.variables = {"user": self.user, "type": _choice("kind", kind, KINDS).upper()}

    def _variables(self, n: int) -> dict[str, Any]:
        return dict(self.variables)  # not paginated: the query declares no $page

    def _records(self, data: dict[str, Any]) -> Iterator[dict[str, Any]]:
        lists = _get(data, "data", "MediaListCollection", "lists", default=[])
        groups = [g for g in lists if isinstance(g, dict)]
        groups.sort(key=lambda g: bool(g.get("isCustomList")))  # the status lists first
        seen: set[Any] = set()
        for group in groups:
            for entry in group.get("entries") or []:
                media_id = _get(entry, "media", "id")
                if group.get("isCustomList") and media_id in seen:
                    continue
                seen.add(media_id)
                record = list_entry_from_anilist(entry, self.user)
                if self.statuses is None or record["status"] in self.statuses:
                    yield record

    def _has_next(self, data: dict[str, Any], n: int) -> bool:
        return False


# --- manga chapters ---------------------------------------------------------------------


def mangadex_id(value: str) -> str:
    """The manga UUID in a MangaDex ID or URL (``https://mangadex.org/title/<id>/<slug>``)."""
    match = _UUID.search(value)
    if not match:
        raise ValueError(f"not a MangaDex manga ID or URL: {value!r}")
    return match.group(0).lower()


def chapter_from_mangadex(chapter: dict[str, Any]) -> dict[str, Any]:
    """A MangaDex ``chapter`` (fetched with the scanlation_group include) -> a chapter record.

    Officially licensed chapters are hosted elsewhere (``external`` is true and
    ``url`` points to the publisher's reader, e.g. MANGA Plus).
    """
    a = chapter.get("attributes") or {}
    rel = [r for r in chapter.get("relationships") or [] if isinstance(r, dict)]
    chapter_id = chapter.get("id")
    external = a.get("externalUrl")
    return {
        "source": "mangadex",
        "id": chapter_id,
        "manga_id": next((r.get("id") for r in rel if r.get("type") == "manga"), None),
        # Kept as text: "10.5" and "Extra" are both real chapter labels.
        "chapter": a.get("chapter"),
        "number": _number(a.get("chapter")),
        "volume": a.get("volume"),
        "title": a.get("title") or None,
        "language": a.get("translatedLanguage"),
        "published_at": a.get("publishAt"),
        "pages": a.get("pages"),
        "groups": [
            n for r in rel if r.get("type") == "scanlation_group" and (n := _get(r, "attributes", "name"))
        ],
        "external": bool(external),
        "url": external or (f"https://mangadex.org/chapter/{chapter_id}" if chapter_id else None),
    }


class MangaDexChapterSpider(ApiSpider):
    """The chapters of one manga on MangaDex, newest first by default.

    Example::

        MangaDexChapterSpider(
            "https://mangadex.org/title/a1c7c817-4e59-43b7-9365-09675a149a6f", languages=["en"]
        )
    """

    name = "mangadex_chapters"
    BASE = MangaDexSpider.BASE
    allowed_domains = MangaDexSpider.allowed_domains
    site_delays = MangaDexSpider.site_delays
    MAX_WINDOW = MangaDexSpider.MAX_WINDOW

    def __init__(
        self,
        manga: str,
        languages: Iterable[str] | None = ("en",),
        pages: int = 5,
        limit: int = 100,
        newest_first: bool = True,
    ) -> None:
        super().__init__(pages)
        self.manga_id = mangadex_id(manga)
        self.limit = _clamp(limit, 500)
        self.params: list[tuple[str, str]] = [("includes[]", "scanlation_group")]
        self.params += [("translatedLanguage[]", lang.strip()) for lang in languages or ()]
        self.params += [("contentRating[]", r) for r in _ALL_RATINGS]
        self.params.append(("order[chapter]", "desc" if newest_first else "asc"))

    def _page(self, n: int) -> Request:
        window = [("limit", str(self.limit)), ("offset", str((n - 1) * self.limit))]
        return self._get(f"{self.BASE}/manga/{self.manga_id}/feed?{urlencode([*self.params, *window])}", n)

    _check = MangaDexSpider._check

    def _records(self, data: dict[str, Any]) -> Iterator[dict[str, Any]]:
        for chapter in data.get("data") or []:
            yield chapter_from_mangadex(chapter)

    def _has_next(self, data: dict[str, Any], n: int) -> bool:
        end = n * self.limit
        return end < (data.get("total") or 0) and end + self.limit <= self.MAX_WINDOW


# --- the airing schedule of one user's list -----------------------------------------------


class UserAiringSpider(AiringScheduleSpider):
    """Upcoming episodes of the anime on a user's public AniList list, soonest first.

    The first request reads the list; the next ones ask for the schedule of those titles
    only. Each record is an airing slot plus the user's ``list_status`` and ``progress``
    (episodes watched). A private list or an unknown user makes AniList answer HTTP 404.

    Example::

        UserAiringSpider("username", days=7)
        UserAiringSpider("username", statuses=["current", "planning"])
    """

    name = "anilist_user_airing"
    LIST_QUERY = """
query ($user: String, $statuses: [MediaListStatus]) {
  MediaListCollection(userName: $user, type: ANIME, status_in: $statuses) {
    lists { entries { status progress media { id } } }
  }
}"""

    def __init__(
        self,
        user: str,
        days: float = 7,
        start: datetime | None = None,
        statuses: Iterable[str] = ("current", "repeating"),
        include_adult: bool = False,
        pages: int = 20,
    ) -> None:
        super().__init__(days, start, include_adult, pages)
        if not user.strip():
            raise ValueError("user must not be empty")
        self.user: str = user.strip()
        self.statuses: list[str] = sorted({_choice("status", s, LIST_STATUSES) for s in statuses})
        if not self.statuses:
            raise ValueError("statuses must name at least one list status")
        #: AniList media ID -> the user's list entry; filled by the first reply.
        self.entries: dict[int, dict[str, Any]] = {}

    def start_requests(self) -> Iterator[Request]:
        variables = {"user": self.user, "statuses": [s.upper() for s in self.statuses]}
        body = {"query": self.LIST_QUERY, "variables": variables}
        yield Request.post_json(self.ENDPOINT, body, callback=self.parse_list, meta={"retry_unsafe": True})

    def parse_list(self, response: Response) -> Iterator[Request]:
        """Remember the user's titles, then ask for the first page of their schedule."""
        data = self._decode(response)
        for group in _get(data, "data", "MediaListCollection", "lists", default=[]):
            for entry in _get(group, "entries", default=[]):
                media_id = _get(entry, "media", "id")
                if media_id is not None:
                    self.entries[media_id] = entry  # also in a custom list: the same entry again
        if self.entries:  # without IDs there would be nothing to filter by
            self.variables["ids"] = sorted(self.entries)
            yield self._page(1)

    def _records(self, data: dict[str, Any]) -> Iterator[dict[str, Any]]:
        for record in super()._records(data):
            entry = self.entries.get(record["media"]["ids"].get("anilist"))
            if entry is None:
                continue
            yield {
                **record,
                "user": self.user,
                "list_status": (entry.get("status") or "").lower() or None,
                "progress": entry.get("progress"),
            }
