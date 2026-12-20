// Copies the brand assets into public/ and generates the API reference pages.
// Run by "npm run dev" and "npm run build"; both outputs are git-ignored.
import { cpSync, mkdirSync } from "node:fs";
import { spawnSync } from "node:child_process";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const site = join(dirname(fileURLToPath(import.meta.url)), "..");
const root = join(site, "..");

mkdirSync(join(site, "public", "media"), { recursive: true });
cpSync(join(root, "assets", "brand"), join(site, "public", "media", "brand"), { recursive: true });

const script = join(root, "scripts", "gen_api.py");
const out = join(site, "docs", "api");
const candidates = process.env.PYTHON ? [process.env.PYTHON] : ["python3", "python", "py"];
for (const python of candidates) {
  const run = spawnSync(python, [script, out], { stdio: "inherit" });
  if (run.error?.code === "ENOENT") continue;
  if (run.status !== 0) {
    console.error(`\nThe API reference failed to build. Is griffe installed? pip install -e ".[docs]"`);
    process.exit(run.status ?? 1);
  }
  process.exit(0);
}
console.error("No Python found to generate the API reference; set PYTHON to its path.");
process.exit(1);
