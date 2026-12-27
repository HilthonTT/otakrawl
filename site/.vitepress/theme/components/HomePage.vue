<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { useData, withBase } from "vitepress";

const REPO_URL = "https://github.com/HilthonTT/otakrawl";
const INSTALL = 'pip install otakrawl';

const { theme } = useData();
const version = computed(() => (theme.value.version ? `v${theme.value.version}` : ""));

// Hero: the banner and a terminal, taking turns every few seconds.
const slides = ["banner", "terminal"] as const;
const slide = ref(0);
const paused = ref(false);
let timer: ReturnType<typeof setInterval> | undefined;

function show(i: number) {
  slide.value = i;
  restart();
}

function restart() {
  if (timer) clearInterval(timer);
  if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  timer = setInterval(() => {
    if (!paused.value && !document.hidden) slide.value = (slide.value + 1) % slides.length;
  }, 5500);
}

onMounted(restart);
onBeforeUnmount(() => timer && clearInterval(timer));

const copied = ref(false);
let copiedTimer: ReturnType<typeof setTimeout> | undefined;
async function copyInstall() {
  try {
    await navigator.clipboard.writeText(INSTALL);
    copied.value = true;
    clearTimeout(copiedTimer); // a second click starts the time again
    copiedTimer = setTimeout(() => (copied.value = false), 1800);
  } catch {
    // Clipboard refused (insecure context): the command stays visible to copy by hand.
  }
}

const pillars = [
  {
    title: "Fetch",
    text: "HTTP first, through a pooled httpx client. Pages that look blocked or rendered by JavaScript are fetched again in headless Chromium.",
    link: "/docs/guides/downloader",
  },
  {
    title: "Parse",
    text: "Read the JSON-LD and OpenGraph a page already publishes, query it with selectors that survive redesigns, or turn it into clean Markdown.",
    link: "/docs/guides/parsing",
  },
  {
    title: "Keep",
    text: "Items flow through pipelines that tidy, filter, deduplicate and write them. Claude fills the gaps when a page has no structure at all.",
    link: "/docs/guides/pipelines",
  },
];

const features = [
  {
    title: "Anime and manga built in",
    text: "Search, seasons, the airing schedule, new chapters and public watch lists from AniList, MyAnimeList, Kitsu and MangaDex, merged into one record shape.",
    link: "/docs/guides/anime",
    icon: "M2 5h8a2 2 0 0 1 2 2v13a2 2 0 0 0-2-2H2zM22 5h-8a2 2 0 0 0-2 2v13a2 2 0 0 1 2-2h8z",
  },
  {
    title: "Selectors that survive redesigns",
    text: "Save an element's fingerprint once. When the site renames its classes, otakrawl finds the element again by its shape.",
    link: "/docs/guides/parsing#selector",
    icon: "M4 4h6v6H4zM14 14h6v6h-6zM10 7h4a3 3 0 0 1 3 3v4",
  },
  {
    title: "Pages as clean Markdown",
    text: "Menus, cookie banners, adverts and scripts removed, links made absolute: ready to hand to a language model.",
    link: "/docs/guides/parsing#markdown",
    icon: "M3 6h18v12H3zM7 15V9l2.5 3L12 9v6M17 9v6m0 0-2-2m2 2 2-2",
  },
  {
    title: "Polite by default",
    text: "Honours robots.txt as RFC 9309 says, adapts its speed to each server, and backs off on 429 and Retry-After.",
    link: "/docs/guides/politeness",
    icon: "M12 3 4 6v6c0 4.5 3.4 8.3 8 9 4.6-.7 8-4.5 8-9V6zM9 12l2 2 4-4",
  },
  {
    title: "Extraction with Claude",
    text: "Describe the data as a JSON Schema and get records back, or let a browser agent carry out a task, within a token budget you set.",
    link: "/docs/guides/ai",
    icon: "M12 3v3M12 18v3M3 12h3M18 12h3M6 6l2 2M16 16l2 2M6 18l2-2M16 8l2-2M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6z",
  },
  {
    title: "Crawls you can stop",
    text: "Stream items as they come, cache responses while you develop, and resume a stopped crawl right where it left off.",
    link: "/docs/guides/crawling#running-a-crawl",
    icon: "M3 12a9 9 0 1 0 3-6.7L3 8M3 3v5h5M12 7v5l3 2",
  },
];

