---
title: Development
description: Run the tests, linters and type checks, and how CI and releases work.
---

# Development

```bash
pip install -e ".[dev]"
pytest -m "not network" --cov   # tests marked "network" call the live APIs; CI needs 90% coverage
ruff check src tests scripts
ruff format --check src tests scripts
mypy
```

CI runs these on Linux, Windows and macOS for Python 3.10 to 3.14, reports test coverage, and
builds the package. The dev tools are pinned to a minor version, so a new ruff or mypy release
cannot break CI on its own; raise the pins in a change of their own. The tests
marked `browser` drive a real Chromium against a local server in a job of their own; they are skipped on
your machine until you run `pip install -e ".[browser]"` and `playwright install chromium`. A
weekly workflow runs the `network` tests against AniList, Jikan and MangaDex, and pushing a
`v*` tag publishes to PyPI and creates a GitHub release. See [CONTRIBUTING.md](https://github.com/HilthonTT/otakrawl/blob/main/CONTRIBUTING.md),
[CHANGELOG.md](https://github.com/HilthonTT/otakrawl/blob/main/CHANGELOG.md) and [SECURITY.md](https://github.com/HilthonTT/otakrawl/blob/main/SECURITY.md).

## This website

The site is built with [VitePress](https://vitepress.dev/) from the `site/` folder. The guides are
Markdown files in `site/docs/`; the API reference is generated from the docstrings by
`scripts/gen_api.py` each time the site is built, so it is never edited by hand.

```bash
pip install -e ".[docs]"   # griffe, which reads the docstrings
cd site
npm install
npm run dev                # http://localhost:5173/otakrawl/, reloads as you edit
```

`scripts/build-site.sh` builds the whole site into `_site/`, ready for any static host. A push to
`main` publishes it to GitHub Pages. The site is served under `/otakrawl/` by default; set
`DOCS_BASE=/` (and `DOCS_SITE_URL`) to build it for a host that serves it at the root of a domain.
