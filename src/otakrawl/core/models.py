from __future__ import annotations

import codecs
import hashlib
import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from functools import cached_property
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

if TYPE_CHECKING:
    from ..parsing.selector import Selector, SelectorList

_CHARSET = re.compile(r"""charset\s*=\s*["']?([\w.:-]+)""", re.IGNORECASE)
#: Bytes that open a body and settle its encoding, whatever the headers say.
_BOMS = ((codecs.BOM_UTF8, "utf-8"), (codecs.BOM_UTF16_LE, "utf-16-le"), (codecs.BOM_UTF16_BE, "utf-16-be"))
#: Python's codec name -> the wider one browsers use for that name (WHATWG Encoding Standard).
#: Pages rely on it: "Shift_JIS" pages hold cp932 characters, "gb2312" ones GBK.
_WEB_ENCODINGS = {
    "ascii": "cp1252",
    "iso8859-1": "cp1252",
    "iso8859-9": "cp1254",
    "iso8859-11": "cp874",
    "tis-620": "cp874",
    "shift_jis": "cp932",
    "gb2312": "gb18030",
    "gbk": "gb18030",
    "euc_kr": "cp949",
    "big5": "big5hkscs",
}
#: Names browsers know and Python does not.
_WEB_LABELS = {"x-sjis": "cp932", "x-gbk": "gb18030", "x-euc-jp": "euc_jp", "windows-874": "cp874"}


def _text_encoding(label: str) -> str | None:
    """The codec for a charset ``label`` as browsers read it; ``None`` if it names no text encoding."""
    try:
        name = codecs.lookup(_WEB_LABELS.get(label.lower(), label)).name
        name = _WEB_ENCODINGS.get(name, name)
        b"a".decode(name, errors="replace")  # "hex" and "idna" are codecs too, but not of pages
    except (LookupError, ValueError):
        return None
    return name


def get_header(headers: Mapping[str, str], name: str, default: str | None = None) -> str | None:
    """Value of header ``name`` in a plain dict, whatever the case of its key."""
    name = name.lower()
    return next((v for k, v in headers.items() if k.lower() == name), default)


_DEFAULT_PORTS = {"http": "80", "https": "443"}
_ESCAPE = re.compile(r"%([0-9A-Fa-f]{2})")
#: RFC 3986 unreserved characters: escaping them changes nothing, so they are decoded.
_UNRESERVED = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")


def _netloc(scheme: str, netloc: str) -> str:
    """Lower-cased ``netloc`` without the scheme's default port (``:80`` for http) or an empty one."""
    netloc = netloc.lower()
    host, sep, port = netloc.rpartition(":")
    # "]" after the colon means it was inside an IPv6 literal, not before a port.
    if sep and "]" not in port and port in ("", _DEFAULT_PORTS.get(scheme.lower())):
        return host
    return netloc


def _normalize_escapes(path: str) -> str:
    """Decode escaped unreserved characters (``%7E`` -> ``~``) and upper-case the other escapes."""

    def fix(match: re.Match[str]) -> str:
        char = chr(int(match.group(1), 16))
        return char if char in _UNRESERVED else "%" + match.group(1).upper()

    return _ESCAPE.sub(fix, path)


def url_host(url: str) -> str:
    """Lower-cased ``host[:port]`` of ``url``: the key for per-server state such as delays.

    The scheme's default port is left out, so ``http://x.example:80/`` and
    ``http://x.example/`` share one host.
    """
    p = urlsplit(url)
    return _netloc(p.scheme, p.netloc)


def url_origin(url: str) -> str:
    """Lower-cased ``scheme://host[:port]`` of ``url``: the scope of one robots.txt."""
    p = urlsplit(url)
    return f"{p.scheme.lower()}://{_netloc(p.scheme, p.netloc)}"


def join_url(base: str, href: str) -> str:
    """``urljoin(base, href)``, checked: ``ValueError`` naming ``href`` if the result is malformed.

    ``urljoin`` raises a bare ``ValueError`` on some links found in the wild, such
    as an unclosed IPv6 bracket (``http://[oops/``), and passes others through.
    """
    try:
        url = urljoin(base, href.strip())
        _ = urlsplit(url).port  # also checks the host and port
    except ValueError as exc:
        raise ValueError(f"cannot follow the malformed link {href!r} (from {base}): {exc}") from exc
    return url


def canonicalize_url(url: str) -> str:
    """Normalise a URL so that equivalent URLs compare equal.

    Sorts the query string, lower-cases scheme and host, drops the scheme's
    default port, decodes needlessly escaped characters in the path (``%7E``
    is ``~``) and upper-cases the other escapes, turns an empty path into
    ``/`` and drops the fragment (it never reaches the server).
    """
    parts = urlsplit(url)
    # surrogateescape: an escape that is not UTF-8 (%E9 from a Latin-1 site) survives the round
    # trip instead of becoming U+FFFD, which would make different queries look the same.
    pairs = parse_qsl(parts.query, keep_blank_values=True, errors="surrogateescape")
    query = urlencode(sorted(pairs), errors="surrogateescape")
    scheme = parts.scheme.lower()
    path = _normalize_escapes(parts.path) or "/"
    return urlunsplit((scheme, _netloc(scheme, parts.netloc), path, query, ""))


