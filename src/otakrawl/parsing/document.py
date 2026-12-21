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
#: Nesting beyond which the rest of a page is given up: only a hostile page goes so deep,
#: and the time it takes grows with the square of its depth.
_ABSURD_DEPTH = 20_000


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
            whole = lxml_html.fromstring(text, parser=lxml_html.HTMLParser(huge_tree=True))
            if _limit_depth(whole):
                return whole
        return root
    except etree.ParserError:  # "Document is empty"
        return _empty()


def _limit_depth(root: HtmlElement) -> bool:
    """Make the elements below :data:`MAX_DEPTH` siblings, in document order.

    ``False``, with the tree as it was, if it is absurdly deep.

    Queries on a tree thousands of levels deep take quadratic time, and rendering it
    would exhaust Python's stack.
    """
    depth = 0
    deepest = []
    for event, el in etree.iterwalk(root, events=("start", "end")):
        if event == "start":
            depth += 1
            if depth == MAX_DEPTH:
                deepest.append(el)
            elif depth > _ABSURD_DEPTH:
                return False
        else:
            depth -= 1
    for top in deepest:
        nodes: list[Any] = []
        tails: list[str] = []
        for event, el in etree.iterwalk(top, events=("start", "end", "comment", "pi")):
            if el is top:
                continue
            if event != "end":
                nodes.append(el)
                tails.append("")
            if event != "start":  # what follows an element comes after all it held
                tails[-1] += el.tail or ""
        # Last first: each element has then lost its own children when it is moved.
        for el, tail in zip(reversed(nodes), reversed(tails), strict=True):
            el.tail = None
            top.insert(0, el)
            el.tail = tail or None
    return True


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