const more: [string, string][] = [
  ["Async throughout", "Built on asyncio, httpx and lxml."],
  ["Command line", "Lookups, seasons, Markdown and site maps."],
  ["Site maps", "Every URL from robots.txt and sitemaps."],
  ["HTTP cache", "Replay responses while you experiment."],
  ["Typed", "Ships py.typed, checked with mypy."],
  ["Python 3.10+", "Tested on Linux, Windows and macOS."],
  ["Middlewares", "Retries, redirects, throttling, headers."],
  ["MIT licensed", "Use it in any project."],
];

const steps = [
  { title: "Install", text: "One pip command. Add the browser, ai or http2 extras when you need them.", link: "/docs/getting-started#install" },
  { title: "Look something up", text: "Run otakrawl anime lookup from a terminal, or call lookup() from Python.", link: "/docs/guides/anime" },
  { title: "Write a spider", text: "Say where a crawl starts and how each page becomes items.", link: "/docs/guides/crawling" },
  { title: "Read the reference", text: "Every public class and function, generated from the docstrings.", link: "/docs/api/" },
];
</script>

<template>
  <div class="home">
    <section class="hero">
      <div class="hero-text">
        <p class="eyebrow">Async web crawling for Python</p>
        <h1>Crawl anime and manga sites <span>without the fragile parts.</span></h1>
        <p class="lead">
          otakrawl fetches pages, finds what you want in them, and gives it back in a form you or a language
          model can use. It knows AniList, MyAnimeList, Kitsu and MangaDex, and turns any of them, or a fan site,
          into records of one shape.
        </p>
        <div class="install">
          <code><span class="prompt" aria-hidden="true">$</span> {{ INSTALL }}</code>
          <button type="button" :aria-label="copied ? 'Copied' : 'Copy the install command'" @click="copyInstall">
            <svg v-if="!copied" viewBox="0 0 24 24" aria-hidden="true">
              <path d="M9 9h11v11H9zM5 15H4V4h11v1" />
            </svg>
            <svg v-else viewBox="0 0 24 24" aria-hidden="true"><path d="m5 12 5 5L20 7" /></svg>
          </button>
        </div>
        <div class="actions">
          <a class="ok-btn ok-btn-primary" :href="withBase('/docs/getting-started')">Get started</a>
          <a class="ok-btn ok-btn-alt" :href="withBase('/playground')">Get an API key</a>
        </div>
        <p class="fine">
          <template v-if="version">{{ version }} · </template>MIT License · Python 3.10+ ·
          <a :href="REPO_URL">Source on GitHub</a>
        </p>
      </div>
      <div
        class="hero-art"
        @mouseenter="paused = true"
        @mouseleave="paused = false"
        @focusin="paused = true"
        @focusout="paused = false"
      >
        <div class="stage">
          <figure class="layer banner" :class="{ active: slide === 0 }" :inert="slide !== 0">
            <img :src="withBase('/media/brand/banner.webp')" alt="otakrawl" width="2400" height="1260" fetchpriority="high" />
          </figure>
          <figure class="layer ok-window term" :class="{ active: slide === 1 }" :inert="slide !== 1">
            <div class="ok-titlebar" aria-hidden="true"><i></i><i></i><i></i><span>otakrawl</span></div>
            <pre><code><span class="c">$</span> otakrawl anime lookup frieren --kind anime
<span class="p">{</span><span class="k">"title"</span>: <span class="s">"Sousou no Frieren"</span>, <span class="k">"title_english"</span>: <span class="s">"Frieren: Beyond Journey's End"</span>,
 <span class="k">"kind"</span>: <span class="s">"anime"</span>, <span class="k">"status"</span>: <span class="s">"finished"</span>, <span class="k">"episodes"</span>: <span class="n">28</span>, <span class="k">"year"</span>: <span class="n">2023</span>,
 <span class="k">"ids"</span>: <span class="p">{</span><span class="k">"anilist"</span>: <span class="n">154587</span>, <span class="k">"mal"</span>: <span class="n">52991</span><span class="p">}</span>, <span class="k">"score"</span>: <span class="n">93</span>, ...<span class="p">}</span>

