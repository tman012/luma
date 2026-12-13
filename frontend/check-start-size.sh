#!/usr/bin/env bash
# Fails when the scripts index.html loads up front pass the limit: usually a page that is meant to be fetched on
# its own (src/pages/settingsChunk.tsx) got imported directly again.
#   check-start-size.sh <build folder>
set -euo pipefail
LIMIT_KB=1150
total=0
for f in $(grep -oE 'assets/[A-Za-z0-9_-]+\.js' "$1/index.html" | sort -u); do
  total=$((total + $(wc -c < "$1/$f")))
done
echo "Scripts loaded at the start: $((total / 1000)) KB (limit $LIMIT_KB KB)"
[ "$total" -gt 0 ] && [ $((total / 1000)) -le $LIMIT_KB ]
