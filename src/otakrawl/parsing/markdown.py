from __future__ import annotations

import re
from collections.abc import Iterable

from lxml.html import HtmlElement

from .document import document_base, join_url, parse_html

#: Never useful to a reader or a model.
DROP_TAGS = frozenset({"script", "style", "noscript", "svg", "iframe", "button", "template"})
#: The controls of a form that are left out when the form itself is kept.
_CONTROL_TAGS = ("select", "textarea", "datalist")
#: Tags that start a paragraph of their own.
_BLOCK_TAGS = frozenset(
    {"p", "div", "section", "article", "main", "body", "header", "footer", "nav", "aside", "address"}
    | {"figure", "figcaption", "details", "summary", "form", "fieldset", "legend", "hgroup", "center", "li"}
)
#: Always boilerplate when only the main content is wanted.
BOILERPLATE_TAGS = frozenset({"nav", "aside"})
#: Boilerplate only at page level: inside an article, <header> holds the article title.
PAGE_LEVEL_ONLY_TAGS = frozenset({"header", "footer"})
SECTIONING_TAGS = frozenset({"article", "section", "main"})
#: Words in a class or id that usually mark boilerplate
BOILERPLATE_WORDS = frozenset(
    {"cookie", "cookies", "banner", "newsletter", "sidebar", "advert", "advertisement"}
    | {"popup", "modal", "breadcrumb", "breadcrumbs"}
)
#: Words that make a name describe the layout: "has-sidebar" is not a sidebar
_LAYOUT_WORDS = frozenset({"has", "with", "no"})
_WORDS = re.compile(r"[a-z0-9]+")

_MAIN_QUERIES = ("main", "article", "[role=main]", "#content", ".content")


def _is_boilerplate(el: HtmlElement) -> bool:
    """Whether a class or the id of ``el`` names it as boilerplate."""
    for name in f"{el.get('class', '')} {el.get('id', '')}".lower().split():
        words = set(_WORDS.findall(name))
        if words & BOILERPLATE_WORDS and not words & _LAYOUT_WORDS:
            return True
    return False


def main_content(root: HtmlElement) -> HtmlElement:
    """The element that most likely holds the page's real content."""
    for query in _MAIN_QUERIES:
        hits = root.cssselect(query)
        if len(hits) == 1:  # several articles are a listing: keep them
            return hits[0]
    body = root.find(".//body")
    return body if body is not None else root


def clean(root: HtmlElement, only_main: bool = True) -> None:
    """Remove comments, scripts and (with ``only_main``) boilerplate, in place."""
    for el in list(root.iter()):
        if not isinstance(el.tag, str):  # comments, processing instructions
            if el.getparent() is not None:
                el.drop_tree()
            continue
        drop = (
            el.tag in DROP_TAGS
            or (only_main and el.tag in BOILERPLATE_TAGS)
            or (
                only_main
                and el.tag in PAGE_LEVEL_ONLY_TAGS
                and not any(a.tag in SECTIONING_TAGS for a in el.iterancestors())
            )
            or (only_main and _is_boilerplate(el))
        )
        # drop_tree keeps the tail text; never drop the content root itself.
        if drop and el is not root and el.getparent() is not None:
            el.drop_tree()
    _clean_forms(root)


def _text_length(el: HtmlElement) -> int:
    return sum(len(t.strip()) for t in el.itertext())


def _clean_forms(root: HtmlElement) -> None:
    """Remove search boxes, comment forms and the like, but keep a form that holds the page.

    ASP.NET Web Forms wraps every page in one ``<form>``. A form with at least half of
    the text is taken for such a wrapper, and loses only its controls.
    """
    forms = list(root.iter("form"))
    if not forms:
        return
    total = _text_length(root)
    for form in forms:
        if form is not root and _text_length(form) * 2 < total:
            form.drop_tree()
        else:
            for control in list(form.iter(*_CONTROL_TAGS)):
                control.drop_tree()


def to_markdown(html: str, base_url: str = "", only_main: bool = True) -> str:
    """Convert HTML to Markdown.

    ``base_url`` (the page's URL) makes relative links and images absolute; a
    ``<base href>`` in the page takes precedence, as in a browser.
    """
    root = parse_html(html)
    base = document_base(root, base_url)  # before clean(): <base> sits in <head>
    content = main_content(root) if only_main else root
    clean(content, only_main=only_main)
    return _tidy(_render(content, base)).strip() + "\n"


_HEADING_TAGS = ("h1", "h2", "h3", "h4", "h5", "h6")
_LIST_ITEM = re.compile(r"^ *(?:-|\d+\.) ")
#: Backticks further on make it a code span, which may start a line too.
_FENCE = re.compile(r"^(`{3,})[^`]*$")
_BACKTICKS = re.compile(r"`+")


