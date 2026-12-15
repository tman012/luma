#!/usr/bin/env bash
# Deploys one commit of Luma, or nothing. Every step must pass before the next starts; the live app changes only at
# step 5, and a start that doesn't come up healthy on the right version is rolled back (when the database allows it).
#
#   scripts/deploy.sh <commit> [--allow-red "<why>"]
#
# 1. The commit is exactly origin/main (fetched now): what is deployed is what GitHub has and tested.
# 2. GitHub's checks for it passed (the latest run of each of REQUIRED_CHECKS). --allow-red deploys over a failed or
#    missing check only with a written reason, which goes in the log: the owner's decision, never a default.
# 3. The image is built from `git archive <commit>`: the tested files and nothing else (no uncommitted edits), with
#    GIT_SHA set here. The built image must report that commit.
# 4. The running image is tagged as the rollback; the tv.db schema of the new image is compared with the live one.
# 5. The new image starts. It must turn healthy, /api/version must name the commit, /sw.js must carry the web app
#    version of that commit, and every CHECK_URLS address must answer 200.
# 6. If 5 fails: the rollback image is started again when the schema is unchanged; otherwise nothing is rolled back
#    (an older build refuses a newer tv.db) and the restore steps are printed.
#
# Settings, from the environment or $LUMA_HOME/deploy.env (the folder with docker-compose.yml and src/): LUMA_SERVICE,
# LUMA_IMAGE, LUMA_PORT, LUMA_REPO, LUMA_REQUIRED_CHECKS, LUMA_CHECK_URLS (the addresses people use, e.g. the tunnel and the
# LAN proxy, each must answer 200 on /health), GITHUB_API. A read-only GitHub token, needed when the repository is
# private, goes in $LUMA_HOME/.github-token (mode 600). Log: $LUMA_HOME/deploy.log.
set -euo pipefail
export PATH=/usr/local/bin:/usr/bin:/bin

