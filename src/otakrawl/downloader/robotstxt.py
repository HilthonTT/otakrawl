"""Reading robots.txt (RFC 9309): fetching it, parsing it and matching its rules."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from urllib import robotparser
from urllib.parse import quote, unquote, urlsplit

import httpx

log = logging.getLogger(__name__)

#: RFC 9309 lets a crawler stop reading a robots.txt after its first 500 KiB.
MAX_ROBOTS_SIZE = 500 * 1024

#: Characters left as they are when paths are compared: RFC 3986 reserved characters.
#: Everything else (non-ASCII, spaces, a literal "%") is percent-encoded, on both sides.
_SAFE = "/:?#[]@!$&'()*+,;="


async def read_capped(response: httpx.Response, limit: int) -> tuple[bytes, bool]:
    """Read at most ``limit`` bytes of a streamed body; the flag is ``True`` if more was left."""
    chunks: list[bytes] = []
    size = 0
    async for chunk in response.aiter_bytes():
        room = limit - size
        if len(chunk) > room:
            chunks.append(chunk[:room])
            return b"".join(chunks), True
        chunks.append(chunk)
        size += len(chunk)
    return b"".join(chunks), False


async def read_robots_txt(client: httpx.AsyncClient, url: str) -> tuple[int, str]:
    """Fetch a robots.txt: its status and, for a 200, its text (other statuses give ``""``).

    Only the first :data:`MAX_ROBOTS_SIZE` bytes are read, cut back to the last
    whole line; the text is decoded as UTF-8, as RFC 9309 asks.
    Raises :class:`httpx.HTTPError` when the file cannot be fetched.
    """
    async with client.stream("GET", url) as r:
        if r.status_code != 200:
            return r.status_code, ""
        body, cut = await read_capped(r, MAX_ROBOTS_SIZE)
    if cut:
        log.info("robots.txt at %s is over %d bytes: reading only the start", url, MAX_ROBOTS_SIZE)
        body = body[: body.rfind(b"\n") + 1]
    return 200, body.decode("utf-8-sig", errors="replace")


def _canon(path: str) -> str:
    """A path in one canonical percent-encoding, so that equal paths compare equal."""
    return quote(unquote(path), safe=_SAFE)


class _Rule:
    """One Allow or Disallow line, with ``*`` (any characters) and a final ``$`` (end)."""

    __slots__ = ("allow", "anchored", "length", "pieces")

    def __init__(self, allow: bool, path: str) -> None:
        self.allow = allow
        self.anchored = path.endswith("$")
        if self.anchored:
            path = path[:-1]
        # Split on the wildcards before decoding, so that an escaped "%2A" stays a literal "*".
        self.pieces = [_canon(piece) for piece in path.split("*")]
        #: How specific the rule is (RFC 9309: the match with the most octets wins).
        self.length = len("*".join(self.pieces)) + self.anchored

    def matches(self, target: str) -> bool:
        """Whether the canonical path-and-query ``target`` is covered by this rule.

        Plain string searches, never a regular expression: a rule full of ``*`` cannot
        make matching slow.
        """
        first, *rest = self.pieces
        if not rest:
            return target == first if self.anchored else target.startswith(first)
        if not target.startswith(first):
            return False
        pos = len(first)
        *middle, last = rest
        for piece in middle:
            found = target.find(piece, pos)
            if found < 0:
                return False
            pos = found + len(piece)
        if self.anchored:
            return len(target) - len(last) >= pos and target.endswith(last)
        return target.find(last, pos) >= 0


@dataclass
class _Group:
    rules: list[_Rule] = field(default_factory=list)
    crawl_delay: float | None = None
    request_rate: robotparser.RequestRate | None = None


class RobotRules:
    """The rules of one robots.txt, read as RFC 9309 says on every Python version.

    ``*`` in a path matches any characters and a final ``$`` the end of the URL;
    the most specific (longest) matching rule decides, and Allow wins a tie.
    :mod:`urllib.robotparser` only learned wildcards and longest match in Python
    3.14. The methods have the names and arguments of
    :class:`urllib.robotparser.RobotFileParser`'s: :meth:`can_fetch`,
    :meth:`crawl_delay` and :meth:`request_rate`.

    The group for an agent is the one whose name appears in the agent's product
    token (``"MyBot/1.0"`` is ``mybot``), as with the standard library, else the ``*`` group.
    """

    def __init__(
        self, groups: dict[str, list[tuple[str, str]]] | None = None, sitemaps: list[str] | None = None
    ) -> None:
        self._groups: dict[str, _Group] = {}
        for agent, lines in (groups or {}).items():
            group = self._groups[agent] = _Group()
            for key, value in lines:
                if key in ("allow", "disallow"):
                    if value:  # an empty path is no rule
                        group.rules.append(_Rule(key == "allow", value))
                elif key == "crawl-delay":
                    try:
                        group.crawl_delay = float(value)
                    except ValueError:
                        pass
                elif key == "request-rate":
                    requests, _, seconds = value.partition("/")
                    try:
                        group.request_rate = robotparser.RequestRate(int(requests), int(seconds))
                    except ValueError:
                        pass
        #: The URLs of the ``Sitemap:`` lines.
        self.sitemaps: list[str] = list(sitemaps or [])

    @classmethod
    def parse(cls, text: str) -> RobotRules:
        """Rules of the robots.txt ``text``."""
        groups, sitemaps, _ = scan_robots_txt(text)
        return cls(groups, sitemaps)

    @classmethod
    def disallow_all(cls) -> RobotRules:
        """Rules that allow nothing (but robots.txt itself), for a robots.txt that cannot be read."""
        return cls({"*": [("disallow", "/")]})

    def _group(self, agent: str) -> _Group | None:
        token = _token(agent)
        own = [g for name, g in self._groups.items() if name not in ("", "*") and name in token]
        if own:
            if len(own) == 1:
                return own[0]
            merged = _Group([r for g in own for r in g.rules])
            merged.crawl_delay = next((g.crawl_delay for g in own if g.crawl_delay is not None), None)
            merged.request_rate = next((g.request_rate for g in own if g.request_rate is not None), None)
            return merged
        return self._groups.get("*")

    def can_fetch(self, useragent: str, url: str) -> bool:
        """Whether ``useragent`` may fetch ``url``."""
        group = self._group(useragent)
        if group is None or not group.rules:
            return True
        parts = urlsplit(url)
        if parts.path == "/robots.txt":
            return True  # RFC 9309: always allowed
        target = _canon(parts.path or "/") + ("?" + _canon(parts.query) if parts.query else "")
        best: _Rule | None = None
        for rule in group.rules:
            if (
                best is None or rule.length > best.length or (rule.length == best.length and rule.allow)
            ) and (rule.matches(target)):
                best = rule
        return best is None or best.allow

    def crawl_delay(self, useragent: str) -> float | None:
        """The ``Crawl-delay`` of the agent's group, in seconds."""
        group = self._group(useragent)
        return group.crawl_delay if group is not None else None

    def request_rate(self, useragent: str) -> robotparser.RequestRate | None:
        """The ``Request-rate`` (requests per seconds) of the agent's group."""
        group = self._group(useragent)
        return group.request_rate if group is not None else None


