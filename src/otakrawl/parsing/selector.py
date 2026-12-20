"""CSS and XPath queries over a parsed page."""

from __future__ import annotations

from collections.abc import Hashable, Iterable
from typing import Any
from urllib.parse import urlsplit

from cssselect import ExpressionError
from cssselect import parse as parse_css
from cssselect.parser import FunctionalPseudoElement, PseudoElement
from lxml import etree
from lxml import html as lxml_html
from lxml.cssselect import LxmlHTMLTranslator
from lxml.html import HtmlElement

from .adaptive import ADAPTIVE_THRESHOLD, AdaptiveStore, element_tag, fingerprint, similarity
from .document import document_base, join_url, parse_html

#: Tags that end a word: the text before and after them is kept apart.
# fmt: off
_BREAKING_TAGS = frozenset({
    "address", "article", "aside", "blockquote", "body", "br", "caption", "center", "dd", "details",
    "dialog", "dir", "div", "dl", "dt", "fieldset", "figcaption", "figure", "footer", "form", "h1", "h2",
    "h3", "h4", "h5", "h6", "head", "header", "hr", "legend", "li", "main", "menu", "nav", "ol", "optgroup",
    "option", "p", "pre", "search", "section", "select", "summary", "table", "tbody", "td", "tfoot", "th",
    "thead", "title", "tr", "ul",
})
# fmt: on
#: Tags whose content is code, not text of the page.
_CODE_TAGS = frozenset({"script", "style", "template"})


def _visible_text(root: HtmlElement) -> str:
    """Text of ``root``, whitespace collapsed, without the code of nested scripts and styles."""
    parts: list[str] = []
    stack: list[Any] = [root]  # not recursive: broken HTML can be nested very deeply
    while stack:
        node = stack.pop()
        if isinstance(node, str):
            parts.append(node)
            continue
        if not isinstance(node.tag, str):  # comments, processing instructions
            continue
        if node.tag in _CODE_TAGS and node is not root:
            continue
        space = " " if node.tag in _BREAKING_TAGS else ""
        content: list[Any] = [space, node.text or ""]
        for child in node:
            content += (child, child.tail or "")
        content.append(space)
        stack.extend(reversed(content))
    return " ".join("".join(parts).split())


def _pseudo_step(pseudo: PseudoElement | None) -> str:
    """The XPath step for ``::text`` or ``::attr(name)``; empty without a pseudo-element."""
    if pseudo is None:
        return ""
    if pseudo == "text":
        return "/text()"
    if isinstance(pseudo, FunctionalPseudoElement) and pseudo.name == "attr":
        if pseudo.argument_types() in (["IDENT"], ["STRING"]):
            name = str(pseudo.arguments[0].value).lower()  # the HTML parser lower-cases names
            return f"/@*[name() = {LxmlHTMLTranslator.xpath_literal(name)}]"
        raise ExpressionError("::attr() takes one attribute name, as in a::attr(href)")
    name = pseudo.name if isinstance(pseudo, FunctionalPseudoElement) else pseudo
    raise ExpressionError(f"Unsupported pseudo-element ::{name}; use ::text or ::attr(name)")


