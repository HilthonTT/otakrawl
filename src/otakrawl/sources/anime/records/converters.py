"""One ``from_<source>()`` converter per source: its own reply -> a shared record."""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any
from urllib.parse import urljoin

from ....parsing.structured import find_types
from .fields import MediaRecord, _date, _format, _get, _lower, _number, _unique, new_record, normalize_status

#: Country of origin -> what the comic is usually called.
COMIC_BY_COUNTRY = {"JP": "manga", "KR": "manhwa", "CN": "manhua", "TW": "manhua", "HK": "manhua"}

#: MangaDex gives a language code, not a country.
COUNTRY_BY_LANG = {"ja": "JP", "ko": "KR", "zh": "CN", "zh-hk": "HK", "zh-tw": "TW"}

#: AniList staff roles that mean "created the original work", with an optional note such as
#: "(vols 1-3)". The whole role counts: "Art Director" and "Story Editor" are other jobs.
_CREATOR_ROLE = re.compile(
    r"\s*(?:story(?: & art)?|art|original (?:story(?: & art)?|creator|work))\s*(?:\(.*\)\s*)?", re.IGNORECASE
)

_ANIME_LD_TYPES = ("TVSeries", "TVSeason", "Movie", "VideoObject", "CreativeWorkSeason")

_MANGA_LD_TYPES = ("Book", "BookSeries", "ComicSeries", "ComicStory", "ComicIssue", "CreativeWorkSeries")


def _names(value: Any) -> list[str]:
    """Names from JSON-LD values: ``"X"``, ``{"name": "X"}``, ``{"@value": "X"}``, or lists of them."""
    if isinstance(value, list):
        return [n for v in value for n in _names(v)]
    if isinstance(value, dict):
        value = value.get("name") or value.get("@value")
    if isinstance(value, int) and not isinstance(value, bool):  # the title "86" written as a number
        value = str(value)
    return [value] if isinstance(value, str) and value.strip() else []


def _ld_score(rating: Any) -> int | None:
    """A schema.org ``aggregateRating`` (or a list of them) -> 0-100."""
    if isinstance(rating, list):
        rating = next((r for r in rating if isinstance(r, dict)), None)
    value, best = _number(_get(rating, "ratingValue")), _number(_get(rating, "bestRating"))
    if value is None or value < 0:
        return None
    if not best or best < value:
        # Left out, or wrong. schema.org's default is 5; a higher value is on a larger scale.
        best = next((scale for scale in (5, 10, 100) if value <= scale), None)
    return round(value / best * 100) if best else None


def _western_order(name: str) -> str:
    """MyAnimeList's "Last, First" -> "First Last"."""
    last, sep, first = name.partition(", ")
    return f"{first} {last}" if sep else name


def from_anilist(m: dict[str, Any]) -> MediaRecord:
    """Convert an AniList ``Media`` object."""
    kind = (m.get("type") or "ANIME").lower()
    fmt = _format(m.get("format"))
    country = m.get("countryOfOrigin")
    # AniList labels Korean and Chinese comics "MANGA" too.
    if kind == "manga" and fmt == "manga":
        fmt = COMIC_BY_COUNTRY.get(country or "", "manga")
    title = _get(m, "title", default={})
    # AniList lists producers next to animation studios; keep the studios when it says which is which.
    studios = [
        n.get("name")
        for n in _get(m, "studios", "nodes", default=[])
        if isinstance(n, dict) and n.get("isAnimationStudio", True)
    ]
    authors = [
        _get(e, "node", "name", "full")
        for e in _get(m, "staff", "edges", default=[])
        if _CREATOR_ROLE.fullmatch(_get(e, "role", default=""))
    ]
    return new_record(
        "anilist",
        kind=kind,
        format=fmt,
        title=title.get("romaji") or title.get("english"),
        title_english=title.get("english"),
        title_native=title.get("native"),
        alt_titles=m.get("synonyms"),
        status=normalize_status(m.get("status")),
        episodes=m.get("episodes"),
        chapters=m.get("chapters"),
        volumes=m.get("volumes"),
        season=_lower(m.get("season")),
        year=m.get("seasonYear") or _get(m, "startDate", "year"),
        start_date=_date(m.get("startDate")),
        score=m.get("averageScore"),
        genres=m.get("genres"),
        studios=studios,
        authors=authors,
        country=country,
        is_adult=m.get("isAdult"),
        cover_url=_get(m, "coverImage", "large"),
        url=m.get("siteUrl"),
        ids={"anilist": m.get("id"), "mal": m.get("idMal")},
    )


