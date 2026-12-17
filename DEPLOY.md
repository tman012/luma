# Luma Deployment Notes

## Folders and mounts

| Container path | Host side (compose variable, default) | Contents |
|---|---|---|
| `/app/data` (`LUMA_DATA_DIR`) | `LUMA_DATA_HOST_DIR`, the `luma-data` volume | `media.db`, `settings.json`, other state. Back this up. |
| `/app/cache` (`LUMA_CACHE_DIR`) | `LUMA_CACHE_HOST_DIR`, the `luma-cache` volume | Rebuildable caches (`library/`, `ultrablur/`, and `art/`, the artwork cache: `LUMA_ART_CACHE_GB`, default 30, and `LUMA_ART_CACHE_MIN_FREE_GB`, default 20 free on that disk; see docs/performance.md). Keep it on a local disk, not a network share. |
| `/app/spa` | none (built into the image) | The React SPA. Kept outside `/app/static` so a bind-mounted `./static` cannot hide it. Override with `LUMA_SPA_DIR`. |

`LUMA_DATA_DIR` and `LUMA_CACHE_DIR` are container paths and are set in
`docker-compose.yml`. Put host folders in `.env` only as `LUMA_DATA_HOST_DIR` /
`LUMA_CACHE_HOST_DIR`. Older `.env` files that set `LUMA_DATA_DIR=./data`
should rename it to `LUMA_DATA_HOST_DIR`.

Both mounts must be writable by the container user. On start Luma creates and
deletes a temp file in each directory and opens every SQLite database there for
write; if any check fails it logs the reason and exits with status 1 (so a
read-only or wrongly owned mount fails the deploy instead of logging
"readonly database" errors later).

## Reverse proxy

`security.trusted_proxies` starts as `127.0.0.1/32, ::1/128` (a proxy on the same host). Any other proxy:
add its own IP as a single address (`/32` or `/128`) in Settings > Security, or every client looks like the proxy.
List only proxies you control.

The proxy must pass the original `Host` (or `X-Forwarded-Host`). Caddy's `reverse_proxy` keeps the client's `Host`
and sets `X-Forwarded-For` / `X-Forwarded-Host` by default; don't override them with
`header_up Host {upstream_hostport}`.

```caddyfile
luma.example.com {
    reverse_proxy 127.0.0.1:5002
}
```

## HTTPS on the plain-HTTP port

Gunicorn serves plain HTTP on the Luma port (5001 inside the container). Browsers that
try https:// first used to hang there until timeout. The worker class in
gunicorn.conf.py (app.tls_guard.TLSRejectingThreadWorker, a gthread worker)
now closes a connection right away when its first bytes are a TLS
ClientHello, so the handshake fails at once and the browser can fall back to
http://. No compose, entrypoint or Caddy change is needed. When Luma itself
serves HTTPS (a certificate is set) the check is off. Luma never sends
Strict-Transport-Security; keep it that way.

## First deploy

```bash
GIT_SHA=$(git rev-parse HEAD) docker compose up -d --build
```

`GIT_SHA` is baked into the image and reported by `/api/version`.

## Updating

Run from the folder that holds `docker-compose.yml`, with the source checked out in `src/`:

```bash
src/scripts/deploy.sh <commit>
```

It stops at the first thing that is wrong, and changes the running app only after every check before it passed:

1. The commit must be `origin/main` as fetched now.
2. GitHub's `test` and `luma-mcp` checks for it must have passed. If one failed, it stops. `--allow-red "<reason>"`
   deploys anyway, writes the reason in `deploy.log`, and is the owner's call only.
3. The image is built from that commit's files alone (`git archive`), never from the working tree, and `GIT_SHA` is set by
   the script.
4. The running image is kept as `luma:rollback-pre-<commit>-<time>`, and the tv.db schema of both is compared.
5. The new image starts. It must turn healthy, report the commit on `/api/version`, serve that commit's web app version in
   `/sw.js`, and answer 200 on every address in `LUMA_CHECK_URLS`.
6. If step 5 fails, the previous image is started again automatically. When the schema changed it is not: see below.

Settings go in `deploy.env` beside `docker-compose.yml` (see the top of the script), for example
`LUMA_CHECK_URLS="https://luma.example.com/health https://192.168.1.10/health"`. Once the repository is private, put a
read-only GitHub token in `.github-token` (mode 600) so the script can read the checks.

## Going back

Same schema (the usual case): the script does it. By hand:

```bash
docker tag luma:rollback-pre-<commit>-<time> luma:main && docker compose up -d --no-build luma
```

After a tv.db schema change, older builds refuse the newer database, so the image alone can't go back. Before migrating,
Luma saves the old database as `tv.db.bak-v<old version>` in the data folder. Stop Luma, move `tv.db` aside, copy
`tv.db.bak-v<old version>` to `tv.db` (owned by the container user), then start the rollback image as above. TV show
changes made since the update are lost.

## Backups

Back up the data folder (or the `luma-data` volume); the cache can be rebuilt.

Luma tells the admins' phones when a backup failed, or when the last good one is more than two days old. Your backup job
reports each run, and watching starts with the first report:

```bash
docker exec luma python3 -m app.backup_watch ok       # or: failed
```

To stop watching, delete `backup_status.json` from the data folder.
