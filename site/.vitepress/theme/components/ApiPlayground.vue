<script setup lang="ts">
import { computed, onMounted, reactive, ref, shallowRef, watch } from "vue";
import { useData } from "vitepress";
import { endpoints, requestUrl } from "../api";

const STORED = "otakrawl-api-key";

const { theme } = useData();
const base = computed<string>(() => theme.value.apiUrl);

// The key stays in this tab: sessionStorage is emptied when the tab closes.
const key = ref("");
const isNew = ref(false);
const shown = ref(false);
const copied = ref("");
let copiedTimer: ReturnType<typeof setTimeout> | undefined;
const keyBusy = ref(false);
const keyMessage = ref("");

onMounted(() => (key.value = sessionStorage.getItem(STORED) ?? ""));
watch(key, (value) => {
  if (value) sessionStorage.setItem(STORED, value.trim());
  else sessionStorage.removeItem(STORED);
});

interface Reply {
  status: number;
  ok: boolean;
  headers: Headers;
  body: any;
}

async function call(url: string, method = "GET", withKey = true, signal?: AbortSignal): Promise<Reply> {
  const headers: Record<string, string> = withKey ? { Authorization: `Bearer ${key.value.trim()}` } : {};
  const reply = await fetch(url, { method, headers, signal, credentials: "omit" });
  const text = await reply.text();
  let body: any = null;
  try {
    body = text ? JSON.parse(text) : null;
  } catch {
    body = text;
  }
  return { status: reply.status, ok: reply.ok, headers: reply.headers, body };
}

const problem = (reply: Reply): string => reply.body?.error?.message ?? `The API answered ${reply.status}.`;
const UNREACHABLE = "The API could not be reached. Check your connection and try again.";

async function createKey() {
  keyBusy.value = true;
  keyMessage.value = "";
  try {
    const reply = await call(`${base.value}/v1/keys`, "POST", false);
    if (reply.ok) {
      key.value = reply.body.key;
      isNew.value = shown.value = true;
      keyMessage.value = `It is deleted after ${reply.body.deleted_after_idle_days} days without a request.`;
    } else {
      keyMessage.value = problem(reply);
    }
  } catch {
    keyMessage.value = UNREACHABLE;
  } finally {
    keyBusy.value = false;
  }
}

async function deleteKey() {
  if (!window.confirm("Delete this key? Everything that uses it stops working.")) return;
  keyBusy.value = true;
  try {
    const reply = await call(`${base.value}/v1/keys/current`, "DELETE");
    if (reply.ok || reply.status === 401) {
      key.value = "";
      isNew.value = false;
      keyMessage.value = reply.ok ? "The key is deleted." : "That key was not valid any more.";
    } else {
      keyMessage.value = problem(reply);
    }
  } catch {
    keyMessage.value = UNREACHABLE;
  } finally {
    keyBusy.value = false;
  }
}

async function copy(what: string, text: string) {
  try {
    await navigator.clipboard.writeText(text);
    copied.value = what;
    clearTimeout(copiedTimer); // a second click starts the time again
    copiedTimer = setTimeout(() => (copied.value = ""), 1800);
  } catch {
    // Clipboard refused (insecure context): the text stays visible to copy by hand.
    shown.value = true;
  }
}

function keyEdited() {
  isNew.value = false;
  keyMessage.value = ""; // it was about the key before
}

// --- requests

const current = shallowRef(endpoints[0]); // not ref: its proxy would not equal the list's own object
const values = reactive<Record<string, Record<string, string>>>(
  Object.fromEntries(endpoints.map((e) => [e.id, Object.fromEntries(e.fields.map((f) => [f.name, f.value]))])),
);
const url = computed(() => requestUrl(base.value, current.value, values[current.value.id]));
const curl = computed(() => `curl -H "Authorization: Bearer $OTAKRAWL_KEY" '${url.value}'`);

