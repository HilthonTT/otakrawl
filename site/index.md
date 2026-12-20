---
layout: home
markdownStyles: false
title: otakrawl
titleTemplate: Async web crawling for anime and manga sites
description: otakrawl is an async Python crawling framework for anime and manga sites, with adaptive selectors, LLM-ready Markdown and Claude-powered extraction.
---

<HomePage>
<template #code>

::: code-group

```python [Anime lookup]
import asyncio
from otakrawl.sources.anime import lookup

# AniList, Jikan and MangaDex at once: one merged record per title.
for record in asyncio.run(lookup("frieren")):
    print(record["title"], record["year"], record["score"], record["ids"])
```

```python [Spider]
from otakrawl.core import Item, Spider, crawl


class BlogSpider(Spider):
    name = "blog"
    start_urls = ["https://example.com/blog/"]
    allowed_domains = ["example.com"]

    async def parse(self, response):
        for link in response.css("article h2 a::attr(href)").getall():
            yield response.follow(link, callback=self.parse_post)

    def parse_post(self, response):
        yield Item(url=response.url, title=response.css("h1").get())


items = crawl(BlogSpider(), concurrency=4)
```

```python [Adaptive selectors]
from otakrawl.parsing import Selector

# Save the element's fingerprint the first time...
price = Selector(html, url="https://shop.example").css(".price", auto_save=True).get()

# ...and find it again after the site renames .price.
price = Selector(new_html, url="https://shop.example").css(".price", adaptive=True).get()
```

```python [Markdown]
from otakrawl.parsing import find_types, structured_data, to_markdown

# The main content only: no menus, cookie banners or scripts.
md = to_markdown(html, base_url="https://example.com/post/1")

# The JSON-LD and OpenGraph data the page already publishes.
data = structured_data(html)
products = find_types(data["json_ld"], "Product")
```

```python [Claude]
from otakrawl.ai import AIExtractor

SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "episodes": {"anyOf": [{"type": "integer"}, {"type": "null"}]},
    },
}

ai = AIExtractor(effort="low", token_budget=200_000)
records = await ai.extract(html, SCHEMA, url="https://site.example/anime/1")
```

```bash [CLI]
otakrawl anime lookup "dungeon meshi" --kind manga
otakrawl anime airing --days 3
otakrawl manga chapters https://mangadex.org/title/<id> --lang en
otakrawl markdown https://example.com/post/1 -o post.md
otakrawl map https://example.com --include "*/anime/*" --limit 500
```

:::

</template>
</HomePage>
