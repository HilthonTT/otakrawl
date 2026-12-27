import { readFileSync } from "node:fs";
import { defineConfig } from "vitepress";

const repo = "https://github.com/HilthonTT/otakrawl";

// GitHub Pages serves the site under /otakrawl/. Set DOCS_BASE=/ for a host that serves it at the
// root of a domain (a custom domain, Cloudflare Pages, Netlify), and DOCS_SITE_URL for its address.
const base = withSlashes(process.env.DOCS_BASE || "/otakrawl/");
const siteUrl = (process.env.DOCS_SITE_URL || "https://hilthontt.github.io/otakrawl/").replace(/\/?$/, "/");

// Where the web API runs (src/otakrawl/web), for the playground. "npm run dev" uses a local one.
const apiUrl = (
  process.env.API_URL || (process.argv.includes("build") ? "" : "http://localhost:8000")
).replace(/\/+$/, "");

const version =
  readFileSync(new URL("../../src/otakrawl/__init__.py", import.meta.url), "utf8").match(
    /__version__\s*=\s*"([^"]+)"/,
  )?.[1] ?? "";

function withSlashes(path: string) {
  return `/${path.replace(/^\/+|\/+$/g, "")}/`.replace(/^\/\/$/, "/");
}

const guide = (page: string) => `/docs/guides/${page}`;
const api = (page: string) => `/docs/api/${page}`;

export default defineConfig({
  lang: "en",
  title: "otakrawl",
  titleTemplate: ":title · otakrawl",
  description:
    "An async web-crawling framework for anime and manga sites, with adaptive selectors, LLM-ready Markdown and Claude-powered extraction.",
  base,
  cleanUrls: true,
  lastUpdated: true,

  head: [
    ["link", { rel: "icon", type: "image/svg+xml", href: `${base}media/brand/mark-flat.svg` }],
    ["meta", { name: "theme-color", content: "#ee4c9b" }],
    ["meta", { property: "og:type", content: "website" }],
    ["meta", { property: "og:site_name", content: "otakrawl" }],
    ["meta", { property: "og:image", content: `${siteUrl}media/brand/banner.png` }],
    ["meta", { name: "twitter:card", content: "summary_large_image" }],
  ],

  sitemap: { hostname: siteUrl },

  markdown: {
    theme: { light: "github-light", dark: "github-dark" },
  },

  themeConfig: {
    version,
    apiUrl,
    logo: { src: "/media/brand/mark-flat.svg", alt: "" },
    siteTitle: "otakrawl",

    nav: [
      { text: "Guide", link: "/docs/getting-started", activeMatch: "^/docs/(getting-started|guides/|development)" },
      { text: "Reference", link: "/docs/api/", activeMatch: "^/docs/api/" },
      { text: "Web API", link: "/playground" },
      { text: "Changelog", link: "/changelog" },
      {
        text: version ? `v${version}` : "Links",
        items: [
          { text: "Releases", link: `${repo}/releases` },
          { text: "Contributing", link: `${repo}/blob/main/CONTRIBUTING.md` },
          { text: "Security", link: `${repo}/blob/main/SECURITY.md` },
        ],
      },
    ],

    sidebar: {
      "/docs/": [
        {
          text: "Introduction",
          items: [{ text: "Getting started", link: "/docs/getting-started" }],
        },
        {
          text: "Anime and manga",
          items: [
            { text: "Sources and records", link: guide("anime") },
            { text: "Command line", link: guide("cli") },
            { text: "MCP server", link: guide("mcp") },
            { text: "Web API", link: guide("web-api") },
          ],
        },
        {
          text: "Crawling",
          items: [
            { text: "Spiders and crawls", link: guide("crawling") },
            { text: "Mapping a site", link: guide("mapping") },
            { text: "Downloader", link: guide("downloader") },
            { text: "Item pipelines", link: guide("pipelines") },
            { text: "Crawl politely", link: guide("politeness") },
          ],
        },
        {
          text: "Data",
          items: [
            { text: "Parsing", link: guide("parsing") },
            { text: "Extraction with Claude", link: guide("ai") },
          ],
        },
        {
          text: "API reference",
          collapsed: false,
          items: [
            { text: "Overview", link: api("") },
            { text: "otakrawl.core", link: api("core") },
            { text: "otakrawl.downloader", link: api("downloader") },
            { text: "otakrawl.downloader.<wbr>middlewares", link: api("middlewares") },
            { text: "otakrawl.pipelines", link: api("pipelines") },
            { text: "otakrawl.parsing", link: api("parsing") },
            { text: "otakrawl.mapper", link: api("mapper") },
            { text: "otakrawl.sources.anime", link: api("anime") },
            { text: "otakrawl.ai", link: api("ai") },
          ],
        },
        {
          text: "Project",
          items: [
            { text: "Development", link: "/docs/development" },
            { text: "Changelog", link: "/changelog" },
          ],
        },
      ],
      "/changelog": [
        {
          text: "Project",
          items: [
            { text: "Getting started", link: "/docs/getting-started" },
            { text: "Development", link: "/docs/development" },
            { text: "Changelog", link: "/changelog" },
          ],
        },
      ],
    },

    outline: { level: [2, 3], label: "On this page" },
    editLink: { pattern: `${repo}/edit/main/site/:path`, text: "Edit this page on GitHub" },
    lastUpdated: { text: "Last updated", formatOptions: { dateStyle: "medium" } },
    docFooter: { prev: "Previous", next: "Next" },
    footer: {
      message:
        'otakrawl is not affiliated with AniList, MyAnimeList, Kitsu, MangaDex or Anthropic. Released under the <a href="https://github.com/HilthonTT/otakrawl/blob/main/LICENSE">MIT License</a>.',
    },

    search: { provider: "local" },
    socialLinks: [{ icon: "github", link: repo, ariaLabel: "otakrawl on GitHub" }],
    externalLinkIcon: true,
  },
});
