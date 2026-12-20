---
title: Extraction with Claude
description: Turn pages into structured data with Claude, or let an agent carry out a task in a browser.
---

# Extraction with Claude

Two optional tools use the [Claude API](https://platform.claude.com/docs): `AIExtractor` turns a page
into data of the shape you ask for, and `BrowserAgent` carries out a task in a browser. Both cost
tokens, so try JSON-LD, OpenGraph and selectors first (see [Parsing](./parsing)).

```bash
pip install "otakrawl[ai] @ git+https://github.com/HilthonTT/otakrawl"
```

Set your API key in `ANTHROPIC_API_KEY`, or pass your own `AsyncAnthropic` as `client`.

## Extract data from a page

Describe the result as a JSON Schema. Every property is required in the reply, so let those a page may
lack be `null`.

```python
from otakrawl import Engine, Spider
from otakrawl.ai import AIExtractor

SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "episodes": {"anyOf": [{"type": "integer"}, {"type": "null"}]},
    },
}


class Titles(Spider):
    name = "titles"
    start_urls = ["https://site.example/anime/1"]
    ai = AIExtractor(effort="low", token_budget=200_000)

    async def parse(self, response):
        for record in await self.ai.extract_response(response, SCHEMA, prompt="Extract the anime."):
            yield record
```

The result is a list: one entry per part of the page, and only very long pages have more than one.
With only HTML at hand, use `extract(html, SCHEMA, url=...)`. For anime and manga sites,
`MediaPageSpider(ai=AIExtractor())` reads structured data first and asks Claude only when there is none.

| Error                 | Meaning                                                                         |
| --------------------- | ------------------------------------------------------------------------------- |
| `ExtractionError`     | No usable reply: refused, not JSON, or cut at `max_tokens` (raise it)           |
| `TokenBudgetExceeded` | The `token_budget` is spent; nothing was sent                                   |
| `AIInputDisallowed`   | The site's robots.txt sets `ai-input=no`; nothing was sent                      |

The last two are `ExtractionError`s too.

## Carry out a task in a browser

`BrowserAgent` also needs the `browser` extra and `playwright install chromium`.

```python
import asyncio
from otakrawl.ai import BrowserAgent

agent = BrowserAgent(allowed_domains=["site.example"], max_steps=15, token_budget=300_000)
result = asyncio.run(agent.run("When does the next episode air?", start_url="https://site.example/"))
print(result)  # {"answer": "...", "success": True, "steps": 4}
```

::: warning
A web page can contain text written to mislead the model. The agent is told to treat pages as
untrusted data, but that is no guarantee. Set `allowed_domains`, and do not give it tasks where a
wrong click does harm.
:::

The agent opens only pages that `allowed_domains` and robots.txt allow, and leaves sites that set
`ai-input=no`. A redirect is followed by the browser before it can be checked: the target is then
closed without the model seeing it. `obey_robots=False` turns the robots.txt and `ai-input` checks off.

## Keep the cost in check

Both tools count their tokens in `usage`: `AIExtractor` over its lifetime, `BrowserAgent` per run.

```python
print(agent.usage)        # TokenUsage(requests=4, input_tokens=..., output_tokens=..., ...)
print(agent.usage.spent)  # what token_budget counts: everything but cache reads
```

`token_budget` is checked before each request, so the total can end somewhat above it. Other ways to
spend less: a lower `effort` (`AIExtractor`), a smaller `model`, fewer `max_steps`, and leaving
`use_vision` off. `BrowserAgent` caches its history, so earlier steps are cheap to send again.