<span class="c">$</span> otakrawl anime airing --days 1
<span class="p">{</span><span class="k">"episode"</span>: <span class="n">12</span>, <span class="k">"airing_at"</span>: <span class="s">"2026-12-22T15:00:00+00:00"</span>, <span class="k">"media"</span>: <span class="p">{</span>...<span class="p">}}</span>

<span class="c">$</span> otakrawl markdown https://example.com/post/1 -o post.md
<span class="c">$</span> <span class="cursor"></span></code></pre>
          </figure>
        </div>
        <div class="dots" role="group" aria-label="Choose a picture">
          <button
            v-for="(name, i) in slides"
            :key="name"
            type="button"
            :class="{ on: slide === i }"
            :aria-pressed="slide === i"
            :aria-label="name === 'banner' ? 'Show the banner' : 'Show the command line'"
            @click="show(i)"
          ></button>
        </div>
      </div>
    </section>

    <section class="section" aria-labelledby="how">
      <h2 id="how">How it works</h2>
      <p class="sub">A crawl is three steps, and each one has sensible defaults you can replace.</p>
      <div class="pillars">
        <a v-for="(p, i) in pillars" :key="p.title" class="pillar" :href="withBase(p.link)">
          <span class="index" aria-hidden="true">{{ i + 1 }}</span>
          <h3>{{ p.title }}</h3>
          <p>{{ p.text }}</p>
        </a>
      </div>
    </section>

    <section class="section" aria-labelledby="features">
      <h2 id="features">What's in the box</h2>
      <p class="sub">Everything a careful crawler needs, without a framework's worth of ceremony.</p>
      <div class="grid">
        <a v-for="f in features" :key="f.title" class="card" :href="withBase(f.link)">
          <span class="icon" aria-hidden="true">
            <svg viewBox="0 0 24 24"><path :d="f.icon" /></svg>
          </span>
          <h3>{{ f.title }}</h3>
          <p>{{ f.text }}</p>
        </a>
      </div>
      <ul class="more" aria-label="More features">
        <li v-for="[name, d] in more" :key="name">
          <strong>{{ name }}</strong>
          <span>{{ d }}</span>
        </li>
      </ul>
    </section>

    <section class="section" aria-labelledby="code">
      <h2 id="code">See it in code</h2>
      <p class="sub">A few lines each. Pick a tab.</p>
      <div class="code vp-doc">
        <slot name="code" />
      </div>
    </section>

    <section class="section" aria-labelledby="start">
      <h2 id="start">Get started</h2>
      <p class="sub">otakrawl is in early alpha: the API may still change between releases.</p>
      <ol class="steps">
        <li v-for="(s, i) in steps" :key="s.title">
          <span class="index" aria-hidden="true">{{ i + 1 }}</span>
          <h3><a :href="withBase(s.link)">{{ s.title }}</a></h3>
          <p>{{ s.text }}</p>
        </li>
      </ol>
      <div class="cta">
        <a class="ok-btn ok-btn-primary" :href="withBase('/docs/getting-started')">Read the guide</a>
        <a class="ok-btn ok-btn-alt" :href="REPO_URL">GitHub</a>
        <a class="ok-btn ok-btn-alt" :href="withBase('/changelog')">Changelog</a>
      </div>
    </section>
  </div>
</template>