def _value_text(value: Any) -> str:
    """A computed XPath result as XPath's own ``string()`` writes it (``3``, not ``3.0``)."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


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
        """Run a CSS query. ``identifier`` keys the stored fingerprint (default: the query).

        As in Scrapy, ``::text`` selects the text directly inside the matched elements
        and ``::attr(name)`` an attribute: ``css("a::attr(href)").getall()``.
        """
        key = identifier or query
        if "::" not in query:
            return self._wrap(self._match(self.root.cssselect(query), key, auto_save, adaptive))
        translator = LxmlHTMLTranslator()
        paths = [(translator.selector_to_xpath(s), _pseudo_step(s.pseudo_element)) for s in parse_css(query)]
        results = self.root.xpath(" | ".join(path + step for path, step in paths))
        if auto_save or adaptive:
            # The fingerprint is the element's, not that of its text or attribute.
            elements = self.root.xpath(" | ".join(path for path, _ in paths))
            matched = self._match(elements, key, auto_save, adaptive)
            if matched and not elements:
                results = matched[0].xpath(" | ".join(f"self::*{step}" for _, step in paths))
        return self._wrap(results)

    def xpath(
        self, query: str, *, identifier: str | None = None, auto_save: bool = False, adaptive: bool = False
    ) -> SelectorList:
        """Run an XPath query.

        Attributes, text nodes and computed values (``//a/@href``, ``//p/text()``,
        ``count(//p)``) are selectors too: ``.text``, ``.get()`` and ``.getall()`` give the
        value. Only elements have a fingerprint: ``auto_save`` with a query that
        gives none raises ``ValueError``.
        """
        found = self.root.xpath(query)
        results: list[Any] = found if isinstance(found, list) else [found]
        if auto_save or adaptive:
            elements = [r for r in results if isinstance(r, HtmlElement)]
            if auto_save and results and not elements:
                raise ValueError(f"auto_save needs a query that selects elements, got {query!r}")
            if elements or not results:
                matched = self._match(elements, identifier or query, auto_save, adaptive)
                results = results or matched
        return self._wrap(results)

    def _wrap(self, results: Iterable[Any]) -> SelectorList:
        """Selectors for what lxml's ``xpath()`` returned: elements, strings or a computed value."""
        wrapped = SelectorList()
        for r in results:
            if isinstance(r, HtmlElement):
                wrapped.append(self._child(r))
            elif isinstance(r, (str, float, bool)):
                wrapped.append(_ValueSelector(r, self))
            elif isinstance(r, etree._Comment):
                wrapped.append(_ValueSelector(r.text or "", self))
        return wrapped

    @property
    def _key(self) -> Hashable:
        """The same for two selectors of one node (while both are alive)."""
        return id(self.root)

    def _active_store(self) -> AdaptiveStore:
        if self._store is not None:
            return self._store
        if Selector.store is None:
            Selector.store = AdaptiveStore()
        return Selector.store

    def _match(
        self, found: list[HtmlElement], key: str, auto_save: bool, adaptive: bool
    ) -> list[HtmlElement]:
        """``found``, its first element's fingerprint saved, or the adaptive match when it is empty."""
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
        return found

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
        """All text inside the element, whitespace collapsed.

        ``<br>`` and block elements (paragraphs, list items, table cells...) separate
        words. Scripts, styles and templates inside the element are left out; select
        one itself to read its code.
        """
        return _visible_text(self.root)

    @property
    def attrib(self) -> dict[str, str]:
        return dict(self.root.attrib)

    @property
    def html(self) -> str:
        """Outer HTML of the element, without the text that follows it."""
        return lxml_html.tostring(self.root, encoding="unicode", with_tail=False)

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


class _ValueSelector(Selector):
    """A query result that is not an element: an attribute, a text node or a computed value.

    ``root`` is the element it was found at, for :attr:`base_url`. It has no
    attributes, links or children of its own.
    """

    def __init__(self, value: Any, parent: Selector) -> None:
        # lxml's strings know their element; computed ones (string(), count()) have none.
        owner = value.getparent() if hasattr(value, "getparent") else None
        super().__init__(
            root=owner if owner is not None else parent.root, url=parent.url, store=parent._store
        )
        self._value = _value_text(value)
        self._node_key: Hashable = (
            id(self) if owner is None else (id(owner), value.attrname, bool(value.is_tail))
        )

    @property
    def _key(self) -> Hashable:
        return self._node_key

    @property
    def text(self) -> str:
        """The value, whitespace collapsed."""
        return " ".join(self._value.split())

    @property
    def attrib(self) -> dict[str, str]:
        return {}

    @property
    def html(self) -> str:
        """The value as it is, whitespace included and not escaped."""
        return self._value

    def css(
        self, query: str, *, identifier: str | None = None, auto_save: bool = False, adaptive: bool = False
    ) -> SelectorList:
        return SelectorList()

    def xpath(
        self, query: str, *, identifier: str | None = None, auto_save: bool = False, adaptive: bool = False
    ) -> SelectorList:
        return SelectorList()

    def links(self) -> list[str]:
        return []

    def find_similar(self, threshold: float = 0.6) -> SelectorList:
        return SelectorList()

    def __repr__(self) -> str:
        return f"<Selector value {self.text[:40]!r}>"


def _unique(selectors: Iterable[Selector]) -> SelectorList:
    """``selectors`` without the nodes already seen, such as those inside two nested matches."""
    kept: dict[Hashable, Selector] = {}  # keeps the nodes alive, so no id is reused
    for s in selectors:
        kept.setdefault(s._key, s)
    return SelectorList(kept.values())


class SelectorList(list[Selector]):
    """A list of selectors with Scrapy-style chainable helpers."""

    def css(self, query: str) -> SelectorList:
        """Run a CSS query on every element; a node matched from several of them is kept once."""
        return _unique(m for s in self for m in s.css(query))

    def xpath(self, query: str) -> SelectorList:
        """Run an XPath query on every element; a node matched from several of them is kept once."""
        return _unique(m for s in self for m in s.xpath(query))

    def get(self, default: str | None = None) -> str | None:
        """Text of the first element, or ``default``."""
        return self[0].text if self else default

    def getall(self) -> list[str]:
        """Text of every element."""
        return [s.text for s in self]

    def attr(self, name: str, default: str | None = None) -> str | None:
        """Attribute of the first element, or ``default``."""
        return self[0].attrib.get(name, default) if self else default
