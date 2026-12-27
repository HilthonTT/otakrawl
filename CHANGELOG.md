# Changelog

All notable changes to otakrawl are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.2.0] - 2026-12-27

### Added

- `otakrawl mcp`: an MCP server that gives Claude and other assistants the anime and manga lookups as
  tools. Needs the `mcp` extra.
- A web API (`otakrawl.web`, the `web` extra) with the same lookups, free API keys that are deleted when
  unused, rate limits and a Swagger UI, ready for Vercel and Neon. The site has a page to get a key and
  try it.
- `HttpFetcher(proxy=...)` sends a crawl through a proxy: its requests, robots.txt and the pages
  rendered in the browser. `BrowserFetcher` and `RobotsTxtMiddleware` take a `proxy` of their own too.
- `HttpFetcher(max_connections=...)` caps the open connections.
- `otakrawl anime airing --user NAME`, and `UserAiringSpider` from Python: the coming episodes of the
  titles on someone's public AniList list, with their progress.

### Changed

- Checkpoints of a resumable crawl write only what changed since the last one, in a worker thread, so
  they hold up a large crawl far less. The state is now an SQLite file, `state.db`; a `state.json` saved
  by an earlier version is still resumed.
- `AIExtractor` and `BrowserAgent` use `claude-opus-5-6` by default.
- Command line: a crawl that was answered but found nothing says so, instead of "no response".
- New logo and banner.

### Fixed

- `BrowserAgent` waits for the tab a click opens. Before, the model was shown the old page, and its next
  action could land on whatever had the same number in the new tab.
- A resumed crawl continues its stats instead of counting from zero.
- `Engine(concurrency=...)` above 100 is no longer held back by a limit of 100 open connections, which
  could end in timeouts.
- `merge_media()` and `lookup()` no longer merge two works of one source that share a title and year,
  such as a manga and its light novel. The second one's ID was lost.
- `to_markdown()`, and so `AIExtractor`, keep a page that is wrapped in one `<form>`, as ASP.NET pages
  are, instead of returning nothing.
- One item holding a lone surrogate (half of an emoji) no longer makes `JsonLinesPipeline` lose the rest
  of its batch, or the command line lose all its results.
- A malformed sitemap URL (a bad port, a line break) no longer fails the whole `map_site()` call.
- HTML nested more than 255 levels deep keeps all its content, and `parse_html()` accepts lone surrogates.
- `Response.text` reads `Shift_JIS`, `gb2312`, `ISO-8859-1` and the like as browsers do, so `①` and `髙`
  survive. It leaves out the byte order mark, which made `Response.json()` fail, and a `charset` that is
  no text encoding no longer raises.
- `from_structured()` accepts a list of ratings and names that are lists or objects, and a rating of 87
  without a `bestRating` is a score of 87, not 870. `find_types()` also matches types written in full
  (`http://schema.org/TVSeries`), and absurdly nested JSON-LD is skipped.
- AniList requests are retried after a timeout.
- AniList staff such as "Story Editor" or "Art Assistant" are no longer listed as authors.
- `AniListUserListSpider` includes entries that are only in a custom list.
- `to_markdown()` puts `<dl>`, `<figure>`, `<details>` and `<address>` on lines of their own, keeps lists
  nested inside a `<div>` and text placed directly in a `<ul>`, and keeps `<br>` and blank lines in code
  blocks. Links around a heading, or with spaces or unbalanced brackets, are valid Markdown.
- `Request.follow()` and `Response.follow()` ignore spaces around a link.
- `HttpFetcher` follows redirects and retries errors whose `Content-Type` is not a text type, instead of
  skipping them. `allowed_types` applies to 2xx responses.
- A `BrowserFetcher` fetch that waits for a free page while Chromium crashes uses the relaunched browser
  instead of failing.
- An HTML page whose `<meta charset>` wrongly says UTF-16 is read as UTF-8, as in browsers.
- `to_markdown()` writes no emphasis or links inside code spans, where they would show as `**` and `[]()`,
  and a line that starts with a code span of three backticks no longer opens a code block.
- `otakrawl anime airing --days` with a huge number is a usage error instead of a traceback.

## [0.1.1] - 2026-12-21

### Changed

- otakrawl is on PyPI: install it with `pip install otakrawl`.
- The source archive no longer includes the brand art and the docs site, so it is 166 KB instead of 2 MB.
- Releases list SHA-256 checksums and carry a signed build attestation, which
  `gh attestation verify FILE --repo HilthonTT/otakrawl` checks.

