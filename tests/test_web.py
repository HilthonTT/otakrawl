"""The web API: keys, limits, validation, status codes and headers. The lookups are replaced by fakes."""

from __future__ import annotations

import asyncio
import re
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

pytest.importorskip("fastapi", reason="needs the web extra")
pytest.importorskip("asyncpg", reason="needs the web extra")

import httpx

from otakrawl import lookups
from otakrawl.lookups import NotFound, Results, SourceFailed, SourceTimeout
from otakrawl.web import app as web_app
from otakrawl.web import security
from otakrawl.web.app import create_app
from otakrawl.web.settings import Settings
from otakrawl.web.store import ApiKey, StoreUnavailable, _connection

SECRET = "a-secret-of-enough-length"
SITE = "https://site.example"
SETTINGS = Settings("postgresql://unused", SECRET, allowed_origins=(SITE,))
MANGA_ID = "a1c7c817-4e59-43b7-9365-09675a149a6f"
FOUND = {"results": [{"title": "<script>alert(1)</script>"}], "more": False}


class MemoryStore:
    """The store without a database. ``now`` can be moved to let time pass."""

    def __init__(self) -> None:
        self.now = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.keys: dict[bytes, tuple[ApiKey, datetime]] = {}
        self.hits: dict[str, tuple[int, datetime]] = {}
        self.answers: dict[str, dict[str, Any]] = {}
        self.kept_for: list[int] = []

    async def open(self) -> None: ...

    async def close(self) -> None: ...

    async def create_key(self, key_hash: bytes) -> ApiKey:
        key = ApiKey(len(self.keys) + 1, self.now)
        self.keys[key_hash] = key, self.now
        return key

    async def use_key(self, key_hash: bytes, idle_days: int) -> ApiKey | None:
        key, used = self.keys.get(key_hash, (None, self.now))
        if key is None or used <= self.now - timedelta(days=idle_days):
            return None
        self.keys[key_hash] = key, self.now
        return key

    async def delete_key(self, key_id: int) -> None:
        self.keys = {h: v for h, v in self.keys.items() if v[0].id != key_id}

    async def hit(self, bucket: str, window: int, cost: int = 1) -> tuple[int, float]:
        hits, resets = self.hits.get(bucket, (0, self.now))
        if resets <= self.now:
            hits, resets = 0, self.now + timedelta(seconds=window)
        self.hits[bucket] = hits + cost, resets
        return hits + cost, (resets - self.now).total_seconds()

    async def cached(self, lookup: str) -> dict[str, Any] | None:
        return self.answers.get(lookup)

    async def cache(self, lookup: str, body: dict[str, Any], seconds: int) -> None:
        self.answers[lookup] = body
        self.kept_for.append(seconds)

    async def cleanup(self, idle_days: int) -> int:
        idle = [h for h, (_, used) in self.keys.items() if used <= self.now - timedelta(days=idle_days)]
        for key_hash in idle:
            del self.keys[key_hash]
        return len(idle)


class Api:
    """A client of an app of its own."""

    def __init__(self, settings: Settings = SETTINGS) -> None:
        self.store = MemoryStore()
        self.app = create_app(settings, self.store)

    def request(self, method: str, url: str, key: str | None = None, **kwargs: Any) -> httpx.Response:
        headers = {**({"Authorization": f"Bearer {key}"} if key else {}), **kwargs.pop("headers", {})}

        async def go() -> httpx.Response:
            transport = httpx.ASGITransport(self.app, raise_app_exceptions=False)
            async with httpx.AsyncClient(transport=transport, base_url="https://api.example") as client:
                return await client.request(method, url, headers=headers, **kwargs)

        return asyncio.run(go())

    def get(self, url: str, key: str | None = None, **kwargs: Any) -> httpx.Response:
        return self.request("GET", url, key, **kwargs)

    def new_key(self) -> str:
        reply = self.request("POST", "/v1/keys")
        assert reply.status_code == 201
        return str(reply.json()["key"])


@pytest.fixture
def api() -> Api:
    return Api()


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Any, ...]]:
    """Replace every lookup; the list gets the arguments of each call."""
    seen: list[tuple[Any, ...]] = []

    def fake(name: str) -> Any:
        async def lookup(*args: Any) -> Results:
            seen.append((name, *args))
            return Results([{"title": "<script>alert(1)</script>"}], more=False)

        lookup.__name__ = name
        return lookup

    for name in ("find_titles", "season_anime", "airing_episodes", "user_list", "manga_chapters"):
        monkeypatch.setattr(lookups, name, fake(name))
    return seen