def _fence_for(text: str) -> str:
    """A run of backticks longer than any in ``text``, so the text cannot close it."""
    longest = max((len(m) for m in _BACKTICKS.findall(text)), default=0)
    return "`" * (longest + 1)


def _tidy(md: str) -> str:
    """Drop indentation that came from the HTML source, and blank lines after the first.

    Four leading spaces would turn a paragraph into a Markdown code block. Nested
    list items keep their indentation, and fenced code is left as it is.
    """
    out: list[str] = []
    fence = ""  # the fence of the code block we are in, if any
    for line in md.split("\n"):
        stripped = line.strip()
        match = _FENCE.match(stripped)
        if not fence:
            if match:
                fence = match.group(1)
            else:
                line = line.rstrip() if _LIST_ITEM.match(line) else line.strip()
                if not line and out and not out[-1]:
                    continue
        # Only a line of backticks alone, at least as long as the opening one, closes it.
        elif match and stripped == "`" * len(stripped) and len(stripped) >= len(fence):
            fence = ""
        out.append(line)
    return "\n".join(out)


def _inner(el: HtmlElement, base: str, list_depth: int) -> str:
    parts = [el.text or ""]
    for child in el:
        if isinstance(child.tag, str):
            parts.append(_render(child, base, list_depth))
        parts.append(child.tail or "")
    return "".join(parts)


def _lift_blocks(li: HtmlElement) -> list[HtmlElement]:
    """Take the lists and code blocks out of a list item, those inside a ``<div>`` included."""
    lifted: list[HtmlElement] = []
    stack = list(reversed(li))
    while stack:
        el = stack.pop()
        if el.tag in ("ul", "ol", "pre"):
            lifted.append(el)
        elif el.tag == "span" or el.tag in _BLOCK_TAGS:
            stack.extend(reversed(el))
    for el in lifted:
        el.tail = " " + (el.tail or "")  # keeps the text before and after it apart
        el.drop_tree()
    return lifted


def _render_list(el: HtmlElement, tag: str, base: str, list_depth: int) -> str:
    try:
        first = int(el.get("start", "1"))
    except ValueError:
        first = 1
    lines: list[str] = []
    indent = "  " * list_depth
    n = first

    def add(text: str, blocks: Iterable[HtmlElement] = ()) -> None:
        nonlocal n
        bullet = f"{n}." if tag == "ol" else "-"
        n += 1
        lines.append(f"{indent}{bullet} {' '.join(text.split())}".rstrip())
        for block in blocks:
            if block.tag == "pre":  # its line breaks matter
                margin = indent + " " * (len(bullet) + 1)
                code = _render(block, base).strip("\n")
                lines.append("\n".join(margin + line for line in code.split("\n")))
            else:
                lines.append(_render(block, base, list_depth + 1).strip("\n"))

    if (el.text or "").strip():
        add(el.text or "")
    for item in el:
        tail = item.tail or ""
        if item.tag in ("ul", "ol"):  # invalid but common: a nested list next to the items
            lines.append(_render(item, base, list_depth + 1).strip("\n"))
        elif isinstance(item.tag, str):
            blocks = _lift_blocks(item)
            text = _inner(item, base, list_depth) if item.tag == "li" else _render(item, base, list_depth)
            if item.tag == "li" or blocks or text.strip():  # anything but an <li> is invalid, yet content
                add(text, blocks)
        if tail.strip():
            add(tail)
    return "\n\n" + "\n".join(lines) + "\n\n"


def _render_table(el: HtmlElement, base: str) -> str:
    # A "|" inside a cell would end the cell early.
    rows = [
        [
            " ".join(_inner(c, base, 0).split()).replace("|", "\\|")
            for c in tr
            if getattr(c, "tag", "") in ("td", "th")
        ]
        # Only this table's rows: those of a table nested in a cell are part of that cell.
        for tr in el.xpath("./tr | ./thead/tr | ./tbody/tr | ./tfoot/tr")
    ]
    rows = [r for r in rows if r]
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    out = ["| " + " | ".join(rows[0]) + " |", "|" + " --- |" * width]
    out += ["| " + " | ".join(r) + " |" for r in rows[1:]]
    return "\n\n" + "\n".join(out) + "\n\n"


def _around(text: str, rendered: str) -> str:
    """``rendered`` with a space before and after it if ``text`` had one there.

    Markers must sit against the words (``**word **`` is not bold), but dropping the
    spaces would join the words on either side.
    """
    lead = " " if text[:1].isspace() else ""
    trail = " " if text[-1:].isspace() else ""
    return f"{lead}{rendered}{trail}"


def _wrap(marker: str, text: str) -> str:
    core = text.strip()
    return _around(text, f"{marker}{core}{marker}") if core else text


