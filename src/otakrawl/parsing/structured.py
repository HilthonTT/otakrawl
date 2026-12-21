from __future__ import annotations

import json
import re
from typing import Any

from lxml.html import HtmlElement

from .document import parse_html


def _flatten(data: Any) -> list[dict[str, Any]]:
    """JSON-LD may be one object, a list, or an ``{"@graph": [...]}`` wrapper."""
    if isinstance(data, list):
        return [obj for item in data for obj in _flatten(item)]
    if not isinstance(data, dict):
        return []
    if "@graph" in data:
        return _flatten(data["@graph"])
    return [data]


#: The CDATA wrapper some sites (and older CMSs) put around script content, commented out.
_CDATA_START = re.compile(r"^(?://|/\*)?\s*<!\[CDATA\[(?:\s*\*/)?")
_CDATA_END = re.compile(r"(?://|/\*)?\s*\]\]>(?:\s*\*/)?$")


def json_ld(root: HtmlElement) -> list[dict[str, Any]]:
    """All JSON-LD objects on the page; malformed blocks are skipped."""
    objects: list[dict[str, Any]] = []
    # contains(): some sites add parameters, e.g. "application/ld+json; charset=utf-8".
    for script in root.xpath('//script[contains(@type, "ld+json")]'):
        text = (script.text or "").strip()
        text = _CDATA_END.sub("", _CDATA_START.sub("", text)).strip()
        if not text:
            continue
        try:
            # strict=False: raw newlines inside strings are common in hand-written JSON-LD.
            objects += _flatten(json.loads(text, strict=False))
        except (ValueError, RecursionError):  # not JSON, or nested absurdly deep
            continue
    return objects


def meta_tags(root: HtmlElement) -> dict[str, str]:
    """``<meta>`` values keyed by lower-cased ``property``/``name`` (first occurrence wins)."""
    tags: dict[str, str] = {}
    for m in root.xpath("//meta[@content]"):
        key = (m.get("property") or m.get("name") or "").strip().lower()
        if key and key not in tags:
            tags[key] = m.get("content", "").strip()
    return tags


def structured_data(html: str) -> dict[str, Any]:
    """Return ``{"json_ld": [...], "meta": {...}}`` for a page."""
    root = parse_html(html)
    return {"json_ld": json_ld(root), "meta": meta_tags(root)}


#: A type may be written in full: ``http://schema.org/TVSeries`` or ``schema:TVSeries``.
_SCHEMA_PREFIX = re.compile(r"^(?:https?://(?:www\.)?schema\.org/|schema:)", re.IGNORECASE)


def _type_name(name: str) -> str:
    return _SCHEMA_PREFIX.sub("", name.strip()).lower()


def find_types(objects: list[dict[str, Any]], *types: str) -> list[dict[str, Any]]:
    """JSON-LD objects whose ``@type`` (a string or a list) is one of ``types``.

    Case does not matter, nor whether a type is written in full (``http://schema.org/TVSeries``).
    """
    wanted = {_type_name(t) for t in types}
    found = []
    for obj in objects:
        declared = obj.get("@type")
        names = declared if isinstance(declared, list) else [declared]
        if any(isinstance(n, str) and _type_name(n) in wanted for n in names):
            found.append(obj)
    return found
