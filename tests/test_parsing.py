"""HTML parsing: lxml wrapper, adaptive selectors, Markdown and structured data."""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from cssselect import ExpressionError

from otakrawl.parsing import AdaptiveStore, Selector, find_types, parse_html, structured_data, to_markdown
from otakrawl.parsing.adaptive import flush_dirty_stores, similarity


@pytest.mark.parametrize(
    "doc",
    ["<!-- only a comment -->", "", "   ", "<?xml version='1.0' encoding='utf-8'?><html><p>x</p></html>"],
)
def test_parse_html_accepts_odd_documents(doc: str) -> None:
    parse_html(doc)


def test_css_and_xpath() -> None:
    sel = Selector('<ul><li class="t">Frieren</li><li class="t">Dungeon Meshi</li></ul>')
    assert sel.css("li.t").getall() == ["Frieren", "Dungeon Meshi"]
    assert sel.xpath("//li[2]").get() == "Dungeon Meshi"


def test_json_ld_with_type_parameters_and_raw_newline() -> None:
    data = structured_data(
        '<script type="application/ld+json; charset=utf-8">{"@type": "TVSeries", "name": "A\nB"}</script>'
    )
    assert data["json_ld"] == [{"@type": "TVSeries", "name": "A\nB"}]


def test_markdown_drops_empty_emphasis() -> None:
    md = to_markdown('<p>Rated <i class="fa fa-star"></i> 5 <b> </b><b>bold</b> <code></code></p>')
    assert "**bold**" in md
    assert "**" not in md.replace("**bold**", "") and "``" not in md


def test_markdown_escapes_pipes_in_tables() -> None:
    md = to_markdown("<table><tr><th>a</th><th>b</th></tr><tr><td>x | y</td><td>z</td></tr></table>")
    assert "x \\| y" in md


def test_markdown_links_are_absolute() -> None:
    md = to_markdown('<main><p><a href="/anime/1">Frieren</a></p></main>', "https://site.example/list")
    assert "(https://site.example/anime/1)" in md


@pytest.fixture
def store(tmp_path: Path) -> Iterator[Path]:
    Selector.store = AdaptiveStore(tmp_path / "store.json")
    yield tmp_path / "store.json"
    Selector.store = None


def test_auto_save_next_to_a_comment(store: Path) -> None:
    page = '<div><!-- note --><span class="price">5</span><p>x</p></div>'
    assert Selector(page, url="https://shop.example").css(".price", auto_save=True).get() == "5"
    saved = json.loads(store.read_text("utf-8"))
    assert saved["shop.example"][".price"]["siblings"] == ["span", "p"]


def test_adaptive_selector_survives_a_rename(store: Path) -> None:
    before = '<div class="card"><h2 class="title">Frieren</h2><span class="score">9.3</span></div>'
    Selector(before, url="https://site.example").css(".score", auto_save=True)
    after = '<div class="card"><h2 class="title">Frieren</h2><span class="rating-v2">9.3</span></div>'
    assert Selector(after, url="https://site.example").css(".score", adaptive=True).get() == "9.3"


def test_store_that_is_not_an_object_loads_empty(tmp_path: Path) -> None:
    (tmp_path / "bad.json").write_text("[1, 2]", "utf-8")
    assert AdaptiveStore(tmp_path / "bad.json").data == {}


def test_store_defers_writes_inside_an_event_loop(tmp_path: Path) -> None:
    path = tmp_path / "store.json"
    store = AdaptiveStore(path)

    async def crawl() -> bool:
        Selector('<p class="a">x</p>', url="https://s.example", store=store).css(".a", auto_save=True)
        written_during = path.exists()
        await flush_dirty_stores()
        return written_during

    assert asyncio.run(crawl()) is False
    assert ".a" in json.loads(path.read_text("utf-8"))["s.example"]


def test_child_selectors_share_their_store(tmp_path: Path) -> None:
    store = AdaptiveStore(tmp_path / "own.json")
    root = Selector('<div><p class="a">x</p></div>', url="https://s.example", store=store)
    root.css("div")[0].css(".a", auto_save=True)
    assert store.load("s.example", ".a") is not None
    assert Selector.store is None  # the process-wide store was never touched