LUMA_HOME=${LUMA_HOME:-$HOME/luma}
# shellcheck source=/dev/null
if [ -f "$LUMA_HOME/deploy.env" ]; then . "$LUMA_HOME/deploy.env"; fi
SRC=$LUMA_HOME/src
SERVICE=${LUMA_SERVICE:-luma}
IMAGE=${LUMA_IMAGE:-luma:main}
PORT=${LUMA_PORT:-5002}
REPO=${LUMA_REPO:-tman012/luma}
GITHUB_API=${GITHUB_API:-https://api.github.com}
REQUIRED_CHECKS=${LUMA_REQUIRED_CHECKS:-test luma-mcp}
CHECK_URLS=${LUMA_CHECK_URLS:-}
HEALTHY_WITHIN_S=${LUMA_HEALTHY_WITHIN_S:-180}
LOG=$LUMA_HOME/deploy.log

usage() { echo "usage: $0 <commit> [--allow-red \"<why>\"]" >&2; exit 2; }
[ $# -ge 1 ] || usage
WANT=$1; shift
ALLOW_RED=
if [ $# -gt 0 ]; then
  [ "$1" = --allow-red ] && [ $# -eq 2 ] && [ -n "${2// }" ] || usage
  ALLOW_RED=$2
fi

log() { echo "$(date -u '+%F %T') $*" | tee -a "$LOG"; }
die() { log "STOPPED: $*"; exit 1; }

exec 9>"$LUMA_HOME/.deploy.lock"
flock -n 9 || die 'another deploy is running'

WORK=$(mktemp -d /var/tmp/luma-deploy.XXXXXX)
trap 'rm -rf "$WORK"' EXIT

# 1. Exactly origin/main.
git -C "$SRC" fetch --quiet origin || die 'git fetch failed'
SHA=$(git -C "$SRC" rev-parse --verify --quiet "$WANT^{commit}") || die "$WANT is not a commit here"
MAIN=$(git -C "$SRC" rev-parse origin/main)
[ "$SHA" = "$MAIN" ] || die "$WANT ($SHA) is not origin/main ($MAIN): merge and push first"
SHORT=$(git -C "$SRC" rev-parse --short "$SHA")
log "deploy $SHORT: is origin/main"

# 2. GitHub's checks.
AUTH=()
if [ -s "$LUMA_HOME/.github-token" ]; then AUTH=(-H "Authorization: Bearer $(cat "$LUMA_HOME/.github-token")"); fi
curl -fsS --max-time 30 "${AUTH[@]}" -H 'Accept: application/vnd.github+json' \
  "$GITHUB_API/repos/$REPO/commits/$SHA/check-runs?per_page=100" -o "$WORK/checks.json" \
  || die 'could not read GitHub checks (private repository without a token in .github-token?)'
if VERDICT=$(python3 -I - "$WORK/checks.json" $REQUIRED_CHECKS <<'PY'
import json, sys
runs = json.load(open(sys.argv[1])).get('check_runs', [])
problems = []
for name in sys.argv[2:]:
    mine = sorted((r for r in runs if r.get('name') == name), key=lambda r: r.get('started_at') or '')
    if not mine:
        problems.append(f'{name}: no run')
        continue
    last = mine[-1]                       # a re-run counts, not the attempt before it
    if last.get('status') != 'completed':
        problems.append(f'{name}: still {last.get("status")}')
    elif last.get('conclusion') != 'success':
        problems.append(f'{name}: {last.get("conclusion")}')
print('; '.join(problems) or 'all passed')
sys.exit(1 if problems else 0)
PY
); then
  log "deploy $SHORT: GitHub checks $VERDICT"
elif [ -n "$ALLOW_RED" ]; then
  log "deploy $SHORT: GitHub checks NOT passed ($VERDICT); deploying anyway, as the owner decided: $ALLOW_RED"
else
  die "GitHub checks for $SHORT: $VERDICT"
fi

# 3. Build the tested tree only.
mkdir "$WORK/src"
git -C "$SRC" archive --format=tar "$SHA" | tar -x -C "$WORK/src"
NEW="${IMAGE%%:*}:build-$SHORT"
log "deploy $SHORT: building $NEW"
docker build -q -t "$NEW" --build-arg GIT_SHA="$SHA" "$WORK/src" >/dev/null || die 'build failed'
[ "$(docker run --rm --network none --entrypoint cat "$NEW" /app/GIT_SHA)" = "$SHA" ] || die "$NEW does not report $SHA"

# 4. Rollback image and database schema.
schema_of() { docker run --rm --network none --entrypoint python "$1" -c 'from app import tv_store; print(tv_store.SCHEMA_VERSION)'; }
OLD_ID=$(docker image inspect -f '{{.Id}}' "$IMAGE" 2>/dev/null) || die "no running image $IMAGE to roll back to"
ROLLBACK="${IMAGE%%:*}:rollback-pre-$SHORT-$(date -u +%Y%m%d-%H%M)"
docker tag "$OLD_ID" "$ROLLBACK"
OLD_SCHEMA=$(schema_of "$ROLLBACK") || die 'could not read the running image'\''s tv.db schema'
NEW_SCHEMA=$(schema_of "$NEW") || die 'could not read the new image'\''s tv.db schema'
log "deploy $SHORT: rollback image $ROLLBACK; tv.db schema $OLD_SCHEMA -> $NEW_SCHEMA"
WANT_SW=$(grep -o "CACHE_VERSION = '[^']*'" "$WORK/src/static/sw.js" | cut -d"'" -f2)

# 5. Start and verify.
cd "$LUMA_HOME"
start() {   # image to run as $IMAGE
  docker tag "$1" "$IMAGE"
  GIT_SHA=$2 docker compose up -d --no-build "$SERVICE" >/dev/null 2>&1
}
healthy() {
  local id i
  id=$(docker compose ps -q "$SERVICE") || return 1
  for ((i = 0; i < HEALTHY_WITHIN_S; i += 5)); do
    # A stopped or restarting container never reports unhealthy: it has failed already.
    case $(docker inspect -f '{{.State.Status}}/{{.RestartCount}}/{{.State.Health.Status}}' "$id" 2>/dev/null) in
      running/0/healthy) return 0 ;;
      running/0/*) ;;
      *) return 1 ;;
    esac
    sleep 5
  done
  return 1
}
verify() {
  local v sw u
  healthy || { echo 'not healthy'; return 1; }
  v=$(curl -fsS --max-time 10 "http://127.0.0.1:$PORT/api/version" | python3 -Ic 'import json,sys; print(json.load(sys.stdin).get("version",""))') \
    || { echo '/api/version did not answer'; return 1; }
  [ -n "$v" ] && [ "${SHA#"$v"}" != "$SHA" ] || { echo "/api/version is $v, not $SHORT"; return 1; }
  sw=$(curl -fsS --max-time 10 "http://127.0.0.1:$PORT/sw.js" | grep -o "CACHE_VERSION = '[^']*'" | cut -d"'" -f2) || true
  [ "$sw" = "$WANT_SW" ] || { echo "/sw.js is ${sw:-missing}, not $WANT_SW"; return 1; }
  for u in $CHECK_URLS; do
    [ "$(curl -sk -o /dev/null -m 15 -w '%{http_code}' "$u")" = 200 ] || { echo "$u did not answer 200"; return 1; }
  done
}
log "deploy $SHORT: starting"
if start "$NEW" "$SHA" && WHY=$(verify); then
  docker rmi "$NEW" >/dev/null           # only the build tag: the image stays as $IMAGE
  log "deploy $SHORT: LIVE and checked (healthy, version $SHORT, web app $WANT_SW${CHECK_URLS:+, ${CHECK_URLS// /, }})"
  exit 0
fi
WHY=${WHY:-could not start}
log "deploy $SHORT: FAILED after the switch: $WHY"

# 6. Roll back when the database allows it.
if [ "$OLD_SCHEMA" != "$NEW_SCHEMA" ]; then
  log "deploy $SHORT: NOT rolled back: tv.db schema $NEW_SCHEMA may already be applied and $ROLLBACK refuses it."
  log "  To go back, see DEPLOY.md 'Going back': restore tv.db.bak-v$OLD_SCHEMA in the data folder, then run $ROLLBACK."
  exit 1
fi
docker rmi "$NEW" >/dev/null || true   # only the build tag of the failed image
OLD_SHA=$(docker run --rm --network none --entrypoint cat "$ROLLBACK" /app/GIT_SHA)
if start "$ROLLBACK" "$OLD_SHA" && healthy; then
  log "deploy $SHORT: ROLLED BACK to $ROLLBACK (${OLD_SHA:0:7}); it is healthy"
else
  log "deploy $SHORT: ROLLBACK to $ROLLBACK did not come up healthy: look now (docker compose logs $SERVICE)"
fi
exit 1
