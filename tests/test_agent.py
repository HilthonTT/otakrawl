"""The browser agent, against a fake page and a fake client: no browser, no API calls."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from otakrawl.ai.agent import READ_PAGE_CHARS, BrowserAgent

START = "https://site.example/"


class FakeLocator:
    def __init__(self, page: FakePage, selector: str) -> None:
        self.page, self.selector = page, selector

    async def click(self, timeout: int) -> None:
        if self.selector not in self.page.known:
            raise RuntimeError("element not found")
        self.page.actions.append(("click", self.selector))

    async def fill(self, text: str, timeout: int) -> None:
        self.page.actions.append(("fill", text))

    async def press(self, key: str) -> None:
        self.page.actions.append(("press", key))


class FakePage:
    """Enough of a Playwright page for the agent: one link, and a record of what was done."""

    known = ("[data-otakrawl-idx='0']",)

    def __init__(self, html: str = "<p>Hello</p>", url: str = START) -> None:
        self.html, self.url = html, url
        self.actions: list[tuple[str, Any]] = []
        self.evaluate_failures = 0
        self.mouse = SimpleNamespace(wheel=self._wheel)

    async def _wheel(self, x: int, y: int) -> None:
        self.actions.append(("wheel", y))

    async def wait_for_load_state(self, state: str) -> None:
        pass

    async def evaluate(self, script: str) -> list[dict[str, Any]]:
        if self.evaluate_failures:
            self.evaluate_failures -= 1
            raise RuntimeError("Execution context was destroyed")
        return [{"i": 0, "tag": "a", "type": "", "label": "Next", "href": "/next"}]

    async def content(self) -> str:
        return f"<html><body>{self.html}</body></html>"

    async def title(self) -> str:
        return "A page"

    async def screenshot(self, type: str) -> bytes:
        return b"png"

    async def goto(self, url: str, wait_until: str = "") -> None:
        self.actions.append(("goto", url))
        self.url = url

    def locator(self, selector: str) -> FakeLocator:
        return FakeLocator(self, selector)


def call(name: str, **args: Any) -> SimpleNamespace:
    return SimpleNamespace(type="tool_use", id=f"id-{name}", name=name, input=args)


def say(text: str) -> SimpleNamespace:
    return SimpleNamespace(type="text", text=text)


USAGE = SimpleNamespace(
    input_tokens=100, output_tokens=10, cache_creation_input_tokens=5, cache_read_input_tokens=1000
)


class FakeClient:
    """Plays the given turns; a turn is its content blocks, or a stop reason."""

    def __init__(self, *turns: list[Any] | str) -> None:
        self.turns = list(turns)
        self.sent: list[dict[str, Any]] = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    async def _create(self, **kwargs: Any) -> Any:
        self.sent.append({**kwargs, "messages": list(kwargs["messages"])})
        turn = self.turns.pop(0)
        if isinstance(turn, str):
            return SimpleNamespace(stop_reason=turn, content=[], usage=USAGE)
        return SimpleNamespace(stop_reason="tool_use", content=turn, usage=USAGE)


def drive(client: Any, page: FakePage | None = None, **options: Any) -> tuple[dict[str, Any], FakePage]:
    """Run the agent's loop on ``page``, without launching a browser."""
    agent = BrowserAgent(client=client, **options)
    agent.page = page or FakePage()
    return asyncio.run(agent._loop("find it")), agent.page


def test_acts_until_done() -> None:
    client = FakeClient(
        [call("click", index=0)],
        [call("type_text", index=0, text="frieren", press_enter=True)],
        [call("scroll", direction="up")],
        [call("navigate", url="https://site.example/b")],
        [call("done", answer="42", success=True)],
    )
    result, page = drive(client)
    assert result == {"answer": "42", "success": True, "steps": 5}
    assert page.actions == [
        ("click", "[data-otakrawl-idx='0']"),
        ("fill", "frieren"),
        ("press", "Enter"),
        ("wheel", -800),
        ("goto", "https://site.example/b"),
    ]