def _token(agent: str) -> str:
    """The product token of a User-Agent: ``"MyBot/1.0 (+url)"`` is ``mybot``."""
    return agent.split("/", 1)[0].strip().lower()


def scan_robots_txt(
    text: str, agent: str = "*"
) -> tuple[dict[str, list[tuple[str, str]]], list[str], dict[str, str]]:
    """Rule lines per (lower-cased) agent, groups for the same agent merged (RFC 9309);
    the sitemap URLs; and the content signals that apply to ``agent``."""
    rules: dict[str, list[tuple[str, str]]] = {}
    sitemaps: list[str] = []
    # Signals per group kind: a group naming this agent overrides the "*" groups.
    signals: dict[bool, dict[str, str]] = {True: {}, False: {}}
    current: list[str] = []
    in_rules = False
    token = _token(agent)
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        key, value = (s.strip() for s in line.split(":", 1))
        key = key.lower()
        if key == "user-agent":
            # A User-agent line after rules starts a new group.
            if in_rules:
                current, in_rules = [], False
            current.append(value.lower())
        elif key == "content-signal":
            # Same agent matching as for the rules: the product token contains the group's name.
            own = any(a not in ("", "*") and a in token for a in current)
            if own or "*" in current:
                for part in value.split(","):
                    if "=" in part:
                        k, v = (s.strip().lower() for s in part.split("=", 1))
                        signals[own][k] = v
        elif key in ("allow", "disallow", "crawl-delay", "request-rate") and current:
            in_rules = True
            for a in current:
                rules.setdefault(a, []).append((key, value))
        elif key == "sitemap" and value:
            sitemaps.append(value)
    return rules, sitemaps, signals[True] or signals[False]
