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
