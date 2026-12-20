#!/usr/bin/env bash
# Build the documentation site into a folder ready to upload to any static host.
#   scripts/build-site.sh [OUT_DIR]     (default: _site)
# DOCS_BASE sets the path the site is served under (default /otakrawl/, for GitHub Pages);
# use DOCS_BASE=/ for a host that serves it at the root of a domain.
# Needs Node 20+ and a Python with griffe (pip install -e ".[docs]").
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
out="${1:-$root/_site}"
case "$out" in
  /*) ;;
  *) out="$PWD/$out" ;;
esac
cd "$root/site"
npm ci --no-audit --no-fund
npm run build
rm -rf "$out"
cp -r "$root/site/.vitepress/dist" "$out"
touch "$out/.nojekyll"
echo "Site built in $out"
