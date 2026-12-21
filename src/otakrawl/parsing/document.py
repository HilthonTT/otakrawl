from __future__ import annotations

import re
from typing import Any
from urllib.parse import urljoin, urlsplit

from lxml import etree
from lxml import html as lxml_html
from lxml.html import HtmlElement

_XML_DECL = re.compile(r"^\s*<\?xml[^>]*\?>", re.IGNORECASE)
#: Lone surrogates: ``json.loads`` lets them through, but they are no text and lxml refuses them.
_SURROGATES = re.compile(f"[{chr(0xD800)}-{chr(0xDFFF)}]")
#: Deepest nesting kept in a tree. libxml2 drops everything after 255 levels unless told otherwise.
MAX_DEPTH = 250
#: Nesting beyond which the rest of a page is given up: only a hostile page goes so deep.
_ABSURD_DEPTH = 20_000
_TABLE_PARTS = frozenset({"table", "thead", "tbody", "tfoot", "tr"})


def parse_html(text: str | None) -> HtmlElement:
    """Parse HTML; never raises.

    Handles the inputs on which lxml raises:

    * XHTML that starts with an XML declaration (lxml refuses an encoding
      declaration in ``str`` input; the text is already decoded, so it is dropped);
    * a document with no elements (empty, whitespace or only a comment), which
      gives an empty ``<html>``;
    * lone surrogates, which become U+FFFD.

    Elements nested deeper than :data:`MAX_DEPTH` become siblings, as in browsers, so
    broken HTML loses none of its content (only beyond 20,000 levels is the rest cut off).
    """
    text = _SURROGATES.sub(chr(0xFFFD), _XML_DECL.sub("", text or "", count=1))
    if not text.strip():
        return _empty()
    parser = lxml_html.HTMLParser()
    try:
        root = lxml_html.fromstring(text, parser=parser)
        if any("depth" in entry.message.lower() for entry in parser.error_log):
            target: Any = _FlatTreeBuilder()  # the stubs disagree on what a target is
            try:
                return lxml_html.fromstring(text, parser=lxml_html.HTMLParser(target=target))
            except _TooDeep:
                pass
        return root
    except etree.ParserError:  # "Document is empty"
        return _empty()


class _TooDeep(Exception):
    """The page goes deeper than :data:`_ABSURD_DEPTH`."""


class _FlatTreeBuilder:
    """Parser target that makes the elements below :data:`MAX_DEPTH` siblings, in document order.

    libxml2 limits the depth of the trees it builds itself: to 256 levels, and since 2.14 to
    2048 even with ``huge_tree``. It has no such limit when it only reports what it reads.

    Raises :class:`_TooDeep` if the page is absurdly deep.
    """

    def __init__(self) -> None:
        factory: Any = lxml_html.HTMLParser().makeelement  # makes HtmlElements
        self._builder: Any = etree.TreeBuilder(element_factory=factory)
        self._open: list[str] = []  # the open elements, down to MAX_DEPTH
        self._below = 0  # how many more are open below those
        self._flat: str | None = None  # the last of these, until the next node makes it a sibling

    def _close_flat(self) -> None:
        if self._flat is not None:
            self._builder.end(self._flat)
            self._flat = None

    def _has_room(self) -> bool:
        depth = len(self._open)
        # A table only shows what is in its cells, so go on to the cell: at most tbody, tr and td.
        return depth < MAX_DEPTH or (depth < MAX_DEPTH + 3 and self._open[-1] in _TABLE_PARTS)

    def start(self, tag: str, attrib: Any) -> None:
        self._close_flat()
        if self._has_room():
            self._open.append(tag)
        else:
            self._below += 1
            if self._below > _ABSURD_DEPTH - MAX_DEPTH:
                raise _TooDeep
            self._flat = tag
        self._builder.start(tag, attrib)

    def end(self, tag: str) -> None:
        self._close_flat()
        if self._below:
            self._below -= 1
        elif len(self._open) > 1:  # the root stays open for what follows </html>, as in libxml2
            self._builder.end(self._open.pop())

    def data(self, data: str) -> None:
        self._builder.data(data)

    def comment(self, text: str) -> None:
        self._close_flat()
        self._builder.comment(text)

    def pi(self, target: str, data: str | None = None) -> None:
        self._close_flat()
        self._builder.pi(target, data)

    def close(self) -> Any:
        # Also called after an error, with any number of elements still open.
        self._close_flat()
        while self._open:
            self._builder.end(self._open.pop())
        return self._builder.close()


def _empty() -> HtmlElement:
    return lxml_html.fromstring("<html></html>")


def join_url(base: str, href: str) -> str | None:
    """``urljoin(base, href)``, or None when either is not a well-formed URL.

    ``urljoin`` raises ``ValueError`` on some malformed links found in the wild,
    such as an unclosed IPv6 bracket (``http://[oops/``); one bad link on a page
    must not fail the whole page.
    """
    try:
        url = urljoin(base, href.strip())
        urlsplit(url)  # urljoin can pass a malformed absolute href through unchecked
    except ValueError:
        return None
    return url


def document_base(root: HtmlElement, url: str) -> str:
    """The URL relative links of ``root``'s document resolve against.

    That is the first ``<base href>`` resolved against ``url`` (HTML Living
    Standard), or ``url`` itself when there is none or it is not http(s).
    """
    hrefs = root.getroottree().getroot().xpath("(//base[@href])[1]/@href")
    if not hrefs:
        return url
    base = join_url(url, str(hrefs[0]).strip())
    return base if base is not None and urlsplit(base).scheme in ("http", "https") else url
