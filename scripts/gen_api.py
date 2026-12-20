"""Generate the API reference pages of the docs site from the docstrings in src/.

Usage: python scripts/gen_api.py [OUT_DIR]   (default: site/docs/api)

Reads the source statically with griffe, so the optional extras (anthropic, playwright) need not be
installed. Each module listed in MODULES becomes one Markdown page.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import griffe

ROOT = Path(__file__).resolve().parent.parent
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "site" / "docs" / "api"
TICK = chr(96)
FENCE = TICK * 3

# (module, page slug, one-line summary for the index)
MODULES = [
    ("otakrawl.core", "core", "Spiders, requests, responses, the scheduler and the engine."),
    ("otakrawl.downloader", "downloader", "Fetchers, and the router that escalates to the browser."),
    (
        "otakrawl.downloader.middlewares",
        "middlewares",
        "Robots.txt, throttling, retries, redirects, headers and the cache.",
    ),
    ("otakrawl.pipelines", "pipelines", "What happens to each item after it is scraped."),
    ("otakrawl.parsing", "parsing", "Selectors, Markdown conversion and structured data."),
    ("otakrawl.mapper", "mapper", "Every URL of a site, from robots.txt, sitemaps and links."),
    ("otakrawl.sources.anime", "anime", "AniList, Jikan, Kitsu and MangaDex spiders, and their records."),
    ("otakrawl.ai", "ai", "Claude-powered extraction and the browser agent."),
]

_ROLE = re.compile(r":(?:py:)?[a-z]+:`~?([^`]+)`")
_DOUBLE = re.compile(r"``(.+?)``")


def rst_to_md(text: str) -> str:
    """Turn the reST markup of the docstrings into Markdown, and keep Vue away from the prose."""
    text = _ROLE.sub(lambda m: TICK + m.group(1).rsplit(".", 1)[-1] + TICK, text)
    text = _DOUBLE.sub(lambda m: TICK + m.group(1) + TICK, text)
    out: list[str] = []
    fenced = False
    for line in text.splitlines():
        if line.lstrip().startswith(FENCE):
            fenced = not fenced
            out.append(line)
            continue
        out.append(line if fenced else _escape_prose(line))
    return "\n".join(out)


def _escape_prose(line: str) -> str:
    parts = line.split(TICK)
    for i in range(0, len(parts), 2):  # even parts are outside inline code
        parts[i] = parts[i].replace("<", "&lt;").replace("{{", "&#123;&#123;")
    return TICK.join(parts)


def one_line(text: str) -> str:
    return " ".join(rst_to_md(text).split()).replace("|", "\\|")


def _annotation(value: object) -> str:
    return "" if value is None else str(value)


def code(text: str) -> str:
    return f"{FENCE}python\n{text}\n{FENCE}"


def signature(obj: griffe.Object) -> str:
    func = obj
    if obj.is_class:
        init = obj.members.get("__init__")
        if init is None or not init.is_function:
            return f"class {obj.name}"
        func = init
    params = []
    for p in func.parameters:
        if p.name in ("self", "cls"):
            continue
        kind = p.kind.name if p.kind else ""
        s = {"var_positional": "*", "var_keyword": "**"}.get(kind, "") + p.name
        ann = _annotation(p.annotation)
        if ann:
            s += f": {ann}"
        if p.default is not None:
            s += f" = {p.default}" if ann else f"={p.default}"
        params.append(s)
    kw = "class " if obj.is_class else ("async def " if "async" in obj.labels else "def ")
    joined = ", ".join(params)
    if len(kw + obj.name + joined) > 88:
        joined = "\n    " + ",\n    ".join(params) + ",\n"
    ret = ""
    if not obj.is_class and func.returns is not None:
        ret = f" -> {_annotation(func.returns)}"
    return f"{kw}{obj.name}({joined}){ret}"


def render_docstring(obj: griffe.Object) -> str:
    if not obj.docstring:
        return ""
    out: list[str] = []
    for section in obj.docstring.parse("google"):
        kind = section.kind.value
        value = section.value
        if kind == "text":
            out.append(rst_to_md(value))
        elif kind in ("parameters", "other parameters", "attributes"):
            titles = {"parameters": "Parameters", "other parameters": "Other parameters"}
            title = titles.get(kind, "Attributes")
            rows = [f"**{title}**\n\n| Name | Type | Description |\n| --- | --- | --- |"]
            for p in value:
                ann = _annotation(p.annotation).replace("|", "\\|")
                typ = TICK + ann + TICK if ann else ""
                rows.append(f"| {TICK}{p.name}{TICK} | {typ} | {one_line(p.description or '')} |")
            out.append("\n".join(rows))
        elif kind in ("returns", "yields", "receives", "raises", "warns"):
            lines = []
            for r in value:
                ann = _annotation(r.annotation)
                lead = f"{TICK}{ann}{TICK}: " if ann else ""
                lines.append(f"- {lead}{one_line(r.description or '')}")
            out.append(f"**{kind.capitalize()}**\n\n" + "\n".join(lines))
        elif kind == "examples":
            blocks = ["**Examples**"]
            for sub_kind, text in value:
                blocks.append(code(text) if sub_kind.value == "examples" else rst_to_md(text))
            out.append("\n\n".join(blocks))
        elif kind == "admonition":
            title = (value.annotation or "note").capitalize()
            out.append(f"::: info {title}\n{rst_to_md(value.description)}\n:::")
    return "\n\n".join(out)


def public_members(cls: griffe.Object) -> list[griffe.Object]:
    members = []
    for name, member in cls.members.items():
        if name.startswith("_") or member.is_alias:
            continue
        if member.is_function or (member.is_attribute and "property" in member.labels):
            members.append(member)
    return members


def render_object(obj: griffe.Object) -> str:
    kind = "class" if obj.is_class else ("function" if obj.is_function else "attribute")
    parts = [f'## {obj.name} <Badge type="info" text="{kind}" /> {{#{obj.name}}}']
    if obj.is_attribute:
        ann = _annotation(obj.annotation)
        value = str(obj.value) if obj.value is not None else ""
        if len(value) > 300:
            value = value[:300] + " ..."
        parts.append(code(obj.name + (f": {ann}" if ann else "") + (f" = {value}" if value else "")))
    else:
        parts.append(code(signature(obj)))
    doc = render_docstring(obj)
    if doc:
        parts.append(doc)
    if obj.is_class:
        for member in public_members(obj):
            label = "property" if member.is_attribute else "async" if "async" in member.labels else "method"
            anchor = f"{obj.name}-{member.name}"
            parts.append(f'### {obj.name}.{member.name} <Badge type="tip" text="{label}" /> {{#{anchor}}}')
            if member.is_function:
                parts.append(code(signature(member)))
            mdoc = render_docstring(member)
            if mdoc:
                parts.append(mdoc)
    return "\n\n".join(parts)


def exported(module: griffe.Object) -> list[griffe.Object]:
    names = module.exports
    if names is None:
        names = [n for n, m in module.members.items() if not n.startswith("_") and not m.is_alias]
    objects = []
    for name in map(str, names):
        obj = module.members.get(name)
        if obj is None:
            continue
        if obj.is_alias:
            try:
                obj = obj.final_target
            except griffe.AliasResolutionError:
                continue
        if not obj.is_module:
            objects.append(obj)
    return objects


def main() -> None:
    package = griffe.load("otakrawl", search_paths=[str(ROOT / "src")], docstring_parser="google")
    OUT.mkdir(parents=True, exist_ok=True)
    index = [
        "---\ntitle: API reference\n"
        "description: Every public class and function of otakrawl, from its docstrings.\n---",
        "# API reference",
        "Generated from the docstrings in the source each time the site is built. Everything listed "
        "can be imported from the module that names its page.",
        "| Module | What it holds |\n| --- | --- |",
    ]
    for path, slug, summary in MODULES:
        module = package[path.split(".", 1)[1]]
        objects = exported(module)
        page = [f'---\ntitle: {path}\ndescription: "{summary}"\noutline: [2, 2]\n---', f"# {path}"]
        page.append(rst_to_md(module.docstring.value) if module.docstring else summary)
        if objects:
            page.append(code(f"from {path} import {objects[0].name}"))
        page.extend(render_object(obj) for obj in objects)
        text = "\n\n".join(page).replace(TICK, chr(96)) + "\n"
        (OUT / f"{slug}.md").write_text(text, encoding="utf-8")
        index[-1] += f"\n| [{TICK}{path}{TICK}](./{slug}) | {summary} |"
    (OUT / "index.md").write_text("\n\n".join(index).replace(TICK, chr(96)) + "\n", encoding="utf-8")
    print(f"API reference written to {OUT}")


if __name__ == "__main__":
    main()