def fail_with(monkeypatch: pytest.MonkeyPatch, exc: Exception) -> None:
    async def lookup(*args: Any) -> Results:
        raise exc

    monkeypatch.setattr(lookups, "find_titles", lookup)


def error_code(reply: httpx.Response) -> str:
    return str(reply.json()["error"]["code"])


ROUTES = [
    "/v1/titles?query=frieren",
    "/v1/seasons/2023/fall",
    "/v1/airing",
    "/v1/users/someone/list",
    f"/v1/manga/{MANGA_ID}/chapters",
]

# --- keys -----------------------------------------------------------------------------------


@pytest.mark.parametrize("url", [*ROUTES, "/v1/keys/current", "/v1/titles?limit=wrong"])
@pytest.mark.parametrize("key", [None, "nonsense", "otk_" + "A" * 43])
def test_nothing_is_served_without_a_valid_key(url: str, key: str | None, api: Api, calls: list[Any]) -> None:
    reply = api.get(url, key)
    assert (reply.status_code, error_code(reply)) == (401, "invalid_key")
    assert reply.headers["www-authenticate"] == "Bearer"
    assert not calls


def test_only_a_hash_of_the_key_is_kept(api: Api) -> None:
    key = api.new_key()
    assert re.fullmatch(r"otk_[\w-]{43}", key)
    assert list(api.store.keys) == [security.hash_key(key)]
    assert api.get("/v1/keys/current", key).json()["deleted_after_idle_days"] == 30


def test_a_deleted_key_stops_working(api: Api) -> None:
    key, other = api.new_key(), api.new_key()
    reply = api.request("DELETE", "/v1/keys/current", key)
    assert (reply.status_code, reply.content) == (204, b"")
    assert api.get("/v1/keys/current", key).status_code == 401
    assert api.get("/v1/keys/current", other).status_code == 200


def test_an_idle_key_stops_working_and_is_deleted(api: Api) -> None:
    idle, used = api.new_key(), api.new_key()
    api.store.now += timedelta(days=20)
    assert api.get("/v1/keys/current", used).status_code == 200
    api.store.now += timedelta(days=10)
    assert api.get("/v1/keys/current", idle).status_code == 401  # before any cleanup
    reply = api.get("/internal/cleanup", SECRET)
    assert (reply.status_code, reply.json()) == (200, {"deleted_keys": 1})
    assert api.get("/v1/keys/current", used).status_code == 200


@pytest.mark.parametrize("secret", [None, "wrong", "é"])
def test_only_the_scheduler_may_clean_up(secret: str | None, api: Api) -> None:
    headers = {b"Authorization": f"Bearer {secret}".encode()} if secret else {}
    assert api.get("/internal/cleanup", headers=headers).status_code == 401


# --- limits ---------------------------------------------------------------------------------


def test_new_keys_are_limited_by_address(api: Api) -> None:
    for _ in range(security.NEW_KEYS_LIMIT):
        api.new_key()
    reply = api.request("POST", "/v1/keys", headers={"X-Real-IP": "9.9.9.9", "X-Forwarded-For": "9.9.9.9"})
    assert (reply.status_code, reply.headers["retry-after"]) == (429, "86400")
    assert not any("127.0.0.1" in bucket for bucket in api.store.hits)  # only a hash of it
    api.store.now += timedelta(days=1)
    api.new_key()


def test_on_vercel_the_address_comes_from_its_header() -> None:
    api = Api(Settings("postgresql://unused", SECRET, on_vercel=True))
    for ip in ("1.1.1.1", "2.2.2.2", "2001:db8::1", "2001:db8::ffff", "2001:db8:0:1::1"):
        assert api.request("POST", "/v1/keys", headers={"X-Real-IP": ip}).status_code == 201
    assert len(api.store.hits) == 4  # the two in one IPv6 /64 are one customer


def test_ipv4_written_as_ipv6_is_still_one_address_each() -> None:
    api = Api(Settings("postgresql://unused", SECRET, on_vercel=True))
    for ip in ("1.1.1.1", "::ffff:1.1.1.1", "::ffff:2.2.2.2"):
        assert api.request("POST", "/v1/keys", headers={"X-Real-IP": ip}).status_code == 201
    assert sorted(hits for hits, _ in api.store.hits.values()) == [1, 2]


def test_requests_are_limited_by_key(api: Api) -> None:
    key, other = api.new_key(), api.new_key()
    for left in reversed(range(security.KEY_LIMIT)):
        reply = api.get("/v1/keys/current", key)
        assert (reply.status_code, reply.headers["ratelimit-remaining"]) == (200, str(left))
    reply = api.get("/v1/keys/current", key)
    assert (reply.status_code, error_code(reply)) == (429, "rate_limited")
    assert (reply.headers["retry-after"], reply.headers["ratelimit-remaining"]) == ("60", "0")
    assert api.get("/v1/keys/current", other).status_code == 200
    api.store.now += timedelta(minutes=1)
    assert api.get("/v1/keys/current", key).status_code == 200


