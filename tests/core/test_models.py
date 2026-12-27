"""URL helpers and request fingerprints."""

from __future__ import annotations

import pytest

from otakrawl.core import Request


def test_url_helpers() -> None:
    from otakrawl.core.models import url_host, url_origin

    assert url_host("HTTPS://Api.Example:8443/x?y") == "api.example:8443"
    assert url_origin("HTTPS://Api.Example:8443/x?y") == "https://api.example:8443"
    # A default port is the same server: one throttle, one robots.txt.
    assert url_host("http://x.example:80/") == url_host("http://x.example/") == "x.example"
    assert url_origin("https://x.example:443/a") == "https://x.example"
    assert url_host("http://x.example:443/") == "x.example:443"  # not http's default
    assert url_host("http://[::1]:80/") == "[::1]" and url_host("http://[::1]/") == "[::1]"
    assert url_host("http://user:pw@x.example/") == "user:pw@x.example"


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("http://x.example:80/a", "http://x.example/a"),
        ("https://X.example:443", "https://x.example/"),
        ("https://x.example:/a", "https://x.example/a"),
        ("https://x.example/%7Euser/a%2db", "https://x.example/~user/a-b"),
        ("https://x.example/a%2fb", "https://x.example/a%2Fb"),
        ("https://x.example/?b=2&a=1#top", "https://x.example/?a=1&b=2"),
    ],
)
def test_equivalent_urls_are_duplicates(a: str, b: str) -> None:
    from otakrawl.core import canonicalize_url

    assert canonicalize_url(a) == canonicalize_url(b)
    assert Request(a).fingerprint == Request(b).fingerprint


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("http://x.example:8080/", "http://x.example/"),
        ("https://x.example:80/", "https://x.example/"),
        ("https://x.example/a%2Fb", "https://x.example/a/b"),  # an escaped "/" is not a "/"
        ("https://x.example/A", "https://x.example/a"),
    ],
)
def test_different_urls_stay_different(a: str, b: str) -> None:
    from otakrawl.core import canonicalize_url

    assert canonicalize_url(a) != canonicalize_url(b)


def test_query_escapes_that_are_not_utf8_stay_apart() -> None:
    # A Latin-1 site: %E9 and %E8 are different letters, not both U+FFFD.
    assert Request("http://x.example/s?q=%E9").fingerprint != Request("http://x.example/s?q=%E8").fingerprint
    # UTF-8 queries canonicalize as before, written out or escaped.
    assert Request("http://x.example/s?q=é").fingerprint == Request("http://x.example/s?q=%C3%A9").fingerprint


def test_body_charset_is_sniffed_in_html_only() -> None:
    from otakrawl.core import Response

    body = '{"html": "<meta charset=windows-1252>", "name": "café"}'.encode()
    response = Response("http://x/", 200, {"Content-Type": "application/json"}, body, Request("http://x/"))
    assert response.json()["name"] == "café"
    page = Response("http://x/", 200, {}, b"<meta charset=windows-1252><p>caf\xe9</p>", Request("http://x/"))
    assert page.encoding == "cp1252" and "café" in page.text


def test_a_page_that_calls_itself_utf16_in_ascii_is_utf8() -> None:
    from otakrawl.core import Response

    page = Response("http://x/", 200, {}, '<meta charset="utf-16"><p>café</p>'.encode(), Request("http://x/"))
    assert "café" in page.text


def test_post_json_headers_ignore_case() -> None:
    request = Request.post_json("http://x/", {}, headers={"content-type": "text/plain", "accept": "text/csv"})
    assert request.headers == {"accept": "text/csv", "Content-Type": "application/json"}


def test_follow_takes_a_depth() -> None:
    assert Request("http://x/", depth=2).follow("a").depth == 3
    assert Request("http://x/", depth=2).follow("a", depth=0).depth == 0


@pytest.mark.parametrize(
    ("charset", "codec", "text"),
    [
        ("Shift_JIS", "cp932", "①髙橋"),
        ("x-sjis", "cp932", "①"),
        ("gb2312", "gbk", "镕"),
        ("iso-8859-1", "cp1252", "it’s"),
        ("hex", "utf-8", "é"),  # a Python codec, but no text encoding
        ("idna", "utf-8", "é"),
        ("no-such-charset", "utf-8", "é"),
    ],
)
def test_charsets_mean_what_they_mean_to_browsers(charset: str, codec: str, text: str) -> None:
    from otakrawl.core import Response

    headers = {"Content-Type": f"text/html; charset={charset}"}
    assert Response("http://x/", 200, headers, text.encode(codec), Request("http://x/")).text == text


def test_a_byte_order_mark_is_not_part_of_the_text() -> None:
    from otakrawl.core import Response

    headers = {"Content-Type": "application/json; charset=iso-8859-1"}
    for codec in ("utf-8-sig", "utf-16"):
        response = Response("http://x/", 200, headers, '{"a": "é"}'.encode(codec), Request("http://x/"))
        assert response.json() == {"a": "é"}


def test_follow_ignores_spaces_around_a_link() -> None:
    assert Request("http://x/a").follow(" /b \n").url == "http://x/b"