def test_pruned_adaptive_search_finds_the_brute_force_best(store: Path) -> None:
    cards = "".join(
        f'<div class="card c{i}"><h2>Title {i}</h2><span class="meta">{i * 7} eps</span></div>'
        for i in range(60)
    )
    Selector(f"<main>{cards}</main>", url="https://s.example").css(".c42 .meta", auto_save=True)
    renamed = cards.replace('class="meta"', 'class="info-v2"')
    sel = Selector(f"<main>{renamed}</main>", url="https://s.example")
    found = sel.css(".c42 .meta", adaptive=True)

    fp = Selector.store.load("s.example", ".c42 .meta") if Selector.store else None
    assert fp is not None
    brute = max(sel.root.iter(), key=lambda e: similarity(fp, e))
    assert found.get() == "294 eps" == " ".join(brute.text_content().split())


def test_markdown_renders_lists_tables_and_inline_markup() -> None:
    html = """<body><article>
      <h2>Season <em>2</em></h2>
      <p>Read <a href="/a">this</a>, <a href="javascript:void(0)">not this</a>
         and <strong>bold</strong>, <b></b><i class="fa-x"></i><code>x = 1</code>.<br>Next line</p>
      <ol start="3"><li>three<ul><li>nested</li></ul></li><li>four</li></ol>
      <table><tr><th>Title</th><th>Score</th></tr><tr><td>A | B</td></tr></table>
      <blockquote>Quoted
      text</blockquote>
      <pre>  keep
    indent</pre>
      <img src="/cover.jpg" alt="Cover"><img src="data:image/png;base64,AAAA" alt="inline">
    </article></body>"""
    md = to_markdown(html, base_url="https://site.example/post/")
    assert "## Season *2*" in md
    assert "[this](https://site.example/a)" in md and "not this" in md and "javascript" not in md
    assert "**bold**" in md and "****" not in md and "`x = 1`" in md
    assert "3. three\n  - nested\n4. four" in md
    assert "| Title | Score |\n| --- | --- |\n| A \\| B |  |" in md
    assert "> Quoted\n> text" in md
    assert "```\n  keep\n    indent\n```" in md
    assert "![Cover](https://site.example/cover.jpg)" in md and "inline" in md and "base64" not in md


def test_markdown_drops_boilerplate_only_when_asked() -> None:
    html = """<body><header>Site</header><div class="cookie-banner">Accept</div>
      <p>Story</p><aside>Links</aside><footer>(c)</footer><script>x()</script><!-- note --></body>"""
    main = to_markdown(html)
    assert "Story" in main and not any(w in main for w in ("Site", "Accept", "Links", "(c)", "x()"))
    whole = to_markdown(html, only_main=False)
    assert all(w in whole for w in ("Site", "Accept", "Links", "(c)")) and "x()" not in whole


# --- <base href> ----------------------------------------------------------------------------

_BASED = """<html><head><base href="/docs/v2/"></head>
<body><main><p><a href="intro">Intro</a> <a href="/top">Top</a>
<img src="logo.png" alt="logo"></p></main></body></html>"""


def test_links_resolve_against_base_href() -> None:
    sel = Selector(_BASED, url="https://site.example/page")
    assert sel.base_url == "https://site.example/docs/v2/"
    assert sel.links() == ["https://site.example/docs/v2/intro", "https://site.example/top"]
    # A nested selector still sees the document's <base>.
    assert sel.css("main")[0].links()[0] == "https://site.example/docs/v2/intro"


def test_markdown_resolves_against_base_href() -> None:
    md = to_markdown(_BASED, base_url="https://site.example/page")
    assert "[Intro](https://site.example/docs/v2/intro)" in md
    assert "(https://site.example/docs/v2/logo.png)" in md


@pytest.mark.parametrize(
    "head", ["", '<base target="_blank">', '<base href="javascript:alert(1)">', '<base href="  ">']
)
def test_without_a_usable_base_links_resolve_against_the_page(head: str) -> None:
    html = f"<html><head>{head}</head><body><a href='intro'>x</a></body></html>"
    assert Selector(html, url="https://site.example/a/page").links() == ["https://site.example/a/intro"]


