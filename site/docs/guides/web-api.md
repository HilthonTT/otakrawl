---
title: Web API
description: otakrawl's lookups over HTTP, with free API keys. Endpoints, limits, errors and how to host it.
---

# Web API

The lookups are also a small HTTP API. [Create a free key](/playground), then send it with every request:

```bash
curl -H "Authorization: Bearer $OTAKRAWL_KEY" "https://YOUR-API/v1/titles?query=frieren"
```

| Endpoint                            | Gives                                   | Parameters                  |
| ----------------------------------- | --------------------------------------- | --------------------------- |
| `GET /v1/titles`                    | Anime or manga by title                 | `query`, `kind`, `limit`    |
| `GET /v1/seasons/{year}/{season}`   | The anime of one season                 | `limit`                     |
| `GET /v1/airing`                    | The next episodes                       | `days`, `user`, `limit`     |
| `GET /v1/users/{user}/list`         | A public AniList list                   | `kind`, `status`, `limit`   |
| `GET /v1/manga/{manga_id}/chapters` | The newest chapters on MangaDex         | `language`, `limit`         |
| `POST /v1/keys`                     | A new key (the only one without a key)  |                             |
| `GET /v1/keys/current`              | When your key was made                  |                             |
| `DELETE /v1/keys/current`           | Deletes your key                        |                             |

The API's own `/docs` page is a Swagger UI with every parameter. A lookup gives `results`, `more` (there
are more than `limit`), and `incomplete` with the reason when a source failed.

## Keys and limits

- A key is shown once, and only a hash of it is stored. It is **deleted after 30 days without a request**.
- 30 requests a minute for each key, of which 10 may be new lookups. Repeated ones come from a cache.
- 3 new keys a day for each IP address.
- All callers share what AniList and MangaDex allow, so a busy minute can give a `503`.

The `RateLimit-Limit`, `RateLimit-Remaining` and `RateLimit-Reset` headers say where you stand.

## Errors

Every error is `{"error": {"code": "...", "message": "..."}}`.

| Status | Meaning                                                                        |
| ------ | ------------------------------------------------------------------------------ |
| `401`  | No key, or one that is unknown or was deleted                                  |
| `404`  | No such user or title, or a private list                                       |
| `422`  | A parameter is wrong or misspelt; `details` names it                           |
| `429`  | You reached a limit: wait for `Retry-After` seconds                            |
| `502`  | AniList, MyAnimeList or MangaDex failed                                        |
| `503`  | The API or a source is busy: wait for `Retry-After` seconds                    |
| `504`  | A source did not answer in time                                                |

## Host your own

It runs on Vercel with a [Neon](https://neon.com) Postgres database.

1. Copy `.env.example` to `.env`, fill it in, and create the tables:

   ```bash
   uv run --extra web --env-file .env python -m otakrawl.web.migrate
   ```

2. Import the repository in Vercel, and set `DATABASE_URL` (the pooled one) and `CRON_SECRET` there.
   Set `ALLOWED_ORIGINS` too if pages of your own site call the API: browsers are refused everywhere else.
3. Deploy. `vercel.json` installs the `web` extra and deletes idle keys every day.
4. Build this site with `API_URL` set to the address of the API (for GitHub Pages: a repository variable
   of that name).

To run it on your computer, allow the site's development server and start both:

```bash
uv run --extra web --with uvicorn --env-file .env uvicorn otakrawl.web.main:app   # with ALLOWED_ORIGINS=http://localhost:5173
npm --prefix site run dev
```

::: warning Outside Vercel
New keys are limited by IP address. Behind another proxy, every caller seems to have the proxy's address,
and shares one limit: have the proxy limit `POST /v1/keys` instead.
:::