## [0.1.0] - 2026-12-21

### Fixed

- Command line: `anime lookup` exits with `3` (partial results) and names the source when one failed,
  instead of `0`, and honours `--stats` (counters per source). From Python, the new
  `lookup_sources()` returns the records with each source's problems and counters.
- `AIExtractor(max_tokens=...)` sets the longest reply (default 16000, as before), so the advice in the
  "Reply truncated" error can be followed. Replies are streamed, which the SDK requires for high limits.
- `Selector.xpath()` returns attributes, text nodes and computed values (`//a/@href`, `//p/text()`,
  `count(//p)`) instead of dropping them or raising a `TypeError`. `auto_save=True` with a query that
  selects no element but a value raises a `ValueError`.
- `Selector.css()` supports Scrapy's `::text` and `::attr(name)`, also with `auto_save` and `adaptive`.
- `Selector.text` (so `.get()` and `.getall()`) separates words at `<br>` and block elements
  (`one<br>two` is `one two`, not `onetwo`) and leaves out scripts, styles and templates inside the
  element.
- `Selector.html` no longer includes the text that follows the element.
- `SelectorList.css()` and `.xpath()` return a node once when nested elements of the list both
  contain it.
- `to_markdown()` matches boilerplate words whole, so a `has-sidebar` wrapper or a `multimodal` class
  no longer loses its content. It keeps every `<article>` of a listing instead of the first, links in
  table cells, and the line breaks of code blocks in list items.
- `HttpCacheMiddleware` keeps the site's `Content-Signal` with each page, so `MediaPageSpider` also
  honours `ai-input=no` on cached pages. Entries saved before this are fetched again.
- Command line: `anime season`, `anime airing`, `anime list` and `manga chapters` say on stderr when
  some pages failed, and exit with the new code `3` (partial results) instead of `0`. The results that
  did arrive are still written.
- `map_site` resolves the start page's links against its `<base href>`.
- Command line: `-v`, `-o`, `--cache` and `--stats` are accepted after the command as well as before
  it. An `-o` path in a missing folder is refused before the crawl instead of failing after it, `map`
  refuses `--cache` and `--stats` instead of ignoring them, and `map` and `markdown` assume `https://`
  for a URL without a scheme and refuse one that is not http(s).
- A malformed link (such as `http://[oops/`) no longer fails the page it is on:
  `Selector.links()`, `to_markdown()` and the default `Spider.parse` skip it, `from_structured()`
  leaves the cover URL out, and the scheduler refuses a request whose URL cannot be parsed
  (`invalid_urls` in the stats). `Request.follow()` and `Response.follow()` raise a
  `ValueError` that names the link.
- `HttpCacheMiddleware(vary=...)` stores a response under the key it was looked up with, so a
  header that `DefaultHeadersMiddleware` fills in later (`Accept-Language`) no longer makes every
  lookup miss. A failed cache write (a full disk) is logged and the page kept, two writes of one
  entry no longer share a temporary file, and expired entries are deleted when found.
