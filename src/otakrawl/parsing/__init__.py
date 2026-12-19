"""Parsing: selectors, HTML-to-Markdown and structured data (JSON-LD / OpenGraph)."""

from .adaptive import AdaptiveStore
from .document import parse_html
from .markdown import to_markdown
from .selector import Selector, SelectorList
from .structured import find_types, structured_data

__all__ = [
    "AdaptiveStore",
    "Selector",
    "SelectorList",
    "find_types",
    "parse_html",
    "structured_data",
    "to_markdown",
]
