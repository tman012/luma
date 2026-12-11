# Luma Deployment Notes

## Folders and mounts

| Container path | Host side (compose variable, default) | Contents |
|---|---|---|
| `/app/data` (`LUMA_DATA_DIR`) | `LUMA_DATA_HOST_DIR`, `./data` | `media.db`, `settings.json`, `hero_content.json`, other state. Back this up. |
| `/app/cache` (`LUMA_CACHE_DIR`) | `LUMA_CACHE_HOST_DIR`, `./cache` | Rebuildable caches: `explore/`, `library/`, `hero/` (hero images). |
| `/app/spa` | none (built into the image) | The React SPA. Kept outside `/app/static` so a bind-mounted `./static` cannot hide it. Override with `LUMA_SPA_DIR`. |

`LUMA_DATA_DIR` and `LUMA_CACHE_DIR` are container paths and are set in
`docker-compose.yml`. Put host folders in `.env` only as `LUMA_DATA_HOST_DIR` /
`LUMA_CACHE_HOST_DIR`. Older `.env` files that set `LUMA_DATA_DIR=./data`
should rename it to `LUMA_DATA_HOST_DIR`. `HERO_CACHE_DIR` (container path)
defaults to `$LUMA_CACHE_DIR/hero` and normally stays unset.

Both mounts must be writable by the container user. On start Luma creates and
deletes a temp file in each directory and opens every SQLite database there for
write; if any check fails it logs the reason and exits with status 1 (so a
read-only or wrongly owned mount fails the deploy instead of logging
"readonly database" errors later).

## Hero cache

- Images live in `$LUMA_CACHE_DIR/hero` and are served at `/static/hero_cache/<file>`.
- URLs from before the move still work: if a file is not in the hero cache dir,
  it is served from the legacy `<static>/hero_cache` folder.
- Refresh/heal runs only in a background scheduler, never from a request, and
  at most one refresh runs at a time (also across processes sharing the cache).
- On start: no `hero_content.json` -> one refresh. A `hero_content.json` that
  references images missing from the hero cache dir (e.g. after a container
  recreate with a fresh cache) -> heal immediately. Then a daily refresh at
  05:00 plus a heal check every 5 minutes.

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

## First deploy / upgrade

```bash
GIT_SHA=$(git rev-parse HEAD) docker compose up -d --build
```

`GIT_SHA` is baked into the image and reported by `/api/version`.

Clear the hero image cache (it is rebuilt on the next start):

```bash
docker compose exec luma rm -rf /app/cache/hero && docker compose restart luma
```

Back up the data folder (or the `luma-data` volume); the cache can be rebuilt.