- `map_site`: sitemaps are read whatever their XML namespace (none, an `https://` variant,
  Google's 0.84), each is fetched once even when an index lists itself, sitemaps an index lists
  on another host are skipped, a sitemap or `.gz` over 50 MB uncompressed is skipped, the start
  page is read up to 10 MB, and its links are taken only if it is a `2xx` HTML page.
- `FetcherRouter` no longer escalates a redirect to the browser, which would follow it past
  `allowed_domains` and robots.txt, nor an error page that holds scripts: the JavaScript-shell
  check applies to `2xx` pages only.
- `BrowserFetcher` sends the request's headers (`Authorization`, `Cookie`...) only with the
  page's requests to its own origin, no longer to the third-party scripts, images and trackers it
  loads.
- `DedupePipeline(keys=...)` lets an item that lacks a key (or has it as `None`) through, counted
  as `dedupe_missing_keys` in the stats; before, all such items looked alike and only the first
  was kept.
- A crawl that stops waits for its workers, progress reporter and retry timers to unwind before
  middlewares and pipelines are closed under them.
- Sets, frozensets and tuples in `meta` (such as `meta["handle_statuses"]`) are saved with a
  resumable job as lists, instead of making the request unsaveable; a request that still cannot be
  saved is logged with its URL and the reason.
- `lookup(sources="jikan")` takes a single source name; before, it was read letter by letter.
- `RetryMiddleware` no longer retries errors of the request itself (`UnsupportedProtocol`,
  `LocalProtocolError`), and retries a `POST` or `PATCH` after a network error only if it cannot
  have reached the server (a failed connection), unless `meta["retry_unsafe"] = True`.
- A server that sends a trickle of bytes no longer holds a worker forever:
  `HttpFetcher(total_timeout=120.0)` caps the whole fetch and raises `TransientFetchError`, which
  `RetryMiddleware` retries.
- robots.txt rules are matched as RFC 9309 says on every Python version (`*` and `$` wildcards,
  the longest match wins), by the new `RobotRules`, in crawls and in `map_site`. Only the first
  500 KiB of a robots.txt are read.
- An errback that raises is logged, and the failed fetch counts as one error, not two.
- Resuming a job whose spider no longer has a saved callback raises a `ValueError` that names the
  callback and says to delete the `state.json`, instead of an `AttributeError`.
- `JsonLinesPipeline` finishes a batch it started writing even when the crawl is cancelled, and on
  resume ends a line that a kill left unfinished before it appends.
- Adaptive selector stores serialise their data on the event loop and write it from a worker
  thread through a unique temporary file, so a write never reads data being changed nor collides
  with another.
- robots.txt `Crawl-delay` and `Request-rate` are honoured during crawls: `RobotsTxtMiddleware`
  puts the delay in `meta["crawl_delay"]` and `AutoThrottleMiddleware` never goes faster.
- robots.txt is fetched again after `RobotsTxtMiddleware(max_age=86400.0)` seconds, as RFC 9309
  asks, so a long crawl follows rules that change while it runs.
- Links resolve against the page's `<base href>` in `Selector.links()`, `Response.follow()` and
  `to_markdown()`. `Selector.base_url` gives it.
- `canonicalize_url()` drops default ports (`:80`, `:443`) and decodes needlessly escaped
  characters (`%7E` is `~`), so those URLs are no longer crawled twice; per-host throttling and
  robots.txt treat `host:80` and `host` as one server. Fingerprints of such URLs change, so a
  resumed job or an existing cache may fetch them once more.
- `Engine.stream(buffer=100)` holds at most `buffer` items for a slow consumer and pauses the
  crawl meanwhile, instead of keeping every item in memory.
- `BrowserFetcher` timeouts and network failures are retried: they raise the new
  `TransientFetchError`, which `RetryMiddleware` handles like an HTTP transport error.
- `BrowserFetcher` recovers when Chromium crashes or disconnects: the pages it was rendering
  raise `TransientFetchError` and are retried, and the next fetch launches a new browser, where
  before every later fetch failed with "Target closed".
- A `wait_selector` that never appears raises the new `SelectorNotFound`, which is not retried;
  it used to count as a timeout and be rendered again up to the retry limit.

### Added

- `BrowserAgent(allowed_domains=[...])` limits the sites the agent may open pages of.
- `AIExtractor` and `BrowserAgent` count the tokens they use in `usage`, and stop once a
  `token_budget` is spent: the extractor raises `TokenBudgetExceeded`, the agent ends its run.
- `BrowserFetcher(selector_timeout_ms=15_000)`: the wait for `wait_selector`, which was fixed.
- `FetcherRouter(max_failed_escalations=3)`: an origin where that many escalations in a row did
  not help (the browser failed or was blocked too) is no longer sent to the browser, so a site
  that blocks browsers as well no longer costs a render per page. `FetcherRouter.escalates_to(url)`
  tells whether a URL would still be escalated.
- `Pipeline.stats`: the engine's stats counter, set before `open()`, for a pipeline to count
  what it does.
- `CleanTextPipeline(fields=..., exclude=...)` chooses the fields to clean.
- `RobotsTxtMiddleware(robots_retries=3, robots_retry_delay=5.0)` (see Changed).
- Periodic checkpoints: `Engine(checkpoint_interval=60.0)` saves a resumable crawl's state while
  it runs, and `Engine.checkpoint()` saves it on demand, so a crawl killed outright resumes from
  its last checkpoint. Pipelines flush first, through the new `Pipeline.checkpoint()` hook.
- `JsonLinesPipeline` also flushes on a timer, so a quiet spell no longer leaves lines in memory.
- `Engine(max_depth=None)` follows links at any depth; `Scheduler.recheck(url)`.
- Memory bounds for broad crawls: `RobotsTxtMiddleware(max_sites=10000)`,
  `AutoThrottleMiddleware(max_hosts=10000)` forget idle sites past that many, and
  `BrowserFetcher(max_open_pages=4)` caps the pages rendered at once.
- `Request(errback=...)`: called with the error response after the last retry, a robots.txt
  block, or the exception of a failed fetch. Saved with resumable jobs like callbacks.
- `Spider.handle_statuses` and `meta["handle_statuses"]`: error statuses whose responses still
  go to the callback.
- Progress reporting: `Engine(progress_interval=60.0)` logs a progress line while a crawl runs, and
  `Engine.progress()` returns the same numbers. `--stats` on the command line prints the crawl's
  counters to stderr.
- `HttpCacheMiddleware(vary=...)`: request headers that are part of the cache key.
- A documentation site (mkdocs, with an API reference from the docstrings), built on every pull
  request and published to GitHub Pages; the `docs` extra installs what it needs.

- Kitsu: `KitsuSpider` and `from_kitsu`, with MyAnimeList and AniList IDs from Kitsu's mappings.
  Kitsu's robots.txt disallows its API, so the spider needs `obey_robots=False` and `lookup`
  leaves it out.
- `AiringScheduleSpider`: episodes airing in a time window, from AniList.
- `AniListUserListSpider`: a user's public anime or manga list.
- `MangaDexChapterSpider`: a manga's chapters by language, with scanlation groups and links to
  official readers.
- CLI: `otakrawl anime airing`, `otakrawl anime list` and `otakrawl manga chapters`.
- `ApiSpider` and `AniListApiSpider` base classes for new JSON API sources.
- A test suite, CI on Linux, Windows and macOS, a weekly check of the live APIs, and releases
  to PyPI from version tags.
- Test coverage in CI.
- `HttpFetcher(max_body_size=..., allowed_types=...)`: bodies are streamed, and oversized or binary
  responses are dropped before download with `ResponseSkipped` (counted as `skipped_*` in stats).
- The `http2` extra, and a clear error when `HttpFetcher(http2=True)` lacks it.
- Resumable crawls: `Engine(job_dir=...)` saves the queue and duplicate filter when a crawl stops
  early, and the next run continues from there.
- `HttpCacheMiddleware` and `Engine(cache_dir=...)`, plus `--cache DIR` on the command line:
  replay responses from disk while developing spiders.
- `Engine.stream()` yields items as they are produced; `Engine(keep_items=False)` stops collecting
  them, for crawls whose items a pipeline already writes out.
- `BaseMiddleware.close()`, called once when a crawl ends to release connections or files.
- `map_site(user_agent=..., obey_robots=..., delay=...)`.

### Fixed

- Redirects no longer get around `allowed_domains` or robots.txt. The HTTP fetcher followed them
  inside the fetch, so a page that redirected to another site or to a disallowed path was fetched
  and parsed. Now the new `RedirectMiddleware` (in the default stack) makes each hop a new
  request, which goes through the scheduler and every middleware like a link: off-site, too deep
  or already crawled targets are not followed (`redirects_dropped` in the stats), robots.txt is
  checked, and the throttle times the host actually contacted. Hops do not count against
  `max_pages`; `meta["redirect_urls"]` lists the URLs that led to a page.
- Markdown: blockquotes no longer keep the HTML source's indentation, which turned their later
  lines into code blocks.
- A pipeline that raises on an item now drops that item only (`pipeline_errors` in the stats);
  before, the rest of the page's items and links were lost.
- Resuming a crawl no longer wipes the earlier output: `JsonLinesPipeline` appends when the run
  continues a saved job, and `DedupePipeline` keeps what it saw. Pipelines get `resumed`,
  `get_state()` and `set_state()` for this, and the state is saved in the job folder.
- A slow or throttled site no longer holds up the others. The scheduler keeps one queue per site
  and the engine skips sites that must still wait, through the new middleware hooks `ready_in`,
  `claim` and `release`. Before, every worker could end up waiting on one site's delay while
  requests to idle sites sat in the queue.
- A damaged `state.json` in a job folder raises a `ValueError` that says so.

### Changed

- **`BrowserAgent` obeys robots.txt** and `Content-Signal: ai-input=no`, however a page is opened (by the
  model, a click, a script or a redirect); pass `obey_robots=False` for the old behaviour. Page content is
  sent inside tool results and marked as untrusted, against prompt injection.
- `AIExtractor.extract_response()` raises `AIInputDisallowed` for a page whose site sets `ai-input=no`;
  before, only `MediaPageSpider` checked it.
- `BrowserAgent` uses prompt caching, so the history it sends again at each step costs a fraction.
- **A robots.txt that fails for a passing reason (a `5xx`, a `429`, a network error) no longer
  blocks its site at once:** the site's requests are held back (workers serve other sites
  meanwhile) while robots.txt is asked for again after 5, 10 and 20 seconds, so they can wait
  about 35 s; only then is the site disallowed for `unreachable_retry` seconds. Before, the first
  failure answered every request with a fake `403` for 300 s. Rules read earlier stay in use while
  a refresh fails.
