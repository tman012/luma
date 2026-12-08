"""HTTP client for a running Luma, authenticated with its service API key.

The MCP server never imports the Flask app: it calls the same /api routes the
web UI uses, so every tool goes through Luma's own auth, settings and service
wiring (Radarr, Sonarr, qBittorrent, Plex, TMDb).
"""

from __future__ import annotations

from typing import Any, Optional

import httpx


class LumaError(Exception):
    """A Luma call failed; the message is written for the model to read."""


class LumaClient:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        timeout: float = 30.0,
        transport: Optional[httpx.AsyncBaseTransport] = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._http = httpx.AsyncClient(
            base_url=self.base_url,
            headers={"X-API-Key": api_key, "Accept": "application/json"},
            timeout=timeout,
            transport=transport,
            follow_redirects=False,
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def get(self, path: str, params: Optional[dict] = None) -> Any:
        return await self._request("GET", path, params=params)

    async def post(self, path: str, body: Optional[dict] = None) -> Any:
        return await self._request("POST", path, json=body or {})

    async def delete(self, path: str) -> Any:
        return await self._request("DELETE", path)

    async def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        if "params" in kwargs and kwargs["params"]:
            kwargs["params"] = {k: v for k, v in kwargs["params"].items() if v is not None}
        try:
            resp = await self._http.request(method, path, **kwargs)
        except httpx.TimeoutException as exc:
            raise LumaError(f"Luma at {self.base_url} timed out on {method} {path}") from exc
        except httpx.HTTPError as exc:
            raise LumaError(f"Cannot reach Luma at {self.base_url}: {exc}") from exc

        try:
            data = resp.json()
        except ValueError:
            data = None

        if resp.status_code in (401, 403):
            raise LumaError(
                "Luma refused the API key. Set LUMA_API_KEY to the service_api_key "
                "from Luma's data/secrets.json (or its SERVICE_API_KEY env var)."
            )
        if resp.is_redirect:
            raise LumaError(
                f"Luma redirected {path} (status {resp.status_code}); check LUMA_URL, "
                "including any URL base path."
            )
        if resp.status_code >= 400:
            detail = _error_text(data) or resp.text[:200].strip()
            # Route missing or gated off: Flask's HTML 404, or Luma's generic
            # API 404 handler ({"error": "Not found", "path": ...}).
            route_missing = data is None or (
                isinstance(data, dict) and data.get("error") == "Not found" and "path" in data
            )
            if resp.status_code == 404 and route_missing:
                detail = (
                    "this route is not available on this Luma (is it running with "
                    "LUMA_MINIMAL=1, or is the feature turned off?)"
                )
            hint = ""
            if isinstance(data, dict) and data.get("needs_setup"):
                hint = f" Connect {data['needs_setup']} in Luma Settings first."
            raise LumaError(f"Luma {method} {path} failed ({resp.status_code}): {detail}.{hint}")
        if data is None:
            raise LumaError(f"Luma {method} {path} did not return JSON")
        return data


def _error_text(data: Any) -> str:
    if isinstance(data, dict):
        for key in ("error", "message", "detail"):
            val = data.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    return ""