const busy = ref(false);
const error = ref("");
const result = ref<{ status: number; ok: boolean; ms: number; left: string | null; text: string } | null>(null);
let running: AbortController | undefined;

function choose(endpoint: (typeof endpoints)[number]) {
  running?.abort();
  current.value = endpoint;
  result.value = null;
  error.value = "";
}

async function send() {
  running?.abort();
  const mine = (running = new AbortController());
  busy.value = true;
  error.value = "";
  result.value = null;
  const started = performance.now();
  try {
    const reply = await call(url.value, "GET", true, mine.signal);
    result.value = {
      status: reply.status,
      ok: reply.ok,
      ms: Math.round(performance.now() - started),
      left: reply.headers.get("RateLimit-Remaining"),
      text: JSON.stringify(reply.body, null, 2),
    };
    if (!reply.ok) error.value = problem(reply);
  } catch {
    if (!mine.signal.aborted) error.value = UNREACHABLE;
  } finally {
    if (running === mine) busy.value = false;
  }
}
</script>

<template>
  <div class="api">
    <p v-if="!base" class="note" role="status">This copy of the site was built without the address of an API.</p>

    <section class="panel" aria-labelledby="key">
      <h2 id="key">Your API key</h2>
      <p>Free, and no account needed. Every request needs one.</p>
      <div class="row">
        <input
          v-model="key"
          :type="shown ? 'text' : 'password'"
          aria-label="API key"
          placeholder="Paste a key, or create one"
          autocomplete="off"
          spellcheck="false"
          @input="keyEdited"
        />
        <template v-if="key">
          <button type="button" class="ok-btn ok-btn-alt" :aria-pressed="shown" @click="shown = !shown">
            {{ shown ? "Hide" : "Show" }}
          </button>
          <button type="button" class="ok-btn ok-btn-alt" @click="copy('key', key)">
            {{ copied === "key" ? "Copied" : "Copy" }}
          </button>
          <button type="button" class="ok-btn ok-btn-alt" :disabled="keyBusy || !base" @click="deleteKey">Delete</button>
        </template>
        <button v-else type="button" class="ok-btn ok-btn-primary" :disabled="keyBusy || !base" @click="createKey">
          {{ keyBusy ? "Creating…" : "Create a free key" }}
        </button>
      </div>
      <p class="message" role="status">
        <strong v-if="isNew">Copy it now: it is shown only this once. </strong>{{ keyMessage }}
      </p>
    </section>

    <section class="panel" aria-labelledby="try">
      <h2 id="try">Try it</h2>
      <div class="tabs" role="group" aria-label="Endpoint">
        <button
          v-for="e in endpoints"
          :key="e.id"
          type="button"
          :aria-pressed="e === current"
          :class="{ on: e === current }"
          @click="choose(e)"
        >
          {{ e.title }}
        </button>
      </div>
      <p>{{ current.text }}</p>
      <form :key="current.id" @submit.prevent="send">
        <div class="fields">
          <label v-for="f in current.fields" :key="f.name">
            <span>{{ f.label }}</span>
            <select v-if="f.options" v-model="values[current.id][f.name]">
              <option v-for="o in f.options" :key="o">{{ o }}</option>
            </select>
            <!-- Not v-model: Vue would turn the text of a number field into a number. -->
            <input
              v-else
              :value="values[current.id][f.name]"
              :type="f.type ?? 'text'"
              :min="f.min"
              :max="f.max"
              :step="f.step"
              :required="f.required"
              maxlength="100"
              @input="values[current.id][f.name] = ($event.target as HTMLInputElement).value"
            />
            <small v-if="f.hint">{{ f.hint }}</small>
          </label>
        </div>
        <div class="request">
          <code>{{ curl }}</code>
          <button type="button" class="ok-btn ok-btn-alt" @click="copy('curl', curl)">
            {{ copied === "curl" ? "Copied" : "Copy" }}
          </button>
        </div>
        <button type="submit" class="ok-btn ok-btn-primary" :disabled="busy || !key || !base">
          {{ busy ? "Asking…" : key ? "Send" : "Create a key first" }}
        </button>
      </form>
      <div aria-live="polite">
        <p v-if="error" class="error">{{ error }}</p>
        <p v-if="result" class="status">
          <strong :class="result.ok ? 'good' : 'bad'">{{ result.status }}</strong> in {{ result.ms }} ms<template
            v-if="result.left !== null"
          >
            · {{ result.left }} requests left this minute</template
          >
        </p>
      </div>
      <!-- Always as text, never v-html: titles come from other sites. -->
      <pre v-if="result" class="reply" tabindex="0" aria-label="Reply"><code>{{ result.text }}</code></pre>
    </section>

    <p v-if="base" class="more">
      Every endpoint is described in the <a :href="`${base}/docs`" target="_blank" rel="noopener noreferrer">Swagger UI</a>.
    </p>
  </div>