@dataclass
class Request:
    """A URL to fetch and the callback that will parse the result.

    ``callback`` receives the :class:`Response`. ``errback``, if set, receives what
    ended the request instead: a :class:`Response` with an error status (after the
    last retry, or a robots.txt block, flagged in ``meta``) or the exception of a
    failed fetch. It may yield items and requests like a callback. ``fetcher`` selects the downloader:
    ``"http"`` (fast, no JavaScript) or ``"browser"`` (Playwright). ``meta`` carries
    data between callbacks.
    """

    url: str
    callback: Callable[..., Any] | None = None
    method: str = "GET"
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes | None = None
    meta: dict[str, Any] = field(default_factory=dict)
    priority: int = 0
    depth: int = 0
    dont_filter: bool = False
    fetcher: str = "http"
    errback: Callable[..., Any] | None = None

    @classmethod
    def post_json(cls, url: str, payload: Any, **kwargs: Any) -> Request:
        """Build a POST request with a JSON body (GraphQL and other JSON APIs)."""
        given = kwargs.pop("headers", None) or {}
        # Header names ignore case: a caller's "accept" replaces the default, and the
        # body's Content-Type replaces any other, instead of both being sent.
        headers = {} if get_header(given, "accept") is not None else {"Accept": "application/json"}
        headers.update({k: v for k, v in given.items() if k.lower() != "content-type"})
        headers["Content-Type"] = "application/json"
        # Sorted keys keep the body, and so the duplicate-filter fingerprint, stable.
        body = json.dumps(payload, sort_keys=True).encode("utf-8")
        return cls(url, method="POST", headers=headers, body=body, **kwargs)

    @property
    def fingerprint(self) -> str:
        """SHA-1 of method, canonical URL and body; equal fingerprints are duplicates."""
        raw = self.method.upper().encode() + canonicalize_url(self.url).encode() + (self.body or b"")
        return hashlib.sha1(raw).hexdigest()

    def follow(self, href: str, callback: Callable[..., Any] | None = None, **kwargs: Any) -> Request:
        """Return a request for a link on this page, one level deeper.

        Raises ``ValueError`` (naming ``href``) if the link is malformed.
        """
        return Request(
            url=join_url(self.url, href),
            callback=callback or self.callback,
            errback=kwargs.pop("errback", self.errback),
            depth=kwargs.pop("depth", self.depth + 1),
            fetcher=kwargs.pop("fetcher", self.fetcher),
            **kwargs,
        )


@dataclass
class Response:
    """What a fetcher returned for a :class:`Request`."""

    url: str
    status: int
    headers: dict[str, str]
    body: bytes
    request: Request
    elapsed: float = 0.0

    def header(self, name: str, default: str | None = None) -> str | None:
        """Value of a response header, matched case-insensitively."""
        return get_header(self.headers, name, default)

    @property
    def mime_type(self) -> str:
        """Media type from ``Content-Type``, lower-cased, without parameters (``""`` if absent)."""
        return (self.header("content-type") or "").split(";", 1)[0].strip().lower()

    @property
    def encoding(self) -> str:
        """Character set of the body.

        Same order of trust as browsers: a byte order mark, the ``Content-Type`` header, then
        (HTML only) a ``<meta charset>`` in the first 2 KB, then UTF-8. Names mean what they
        mean to browsers: ``Shift_JIS`` is cp932, ``ISO-8859-1`` is cp1252.
        """
        for bom, encoding in _BOMS:
            if self.body.startswith(bom):
                return encoding
        match = _CHARSET.search(self.header("content-type") or "")
        if match and (name := _text_encoding(match.group(1))):
            return name
        if self.is_html:  # in JSON or plain text, "charset=" is just content
            match = _CHARSET.search(self.body[:2048].decode("ascii", errors="ignore"))
            if match and (name := _text_encoding(match.group(1))):
                # A tag that can be read as ASCII is not in UTF-16, whatever it says.
                return "utf-8" if name.startswith("utf-16") else name
        return "utf-8"

    @cached_property
    def text(self) -> str:
        """The body decoded with :attr:`encoding`, without its byte order mark.

        Bad bytes are replaced, never raised.
        """
        return self.body.decode(self.encoding, errors="replace").removeprefix(chr(0xFEFF))

    def json(self) -> Any:
        """Parse the body as JSON."""
        return json.loads(self.text)

    @cached_property
    def selector(self) -> Selector:
        """A :class:`~otakrawl.parsing.Selector` over the page, built once."""
        from ..parsing.selector import Selector  # deferred: parsing is optional for API crawls

        return Selector(self.text, url=self.url)

    def css(self, query: str, **kwargs: Any) -> SelectorList:
        """Shortcut for ``response.selector.css(...)``."""
        return self.selector.css(query, **kwargs)

    def xpath(self, query: str, **kwargs: Any) -> SelectorList:
        """Shortcut for ``response.selector.xpath(...)``."""
        return self.selector.xpath(query, **kwargs)

    @property
    def is_html(self) -> bool:
        """Whether the body is an HTML page (or has no ``Content-Type`` to say otherwise)."""
        return self.mime_type in ("", "text/html", "application/xhtml+xml")

    def follow(self, href: str, callback: Callable[..., Any] | None = None, **kwargs: Any) -> Request:
        """Follow a link, resolved as a browser would: against the page's ``<base href>``
        if it is an HTML page that has one, else against the final URL (after redirects).

        Raises ``ValueError`` (naming ``href``) if the link is malformed."""
        try:
            # An absolute link needs no base: no reason to parse the page for one.
            relative = not urlsplit(href.strip()).scheme
        except ValueError:
            relative = False  # join_url below says what is wrong with it
        base = self.selector.base_url if relative and self.is_html else self.url
        return self.request.follow(join_url(base, href), callback=callback, **kwargs)


class Item(dict):
    """One scraped record: a ``dict`` that also allows ``item.field`` access."""

    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(name) from exc
