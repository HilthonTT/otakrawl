"""The site mapper: sitemaps in the wild, and what it refuses to read."""

from __future__ import annotations

import asyncio
import gzip
from collections import Counter
from typing import Any

import httpx
import pytest

from otakrawl import mapper


def _site(monkeypatch: pytest.MonkeyPatch, pages: dict[str, Any]) -> Counter[str]:
    """Serve ``pages`` (path -> httpx.Response or bytes); returns how often each path was asked for."""
    asked: Counter[str] = Counter()

    def handler(request: httpx.Request) -> httpx.Response:
        asked[str(request.url)] += 1
        page = pages.get(str(request.url))
        if page is None:
            return httpx.Response(404)
        return page if isinstance(page, httpx.Response) else httpx.Response(200, content=page)

    real = httpx.AsyncClient
    monkeypatch.setattr(
        mapper.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw)
    )
    return asked


def _map(**kwargs: Any) -> list[str]:
    return asyncio.run(mapper.map_site("https://site.example/", delay=0, **kwargs))


@pytest.mark.parametrize(
    "xmlns",
    [
        "",
        ' xmlns="https://www.sitemaps.org/schemas/sitemap/0.9"',
        ' xmlns="http://www.google.com/schemas/sitemap/0.84"',
        ' xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"',
    ],
)
def test_sitemaps_are_read_whatever_their_namespace(monkeypatch: pytest.MonkeyPatch, xmlns: str) -> None:
    _site(
        monkeypatch,
        {
            "https://site.example/sitemap.xml": f"<sitemapindex{xmlns}><sitemap><loc>https://site.example/a.xml</loc></sitemap></sitemapindex>".encode(),
            "https://site.example/a.xml": f"<urlset{xmlns}><url><loc> https://site.example/p1 </loc></url></urlset>".encode(),
        },
    )
    assert _map() == ["https://site.example/p1"]


def test_each_sitemap_is_fetched_once_and_only_on_the_site(monkeypatch: pytest.MonkeyPatch) -> None:
    index = (
        b"<sitemapindex>"
        b"<sitemap><loc>https://site.example/sitemap.xml</loc></sitemap>"  # itself
        b"<sitemap><loc>https://site.example/idx.xml</loc></sitemap>"
        b"<sitemap><loc>https://site.example:443/a.xml</loc></sitemap>"
        b"<sitemap><loc>https://site.example/a.xml</loc></sitemap>"
        b"<sitemap><loc>https://evil.example/b.xml</loc></sitemap>"
        b"<sitemap><loc>http://[broken/c.xml</loc></sitemap>"
        b"</sitemapindex>"
    )
    asked = _site(
        monkeypatch,
        {
            "https://site.example/robots.txt": httpx.Response(
                200, text="Sitemap: https://site.example/idx.xml\n"
            ),
            "https://site.example/sitemap.xml": index,
            "https://site.example/idx.xml": index,
            "https://site.example/a.xml": b"<urlset><url><loc>https://site.example/p</loc></url></urlset>",
            "https://evil.example/b.xml": b"<urlset><url><loc>https://site.example/q</loc></url></urlset>",
        },
    )
    assert _map() == ["https://site.example/p"]
    assert asked["https://site.example/sitemap.xml"] == 1 and asked["https://site.example/idx.xml"] == 1
    assert asked["https://site.example/a.xml"] == 1
    assert "https://evil.example/b.xml" not in asked


def test_oversized_sitemaps_and_gzip_bombs_are_skipped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mapper, "MAX_SITEMAP_SIZE", 10_000)
    urlset = b"<urlset><url><loc>https://site.example/%s</loc></url>" + b" " * 20_000 + b"</urlset>"
    _site(
        monkeypatch,
        {
            "https://site.example/robots.txt": httpx.Response(
                200,
                text="Sitemap: https://site.example/big.xml\nSitemap: https://site.example/bomb.xml.gz\nSitemap: https://site.example/ok.xml.gz\n",
            ),
            "https://site.example/big.xml": urlset.replace(b"%s", b"big"),
            "https://site.example/bomb.xml.gz": gzip.compress(urlset.replace(b"%s", b"bomb")),
            "https://site.example/ok.xml.gz": gzip.compress(
                b"<urlset><url><loc>https://site.example/ok</loc></url></urlset>"
            ),
        },
    )
    assert _map() == ["https://site.example/ok"]


@pytest.mark.parametrize(
    ("status", "content_type", "links"),
    [
        (200, "text/html; charset=utf-8", ["https://site.example/c"]),
        (200, "application/json", []),
        (200, "text/plain", []),
        (404, "text/html", []),
        (500, "text/html", []),
    ],
)
def test_start_page_links_come_only_from_html_pages(
    monkeypatch: pytest.MonkeyPatch, status: int, content_type: str, links: list[str]
) -> None:
    _site(
        monkeypatch,
        {
            "https://site.example/": httpx.Response(
                status, headers={"Content-Type": content_type}, content=b"<a href='/c#top'>c</a>"
            )
        },
    )
    assert _map() == links


def test_robots_wildcards_apply_to_mapped_urls(monkeypatch: pytest.MonkeyPatch) -> None:
    _site(
        monkeypatch,
        {
            "https://site.example/robots.txt": httpx.Response(200, text="User-agent: *\nDisallow: /*.pdf$\n"),
            "https://site.example/sitemap.xml": b"<urlset><url><loc>https://site.example/a.pdf</loc></url>"
            b"<url><loc>https://site.example/a.html</loc></url></urlset>",
        },
    )
    assert _map() == ["https://site.example/a.html"]