def from_jikan(d: dict[str, Any], kind: str) -> MediaRecord:
    """Convert a Jikan v4 anime or manga object (``kind`` is ``"anime"`` or ``"manga"``)."""
    dates = d.get("aired") or d.get("published") or {}

    def named(key: str) -> list[str]:
        return [x["name"] for x in d.get(key) or [] if isinstance(x, dict) and x.get("name")]

    fmt = _format(d.get("type"))
    score = _number(d.get("score"))
    return new_record(
        "jikan",
        kind=kind,
        format=fmt,
        title=d.get("title"),
        title_english=d.get("title_english"),
        title_native=d.get("title_japanese"),
        alt_titles=[*(d.get("title_synonyms") or []), *(_get(t, "title") for t in d.get("titles") or [])],
        status=normalize_status(d.get("status")),
        episodes=d.get("episodes"),
        chapters=d.get("chapters"),
        volumes=d.get("volumes"),
        season=_lower(d.get("season")),
        year=d.get("year") or _get(dates, "prop", "from", "year"),
        start_date=(dates.get("from") or "")[:10] or None,
        # MyAnimeList scores out of 10; records use 0-100 like AniList.
        score=round(score * 10) if score is not None else None,
        genres=named("genres") + named("themes") + named("demographics"),
        studios=named("studios"),
        authors=[_western_order(a) for a in named("authors")],
        country={"manhwa": "KR", "manhua": "CN"}.get(fmt or ""),
        is_adult=bool(d.get("explicit_genres")) or str(d.get("rating") or "").startswith("Rx"),
        cover_url=_get(d, "images", "jpg", "large_image_url"),
        url=d.get("url"),
        ids={"mal": d.get("mal_id")},
    )


def from_mangadex(d: dict[str, Any]) -> MediaRecord:
    """Convert a MangaDex ``manga`` object (fetched with author/artist/cover_art includes)."""
    a = d.get("attributes") or {}
    manga_id = d.get("id")
    lang = (a.get("originalLanguage") or "").lower()
    titles = a.get("title") or {}
    alts = [t for t in a.get("altTitles") or [] if isinstance(t, dict)]
    rel = [r for r in d.get("relationships") or [] if isinstance(r, dict)]
    links = a.get("links") or {}
    country = COUNTRY_BY_LANG.get(lang)

    def alt_in(code: str) -> str | None:
        return next((t[code] for t in alts if code in t), None)

    def related(*types: str, field: str) -> list[Any]:
        return [_get(r, "attributes", field) for r in rel if r.get("type") in types]

    tags = [
        _get(t, "attributes", "name", "en")
        for t in a.get("tags") or []
        if _get(t, "attributes", "group") in ("genre", "theme")
    ]
    cover = next(iter(_unique(related("cover_art", field="fileName"), key=str)), None)
    return new_record(
        "mangadex",
        kind="manga",
        format=COMIC_BY_COUNTRY.get(country or "", "manga"),
        title=next(iter(titles.values()), None),
        title_english=titles.get("en") or alt_in("en"),
        title_native=alt_in(lang) if lang else None,
        alt_titles=[*titles.values(), *(v for t in alts for v in t.values())],
        status=normalize_status(a.get("status")),
        # Filled by MangaDex only once a final chapter is known.
        chapters=_number(a.get("lastChapter")),
        volumes=_number(a.get("lastVolume")),
        year=a.get("year"),
        genres=[*tags, (a.get("publicationDemographic") or "").capitalize()],
        authors=related("author", "artist", field="name"),
        country=country,
        is_adult=a.get("contentRating") in ("erotica", "pornographic"),
        # The image's own address: MangaDex asks apps that show covers to proxy them, not hotlink.
        cover_url=f"https://uploads.mangadex.org/covers/{manga_id}/{cover}" if manga_id and cover else None,
        url=f"https://mangadex.org/title/{manga_id}" if manga_id else None,
        ids={"mangadex": manga_id, "anilist": _number(links.get("al")), "mal": _number(links.get("mal"))},
    )