- **`FetcherRouter` no longer escalates a plain `503` to the browser**: only a `503` that is a known
  bot-challenge page (Cloudflare, DDoS-Guard, Imperva, Sucuri) is. An overloaded server is left to
  `RetryMiddleware`.
- **`CleanTextPipeline` keeps the line structure**: it tidies spaces within lines and collapses runs
  of blank lines, so Markdown and multi-line text stay readable; before, every string became one
  line. Strings inside lists and dicts are cleaned too.
- **Repeated response headers are joined with `", "`, except `Set-Cookie`, joined with a
  newline**, so `headers["set-cookie"].split("\n")` gives each cookie back; before, cookies were
  joined with `", "` too, which cookie dates also contain.
- The scheduler keeps sites in heaps, so taking a request costs about the same with ten sites or
  a hundred thousand. A site that must wait is asked again once its wait is over or a request to
  it finishes.
- A spider's `custom_settings` keys other than `concurrency`, `max_depth` and `max_pages` are
  named in a warning (they were silently ignored), and an `Engine` runs one crawl: a second
  `run()` or `stream()` raises `RuntimeError`.
- `HttpFetcher` no longer follows redirects unless given `follow_redirects=True`. A custom
  `middlewares` stack needs a `RedirectMiddleware` to follow them; without one, `3xx` responses
  go to the callbacks.