def _code_span(text: str) -> str:
    if not text.strip():
        return text
    ticks = _fence_for(text)  # one backtick more than the longest run inside
    # A space keeps a backtick at the edge of the code from joining the delimiter.
    pad = " " if text[:1] == "`" or text[-1:] == "`" else ""
    return f"{ticks}{pad}{text}{pad}{ticks}"


def _code_text(el: HtmlElement) -> str:
    """The text of a code element: Markdown inside code would be shown as it is written."""
    for br in el.iter("br"):
        br.tail = "\n" + (br.tail or "")
    return str(el.text_content())


def _render_definitions(el: HtmlElement, base: str, list_depth: int) -> str:
    """A ``<dl>``: each term on a line, and each of its definitions on the next after a colon."""
    for group in [el, *el.iterchildren("div")]:  # a <div> may group a term with its definitions
        # The line breaks of the source would come between a term and its definition.
        if not (group.text or "").strip():
            group.text = None
        for child in group:
            if not (child.tail or "").strip():
                child.tail = None
    return f"\n\n{_inner(el, base, list_depth).strip()}\n\n"


def _balanced(text: str, opening: str, closing: str) -> bool:
    depth = 0
    for char in text:
        depth += (char == opening) - (char == closing)
        if depth < 0:
            return False
    return depth == 0


def _link(text: str, url: str) -> str:
    """``[text](url)``, with what would end either part early escaped."""
    if not _balanced(text, "[", "]"):
        text = text.replace("[", "\\[").replace("]", "\\]")
    url = re.sub(r"\s", "%20", url).replace("<", "%3C").replace(">", "%3E")
    if not _balanced(url, "(", ")"):
        url = url.replace("(", "%28").replace(")", "%29")
    return f"[{text}]({url})"


def _heading_level(link: HtmlElement, text: str) -> int:
    """The level of the heading that is all there is in ``link``, else 0.

    Headings inside a link are written without their ``#``, which mean nothing there.
    """
    level = 0
    for heading in list(link.iter(*_HEADING_TAGS)):
        if " ".join(heading.text_content().split()) == text:
            level = int(heading.tag[1])
        heading.tag = "div"
    return level


def _render(el: HtmlElement, base: str, list_depth: int = 0) -> str:
    tag = el.tag.lower() if isinstance(el.tag, str) else ""
    if tag in _HEADING_TAGS:
        return f"\n\n{'#' * int(tag[1])} {' '.join(_inner(el, base, list_depth).split())}\n\n"
    if tag in _BLOCK_TAGS:
        return f"\n\n{_inner(el, base, list_depth).strip()}\n\n"
    if tag == "hr":
        return "\n\n"
    if tag == "dl":
        return _render_definitions(el, base, list_depth)
    if tag == "dt":
        return f"\n\n{' '.join(_inner(el, base, list_depth).split())}\n"
    if tag == "dd":
        body = _inner(el, base, list_depth).strip()
        return f"\n\n{body}\n\n" if "\n" in body else f": {body}\n"
    if tag == "br":
        return "  \n"
    # Empty ones (icon fonts use <i class="fa-...">) must not leave "**" or "``" behind.
    if tag in {"strong", "b"}:
        return _wrap("**", _inner(el, base, list_depth))
    if tag in {"em", "i"}:
        return _wrap("*", _inner(el, base, list_depth))
    if tag == "code":
        return _code_span(_code_text(el))
    if tag == "pre":
        code = _code_text(el).rstrip()
        fence = "`" * max(3, len(_fence_for(code)))
        return f"\n\n{fence}\n{code}\n{fence}\n\n"
    if tag == "a":
        level = _heading_level(el, " ".join(el.text_content().split()))
        inner = _inner(el, base, list_depth)
        text = " ".join(inner.split())
        href = el.get("href", "").strip()
        if not text:
            return text
        # A malformed link stays plain text.
        url = join_url(base, href) if href and not href.lower().startswith("javascript:") else None
        link = _link(text, url) if url is not None else text
        return f"\n\n{'#' * level} {link}\n\n" if level else _around(inner, link)
    if tag == "img":
        src, alt = el.get("src", "").strip(), " ".join(el.get("alt", "").split())
        if not src or src.startswith("data:"):  # inline images can be megabytes of base64
            return alt
        url = join_url(base, src)
        return "!" + _link(alt, url) if url is not None else alt
    if tag in {"ul", "ol"}:
        return _render_list(el, tag, base, list_depth)
    if tag == "table":
        return _render_table(el, base)
    if tag == "blockquote":
        # _tidy strips indentation from the HTML source ("> " + 4 spaces would be a code
        # block) but keeps that of code and nested lists.
        body = _tidy(_inner(el, base, list_depth)).strip()
        return "\n\n" + "\n".join(("> " + line).rstrip() for line in body.splitlines()) + "\n\n"
    return _inner(el, base, list_depth)
