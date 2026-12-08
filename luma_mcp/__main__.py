"""Run the Luma MCP server.

    python -m luma_mcp             # stdio (Claude Code, Claude Desktop, Cursor)
    python -m luma_mcp --http      # Streamable HTTP at http://HOST:PORT/mcp
                                   # (Home Assistant, other network clients)

Environment:
  LUMA_URL             Luma's base URL, including any URL base path
                       (default http://localhost:5001)
  LUMA_API_KEY         Luma's service API key, or instead:
  LUMA_API_KEY_FILE    a file holding it: Luma's data/secrets.json (its
                       service_api_key is used) or a plain-text key file
  LUMA_MCP_READ_ONLY   1 to expose only the read tools
  LUMA_MCP_TRANSPORT   stdio (default) or http; --http sets http
  LUMA_MCP_HOST        HTTP bind address (default 127.0.0.1)
  LUMA_MCP_PORT        HTTP port (default 8765)
  LUMA_MCP_ALLOWED_HOSTS  comma-separated host names clients may use in the
                       URL (the bind address, localhost and this machine's
                       name are always allowed); blocks DNS-rebinding pages
"""

from __future__ import annotations

import json
import os
import socket
import sys
from pathlib import Path

from .client import LumaClient
from .server import build_server

_TRUE = ("1", "true", "yes", "on")


def load_api_key(env: dict) -> str:
    key = env.get("LUMA_API_KEY", "").strip()
    if key:
        return key
    path = env.get("LUMA_API_KEY_FILE", "").strip()
    if not path:
        return ""
    try:
        text = Path(path).read_text().strip()
    except OSError as exc:
        sys.exit(f"Cannot read LUMA_API_KEY_FILE {path}: {exc}")
    if text.startswith("{"):
        try:
            return str(json.loads(text).get("service_api_key") or "").strip()
        except ValueError:
            sys.exit(f"LUMA_API_KEY_FILE {path} is not valid JSON")
    return text


def allowed_hosts(env: dict, bind: str, port: int) -> list[str]:
    names = {bind, "localhost", "127.0.0.1", socket.gethostname()}
    names |= {h.strip() for h in env.get("LUMA_MCP_ALLOWED_HOSTS", "").split(",") if h.strip()}
    names.discard("0.0.0.0")
    names.discard("")
    return sorted(names | {f"{n}:{port}" for n in names})


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    env = os.environ
    api_key = load_api_key(env)
    if not api_key:
        sys.exit(
            "No API key. Set LUMA_API_KEY, or LUMA_API_KEY_FILE to Luma's "
            "data/secrets.json (its service_api_key is used)."
        )
    base_url = env.get("LUMA_URL", "http://localhost:5001").strip()
    read_only = env.get("LUMA_MCP_READ_ONLY", "").strip().lower() in _TRUE
    transport = "http" if "--http" in argv else env.get("LUMA_MCP_TRANSPORT", "stdio").strip().lower()

    server = build_server(LumaClient(base_url, api_key), read_only=read_only)
    if transport == "stdio":
        server.run("stdio")
        return
    if transport != "http":
        sys.exit(f"Unknown LUMA_MCP_TRANSPORT {transport!r} (use stdio or http)")

    from mcp.server.transport_security import TransportSecuritySettings

    host = env.get("LUMA_MCP_HOST", "127.0.0.1").strip()
    port = int(env.get("LUMA_MCP_PORT", "8765"))
    server.run(
        "streamable-http",
        host=host,
        port=port,
        streamable_http_path="/mcp",
        # Stateless: every request stands alone, so clients such as Home
        # Assistant keep working across restarts of this server.
        stateless_http=True,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=allowed_hosts(env, host, port),
            allowed_origins=[],
        ),
    )


if __name__ == "__main__":
    main()
