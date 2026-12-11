# Luma MCP server

Connects AI clients (Claude Code, Claude Desktop, Cursor, anything that speaks
MCP) to a running Luma, so a model can search the library, look titles up,
check watchlists and downloads, request downloads and start playback.

It is a separate process that calls Luma's existing `/api` routes with the
service API key. It doesn't import the Flask app or change it, and it needs
none of the app's dependencies.

## Tools

| Tool | What it does | Luma route |
| --- | --- | --- |
| `search_library` | Owned titles: fuzzy title match plus genre, year and rating filters | `GET /api/library/search/fast` |
| `find_title` | TMDb lookup by name, with `in_library` on the top hits | `GET /api/tmdb/match-search` |
| `get_title_details` | Plot, cast, directors, runtime, genres, `in_library` | `GET /api/movie/<id>`, `/api/tv/<id>` |
| `get_recently_added` | Newest additions to Plex | `GET /api/library/recent/cached` |
| `get_library_titles` | Every title (title, year, type, rating_key), paged. Used by local voice for matching | `GET /api/library/search/fast` |
| `get_library_stats` | Movie, show and episode counts | `GET /api/library/stats/cached` |
| `get_trending` | Trakt trending movies or shows | `GET /api/trakt/{movies,shows}/trending` |
| `get_watchlist` | Radarr-wanted movies and unpremiered Sonarr shows | `GET /api/watchlist`, `/api/watchlist/tv` |
| `get_downloads` | Active qBittorrent torrents: progress, speed, ETA | `GET /api/downloads/queue` |
| `get_tv_calendar` | Upcoming episodes | `GET /api/sonarr/calendar` |
| `list_rooms` | Rooms and their playback devices | `GET /api/bot/rooms` |
| `request_download` ✎ | Add, monitor and search in Radarr/Sonarr (the Download button) | `POST /api/bot/download` |
| `remove_from_watchlist` ✎ | Unmonitor a movie in Radarr (never deletes files) | `DELETE /api/watchlist/<id>` |
| `play` ✎ | Play a library title on a room's TV | `POST /api/bot/play` |

✎ = changes something. Set `LUMA_MCP_READ_ONLY=1` to leave these out. Nothing
here deletes files, removes torrents or touches settings.

## Setup

```sh
python3 -m venv ~/.venvs/luma-mcp
~/.venvs/luma-mcp/bin/pip install -r luma_mcp/requirements.txt
```

Get Luma's service key (it acts as an admin, so keep it private):

```sh
docker exec luma python -c "import json;print(json.load(open('/app/data/secrets.json'))['service_api_key'])"
```

| Variable | Default | |
| --- | --- | --- |
| `LUMA_URL` | `http://localhost:5001` | Include any URL base path |
| `LUMA_API_KEY` | (required) | `service_api_key` above, or Luma's `SERVICE_API_KEY` |
| `LUMA_MCP_READ_ONLY` | off | `1` exposes only the read tools |

### Claude Code

Run this from the repo root:

```sh
claude mcp add luma --scope user \
  -e LUMA_URL=http://localhost:5001 -e LUMA_API_KEY=<key> \
  -- ~/.venvs/luma-mcp/bin/python -m luma_mcp
```

`python -m luma_mcp` needs the repo root on the import path. Run it from the
repo, or set `PYTHONPATH=/path/to/luma` (add `-e PYTHONPATH=...` above).

### Claude Desktop / other clients

```json
{
  "mcpServers": {
    "luma": {
      "command": "/home/you/.venvs/luma-mcp/bin/python",
      "args": ["-m", "luma_mcp"],
      "env": {
        "PYTHONPATH": "/path/to/luma",
        "LUMA_URL": "http://localhost:5001",
        "LUMA_API_KEY": "<key>"
      }
    }
  }
}
```

## Tests

```sh
~/.venvs/luma-mcp/bin/pip install pytest
~/.venvs/luma-mcp/bin/python -m pytest luma_mcp/tests
```

The tests run against a fake Luma (httpx `MockTransport`), with no app and no
network. `luma_mcp/pytest.ini` keeps the repo-root `conftest.py`, which imports
the Flask app, out of this suite.

### Home Assistant (network / HTTP mode)

Home Assistant's **Model Context Protocol Client** integration only connects to
a URL, so for it the server runs as a container in Streamable HTTP mode:

```sh
docker compose -p luma-mcp -f luma_mcp/docker-compose.yml up -d --build
```

The compose file points at Luma (`http://127.0.0.1:5002`) and reads the
key from Luma's `secrets.json`, mounted read-only, so the key is never
copied. It serves **`http://192.168.1.62:8765/mcp`**, with all tools.

In Home Assistant:

1. Go to **Settings → Devices & services → Add integration → Model Context
   Protocol Client** and enter the URL `http://192.168.1.62:8765/mcp`.
2. Open your voice agent's integration (OpenAI, Anthropic, Gemini or Ollama)
   and click the cogwheel. Under **AI tools**, tick **Luma**, and keep
   **Device control** ticked as well.

How the endpoint is protected (HA can only connect without auth or with OAuth):

- It binds to `192.168.1.62` only. It isn't reachable on Tailscale or
  localhost. Never port-forward it or put it behind a reverse proxy.
- `Host` must be the IP or a name in `LUMA_MCP_ALLOWED_HOSTS` (bad hosts get
  421). Any browser `Origin` header is refused (403), so web pages can't
  drive it.
- Anyone on the LAN who can reach port 8765 can use every tool. Set
  `LUMA_MCP_READ_ONLY: "1"` in the compose file to drop download, watchlist
  and playback actions.

## Notes

- The service key is admin-level and skips CSRF (it is not cookie auth).
  Treat the MCP config as holding a password.
- HTTP mode has no auth of its own, so it is LAN-only by design. Using it from
  claude.ai or outside the house would need OAuth in front of it.
- On a `LUMA_MINIMAL=1` build most routes are off; tools say so instead of
  failing quietly.
