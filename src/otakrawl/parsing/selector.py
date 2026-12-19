"""CSS and XPath queries over a parsed page."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from lxml import etree
from lxml import html as lxml_html
from lxml.html import HtmlElement

from .adaptive import ADAPTIVE_THRESHOLD, AdaptiveStore, element_tag, fingerprint, similarity
from .document import document_base, join_url, parse_html


class Selector:
    """A wrapper around one lxml element with CSS/XPath queries and helpers.

    Fingerprints for ``auto_save``/``adaptive`` go to ``store``. Without one, the
    process-wide ``Selector.store`` is used, created lazily on first use; assign
    your own :class:`AdaptiveStore` to either to choose the file. Selectors
    returned by a query share their parent's store.
    """

    store: AdaptiveStore | None = None

    def __init__(
        self,
        text: str | None = None,
        *,
        root: HtmlElement | None = None,
        url: str = "",
        store: AdaptiveStore | None = None,
    ) -> None:
        self.root: HtmlElement = root if root is not None else parse_html(text)
        self.url = url
        self._store = store

    def _child(self, el: HtmlElement) -> Selector:
        return Selector(root=el, url=self.url, store=self._store)

    def css(
        self, query: str, *, identifier: str | None = None, auto_save: bool = False, adaptive: bool = False
    ) -> SelectorList:
        """Run a CSS query. ``identifier`` keys the stored fingerprint (default: the query)."""
        return self._finish(self.root.cssselect(query), identifier or query, auto_save, adaptive)

    def xpath(
        self, query: str, *, identifier: str | None = None, auto_save: bool = False, adaptive: bool = False
    ) -> SelectorList:
        """Run an XPath query; only element results are kept."""
        found = [r for r in self.root.xpath(query) if isinstance(r, HtmlElement)]
        return self._finish(found, identifier or query, auto_save, adaptive)

    def _active_store(self) -> AdaptiveStore:
        if self._store is not None:
            return self._store
        if Selector.store is None:
            Selector.store = AdaptiveStore()
        return Selector.store

    def _finish(self, found: list[HtmlElement], key: str, auto_save: bool, adaptive: bool) -> SelectorList:
        if auto_save or adaptive:
            store = self._active_store()
            domain = urlsplit(self.url).netloc or "local"
            if found and auto_save:
                store.save(domain, key, fingerprint(found[0]))
            if not found and adaptive:
                fp = store.load(domain, key)
                if fp:
                    best = self._best_match(fp)
                    if best is not None:
                        found = [best]
        return SelectorList(self._child(e) for e in found)

    def _best_match(self, fp: dict[str, Any]) -> HtmlElement | None:
        """The element most like ``fp`` scoring above the threshold, or ``None``.

        Elements with the fingerprint's tag are scored first: they usually hold
        the best match, which then raises the bar that prunes all the others.
        """
        best: HtmlElement | None = None
        best_score = ADAPTIVE_THRESHOLD
        elements = list(self.root.iter(etree.Element))
        same_tag = [e for e in elements if e.tag == fp["tag"]]
        others = [e for e in elements if e.tag != fp["tag"]]
        for el in same_tag + others:
            score = similarity(fp, el, floor=best_score)
            if score > best_score:
                best, best_score = el, score
        return best

    @property
    def text(self) -> str:
        """All text inside the element, whitespace collapsed."""
        return " ".join(self.root.text_content().split())

    @property
    def attrib(self) -> dict[str, str]:
        return dict(self.root.attrib)

    @property
    def html(self) -> str:
        """Outer HTML of the element."""
        return lxml_html.tostring(self.root, encoding="unicode")

    @property
    def base_url(self) -> str:
        """What relative links resolve against: the page's ``<base href>``, else :attr:`url`."""
        return document_base(self.root, self.url)

    def links(self) -> list[str]:
        """Absolute http(s) links under this element (mailto:, javascript: etc. dropped).

        Relative links are resolved against :attr:`base_url`, as a browser would.
        Malformed links (such as ``http://[oops/``) are skipped.
        """
        base = self.base_url
        hrefs = ((a.get("href") or "").strip() for a in self.root.iter("a"))
        urls = (join_url(base, h) for h in hrefs if h)
        return [u for u in urls if u is not None and urlsplit(u).scheme in ("http", "https")]

    def find_similar(self, threshold: float = 0.6) -> SelectorList:
        """Other elements on the page shaped like this one (e.g. the other product cards)."""
        fp = fingerprint(self.root)
        page = self.root.getroottree().getroot()
        tag = element_tag(self.root)
        if not tag:
            return SelectorList()
        matches = [
            e
            for e in page.iter(tag)
            if e is not self.root and similarity(fp, e, ignore_text=True) >= threshold
        ]
        return SelectorList(self._child(e) for e in matches)

    def __repr__(self) -> str:
        return f"<Selector {element_tag(self.root) or '?'} {self.text[:40]!r}>"


class SelectorList(list[Selector]):
    """A list of selectors with Scrapy-style chainable helpers."""

    def css(self, query: str) -> SelectorList:
        return SelectorList(m for s in self for m in s.css(query))

    def xpath(self, query: str) -> SelectorList:
        return SelectorList(m for s in self for m in s.xpath(query))

    def get(self, default: str | None = None) -> str | None:
        """Text of the first element, or ``default``."""
        return self[0].text if self else default

    def getall(self) -> list[str]:
        """Text of every element."""
        return [s.text for s in self]

    def attr(self, name: str, default: str | None = None) -> str | None:
        """Attribute of the first element, or ``default``."""
        return self[0].attrib.get(name, default) if self else default
