# Luma

Luma is a self-hosted home for your Plex library. Browse and search what you own and see what's new. Find films
and shows you don't have yet and download them through your trackers and qBittorrent. Play anything on the TVs in
your house.

## Quick start

You need Docker with the Compose plugin and a Plex Media Server.

```sh
git clone <this repository's URL> luma
cd luma
cp .env.example .env    # optional: host folders, port, timezone
docker compose up -d --build
```

Open `http://<server-ip>:5002` and tap **Continue with Plex**. Pick your server, then create the account you'll
sign in with. Home then shows a short **Finish setting up Luma** checklist:

| Step | Where | Why |
|---|---|---|
| Connect Plex | Settings > Connectors | What you own, and playback. Done already if you signed in with Plex. |
| Add a TMDB key | Settings > Connectors | Posters, search for things you don't have, What you're missing. Free at themoviedb.org. |
| Choose your library folders | Settings > Library paths | Where films and shows live, and where downloads land. |
| Connect qBittorrent | Settings > Connectors | Downloads the releases you pick. |
| Add a tracker | Settings > Trackers | Where Luma searches for releases. |
| Add a room (optional) | Settings > Rooms | Play on an Android TV, Shield or Kodi box. |

The card goes away when everything is done, or when you hide it once Plex and TMDB are in.

## Folders

| In the container | `.env` (host side) | What |
|---|---|---|
| `/app/data` | `LUMA_DATA_HOST_DIR` | Settings, databases, keys. Back this up. |
| `/app/cache` | `LUMA_CACHE_HOST_DIR` | Caches; safe to delete. |
| `/downloads` | `LUMA_DOWNLOADS_DIR` | qBittorrent's download folder (read-only is enough). |
| `/media` | `LUMA_MEDIA_DIR` | The folder that holds your library folders. |

Unset, each is a named Docker volume. Luma only moves or deletes torrents it added itself (qBittorrent tags
`luma-movies` and `luma-tv`).

## Access

Everyone signs in, on your home network too. Other apps (a kiosk, Home Assistant, the MCP server) use the service
key from Settings as `X-API-Key`.

Behind a reverse proxy, add the proxy under **Settings > Security > Trusted proxies** (the default trusts only
`127.0.0.1/32, ::1/128`) and pass the browser's host name through:

```nginx
location / {
    proxy_pass http://luma:5001;
    proxy_set_header Host              $host;
    proxy_set_header X-Forwarded-Host  $host;
    proxy_set_header X-Forwarded-For   $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
}
```

## Updating

```sh
git pull
docker compose up -d --build
```

More in [DEPLOY.md](DEPLOY.md).
