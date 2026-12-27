---
title: MCP server
description: Give Claude and other assistants otakrawl's anime and manga lookups as tools.
---

# MCP server

`otakrawl mcp` serves the lookups to an AI assistant over the
[Model Context Protocol](https://modelcontextprotocol.io/), on stdin and stdout. It needs Python 3.11 or
later:

```bash
pip install "otakrawl[mcp]"
claude mcp add otakrawl -- otakrawl mcp   # Claude Code
```

For an assistant that is set up with a JSON file, such as Claude Desktop:

```json
{ "mcpServers": { "otakrawl": { "command": "otakrawl", "args": ["mcp"] } } }
```

| Tool              | Gives                                                                  |
| ----------------- | ---------------------------------------------------------------------- |
| `find_titles`     | Anime or manga by title, with the IDs on each site                     |
| `season_anime`    | The anime of one season, most popular first                            |
| `airing_episodes` | The next episodes; with `user`, only of what that person is watching   |
| `user_list`       | A public AniList list, by status                                       |
| `manga_chapters`  | The newest chapters of a manga on MangaDex                             |

Every tool only reads public data. Calls run one at a time, about two seconds apart, to stay within
AniList's rate limit. When a source is down, a search gives what the others found and says which one is
missing.

Logs go to stderr; `otakrawl mcp -v` shows each request.