def test_the_model_sees_the_task_and_the_page() -> None:
    client = FakeClient([say("done")])
    result, _ = drive(client, FakePage("<p>Hello</p>"))
    assert result == {"answer": "done", "success": True, "steps": 1}
    sent = str(client.sent[0]["messages"])
    for expected in ("Task: find it", START, "[0] <a> Next -> /next", "Hello"):
        assert expected in sent


def test_history_is_only_ever_appended_to() -> None:
    """A changed earlier message would invalidate the model's thinking, and the prompt cache."""
    client = FakeClient([call("scroll", direction="down")], [call("scroll", direction="down")], [say("x")])
    drive(client, use_vision=True)
    first, second, third = (c["messages"] for c in client.sent)
    assert (len(first), len(second), len(third)) == (1, 3, 5)
    assert third[:3] == second and second[:1] == first


@pytest.mark.parametrize(
    ("bad", "reason"),
    [
        (call("navigate", url="file:///etc/passwd"), "Only http(s)"),
        (call("click", index=7), "element not found"),
        (call("fly"), "Unknown tool"),
    ],
)
def test_a_failed_action_is_reported_to_the_model(bad: Any, reason: str) -> None:
    client = FakeClient([bad], [say("gave up")])
    _, page = drive(client)
    outcome = client.sent[1]["messages"][-1]["content"][0]
    assert outcome["is_error"] is True and outcome["tool_use_id"] == bad.id
    assert reason in str(outcome["content"])
    assert page.actions == []


def test_every_call_of_a_turn_gets_its_result() -> None:
    client = FakeClient([call("click", index=0), call("scroll", direction="down")], [say("x")])
    drive(client)
    content = client.sent[1]["messages"][-1]["content"]
    assert [b["tool_use_id"] for b in content if b["type"] == "tool_result"] == ["id-click", "id-scroll"]


def test_read_page_is_capped() -> None:
    client = FakeClient([call("read_page")], [say("x")])
    drive(client, FakePage("<p>" + "word " * READ_PAGE_CHARS + "</p>"))
    text = client.sent[1]["messages"][-1]["content"][0]["content"][0]["text"]
    assert "[...truncated]" in text and len(text) < READ_PAGE_CHARS + 10_000


def test_vision_sends_a_screenshot() -> None:
    client = FakeClient([say("x")])
    drive(client, use_vision=True)
    assert [b["type"] for b in client.sent[0]["messages"][0]["content"]].count("image") == 1


def test_observing_survives_a_navigation() -> None:
    page = FakePage()
    page.evaluate_failures = 1
    result, _ = drive(FakeClient([say("x")]), page)
    assert result["success"] is True


@pytest.mark.parametrize("reason", ["refusal", "max_tokens"])
def test_stops_when_the_model_does(reason: str) -> None:
    result, _ = drive(FakeClient(reason))
    assert result == {"answer": f"Stopped: {reason}", "success": False, "steps": 1}


def test_max_steps() -> None:
    client = FakeClient(*([call("scroll", direction="down")] for _ in range(2)))
    result, _ = drive(client, max_steps=2)
    assert result == {"answer": "Stopped: max_steps reached", "success": False, "steps": 2}


def test_history_is_cached_and_the_budget_ends_the_run() -> None:
    client = FakeClient(*([call("scroll", direction="down")] for _ in range(5)))
    agent = BrowserAgent(client=client, token_budget=200)  # type: ignore[arg-type]
    agent.page = FakePage()
    result = asyncio.run(agent._loop("find it"))
    assert result == {"answer": "Stopped: token_budget used up", "success": False, "steps": 2}
    assert agent.usage.requests == 2 and agent.usage.spent == 230
    assert all(c["cache_control"] == {"type": "ephemeral"} for c in client.sent)
