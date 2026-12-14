#!/usr/bin/env bash
# Fails when the app's downloads pass their limits (compressed, as they travel; docs/performance.md). The start
# growing a lot usually means a page that is meant to be fetched on its own (src/pages/settingsChunk.tsx) got
# imported directly again.
#   check-start-size.sh <build folder>
set -euo pipefail
cd "$1"
start=$(grep -oE 'assets/[A-Za-z0-9_-]+\.js' index.html | sort -u)
later=$(ls assets/*.js | grep -vxF "$start" || true)
bad=0
check() {          # name, limit in KB, files
  local total=0 f
  for f in $3; do total=$((total + $(gzip -9c "$f" | wc -c))); done
  echo "$1: $((total / 1000)) KB (limit $2 KB)"
  [ "$total" -gt 0 ] && [ "$total" -le $(($2 * 1000)) ] || bad=1
}
check 'Scripts loaded at the start' 330 "$start"
check 'Styles' 11 "$(ls assets/*.css)"
check 'Settings, loaded later' 92 "$later"
exit $bad