def from_kitsu(d: dict[str, Any], included: Iterable[dict[str, Any]] = ()) -> MediaRecord:
    """Convert a Kitsu ``anime`` or ``manga`` resource (fetched with ``include=mappings``).

    ``included`` is the response's ``included`` list. Kitsu sends the mappings of
    every title on the page there together, so this title's are picked out by ID.
    """
    a = d.get("attributes") or {}
    kitsu_id = d.get("id")
    kind = d.get("type") or "anime"
    titles = a.get("titles") or {}
    fmt = _format(a.get("subtype"))
    fmt = "one_shot" if fmt == "oneshot" else fmt
    own = {
        r.get("id") for r in _get(d, "relationships", "mappings", "data", default=[]) if isinstance(r, dict)
    }
    external = {
        _get(m, "attributes", "externalSite"): _get(m, "attributes", "externalId")
        for m in included
        if isinstance(m, dict) and m.get("type") == "mappings" and m.get("id") in own
    }
    start = a.get("startDate")
    rating = _number(a.get("averageRating"))  # a string such as "88.87", already 0-100
    page = a.get("slug") or kitsu_id
    return new_record(
        "kitsu",
        kind=kind,
        format=fmt,
        title=a.get("canonicalTitle") or titles.get("en_jp"),
        title_english=titles.get("en") or titles.get("en_us"),
        title_native=titles.get("ja_jp") or titles.get("ko_kr") or titles.get("zh_cn"),
        alt_titles=[*(a.get("abbreviatedTitles") or []), *titles.values()],
        status=normalize_status(a.get("status")),
        episodes=a.get("episodeCount"),
        chapters=a.get("chapterCount"),
        volumes=a.get("volumeCount"),
        year=_number(start[:4]) if isinstance(start, str) else None,
        start_date=start,
        score=round(rating) if rating is not None else None,
        country={"manhwa": "KR", "manhua": "CN"}.get(fmt or ""),
        is_adult=bool(a.get("nsfw")) or a.get("ageRating") == "R18",
        cover_url=_get(a, "posterImage", "large") or _get(a, "posterImage", "original"),
        url=f"https://kitsu.app/{kind}/{page}" if page else None,
        ids={
            "kitsu": kitsu_id,
            "mal": _number(external.get(f"myanimelist/{kind}")),
            "anilist": _number(external.get(f"anilist/{kind}")),
        },
    )


def _join(base: str, href: str) -> str | None:
    """``urljoin``, or None for a malformed link such as ``http://[oops/`` (it raises ValueError)."""
    try:
        return urljoin(base, href)
    except ValueError:
        return None


def from_structured(data: dict[str, Any], url: str, kind: str | None = None) -> MediaRecord | None:
    """Build a record from :func:`~otakrawl.parsing.structured.structured_data` output.

    Returns ``None`` when the page carries no title in JSON-LD or OpenGraph.
    """
    objs = data.get("json_ld") or []
    meta = data.get("meta") or {}
    anime, manga = find_types(objs, *_ANIME_LD_TYPES), find_types(objs, *_MANGA_LD_TYPES)
    obj = (anime or manga or [{}])[0]
    title = next(iter(_names(obj.get("name"))), None) or meta.get("og:title")
    if not title:
        return None

    start = str(obj.get("startDate") or obj.get("datePublished") or "")[:10] or None
    image = obj.get("image") or meta.get("og:image")
    if isinstance(image, list):
        image = image[0] if image else None
    if isinstance(image, dict):
        image = image.get("url")
    return new_record(
        "web",
        kind=kind or ("anime" if anime else "manga" if manga else None),
        title=title,
        alt_titles=_names(obj.get("alternateName")),
        episodes=_number(obj.get("numberOfEpisodes")),
        year=int(start[:4]) if start and start[:4].isdigit() else None,
        start_date=start,
        score=_ld_score(obj.get("aggregateRating")),
        genres=_names(obj.get("genre")),
        studios=_names(obj.get("productionCompany")),
        authors=_names(obj.get("author")) + _names(obj.get("creator")),
        # Pages often give root-relative image paths.
        cover_url=_join(url, image) if isinstance(image, str) else None,
        url=(_join(url, obj["url"]) if isinstance(obj.get("url"), str) else None) or url,
    )