XXE = b"""<?xml version="1.0"?>
<!DOCTYPE x [<!ENTITY secret SYSTEM "file:///C:/Windows/win.ini">]>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url><loc>https://site.example/a&secret;</loc></url>
  <url><loc>https://site.example/b</loc></url>
</urlset>"""

INDEX = (
    b'<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
    + b"".join(f"<sitemap><loc>https://site.example/sm{i}.xml</loc></sitemap>".encode() for i in range(20))
    + b"</sitemapindex>"
)


@pytest.fixture
def site(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Serve a site with a nested sitemap through httpx.MockTransport; returns the peak load."""
    load: dict[str, Any] = {"now": 0, "peak": 0, "robots": (200, ""), "agents": set()}

    async def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        load["agents"].add(request.headers.get("user-agent"))
        if path == "/robots.txt":
            status, rules = load["robots"]
            return httpx.Response(status, text="Sitemap: https://site.example/index.xml\n" + rules)
        if path == "/sitemap.xml":
            return httpx.Response(200, content=XXE)
        if path == "/index.xml":
            return httpx.Response(200, content=INDEX)
        if path.startswith("/sm"):
            load["now"] += 1
            load["peak"] = max(load["peak"], load["now"])
            await asyncio.sleep(0.01)
            load["now"] -= 1
            n = path[3:-4]
            urlset = '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            return httpx.Response(
                200, content=f"{urlset}<url><loc>https://site.example/p{n}</loc></url></urlset>".encode()
            )
        return httpx.Response(200, text="<a href='/c'>c</a>")

    real = httpx.AsyncClient
    monkeypatch.setattr(
        mapper.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw)
    )
    return load


def test_map_site_respects_limit(site: dict[str, Any]) -> None:
    assert len(asyncio.run(mapper.map_site("https://site.example/", limit=5, delay=0))) == 5


def test_map_site_reads_nested_sitemaps_with_a_cap(site: dict[str, Any]) -> None:
    urls = asyncio.run(mapper.map_site("https://site.example/", delay=0))
    assert all(f"https://site.example/p{i}" in urls for i in range(20))
    assert 0 < site["peak"] <= mapper.MAX_CONCURRENT_SITEMAPS


def test_sitemap_entities_are_not_resolved(site: dict[str, Any]) -> None:
    urls = asyncio.run(mapper.map_site("https://site.example/", delay=0))
    assert "https://site.example/b" in urls
    assert not any("fonts" in u or "extensions" in u.lower() for u in urls)


def test_map_site_obeys_robots_and_names_itself(site: dict[str, Any]) -> None:
    site["robots"] = (200, "User-agent: *\nDisallow: /p1\n")
    urls = asyncio.run(mapper.map_site("https://site.example/", delay=0))
    assert "https://site.example/p2" in urls
    assert not any(u.startswith("https://site.example/p1") for u in urls)  # p1 and p10..p19
    assert site["agents"] == {mapper.DEFAULT_USER_AGENT}


def test_map_site_maps_nothing_when_robots_is_unreachable(site: dict[str, Any]) -> None:
    site["robots"] = (503, "")
    assert asyncio.run(mapper.map_site("https://site.example/", delay=0)) == []


def test_map_site_stops_fetching_once_full(site: dict[str, Any]) -> None:
    asyncio.run(mapper.map_site("https://site.example/", limit=1, delay=0))
    # /sitemap.xml alone gives 2 URLs; most of the 20 nested sitemaps are never fetched.
    assert site["peak"] <= mapper.MAX_CONCURRENT_SITEMAPS


def test_start_page_links_follow_the_base_href(monkeypatch: pytest.MonkeyPatch) -> None:
    html = '<head><base href="/docs/"></head><a href="p1">x</a><a href="http://[oops/">y</a>'
    _site(monkeypatch, {"https://site.example/": httpx.Response(200, html=html)})
    assert _map() == ["https://site.example/docs/p1"]


def test_every_member_of_a_gzip_file_is_read() -> None:
    assert mapper._gunzip(gzip.compress(b"<a/>") + gzip.compress(b"<b/>"), 100) == b"<a/><b/>"
    assert mapper._gunzip(gzip.compress(b"<a/>") + b"\0\0", 100) == b"<a/>"  # padding
    assert mapper._gunzip(gzip.compress(b"x" * 60) + gzip.compress(b"y" * 60), 100) is None  # too large


@pytest.mark.parametrize("bad", ["https://site.example:abc/x.xml", "https://site.example/a\nb.xml"])
def test_a_malformed_sitemap_url_does_not_fail_the_map(monkeypatch: pytest.MonkeyPatch, bad: str) -> None:
    index = f"<sitemapindex><sitemap><loc>{bad}</loc></sitemap><sitemap><loc>https://site.example/good.xml</loc></sitemap></sitemapindex>"
    _site(
        monkeypatch,
        {
            "https://site.example/sitemap.xml": index.encode(),
            "https://site.example/good.xml": b"<urlset><url><loc>https://site.example/p</loc></url></urlset>",
        },
    )
    assert _map() == ["https://site.example/p"]
