"""The command-line interface. Network calls are replaced by canned replies."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

import otakrawl
import otakrawl.cli as cli
from otakrawl.cli import commands
from otakrawl.core import Engine, Request
from otakrawl.sources.anime import LookupResult

from .conftest import FakeFetcher, json_reply, offline

SRC = str(Path(__file__).resolve().parents[1] / "src")


def use_fetcher(monkeypatch: pytest.MonkeyPatch, fetcher: FakeFetcher) -> None:
    """Make every engine the CLI builds use ``fetcher`` and no middlewares."""
    monkeypatch.setattr(commands, "Engine", lambda spider, **kw: Engine(spider, **{**kw, **offline(fetcher)}))


def run_cli(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str, str]:
    code = cli.main(list(argv))
    out, err = capsys.readouterr()
    return code, out, err


# --- argument parsing ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "argv",
    [
        ["anime", "lookup", "x", "--pages", "0"],
        ["map", "https://x.example", "--limit", "-5"],
        ["anime", "season", "fall", "abc"],
        ["anime", "airing", "--days", "0"],
        ["anime", "airing", "--days", "inf"],
        ["anime", "list", "someone", "--status", "watching"],
        ["manga", "chapters", "x", "--pages", "0"],
        ["map", "ftp://x.example"],
        ["map", "https://"],
        ["markdown", "https://x.example:port/"],
        ["markdown", "not a url"],
    ],
)
def test_parser_rejects_bad_values(argv: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(argv)
    assert exc.value.code == cli.EXIT_USAGE


def test_mangadex_for_anime_is_a_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    code, out, err = run_cli(capsys, "anime", "lookup", "x", "--source", "mangadex")
    assert code == cli.EXIT_USAGE
    assert "only lists manga" in err and out == ""


def test_a_window_past_the_calendar_is_a_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    code, out, err = run_cli(capsys, "anime", "airing", "--days", "1e12")
    assert code == cli.EXIT_USAGE
    assert "days is too large" in err and out == ""


def test_bad_mangadex_id_is_a_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    code, _, err = run_cli(capsys, "manga", "chapters", "one piece")
    assert code == cli.EXIT_USAGE
    assert "not a MangaDex manga ID" in err


@pytest.mark.parametrize("command", ["map", "markdown"])
@pytest.mark.parametrize(
    ("given", "url"),
    [
        ("x.example/a", "https://x.example/a"),
        ("x.example:8080", "https://x.example:8080"),
        ("x.example/?next=http://y.example", "https://x.example/?next=http://y.example"),
        ("http://x.example", "http://x.example"),
    ],
)
def test_url_scheme_defaults_to_https(command: str, given: str, url: str) -> None:
    assert cli.build_parser().parse_args([command, given]).url == url


@pytest.mark.parametrize(
    "command",
    [
        ["markdown", "https://x.example"],
        ["anime", "lookup", "x"],
        ["anime", "season", "fall", "2023"],
        ["anime", "airing"],
        ["anime", "list", "someone"],
        ["manga", "chapters", "x"],
    ],
)
def test_common_options_go_before_or_after_the_command(command: list[str]) -> None:
    options = ["-vv", "-o", "out", "--cache", "dir", "--stats"]
    parse = cli.build_parser().parse_args
    before, after = parse([*options, *command]), parse([*command, *options])
    assert before == after
    assert (after.verbose, after.output, after.cache, after.stats) == (2, "out", "dir", True)
    plain = parse(command)
    assert (plain.verbose, plain.output, plain.cache, plain.stats) == (0, None, None, False)


def test_map_takes_output_after_the_command(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    async def fake(*args: Any, **kwargs: Any) -> list[str]:
        return ["https://x.example/a"]

    monkeypatch.setattr(commands, "map_site", fake)
    target = tmp_path / "urls.txt"
    code, out, _ = run_cli(capsys, "map", "x.example", "-o", str(target))
    assert (code, out) == (cli.EXIT_OK, "")
    assert target.read_text("utf-8") == "https://x.example/a\n"


@pytest.mark.parametrize("option", [["--stats"], ["--cache", "dir"]])
def test_map_refuses_options_it_cannot_honour(
    option: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(commands, "map_site", lambda *a, **k: pytest.fail("the site was contacted"))
    code, _, err = run_cli(capsys, *option, "map", "https://x.example")
    assert code == cli.EXIT_USAGE
    assert f"map does not support {option[0]}" in err


# --- anime lookup ---------------------------------------------------------------------------


def test_lookup_prints_json_lines(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    async def fake(*args: Any, **kwargs: Any) -> LookupResult:
        return LookupResult([{"title": "葬送のフリーレン"}, {"title": "Dungeon Meshi"}])

    monkeypatch.setattr(commands, "lookup_sources", fake)
    code, out, _ = run_cli(capsys, "anime", "lookup", "frieren")
    assert code == cli.EXIT_OK
    assert [json.loads(line) for line in out.splitlines()] == [
        {"title": "葬送のフリーレン"},
        {"title": "Dungeon Meshi"},
    ]


def test_lookup_without_results(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    async def fake(*args: Any, **kwargs: Any) -> LookupResult:
        return LookupResult()

    monkeypatch.setattr(commands, "lookup_sources", fake)
    code, out, err = run_cli(capsys, "anime", "lookup", "zzz")
    assert (code, out) == (cli.EXIT_EMPTY, "")
    assert "nothing found" in err


@pytest.mark.parametrize("anilist_works", [True, False])
def test_lookup_tells_when_a_source_failed(
    anilist_works: bool, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def reply(request: Request) -> Any:
        if "jikan" in request.url or not anilist_works:
            return json_reply({}, status=500)
        media = [{"id": 1, "type": "ANIME", "title": {"romaji": "X"}}]
        return json_reply({"data": {"Page": {"pageInfo": {"hasNextPage": False}, "media": media}}})

    fetcher = FakeFetcher(reply)
    monkeypatch.setattr(commands, "engine_kwargs", lambda args: offline(fetcher))
    code, out, err = run_cli(capsys, "anime", "lookup", "x", "--stats")
    assert "jikan: status_500: 1" in err
    stats = next(json.loads(line) for line in err.splitlines() if line.startswith("{"))
    assert stats["jikan"]["status_500"] == 1 and "anilist" in stats
    if anilist_works:
        assert code == cli.EXIT_PARTIAL and "results are incomplete" in err
        assert json.loads(out)["title"] == "X"
    else:
        assert (code, out) == (cli.EXIT_EMPTY, "") and "nothing found" in err


# --- tracking commands ----------------------------------------------------------------------


def test_airing(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    slot = {
        "airingAt": 1767600000,
        "episode": 3,
        "media": {"id": 7, "type": "ANIME", "title": {"romaji": "Show"}},
    }
    reply = {"data": {"Page": {"pageInfo": {"hasNextPage": False}, "airingSchedules": [slot]}}}
    fetcher = FakeFetcher(lambda r: json_reply(reply))
    use_fetcher(monkeypatch, fetcher)
    code, out, _ = run_cli(capsys, "anime", "airing", "--days", "0.5")
    assert code == cli.EXIT_OK
    record = json.loads(out)
    assert (record["episode"], record["media"]["title"]) == (3, "Show")
    sent = json.loads(fetcher.requests[0].body or b"{}")["variables"]
    assert sent["to"] - sent["from"] == 43200


def test_airing_for_a_user(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    entries = [{"status": "CURRENT", "progress": 2, "media": {"id": 7}}]
    slot = {"airingAt": 1767600000, "episode": 3, "media": {"id": 7, "title": {"romaji": "Show"}}}

    def reply(request: Request) -> Any:
        if b"MediaListCollection" in (request.body or b""):
            return json_reply({"data": {"MediaListCollection": {"lists": [{"entries": entries}]}}})
        page = {"pageInfo": {"hasNextPage": False}, "airingSchedules": [slot]}
        return json_reply({"data": {"Page": page}})

    use_fetcher(monkeypatch, FakeFetcher(reply))
    code, out, _ = run_cli(capsys, "anime", "airing", "--user", "someone")
    record = json.loads(out)
    assert code == cli.EXIT_OK
    assert (record["episode"], record["progress"], record["user"]) == (3, 2, "someone")

    entries.clear()
    code, out, err = run_cli(capsys, "anime", "airing", "--user", "someone")
    assert (code, out) == (cli.EXIT_EMPTY, "")
    assert "nothing someone is watching airs" in err and "no matches" in err


def test_airing_for_an_unknown_user_explains_the_404(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    use_fetcher(monkeypatch, FakeFetcher(lambda r: json_reply({"data": None}, status=404)))
    code, _, err = run_cli(capsys, "anime", "airing", "--user", "nobody")
    assert code == cli.EXIT_EMPTY
    assert "HTTP 404" in err and "private list" in err


def test_list_of_unknown_user_explains_the_404(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    reply = {"errors": [{"message": "User not found", "status": 404}], "data": {"MediaListCollection": None}}
    use_fetcher(monkeypatch, FakeFetcher(lambda r: json_reply(reply, status=404)))
    code, out, err = run_cli(capsys, "anime", "list", "nobody")
    assert (code, out) == (cli.EXIT_EMPTY, "")
    assert "HTTP 404" in err and "private list" in err


def test_chapters_options_reach_the_request(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    chapter = {"id": "c1", "attributes": {"chapter": "1", "translatedLanguage": "fr"}, "relationships": []}
    fetcher = FakeFetcher(lambda r: json_reply({"result": "ok", "total": 1, "data": [chapter]}))
    use_fetcher(monkeypatch, fetcher)
    url = "https://mangadex.org/title/a1c7c817-4e59-43b7-9365-09675a149a6f/one-piece"
    code, out, _ = run_cli(capsys, "manga", "chapters", url, "--lang", "fr", "--oldest-first")
    assert code == cli.EXIT_OK
    assert json.loads(out)["language"] == "fr"
    request: Request = fetcher.requests[0]
    assert "translatedLanguage%5B%5D=fr" in request.url and "order%5Bchapter%5D=asc" in request.url


# --- output ---------------------------------------------------------------------------------


def test_failed_command_leaves_output_file_alone(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    target = tmp_path / "page.md"
    target.write_text("previous run", "utf-8")
    use_fetcher(monkeypatch, FakeFetcher(lambda r: json_reply({}, status=503)))
    code, _, err = run_cli(capsys, "-o", str(target), "markdown", "https://site.example/")
    assert code == cli.EXIT_EMPTY
    assert "could not fetch" in err and "HTTP 503" in err
    assert target.read_text("utf-8") == "previous run"


@pytest.mark.parametrize("name", ["missing/page.md", "."])
def test_unusable_output_path_is_refused_before_the_crawl(
    name: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    fetcher = FakeFetcher(lambda r: json_reply({}))
    use_fetcher(monkeypatch, fetcher)
    code, _, err = run_cli(capsys, "markdown", "https://site.example/", "-o", str(tmp_path / name))
    assert code == cli.EXIT_USAGE
    assert "cannot write to" in err
    assert fetcher.requests == []


def test_failed_write_is_reported_without_a_traceback(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    async def fake(*args: Any, **kwargs: Any) -> list[str]:
        return ["https://x.example/a"]

    def full(*args: Any, **kwargs: Any) -> int:
        raise OSError("disk full")

    monkeypatch.setattr(commands, "map_site", fake)
    monkeypatch.setattr(Path, "write_text", full)
    code, _, err = run_cli(capsys, "map", "x.example", "-o", str(tmp_path / "urls.txt"))
    assert code == cli.EXIT_EMPTY
    assert "cannot write to" in err and "disk full" in err


def _python(code: str) -> subprocess.CompletedProcess[bytes]:
    env = {**os.environ, "PYTHONPATH": SRC}
    env.pop("PYTHONIOENCODING", None)
    env.pop("PYTHONUTF8", None)
    return subprocess.run([sys.executable, "-c", code], capture_output=True, env=env, timeout=60)


def test_version_through_python_m() -> None:
    p = _python(
        "import runpy, sys; sys.argv = ['otakrawl', '--version']; runpy.run_module('otakrawl', run_name='__main__')"
    )
    assert p.returncode == 0
    assert p.stdout.decode().strip() == f"otakrawl {otakrawl.__version__}"


def test_japanese_titles_survive_a_pipe() -> None:
    """A Windows pipe defaults to a legacy code page; the CLI writes UTF-8 regardless."""
    p = _python(
        "import otakrawl.cli as c, otakrawl.cli.commands as commands\n"
        "from otakrawl.sources.anime import LookupResult\n"
        "async def fake(*a, **k): return LookupResult([{'title': '葬送のフリーレン'}])\n"
        "commands.lookup_sources = fake\n"
        "raise SystemExit(c.main(['anime', 'lookup', 'frieren']))"
    )
    assert p.returncode == 0, p.stderr.decode(errors="replace")
    assert p.stdout.decode("utf-8").strip() == '{"title": "葬送のフリーレン"}'


def test_cache_option_reaches_every_engine(tmp_path: Path) -> None:
    args = cli.build_parser().parse_args(["--cache", str(tmp_path), "anime", "airing"])
    assert commands.engine_kwargs(args) == {"cache_dir": str(tmp_path)}
    assert commands.engine_kwargs(cli.build_parser().parse_args(["anime", "airing"])) == {}


def test_stats_go_to_stderr(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    reply = {"data": {"Page": {"pageInfo": {"hasNextPage": False}, "airingSchedules": []}}}
    use_fetcher(monkeypatch, FakeFetcher(lambda r: json_reply(reply)))
    _, out, err = run_cli(capsys, "--stats", "anime", "airing")
    stats = json.loads(err.splitlines()[0])
    assert stats["pages"] == 1 and out == ""


def test_a_failed_page_gives_partial_results(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    def reply(request: Request) -> Any:
        if json.loads(request.body or b"")["variables"]["page"] > 1:
            return json_reply({}, status=500)
        media = [{"id": 1, "type": "ANIME", "title": {"romaji": "X"}}]
        return json_reply({"data": {"Page": {"pageInfo": {"hasNextPage": True}, "media": media}}})

    use_fetcher(monkeypatch, FakeFetcher(reply))
    command = ["anime", "season", "fall", "2023", "--pages", "3"]
    code, out, err = run_cli(capsys, *command)
    assert code == cli.EXIT_PARTIAL
    assert json.loads(out)["title"] == "X"
    assert "results are incomplete (status_500: 1)" in err

    target = tmp_path / "out.jsonl"
    code, _, _ = run_cli(capsys, *command, "-o", str(target))
    assert code == cli.EXIT_PARTIAL
    assert json.loads(target.read_text("utf-8"))["title"] == "X"


def test_output_with_a_lone_surrogate_is_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    title = "cut " + chr(0xD83D)

    async def found(*args: Any, **kwargs: Any) -> LookupResult:
        return LookupResult(records=[{"title": title}])

    monkeypatch.setattr(commands, "lookup_sources", found)
    out = tmp_path / "out.jsonl"
    assert run_cli(capsys, "anime", "lookup", "x", "-o", str(out))[0] == cli.EXIT_OK
    assert json.loads(out.read_text("utf-8")) == {"title": title}