</template>

<style scoped>
.api {
  display: grid;
  gap: 24px;
  margin-top: 32px;
}
.panel {
  min-width: 0;
  padding: 24px;
  border: 1px solid var(--vp-c-divider);
  border-radius: 16px;
  background: var(--vp-c-bg-soft);
}
.panel h2 {
  margin: 0 0 8px;
  padding: 0;
  border: 0;
  font-size: 22px;
}
.panel p {
  margin: 0 0 16px;
  color: var(--vp-c-text-2);
}
.row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.row input {
  flex: 1 1 280px;
  font-family: var(--vp-font-family-mono);
}
input,
select {
  width: 100%;
  height: 44px;
  padding: 0 12px;
  border: 1px solid var(--vp-c-border);
  border-radius: 10px;
  background: var(--vp-c-bg);
  color: var(--vp-c-text-1);
  font-size: 15px;
}
select {
  appearance: auto;
}
input:focus-visible,
select:focus-visible,
.reply:focus-visible,
.tabs button:focus-visible {
  outline: 2px solid var(--vp-c-brand-1);
  outline-offset: 1px;
}
.ok-btn:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}
.panel .message {
  min-height: 24px;
  margin: 12px 0 0;
}
.message strong {
  color: var(--vp-c-text-1);
}
.tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin: 12px 0;
}
.tabs button {
  padding: 5px 14px;
  border: 1px solid var(--vp-c-divider);
  border-radius: 999px;
  font-size: 14px;
  color: var(--vp-c-text-2);
}
.tabs button:hover {
  border-color: var(--vp-c-brand-1);
}
.tabs button.on {
  border-color: transparent;
  background: var(--vp-c-brand-soft);
  color: var(--vp-c-brand-1);
  font-weight: 600;
}
.fields {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 16px;
}
.fields span {
  display: block;
  margin-bottom: 4px;
  font-size: 14px;
  font-weight: 600;
}
.fields small {
  color: var(--vp-c-text-2);
}
.request {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 20px 0;
}
.request code {
  flex: 1;
  min-width: 0;
  padding: 12px;
  overflow-x: auto;
  white-space: nowrap;
}
.panel .status,
.panel .error {
  margin: 16px 0 0;
}
.panel .error,
.bad {
  color: var(--vp-c-danger-1);
}
.good {
  color: var(--vp-c-success-1);
}
.reply {
  max-height: 480px;
  margin: 12px 0 0;
  padding: 16px;
  overflow: auto;
  border: 1px solid var(--vp-c-divider);
  border-radius: 10px;
  background: var(--vp-code-block-bg);
  font-size: 13px;
  line-height: 1.6;
}
.reply code {
  padding: 0;
  background: none;
  color: var(--vp-c-text-1);
}
.more {
  margin: 0;
}
@media (max-width: 640px) {
  .panel {
    padding: 16px;
  }
  input,
  select {
    font-size: 16px; /* below this, iOS zooms in on a field that gets the focus */
  }
}
</style>