def test_a_repeated_lookup_comes_from_the_cache(api: Api, calls: list[Any]) -> None:
    key = api.new_key()
    replies = [api.get("/v1/titles?query=frieren", key) for _ in range(web_app.FETCH_LIMIT + 2)]
    assert all((r.status_code, r.json()) == (200, FOUND) for r in replies)
    assert len(calls) == 1


def test_a_default_written_out_is_the_same_lookup(api: Api, calls: list[Any]) -> None:
    key = api.new_key()
    assert api.get("/v1/airing", key).status_code == api.get("/v1/airing?days=7", key).status_code == 200
    assert len(calls) == 1


def test_new_lookups_are_limited_by_key(api: Api, calls: list[Any]) -> None:
    key = api.new_key()
    replies = [api.get(f"/v1/titles?query={n}", key).status_code for n in range(web_app.FETCH_LIMIT + 1)]
    assert replies == [200] * web_app.FETCH_LIMIT + [429]


def test_all_callers_together_stay_within_the_limit_of_a_source(
    api: Api, calls: list[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(web_app.SOURCE_LIMITS, "anilist", 2)
    first, second = api.new_key(), api.new_key()
    assert api.get("/v1/seasons/2023/fall?limit=50", first).status_code == 200  # two pages
    reply = api.get("/v1/airing", second)
    assert (reply.status_code, error_code(reply)) == (503, "source_busy")
    assert "retry-after" in reply.headers
    api.store.now += timedelta(seconds=49.6)  # 10.4 seconds left: after 10 it would still be busy
    assert api.get("/v1/airing", second).headers["retry-after"] == "11"
    assert api.get(f"/v1/manga/{MANGA_ID}/chapters", second).status_code == 200


def test_an_incomplete_answer_is_kept_for_less_time(api: Api, monkeypatch: pytest.MonkeyPatch) -> None:
    async def lookup(*args: Any) -> Results:
        return Results([], False, {"jikan": "errors: 1"})

    monkeypatch.setattr(lookups, "find_titles", lookup)
    assert api.get("/v1/titles?query=x", api.new_key()).json()["incomplete"] == {"jikan": "errors: 1"}
    assert api.store.kept_for == [web_app.INCOMPLETE_CACHE_SECONDS]


# --- validation and status codes --------------------------------------------------------------


def test_every_route_passes_its_parameters_on(api: Api, calls: list[Any]) -> None:
    key = api.new_key()
    urls = [
        "/v1/titles?query=%20dungeon%20meshi%20&kind=manga&limit=3",
        "/v1/seasons/2023/fall?limit=50",
        "/v1/airing?days=1.5&user=someone",
        "/v1/users/someone/list?status=planning",
        f"/v1/manga/{MANGA_ID.upper()}/chapters?language=PT-BR",
    ]
    assert [api.get(url, key).status_code for url in urls] == [200] * 5
    assert calls == [
        ("find_titles", "dungeon meshi", "manga", 3),
        ("season_anime", "fall", 2023, 50),
        ("airing_episodes", 1.5, "someone", 25),
        ("user_list", "someone", "anime", "planning", 50),
        ("manga_chapters", MANGA_ID, "pt-br", 20),
    ]


@pytest.mark.parametrize(
    ("url", "field"),
    [
        ("/v1/titles", "query"),
        ("/v1/titles?query=%20", "query"),
        ("/v1/titles?query=a%00b", "query"),
        (f"/v1/titles?query={'x' * 101}", "query"),
        ("/v1/titles?query=x&limit=0", "limit"),
        ("/v1/titles?query=x&limit=51", "limit"),
        ("/v1/titles?query=x&kind=novel", "kind"),
        ("/v1/titles?query=x&limitt=5", "limitt"),
        ("/v1/seasons/1800/fall", "year"),
        ("/v1/seasons/2023/autumn", "season"),
        ("/v1/airing?days=nan", "days"),
        ("/v1/airing?days=inf", "days"),
        ("/v1/airing?user=a%2Fb", "user"),
        ("/v1/users/a%20b/list", "user"),
        ("/v1/manga/one-piece/chapters", "manga_id"),
        (f"/v1/manga/{MANGA_ID}/chapters?language=en%26x", "language"),
    ],
)
def test_bad_parameters_are_named(url: str, field: str, api: Api, calls: list[Any]) -> None:
    reply = api.get(url, api.new_key())
    assert (reply.status_code, error_code(reply)) == (422, "invalid_request")
    assert [d["field"] for d in reply.json()["error"]["details"]] == [field]
    assert not calls


@pytest.mark.parametrize(
    ("exc", "status", "code"),
    [
        (NotFound("no such user"), 404, "not_found"),
        (SourceFailed("status_500: 1"), 502, "source_failed"),
        (SourceTimeout("too slow"), 504, "source_timeout"),
        (StoreUnavailable("host db.internal"), 503, "unavailable"),
        (RuntimeError("secret detail"), 500, "internal_error"),
    ],
)
def test_failures_have_the_right_status_and_no_internals(
    exc: Exception, status: int, code: str, api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    fail_with(monkeypatch, exc)
    reply = api.get("/v1/titles?query=x", api.new_key())
    assert (reply.status_code, error_code(reply)) == (status, code)
    assert "secret detail" not in reply.text and "db.internal" not in reply.text
    assert reply.headers["x-content-type-options"] == "nosniff"  # even on a 500


def test_unknown_paths_and_methods(api: Api) -> None:
    reply = api.get("/nothing")
    assert (reply.status_code, error_code(reply)) == (404, "not_found")
    reply = api.request("PUT", "/v1/airing")
    assert (reply.status_code, error_code(reply), reply.headers["allow"]) == (
        405,
        "method_not_allowed",
        "GET",
    )


# --- browsers -------------------------------------------------------------------------------


def test_replies_cannot_be_run_framed_or_cached(api: Api, calls: list[Any]) -> None:
    reply = api.get("/v1/titles?query=%3Cscript%3E", api.new_key())
    assert reply.headers["content-type"] == "application/json"
    assert reply.headers["x-content-type-options"] == "nosniff"
    assert reply.headers["content-security-policy"].startswith("default-src 'none'")
    assert reply.headers["cache-control"] == "no-store"


def test_only_named_sites_may_call_from_a_browser(api: Api) -> None:
    preflight = {"Access-Control-Request-Method": "GET", "Access-Control-Request-Headers": "authorization"}
    allowed = api.request("OPTIONS", "/v1/airing", headers={"Origin": SITE, **preflight})
    assert (allowed.status_code, allowed.headers["access-control-allow-origin"]) == (200, SITE)
    assert "access-control-allow-credentials" not in allowed.headers
    for origin in ("https://evil.example", "https://site.example.evil.example", "null"):
        refused = api.request("OPTIONS", "/v1/airing", headers={"Origin": origin, **preflight})
        assert refused.status_code == 400
        assert "access-control-allow-origin" not in refused.headers
        assert "access-control-allow-origin" not in api.get("/health", headers={"Origin": origin}).headers


def test_swagger_ui_runs_only_its_own_scripts(api: Api) -> None:
    reply = api.get("/docs")
    policy = reply.headers["content-security-policy"]
    scripts = policy.split("script-src ")[1].split(";")[0]
    assert reply.status_code == 200 and "unsafe" not in scripts
    assert reply.text.count("integrity=") == 2
    schema = api.get("/openapi.json").json()
    assert "/internal/cleanup" not in schema["paths"]
    for path, methods in schema["paths"].items():
        for method, operation in methods.items():
            assert ("security" in operation) == ((method, path) != ("post", "/v1/keys"))


# --- settings -------------------------------------------------------------------------------

ENV = {"DATABASE_URL": "postgresql://x", "CRON_SECRET": SECRET}


def test_settings_from_the_environment() -> None:
    assert Settings.from_env(ENV).allowed_origins == ("https://hilthontt.github.io",)
    env = {**ENV, "ALLOWED_ORIGINS": "https://a.example/, http://localhost:5173", "KEY_IDLE_DAYS": "7"}
    settings = Settings.from_env(env)
    assert settings.allowed_origins == ("https://a.example", "http://localhost:5173")
    assert (settings.key_idle_days, settings.on_vercel) == (7, False)


@pytest.mark.parametrize(
    "env",
    [
        {},
        {"CRON_SECRET": "short"},
        {"ALLOWED_ORIGINS": "*"},
        {"ALLOWED_ORIGINS": "https://a.example/page"},
        {"KEY_IDLE_DAYS": "0"},
    ],
)
def test_bad_settings_stop_the_app(env: dict[str, str]) -> None:
    with pytest.raises(ValueError):
        Settings.from_env({**ENV, **env} if env else {})


def test_a_remote_database_must_prove_who_it_is() -> None:
    url, tls = _connection("postgresql://u:p%40@db.example/x?sslmode=require&channel_binding=require")
    assert url == "postgresql://u:p%40@db.example/x"
    assert tls is not None and tls.check_hostname
    assert _connection("postgresql://localhost/x")[1] is None