<style scoped>
.home {
  max-width: 1152px;
  margin: 0 auto;
  overflow-x: clip;
  padding: 0 24px 96px;
}
.hero {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1.2fr);
  gap: 56px;
  align-items: center;
  padding: 64px 0 40px;
}
.eyebrow {
  margin: 0 0 16px;
  font-size: 14px;
  font-weight: 600;
  letter-spacing: 0.02em;
  color: var(--vp-c-brand-1);
}
h1 {
  margin: 0;
  font-size: clamp(34px, 4.6vw, 52px);
  line-height: 1.08;
  font-weight: 700;
  letter-spacing: -0.03em;
  color: var(--vp-c-text-1);
}
h1 span {
  display: block;
  color: var(--vp-c-brand-1);
}
.lead {
  margin: 20px 0 0;
  max-width: 34em;
  font-size: 18px;
  line-height: 1.65;
  color: var(--vp-c-text-2);
}
.install {
  display: flex;
  align-items: center;
  gap: 8px;
  max-width: 100%;
  margin-top: 24px;
  padding: 6px 6px 6px 14px;
  border: 1px solid var(--vp-c-divider);
  border-radius: 12px;
  background: var(--vp-c-bg-soft);
}
.install code {
  flex: 1;
  min-width: 0;
  overflow-x: auto;
  white-space: nowrap;
  font-family: var(--vp-font-family-mono);
  font-size: 13px;
  color: var(--vp-c-text-1);
  scrollbar-width: none;
}
.install .prompt {
  color: var(--vp-c-brand-1);
  user-select: none;
}
.install button {
  display: grid;
  flex: none;
  place-items: center;
  width: 34px;
  height: 34px;
  border-radius: 8px;
  color: var(--vp-c-text-2);
  transition: background-color 0.2s, color 0.2s;
}
.install button:hover {
  background: var(--vp-c-default-soft);
  color: var(--vp-c-brand-1);
}
.install button:focus-visible {
  outline: 2px solid var(--vp-c-brand-1);
}
.install svg {
  width: 18px;
  height: 18px;
  fill: none;
  stroke: currentColor;
  stroke-width: 1.8;
  stroke-linecap: round;
  stroke-linejoin: round;
}
.actions,
.cta {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  margin-top: 24px;
}
.cta {
  justify-content: center;
  margin-top: 40px;
}
.fine {
  margin: 16px 0 0;
  font-size: 14px;
  color: var(--vp-c-text-2);
}
.fine a {
  color: var(--vp-c-brand-1);
  text-decoration: underline;
  text-underline-offset: 3px;
}
.hero-art {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 12px;
}
.stage {
  display: grid;
  width: 100%;
  align-items: center;
  perspective: 1400px;
}
.layer {
  grid-area: 1 / 1;
  margin: 0;
  opacity: 0;
  pointer-events: none;
  transform: translateX(48px) rotateY(-22deg) scale(0.9);
  filter: blur(10px);
  transition:
    opacity 0.7s ease,
    transform 1s cubic-bezier(0.22, 1, 0.36, 1),
    filter 0.8s ease;
}
.layer.active {
  opacity: 1;
  pointer-events: auto;
  transform: none;
  filter: none;
}
.layer:not(.active) {
  transform: translateX(-48px) rotateY(22deg) scale(0.9);
}
.layer.active ~ .layer:not(.active) {
  transform: translateX(48px) rotateY(-22deg) scale(0.9);
}
.banner img {
  display: block;
  width: 100%;
  height: auto;
  border-radius: 28px;
  box-shadow: 0 30px 60px -30px rgba(160, 31, 99, 0.6), 0 0 0 1px var(--vp-c-divider);
}
.banner.active {
  transform: rotate(-1.5deg);
}
.term .ok-titlebar span {
  margin-left: 8px;
  font-size: 12px;
  color: var(--vp-c-text-3);
}
.term pre {
  margin: 0;
  padding: 18px 20px 22px;
  overflow-x: auto;
  background: var(--vp-code-block-bg);
  font-family: var(--vp-font-family-mono);
  font-size: 12.5px;
  line-height: 1.75;
  color: var(--vp-c-text-1);
}
.term .c {
  color: var(--vp-c-brand-1);
  user-select: none;
}
.term .k {
  color: var(--vp-c-brand-2);
}
.term .s {
  color: #2f7d4f;
}
.dark .term .s {
  color: #8fd6a8;
}
.term .n {
  color: #b5651d;
}
.dark .term .n {
  color: #f0b47a;
}
.term .p {
  color: var(--vp-c-text-3);
}
.cursor {
  display: inline-block;
  width: 8px;
  height: 1.1em;
  vertical-align: text-bottom;
  background: var(--vp-c-brand-1);
  animation: blink 1.1s steps(1) infinite;
}
@keyframes blink {
  50% {
    opacity: 0;
  }
}
.dots {
  display: flex;
}
.dots button {
  display: grid;
  place-items: center;
  width: 32px;
  height: 32px;
  padding: 0;
  border-radius: 999px;
}
.dots button::before {
  content: "";
  width: 8px;
  height: 8px;
  border-radius: 999px;
  background: var(--vp-c-divider);
  transition:
    width 0.3s ease,
    background-color 0.3s ease;
}
.dots button.on::before {
  width: 24px;
  background: var(--vp-c-brand-1);
}
.dots button:focus-visible {
  outline: 2px solid var(--vp-c-brand-1);
  outline-offset: -2px;
}
@media (prefers-reduced-motion: reduce) {
  .layer,
  .layer:not(.active),
  .layer.active ~ .layer:not(.active),
  .banner.active {
    transform: none;
    filter: none;
  }
  .cursor {
    animation: none;
  }
}
.section {
  padding-top: 96px;
}
.section > h2 {
  margin: 0;
  text-align: center;
  font-size: clamp(28px, 3.5vw, 36px);
  line-height: 1.2;
  font-weight: 700;
  letter-spacing: -0.02em;
  color: var(--vp-c-text-1);
  border: 0;
  padding: 0;
}
.sub {
  max-width: 40em;
  margin: 12px auto 40px;
  text-align: center;
  font-size: 17px;
  line-height: 1.6;
  color: var(--vp-c-text-2);
}
.pillars {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 16px;
}
.pillar,
.card {
  display: block;
  padding: 24px;
  border-radius: 16px;
  border: 1px solid var(--vp-c-divider);
  background: var(--vp-c-bg-soft);
  color: inherit;
  text-decoration: none;
  transition: border-color 0.2s;
}
.pillar:hover,
.card:hover {
  border-color: var(--vp-c-brand-1);
}
.pillar:focus-visible,
.card:focus-visible {
  outline: 2px solid var(--vp-c-brand-1);
  outline-offset: 2px;
}
.index {
  display: inline-grid;
  place-items: center;
  width: 28px;
  height: 28px;
  border-radius: 8px;
  font-size: 14px;
  font-weight: 700;
  color: var(--vp-c-brand-1);
  background: var(--vp-c-brand-soft);
}
.pillar h3,
.card h3,
.steps h3 {
  margin: 14px 0 6px;
  font-size: 17px;
  line-height: 1.4;
  font-weight: 600;
  color: var(--vp-c-text-1);
}
.pillar p,
.card p,
.steps p {
  margin: 0;
  font-size: 15px;
  line-height: 1.6;
  color: var(--vp-c-text-2);
}
.grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 16px;
}
.icon {
  display: grid;
  place-items: center;
  width: 40px;
  height: 40px;
  border-radius: 10px;
  background: var(--vp-c-brand-soft);
  color: var(--vp-c-brand-1);
}
.icon svg {
  width: 20px;
  height: 20px;
  fill: none;
  stroke: currentColor;
  stroke-width: 1.8;
  stroke-linecap: round;
  stroke-linejoin: round;
}
.more {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 24px 20px;
  margin: 40px 0 0;
  padding: 28px 0 0;
  list-style: none;
  border-top: 1px solid var(--vp-c-divider);
}
.more li {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 14px;
  line-height: 1.5;
}
.more strong {
  color: var(--vp-c-text-1);
  font-weight: 600;
}
.more span {
  color: var(--vp-c-text-2);
}
.code {
  max-width: 820px;
  margin: 0 auto;
}
.code :deep(.vp-code-group) {
  margin: 0;
  border-radius: 14px;
  overflow: hidden;
  box-shadow: var(--ok-shadow);
}
.code :deep(.vp-code-group .tabs) {
  border-radius: 0;
  background: var(--ok-stage);
}
.code :deep(.vp-code-group div[class*="language-"]) {
  border-radius: 0;
  margin: 0;
}
.steps {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 16px;
  margin: 0;
  padding: 0;
  list-style: none;
}
.steps li {
  padding: 20px;
  border-radius: 16px;
  border: 1px solid var(--vp-c-divider);
}
.steps h3 a {
  color: inherit;
  text-decoration: none;
}
.steps h3 a:hover {
  color: var(--vp-c-brand-1);
  text-decoration: underline;
  text-underline-offset: 3px;
}
@media (max-width: 1000px) {
  .hero {
    grid-template-columns: minmax(0, 1fr);
    gap: 40px;
    padding-top: 40px;
  }
  .grid,
  .steps,
  .more {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
@media (max-width: 640px) {
  .home {
    padding: 0 16px 64px;
  }
  .banner.active {
    transform: none;
  }
  .banner img {
    border-radius: 16px;
  }
  .actions > * {
    flex: 1 1 auto;
    justify-content: center;
  }
  .pillars,
  .grid,
  .steps {
    grid-template-columns: 1fr;
  }
  .section {
    padding-top: 64px;
  }
  .lead {
    font-size: 17px;
  }
}
</style>