def test_response_follow_uses_base_href_for_html_only() -> None:
    from otakrawl.core import Request, Response

    def response(body: str, ctype: str) -> Response:
        url = "https://site.example/a/page"
        return Response(url, 200, {"Content-Type": ctype}, body.encode(), Request(url))

    html = response(_BASED, "text/html")
    assert html.follow("intro").url == "https://site.example/docs/v2/intro"
    assert html.follow("https://other.example/x").url == "https://other.example/x"
    api = response('{"next": "intro"}', "application/json")
    assert api.follow("intro").url == "https://site.example/a/intro"


# --- malformed links ------------------------------------------------------------------------

_BAD = "http://[oops/"  # urljoin / urlsplit raise ValueError("Invalid IPv6 URL")


def test_links_skip_a_malformed_href() -> None:
    html = f'<a href="{_BAD}">bad</a><a href="/ok">ok</a>'
    assert Selector(html, url="https://site.example/").links() == ["https://site.example/ok"]


def test_markdown_renders_a_malformed_link_as_plain_text() -> None:
    html = f'<main><p><a href="{_BAD}">bad</a> <img src="{_BAD}" alt="pic"> <a href="/ok">ok</a></p></main>'
    md = to_markdown(html, "https://site.example/")
    assert "bad pic [ok](https://site.example/ok)" in md and "oops" not in md


def test_a_malformed_base_href_is_ignored() -> None:
    html = f"<html><head><base href='{_BAD}'></head><body><a href='intro'>x</a></body></html>"
    sel = Selector(html, url="https://site.example/a/page")
    assert sel.links() == ["https://site.example/a/intro"]
    assert "(https://site.example/a/intro)" in to_markdown(html, "https://site.example/a/page")


# --- adaptive store writes ------------------------------------------------------------------


