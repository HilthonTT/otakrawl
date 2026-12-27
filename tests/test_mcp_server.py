"""The MCP server, through a real client session."""

from __future__ import annotations

import asyncio
import itertools
import sys
from typing import Any

import pytest

pytest.importorskip("mcp", reason="needs the mcp extra (Python 3.11 or later)")

from mcp import Client, StdioServerParameters

import otakrawl.cli as cli
from otakrawl import lookups, mcp_server
from otakrawl.lookups import NotFound, Results

TOOLS = {"find_titles", "season_anime", "airing_episodes", "user_list", "manga_chapters"}


@pytest.fixture(autouse=True)
def _no_gap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mcp_server, "CALL_GAP", 0.0)
    monkeypatch.setattr(mcp_server, "_next_turn", 0.0)


def call(name: str, **arguments: Any) -> Any:
    async def go() -> Any:
        async with Client(mcp_server.server) as client:
            return await client.call_tool(name, arguments)

    return asyncio.run(go())


def test_it_starts_from_the_command_line_and_keeps_stdout_clean() -> None:
    async def go() -> set[str]:
        command = StdioServerParameters(command=sys.executable, args=["-m", "otakrawl", "mcp", "-v"])
        async with Client(command) as client:
            tools = (await client.list_tools()).tools
            assert all(t.description and t.annotations and t.annotations.read_only_hint for t in tools)
            return {t.name for t in tools}

    assert asyncio.run(go()) == TOOLS


@pytest.mark.parametrize(
    ("tool", "given", "passed_on"),
    [
        ("find_titles", {"query": "frieren"}, ("frieren", "anime", 5)),
        ("season_anime", {"season": "fall", "year": 2023}, ("fall", 2023, 20)),
        ("airing_episodes", {"user": "someone"}, (7, "someone", 25)),
        ("user_list", {"user": "someone", "status": "planning"}, ("someone", "anime", "planning", 50)),
        (
            "manga_chapters",
            {"manga": "https://mangadex.org/title/a1c7c817-4e59-43b7-9365-09675a149a6f/x"},
            ("a1c7c817-4e59-43b7-9365-09675a149a6f", "en", 20),
        ),
    ],
)
def test_tools_pass_their_arguments_on(
    tool: str, given: dict[str, Any], passed_on: tuple[Any, ...], monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[tuple[Any, ...]] = []

    async def fake(*args: Any) -> Results:
        seen.append(args)
        return Results([{"title": "葬送のフリーレン"}], more=True)

    monkeypatch.setattr(lookups, tool, fake)
    result = call(tool, **given)
    assert not result.is_error
    assert result.structured_content == {"results": [{"title": "葬送のフリーレン"}], "more": True}
    assert seen == [passed_on]


def test_a_failed_lookup_is_an_error_the_model_can_read(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake(*args: Any) -> Results:
        raise NotFound("AniList has no such user")

    monkeypatch.setattr(lookups, "user_list", fake)
    result = call("user_list", user="nobody")
    assert result.is_error and "AniList has no such user." in result.content[0].text


@pytest.mark.parametrize(
    ("tool", "arguments", "message"),
    [
        ("find_titles", {"query": "  "}, "pattern"),
        ("find_titles", {"query": "x", "limit": 0}, "greater than or equal to 1"),
        ("season_anime", {"season": "autumn", "year": 2023}, "'fall'"),
        ("airing_episodes", {"days": 0}, "greater than 0"),
        ("manga_chapters", {"manga": "one piece"}, "ids.mangadex from find_titles"),
        ("manga_chapters", {"manga": "x", "language": " "}, "pattern"),
    ],
)
def test_bad_arguments_never_reach_a_source(tool: str, arguments: dict[str, Any], message: str) -> None:
    result = call(tool, **arguments)
    assert result.is_error and message in result.content[0].text


def test_calls_made_at_once_run_one_by_one(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mcp_server, "CALL_GAP", 0.05)
    spans: list[tuple[float, float]] = []

    async def fake(*args: Any) -> Results:
        loop = asyncio.get_running_loop()
        start = loop.time()
        await asyncio.sleep(0.02)
        spans.append((start, loop.time()))
        return Results([], more=False)

    monkeypatch.setattr(lookups, "find_titles", fake)

    async def go() -> None:
        async with Client(mcp_server.server) as client:
            await asyncio.gather(*(client.call_tool("find_titles", {"query": "x"}) for _ in range(3)))

    asyncio.run(go())
    assert len(spans) == 3
    assert all(later[0] - earlier[1] >= 0.03 for earlier, later in itertools.pairwise(spans))


@pytest.mark.parametrize("option", [["-o", "out"], ["--cache", "dir"], ["--stats"]])
def test_options_that_make_no_sense_are_refused(
    option: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    for argv in (["mcp", *option], [*option, "mcp"]):
        assert cli.main(argv) == cli.EXIT_USAGE
        assert "mcp does not support --" in capsys.readouterr().err


def test_a_missing_sdk_says_what_to_install(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delitem(sys.modules, "otakrawl.mcp_server")
    monkeypatch.setitem(sys.modules, "mcp.server", None)
    assert cli.main(["mcp"]) == cli.EXIT_USAGE
    assert 'pip install "otakrawl[mcp]"' in capsys.readouterr().err
