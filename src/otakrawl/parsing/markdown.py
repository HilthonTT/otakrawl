from __future__ import annotations

import re

from lxml.html import HtmlElement

from .document import document_base, join_url, parse_html

#: Never useful to a reader or a model.
DROP_TAGS = frozenset({"script", "style", "noscript", "svg", "iframe", "button", "template"})
#: The controls of a form that are left out when the form itself is kept.
_CONTROL_TAGS = ("select", "textarea", "datalist")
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
    md = re.sub(r"\n{3,}", "\n\n", _tidy(_render(content, base))).strip()
    return md + "\n"


_LIST_ITEM = re.compile(r"^ *(?:-|\d+\.) ")
_FENCE = re.compile(r"^(`{3,})")
_BACKTICKS = re.compile(r"`+")


def _fence_for(text: str) -> str:
    """A run of backticks longer than any in ``text``, so the text cannot close it."""
    longest = max((len(m) for m in _BACKTICKS.findall(text)), default=0)
    return "`" * (longest + 1)


def _tidy(md: str) -> str:
    """Drop indentation that came from the HTML source.

    Four leading spaces would turn a paragraph into a Markdown code block. Nested
    list items and fenced code keep their indentation.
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


def _render_list(el: HtmlElement, tag: str, base: str, list_depth: int) -> str:
    try:
        first = int(el.get("start", "1"))
    except ValueError:
        first = 1
    lines: list[str] = []
    items = (c for c in el if getattr(c, "tag", None) == "li")
    for n, li in enumerate(items, start=first):
        bullet = f"{n}." if tag == "ol" else "-"
        inline, nested = [li.text or ""], []
        for child in li:
            if getattr(child, "tag", None) in ("ul", "ol"):
                nested.append(_render(child, base, list_depth + 1).strip("\n"))
            elif getattr(child, "tag", None) == "pre":  # its line breaks matter
                indent = "  " * list_depth + " " * (len(bullet) + 1)
                block = _render(child, base).strip("\n")
                nested.append("\n".join(indent + line for line in block.split("\n")))
            elif isinstance(child.tag, str):
                inline.append(_render(child, base, list_depth))
            inline.append(child.tail or "")
        lines.append(f"{'  ' * list_depth}{bullet} {' '.join(''.join(inline).split())}")
        lines.extend(nested)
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


def _render(el: HtmlElement, base: str, list_depth: int = 0) -> str:
    tag = el.tag.lower() if isinstance(el.tag, str) else ""
    if tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
        return f"\n\n{'#' * int(tag[1])} {' '.join(_inner(el, base, list_depth).split())}\n\n"
    if tag in {"p", "div", "section", "article", "main", "body", "form"}:
        return f"\n\n{_inner(el, base, list_depth).strip()}\n\n"
    if tag == "br":
        return "  \n"
    # Empty ones (icon fonts use <i class="fa-...">) must not leave "**" or "``" behind.
    if tag in {"strong", "b"}:
        return _wrap("**", _inner(el, base, list_depth))
    if tag in {"em", "i"}:
        return _wrap("*", _inner(el, base, list_depth))
    if tag == "code":
        return _code_span(_inner(el, base, list_depth))
    if tag == "pre":
        code = el.text_content().rstrip()
        fence = "`" * max(3, len(_fence_for(code)))
        return f"\n\n{fence}\n{code}\n{fence}\n\n"
    if tag == "a":
        inner = _inner(el, base, list_depth)
        text = " ".join(inner.split())
        href = el.get("href", "").strip()
        if not text or not href or href.lower().startswith("javascript:"):
            return _around(inner, text) if text else text
        url = join_url(base, href)
        # A malformed link stays plain text.
        return _around(inner, f"[{text}]({url})" if url is not None else text)
    if tag == "img":
        src = el.get("src", "")
        if not src or src.startswith("data:"):  # inline images can be megabytes of base64
            return el.get("alt", "")
        url = join_url(base, src)
        return f"![{el.get('alt', '')}]({url})" if url is not None else el.get("alt", "")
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