def test_store_serializes_on_the_loop_while_saves_continue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The worker thread only writes text: it never reads the dict the loop is changing."""
    path = tmp_path / "store.json"
    store = AdaptiveStore(path)
    dumped_in: list[threading.Thread] = []
    real_dumps = json.dumps

    def spy(*args: object, **kwargs: object) -> str:
        dumped_in.append(threading.current_thread())
        return real_dumps(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(json, "dumps", spy)

    async def crawl() -> None:
        async def engine(n: int) -> None:  # several engines sharing the store, as lookup() runs them
            for i in range(20):
                store.save(f"s{n}.example", f".a{i}", {"tag": "p", "n": i})
                await store.aflush()

        await asyncio.gather(*(engine(n) for n in range(4)))
        await flush_dirty_stores()

    asyncio.run(crawl())
    assert dumped_in and all(t is threading.main_thread() for t in dumped_in)
    saved = json.loads(path.read_text("utf-8"))
    assert all(len(saved[f"s{n}.example"]) == 20 for n in range(4))
    assert list(tmp_path.iterdir()) == [path]  # no temp files left behind


def test_an_older_snapshot_never_replaces_a_newer_one(tmp_path: Path) -> None:
    store = AdaptiveStore(tmp_path / "store.json")
    store._write(2, '{"new": {}}')
    store._write(1, '{"old": {}}')  # a slower writer finishing last
    assert json.loads((tmp_path / "store.json").read_text("utf-8")) == {"new": {}}


def _page(body: str) -> str:
    return f"<!doctype html><html><head><title>t</title></head><body>{body}</body></html>"


@pytest.mark.parametrize("name", ["page has-sidebar", "layout-with-sidebar", "multimodal-intro"])
def test_markdown_keeps_content_whose_class_only_resembles_boilerplate(name: str) -> None:
    assert to_markdown(_page(f'<div class="{name}"><p>Real</p></div>')) == "Real\n"


@pytest.mark.parametrize("name", ["cookie-banner", "site_sidebar", "modal"])
def test_markdown_still_drops_boilerplate(name: str) -> None:
    assert to_markdown(_page(f'<p>Real</p><div class="{name}">junk</div>')) == "Real\n"


def test_markdown_keeps_every_article_of_a_listing() -> None:
    md = to_markdown(_page("<article><p>one</p></article><article><p>two</p></article>"))
    assert md == "one\n\ntwo\n"


def test_markdown_keeps_links_in_tables() -> None:
    md = to_markdown('<table><tr><td><a href="/x">x</a></td></tr></table>', "https://e.example/")
    assert "| [x](https://e.example/x) |" in md


def test_markdown_keeps_line_breaks_of_code_in_lists() -> None:
    md = to_markdown("<ul><li>run<pre>a\n  b</pre></li></ul>")
    assert md == "- run\n  ```\n  a\n    b\n  ```\n"


# --- selector values, text and chaining ------------------------------------------------------


def test_xpath_returns_attributes_text_and_computed_values() -> None:
    sel = Selector('<p>one <b>x</b> two</p><p>three</p><a href="/a">A</a><a href="/b">B</a><!-- note -->')
    assert sel.xpath("//a/@href").getall() == ["/a", "/b"]
    assert sel.xpath("//p/text()").getall() == ["one", "two", "three"]
    assert sel.xpath("count(//p)").get() == "2"
    assert sel.xpath("count(//p) > 5").get() == "false"
    assert sel.xpath("string(//b)").get() == "x"
    assert sel.xpath("//comment()").get() == "note"
    assert sel.xpath("//a/@title").get() is None


def test_css_text_and_attr_pseudo_elements() -> None:
    sel = Selector('<h1>T</h1><p>one <b>x</b> two</p><a href="/a" data-id="7">A</a><a>B</a>')
    assert sel.css("p::text").getall() == ["one", "two"]
    assert sel.css("a::attr(href)").getall() == ["/a"]
    assert sel.css("a::attr('data-ID')").get() == "7"
    assert sel.css("a::attr(href), h1::text, b").getall() == ["T", "x", "/a"]  # page order
    assert sel.css("a").css("::attr(href)").get() == "/a"


@pytest.mark.parametrize("query", ["p::first-line", "p::nope(x)", "a::attr()", "a::attr(a b)"])
def test_css_refuses_other_pseudo_elements(query: str) -> None:
    with pytest.raises(ExpressionError, match="::"):
        Selector("<p>x</p>").css(query)


def test_a_value_has_no_attributes_or_children() -> None:
    value = Selector('<a href=" /a  b ">A<b>c</b></a>', url="https://s.example").css("a::attr(href)")[0]
    assert (value.text, value.html, value.attrib) == ("/a b", " /a  b ", {})
    assert value.css("b") == value.xpath("//b") == value.find_similar() == value.links() == []
    assert value.base_url == "https://s.example"
    assert "/a b" in repr(value)


def test_pseudo_elements_work_with_adaptive_selection(store: Path) -> None:
    before = '<div><h2 class="title">Frieren</h2><a class="more" href="/1">More</a></div>'
    Selector(before, url="https://s.example").css("a.more::attr(href)", auto_save=True)
    after = '<div><h2 class="title">Frieren</h2><a class="next-v2" href="/2">More</a></div>'
    sel = Selector(after, url="https://s.example")
    assert sel.css("a.more::attr(href)").getall() == []
    assert sel.css("a.more::attr(href)", adaptive=True).getall() == ["/2"]


def test_auto_save_refuses_an_xpath_that_selects_no_element(store: Path) -> None:
    sel = Selector('<a class="x" href="/a">A</a>', url="https://s.example")
    with pytest.raises(ValueError, match="selects elements"):
        sel.xpath("//a/@href", auto_save=True)
    assert sel.xpath("//a", auto_save=True).get() == "A"
    renamed = Selector('<a class="x" href="/a">A</a>', url="https://s.example")
    assert renamed.xpath("//a[@id]", identifier="//a", adaptive=True).get() == "A"


def test_text_separates_lines_and_blocks_but_not_inline_markup() -> None:
    html = "<div><p>one<br>two</p><p>th<b>re</b>e</p><ul><li>a</li><li>b</li></ul></div>"
    assert Selector(html).text == "one two three a b"
    assert Selector("<table><tr><td>1</td><td>2</td></tr></table>").css("tr").get() == "1 2"


def test_text_leaves_out_nested_code() -> None:
    sel = Selector("<div>a<script>var s</script>b<style>.q{}</style><!-- c -->d</div>")
    assert sel.text == "abd"
    assert sel.css("script").get() == "var s"


def test_html_leaves_out_the_text_after_the_element() -> None:
    assert Selector("<p><b>x</b>tail</p>").css("b")[0].html == "<b>x</b>"


def test_chained_queries_return_each_node_once() -> None:
    sel = Selector('<div class="a"><div class="a"><p title="t">x</p><p title="t">x</p></div></div>')
    outer = sel.css(".a")
    assert len(outer) == 2
    assert outer.css("p").getall() == outer.xpath(".//p").getall() == ["x", "x"]  # equal, not the same
    assert outer.css("p::text").getall() == ["x", "x"]
    assert outer.xpath(".//p/@title").getall() == ["t", "t"]
    assert outer.xpath("count(.//p)").getall() == ["2", "2"]  # one per element


def test_markdown_keeps_the_spaces_around_inline_markup() -> None:
    md = to_markdown(
        "<p>Hello<b> world</b> and <em>x </em>y, <a href='/l'>a link </a>end</p>", "http://e.com/"
    )
    assert md == "Hello **world** and *x* y, [a link](http://e.com/l) end\n"


def test_markdown_nested_table_rows_stay_in_their_cell() -> None:
    html = "<table><tr><td>outer<table><tr><td>inner</td></tr></table></td></tr><tr><td>2</td></tr></table>"
    rows = [line for line in to_markdown(html).splitlines() if line.startswith("|")]
    assert len(rows) == 3 and rows[2] == "| 2 |"  # header, separator, the outer table's second row


def test_markdown_code_with_backticks_and_in_quotes() -> None:
    assert to_markdown("<p><code>a`b</code></p>") == "``a`b``\n"
    fenced = to_markdown("<pre>x\n```js\ny</pre><p>after</p>")
    assert fenced == "````\nx\n```js\ny\n````\n\nafter\n"
    quoted = to_markdown("<blockquote><pre>def f():\n    return 1</pre></blockquote>")
    assert quoted == "> ```\n> def f():\n>     return 1\n> ```\n"


def test_markdown_code_spans_hold_no_markup() -> None:
    html = '<p><code>get(<em>key</em>) -> <a href="/str">str</a></code></p>'
    assert to_markdown(html, "https://x.example/") == "`get(key) -> str`\n"


def test_markdown_a_code_span_does_not_open_a_code_block() -> None:
    html = "<div><p><code>a``b</code> text</p>\n\n\n    after</div>"
    assert to_markdown(html) == "```a``b``` text\n\nafter\n"


def test_json_ld_inside_a_cdata_comment() -> None:
    for wrapped in ('//<![CDATA[\n{"@type":"X"}\n//]]>', '/*<![CDATA[*/{"@type":"X"}/*]]>*/'):
        html = f'<script type="application/ld+json">{wrapped}</script>'
        assert structured_data(html)["json_ld"] == [{"@type": "X"}]


def test_dirty_store_is_flushed_after_its_last_reference_is_gone(tmp_path: Path) -> None:
    import gc

    path = tmp_path / "store.json"

    async def crawl() -> None:
        html = "<div><span class='price'>1</span></div>"
        Selector(html, url="https://shop.example/", store=AdaptiveStore(path)).css(".price", auto_save=True)
        gc.collect()
        await flush_dirty_stores()

    asyncio.run(crawl())
    assert path.exists()


# --- odd documents ---------------------------------------------------------------------------


def test_parse_html_replaces_lone_surrogates() -> None:
    assert Selector("<p>a" + chr(0xD83D) + "b</p>").text == "a" + chr(0xFFFD) + "b"


@pytest.mark.parametrize("tag", ["div", "b", "blockquote", "ul><li", "dl><dd", "table><tr><td"])
def test_deeply_nested_html_keeps_all_its_content(tag: str) -> None:
    html = f"<p>before</p>{f'<{tag}>' * 3000}deep <a href='/x'>link</a><p>after</p>"
    page = Selector(html, url="https://x.example/")
    assert page.text.split() == ["before", "deep", "link", "after"]
    assert page.links() == ["https://x.example/x"]
    md = to_markdown(html, "https://x.example/")
    assert all(word in md for word in ("before", "deep", "[link](https://x.example/x)", "after"))


@pytest.mark.parametrize("wrappers", range(4))
def test_deeply_nested_tables_keep_their_content_wherever_the_limit_falls(wrappers: int) -> None:
    tables = "<table><tbody><tr><td>" * 200
    md = to_markdown(
        f"<html><body>{'<div>' * wrappers}{tables}deep <a href='/x'>link</a>", "https://x.example/"
    )
    assert "deep [link](https://x.example/x)" in md


def test_deeply_nested_html_keeps_what_follows_the_end_of_the_document() -> None:
    page = Selector(f"<html><body>{'<div>' * 3000}deep</body></html><p>after</p>")
    assert page.text.split() == ["deep", "after"]


def test_deep_nesting_keeps_the_order_of_text_and_tails() -> None:
    body = "x"
    for n in range(400):
        body = f"<i>a{n} {body} <!-- c -->b{n}</i> t{n} "
    expected = [f"a{n}" for n in reversed(range(400))] + ["x"]
    for n in range(400):
        expected += [f"b{n}", f"t{n}"]
    assert Selector(f"<div>{body}</div>").text.split() == expected


def test_json_ld_nested_absurdly_deep_is_skipped() -> None:
    deep = '<script type="application/ld+json">' + "[" * 100_000 + "</script>"
    data = structured_data(deep + '<script type="application/ld+json">{"name": "ok"}</script>')
    assert data["json_ld"] == [{"name": "ok"}]


def test_find_types_reads_types_written_in_full() -> None:
    objects: list[dict[str, Any]] = [
        {"@type": "http://schema.org/TVSeries"},
        {"@type": ["schema:Movie"]},
        {"@type": "Book"},
    ]
    assert find_types(objects, "TVSeries", "Movie") == objects[:2]


# --- Markdown layout ---------------------------------------------------------------------------


def test_markdown_keeps_a_page_wrapped_in_a_form() -> None:
    search = '<form><input name="q"><label>Search</label></form>'
    page = "<h1>Title</h1><p>All the content of the page.</p><select><option>EUR</option></select>"
    assert to_markdown(f"<body><form id='aspnetForm'>{page}</form></body>") == (
        "# Title\n\nAll the content of the page.\n"
    )
    assert "Search" not in to_markdown(f"<body>{search}<p>All the content of the page.</p></body>")


@pytest.mark.parametrize(
    ("html", "markdown"),
    [
        (
            "<dl>\n <dt>Episodes</dt>\n <dd>28</dd>\n <dt>Studio</dt> <dd>Madhouse</dd></dl>",
            "Episodes\n: 28\n\nStudio\n: Madhouse",
        ),
        ("<dl><div><dt>A</dt> <dd>1</dd></div><div><dt>B</dt><dd>2</dd></div></dl>", "A\n: 1\n\nB\n: 2"),
        ("<figure>pic<figcaption>Caption</figcaption></figure>text", "pic\n\nCaption\n\ntext"),
        ("<details><summary>More</summary>Body</details>", "More\n\nBody"),
        ("<ul><li><div>A<ul><li>b</li><li>c</li></ul>z</div></li></ul>", "- A z\n  - b\n  - c"),
        ("<ul><li>a</li><ul><li>b</li></ul><li>c</li></ul>", "- a\n  - b\n- c"),
        ("<ul>x<!-- y --><li>a</li><a href='/b'>b</a><br></ul>", "- x\n- a\n- [b](https://x.example/b)"),
        ("<pre>a<br>b\n\n\n\nc</pre>", "~~~\na\nb\n\n\n\nc\n~~~".replace("~", chr(96))),
        ('<a href="/my file.pdf">f</a>', "[f](https://x.example/my%20file.pdf)"),
        ('<a href="/a_(b)">f</a>', "[f](https://x.example/a_(b))"),
        ('<a href="/a)b">f]</a>', "[f\\]](https://x.example/a%29b)"),
        ('<a href="/x"><h3>Title</h3></a>', "### [Title](https://x.example/x)"),
        ('<a href="/x"><h3>Title</h3><p>Text</p></a>', "[Title Text](https://x.example/x)"),
    ],
)
def test_markdown_layout(html: str, markdown: str) -> None:
    assert to_markdown(f"<body>{html}</body>", "https://x.example/") == markdown + "\n"


def test_an_absurdly_deep_page_does_not_hang() -> None:
    page = Selector("<p>before</p>" + "<div>" * 1_000_000 + "x")
    assert page.css("p").get() == "before"
