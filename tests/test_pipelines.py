"""The built-in item pipelines."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from otakrawl.core import Item

from .conftest import FakeFetcher, Pages, any_page, run_spider


def test_a_failing_pipeline_drops_only_its_item() -> None:
    from otakrawl.pipelines import Pipeline

    class FailsOnFirst(Pipeline):
        async def process_item(self, item: Any) -> Any:
            if item["n"] == 0:
                raise RuntimeError("boom")
            return item

    # Page 0's item fails, but the links it yields after that item are still followed.
    items, engine = run_spider(Pages(), FakeFetcher(any_page), pipelines=[FailsOnFirst()])
    assert sorted(i["n"] for i in items) == [1, 2, 3, 4, 5]
    assert engine.stats["pipeline_errors"] == 1 and engine.stats["errors"] == 0


def test_json_lines_writes_in_batches_and_keeps_order(tmp_path: Path) -> None:
    from otakrawl.pipelines import JsonLinesPipeline

    out = tmp_path / "out.jsonl"

    async def write() -> list[int]:
        pipe = JsonLinesPipeline(out, flush_every=100, flush_interval=3600)
        await pipe.open()
        on_disk = []
        for n in range(250):
            await pipe.process_item(Item(n=n))
            on_disk.append(len(out.read_text("utf-8").splitlines()))
        await pipe.close()
        return on_disk

    on_disk = asyncio.run(write())
    assert on_disk[98] == 0 and on_disk[99] == 100 and on_disk[249] == 200  # whole batches only
    assert [json.loads(line)["n"] for line in out.read_text("utf-8").splitlines()] == list(range(250))


def test_clean_text_and_dedupe_pipelines() -> None:
    from otakrawl.pipelines import CleanTextPipeline, DedupePipeline

    async def go() -> list[Any]:
        clean, whole, by_url = CleanTextPipeline(), DedupePipeline(), DedupePipeline(keys=["url"])
        cleaned = await clean.process_item(Item(title="  Frieren \n  Beyond ", n=1))
        return [
            cleaned,
            await whole.process_item(Item(a=1, b=2)),
            await whole.process_item(Item(b=2, a=1)),  # same content, other key order
            await by_url.process_item(Item(url="u", x=1)),
            await by_url.process_item(Item(url="u", x=2)),
        ]

    cleaned, first, repeat, url_first, url_repeat = asyncio.run(go())
    assert cleaned == {"title": "Frieren\n  Beyond", "n": 1}  # lines (and indentation) are kept
    assert first is not None and repeat is None
    assert url_first is not None and url_repeat is None
    restored = DedupePipeline()
    restored.set_state(["abc"])
    assert restored.get_state() == ["abc"]


def test_json_lines_must_be_opened_first(tmp_path: Path) -> None:
    from otakrawl.pipelines import JsonLinesPipeline

    with pytest.raises(RuntimeError, match="open"):
        asyncio.run(JsonLinesPipeline(tmp_path / "x.jsonl").process_item(Item(a=1)))
    asyncio.run(JsonLinesPipeline(tmp_path / "x.jsonl").close())  # closing an unopened one is fine


def test_clean_text_keeps_markdown_lines_and_recurses() -> None:
    from otakrawl.pipelines import CleanTextPipeline

    md = "# Title  \r\n\r\nSome   text\there.\n\n\n\n- one\n  - nested\t \n\n    code  block\n"

    async def go() -> list[Any]:
        return [
            await CleanTextPipeline().process_item(Item(md=md, tags=[" a  b ", {"x": "c \n\n\n\nd"}], n=1)),
            await CleanTextPipeline(fields=["a"]).process_item(Item(a=" x  y ", b=" x  y ")),
            await CleanTextPipeline(exclude=["b"]).process_item(Item(a=" x  y ", b=" x  y ")),
        ]

    everything, only, but = asyncio.run(go())
    assert everything["md"] == "# Title\n\nSome text here.\n\n- one\n  - nested\n\n    code block"
    assert everything["tags"] == ["a b", {"x": "c\n\nd"}] and everything["n"] == 1
    assert only == {"a": "x y", "b": " x  y "} and but == {"a": "x y", "b": " x  y "}


def test_dedupe_by_keys_passes_items_without_them() -> None:
    from otakrawl.pipelines import DedupePipeline

    class NoIds(Pages):
        def parse(self, response: Any) -> Any:
            yield {"title": "no id"}
            yield {"title": "no id either", "id": None}

    items, engine = run_spider(NoIds(), FakeFetcher(any_page), pipelines=[DedupePipeline(keys=["id"])])
    assert len(items) == 2 and engine.stats["dedupe_missing_keys"] == 2
    standalone = DedupePipeline(keys=["id", "site"])  # no engine, no stats: logged instead
    assert asyncio.run(standalone.process_item(Item(id=1))) is not None
    assert asyncio.run(standalone.process_item(Item(id=1))) is not None


def test_json_lines_flushes_on_a_timer(tmp_path: Path) -> None:
    from otakrawl.pipelines import JsonLinesPipeline

    out = tmp_path / "out.jsonl"

    async def go() -> str:
        pipe = JsonLinesPipeline(out, flush_every=1000, flush_interval=0.02)
        await pipe.open()
        await pipe.process_item(Item(n=1))
        await asyncio.sleep(0.15)  # no other item comes
        text = out.read_text("utf-8")
        await pipe.close()
        return text

    assert asyncio.run(go()) == '{"n": 1}\n'


def test_json_lines_writes_text_that_has_no_utf8_form(tmp_path: Path) -> None:
    from otakrawl.pipelines import JsonLinesPipeline

    out = tmp_path / "out.jsonl"
    records = [{"t": "é"}, {"t": "cut " + chr(0xD83D)}, {"t": "last"}]

    async def write() -> None:
        pipe = JsonLinesPipeline(out, flush_every=3, flush_interval=0)
        await pipe.open()
        for record in records:
            await pipe.process_item(Item(record))
        await pipe.close()

    asyncio.run(write())
    lines = out.read_text("utf-8").splitlines()
    assert [json.loads(line) for line in lines] == records
    assert "é" in lines[0]  # only the odd line is escaped
