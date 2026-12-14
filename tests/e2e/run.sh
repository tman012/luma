#!/usr/bin/env bash
# Browser tests against a private Luma with a mock Plex and TMDb. Needs the built app in static/spa, and
# pip install playwright pytest; python -m playwright install chromium
#   tests/e2e/run.sh [pytest arguments]
#   tests/e2e/run.sh --measure          speed and memory instead of the tests (docs/performance.md)
set -euo pipefail
cd "$(dirname "$0")/../.."
WORK=$(mktemp -d)
trap 'kill $(jobs -p) 2>/dev/null || true; wait 2>/dev/null || true; rm -rf "${WORK:?}"' EXIT
export LUMA_E2E_PORT=${LUMA_E2E_PORT:-6299} MOCK_PORT=${MOCK_PORT:-6399}
export LUMA_E2E_BASE_URL=http://127.0.0.1:$LUMA_E2E_PORT LUMA_MOCK_URL=http://127.0.0.1:$MOCK_PORT
export LUMA_DATA_DIR=$WORK/data LUMA_CACHE_DIR=$WORK/cache DATABASE_PATH=$WORK/data/media.db
export FLASK_STATIC_FOLDER=$PWD/static LUMA_SPA_DIR=$PWD/static/spa LUMA_DISABLE_ADB=1 SERVICE_API_KEY=qa-key
mkdir -p "$LUMA_DATA_DIR" "$LUMA_CACHE_DIR"

MOCK_SEED_ITEMS=10000 python tests/e2e/mock_upstreams.py "$MOCK_PORT" &
python -c "from app import user_auth as u; u.init_db(); u.create_user('qa', '1234', is_admin=True)"
python tests/e2e/run_luma_mock.py > "$WORK/luma.log" 2>&1 &
for _ in $(seq 60); do curl -fs "$LUMA_E2E_BASE_URL/health" >/dev/null && break; sleep 1; done
if [ "${1:-}" = --measure ]; then python tests/e2e/measure_browser.py; exit; fi
(cd tests/e2e && python -m pytest -q -p no:cacheprovider "$@") || { tail -40 "$WORK/luma.log"; exit 1; }
