#!/usr/bin/env bash
# Warns when the app's downloads pass their warning level and fails past their limit (compressed, as they travel;
# docs/performance.md). A warning asks for a look, not a rewrite: grow on purpose, say why in the commit. The start
# growing a lot usually means a page that is meant to be fetched on its own (src/pages/settingsChunk.tsx) got
# imported directly again.
#   check-start-size.sh <build folder>
set -euo pipefail
cd "$1"
start=$(grep -oE 'assets/[A-Za-z0-9_-]+\.js' index.html | sort -u)
later=$(ls assets/*.js | grep -vxF "$start" || true)
bad=0
check() {          # name, warning level in KB, limit in KB, files
  local total=0 f
  for f in $4; do total=$((total + $(gzip -9c "$f" | wc -c))); done
  echo "$1: $((total / 1000)) KB (warning $2 KB, limit $3 KB)"
  if [ "$total" -eq 0 ] || [ "$total" -gt $(($3 * 1000)) ]; then bad=1
  elif [ "$total" -gt $(($2 * 1000)) ]; then echo "::warning::$1 is past its warning level ($2 KB): check the growth is intended"
  fi
}
check 'Scripts loaded at the start' 300 320 "$start"
check 'Styles' 9 11 "$(ls assets/*.css)"
check 'Loaded later (Settings, TV shows, calendar, library, wheel)' 125 135 "$later"
exit $bad
