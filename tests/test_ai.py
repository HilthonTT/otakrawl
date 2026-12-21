"""Claude-powered extraction, against a fake client: no API calls."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

import pytest

from otakrawl.ai.extract import AIExtractor, chunk, strictify
from otakrawl.ai.usage import TokenUsage
from otakrawl.core import Request, Response
from otakrawl.exceptions import AIInputDisallowed, ExtractionError, TokenBudgetExceeded

SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "staff": {"type": "array", "items": {"type": "object", "properties": {"name": {"type": "string"}}}},
    },
}


def test_strictify_closes_every_object_without_touching_the_input() -> None:
    strict = strictify(SCHEMA)
    assert strict["additionalProperties"] is False
    assert strict["required"] == ["title", "staff"]
    assert strict["properties"]["staff"]["items"]["additionalProperties"] is False
    assert "additionalProperties" not in SCHEMA


def test_chunk_keeps_every_character() -> None:
    text = "\n\n".join(["a" * 30, "b" * 30, "c" * 100])
    parts = chunk(text, size=40)
    assert all(len(p) <= 40 for p in parts)
    assert "".join(parts).replace("\n", "") == text.replace("\n", "")


USAGE = SimpleNamespace(
    input_tokens=100, output_tokens=10, cache_creation_input_tokens=5, cache_read_input_tokens=1000
)


class FakeMessages:
    def __init__(self, reply: Any) -> None:
        self.reply = reply
        self.calls: list[dict[str, Any]] = []

    @asynccontextmanager
    async def stream(self, **kwargs: Any) -> AsyncIterator[Any]:
        self.calls.append(kwargs)

        async def get_final_message() -> Any:
            return self.reply

        yield SimpleNamespace(get_final_message=get_final_message)


def _client(stop_reason: str, *texts: str) -> tuple[Any, FakeMessages]:
    content = [SimpleNamespace(type="text", text=t) for t in texts]
    messages = FakeMessages(SimpleNamespace(stop_reason=stop_reason, content=content, usage=USAGE))
    return SimpleNamespace(beta=SimpleNamespace(messages=messages)), messages


def test_extract_sends_a_strict_schema_and_reads_the_last_text_block() -> None:
    client, messages = _client("end_turn", '{"partial": true}', json.dumps({"title": "Frieren", "staff": []}))
    result = asyncio.run(
        AIExtractor(client=client).extract("<h1>Frieren</h1>", SCHEMA, url="https://x.example")
    )
    assert result == [{"title": "Frieren", "staff": []}]
    sent = messages.calls[0]
    assert sent["output_config"]["format"]["schema"] == strictify(SCHEMA)
    assert sent["fallbacks"] == "default"


@pytest.mark.parametrize(
    ("stop_reason", "texts"),
    [("refusal", ()), ("max_tokens", ('{"title": "Fri',)), ("end_turn", ()), ("end_turn", ("not json",))],
)
def test_extract_failures_raise_extraction_error(stop_reason: str, texts: tuple[str, ...]) -> None:
    client, _ = _client(stop_reason, *texts)
    with pytest.raises(ExtractionError):
        asyncio.run(AIExtractor(client=client).extract("<p>x</p>", SCHEMA))


def test_max_tokens_is_sent_and_named_when_the_reply_is_cut() -> None:
    client, messages = _client("max_tokens", '{"title": "Fri')
    with pytest.raises(ExtractionError, match="at 50000 tokens"):
        asyncio.run(AIExtractor(client=client, max_tokens=50_000).extract("<p>x</p>", SCHEMA))
    assert messages.calls[0]["max_tokens"] == 50_000
    with pytest.raises(ValueError, match="max_tokens"):
        AIExtractor(client=client, max_tokens=0)


def test_usage_is_counted_and_the_budget_stops_further_requests() -> None:
    client, messages = _client("end_turn", "{}")
    ai = AIExtractor(client=client, token_budget=200)
    for _ in range(2):  # 115 tokens each, cache reads aside: the second starts under the budget
        asyncio.run(ai.extract("<p>x</p>", SCHEMA))
    assert ai.usage == TokenUsage(2, 200, 20, 10, 2000)
    with pytest.raises(TokenBudgetExceeded, match="230 of 200"):
        asyncio.run(ai.extract("<p>x</p>", SCHEMA, url="https://x.example"))
    assert len(messages.calls) == 2
    with pytest.raises(ValueError, match="token_budget"):
        AIExtractor(client=client, token_budget=0)


def test_usage_counts_the_model_that_declined_too() -> None:
    usage = TokenUsage()
    usage.add(SimpleNamespace(iterations=[USAGE, USAGE], input_tokens=100, output_tokens=10))
    assert (usage.requests, usage.input_tokens, usage.output_tokens) == (1, 200, 20)


def test_pages_that_refuse_ai_input_are_not_sent() -> None:
    client, messages = _client("end_turn", "{}")
    request = Request("https://x.example/", meta={"content_signal": {"ai-input": "no"}})
    response = Response(request.url, 200, {}, b"<p>x</p>", request)
    with pytest.raises(AIInputDisallowed, match=r"x\.example"):
        asyncio.run(AIExtractor(client=client).extract_response(response, SCHEMA))
    assert messages.calls == []


def test_strictify_closes_objects_whatever_their_type_says() -> None:
    nullable = strictify({"type": ["object", "null"], "properties": {"a": {"type": "string"}}})
    untyped = strictify({"properties": {"a": {"type": "string"}}})
    for schema in (nullable, untyped):
        assert schema["additionalProperties"] is False and schema["required"] == ["a"]


def test_chunk_refuses_a_size_too_small_to_hold_anything() -> None:
    with pytest.raises(ValueError):
        chunk("abcdef", 2)