- The README is shortened to an introduction; the full guide moved to the documentation site.
- `HttpCacheMiddleware` no longer caches requests that carry an `Authorization` or `Cookie`
  header; pass `cache_private=True` for the old behaviour.
- `JsonLinesPipeline` writes in batches from a worker thread (`flush_every`, `flush_interval`)
  instead of writing and flushing each line on the event loop. Every line is on disk once the
  crawl stops; a killed process can lose up to `flush_interval` seconds of lines.
- The project is renamed from crawlwise to **otakrawl**: install `otakrawl`, import `otakrawl`,
  run `otakrawl`. `CrawlwiseError` is now `OtakrawlError`, and adaptive-selector fingerprints
  are stored in `.otakrawl_adaptive.json`.
- New logo and banner.
- `RetryMiddleware` waits with exponential backoff between attempts (`backoff`, `max_backoff`).
- Idle engine workers wait on a condition instead of polling every second.
- `map_site` obeys robots.txt, identifies itself, paces its requests and stops once it has `limit`
  URLs. With a large site the result is the first `limit` URLs found, not the alphabetically
  first.
- Adaptive selectors: candidates are pruned with cheap upper bounds before the exact comparison,
  so recovery on large pages is much faster with the same result. Inside an event loop,
  fingerprints are written when the crawl ends instead of on every change, and `Selector(store=...)`
  sets a store per selector.
- **robots.txt follows RFC 9309 on errors:** a `5xx`, a `429` or a network error now disallows
  the site (`meta["robots_unreachable"]`) and is retried after `unreachable_retry` seconds;
  before, it allowed everything. robots.txt is fetched over one shared client with the crawler's
  User-Agent.
- **The default User-Agent is now `otakrawl/<version> (+https://github.com/HilthonTT/otakrawl)`**
  instead of a rotating browser identity, and robots.txt rules for `otakrawl` apply to it.
  Rotation is opt-in: `rotate_user_agents = True` on a spider, or
  `DefaultHeadersMiddleware(rotate=True)`.
- Dev tools are pinned to a minor version; `scripts/` is linted and formatted in CI.

### Earlier work

Before the rename, as crawlwise and installable from git only: the async engine, scheduler, HTTP
and browser fetchers, downloader middlewares, item pipelines, adaptive selectors, Markdown
conversion, the site mapper, Claude-powered extraction and browser agent, anime and manga
sources (AniList, Jikan, MangaDex, websites) and the command line.
