"""Luma voice service: audio in, spoken reply out. Local speech, MCP tools.

    POST /voice         multipart 'audio' (any browser recording) -> reply
    POST /voice/text    {"text": "..."}                            -> reply
    POST /voice/choice  {"request": {...}} (a choice from a reply)  -> reply
    GET  /health

Only Luma's backend calls this (it proxies signed-in users' requests), so it
listens on the Docker network and requires LUMA_VOICE_KEY in X-Voice-Key.
X-Voice-Owner: 1 says the person speaking is Luma's owner; only they may download.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import secrets
import time
from typing import Any, Optional

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from .brain import Brain, ToolFailed

log = logging.getLogger("luma_voice")
MAX_AUDIO = 10 * 1024 * 1024


class McpLink:
    """One long-lived MCP client session to the Luma MCP server.

    A supervisor task owns the connection (anyio requires the task that opens
    it to close it) and reopens it whenever a call finds it broken.
    """

    def __init__(self, url: str):
        self.url = url
        self.session = None
        self._ready = asyncio.Event()
        self._broken = asyncio.Event()
        self._task: Optional[asyncio.Task] = None

    async def start(self) -> None:
        self._task = asyncio.create_task(self._supervise())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._task

    async def _supervise(self) -> None:
        from mcp.client.session import ClientSession
        from mcp.client.streamable_http import streamable_http_client

        delay = 1.0
        while True:
            try:
                async with streamable_http_client(self.url) as (r, w, *_):
                    async with ClientSession(r, w) as session:
                        await session.initialize()
                        self.session, delay = session, 1.0
                        self._broken.clear()
                        self._ready.set()
                        log.info("connected to MCP at %s", self.url)
                        await self._broken.wait()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - reconnect on anything
                log.warning("MCP connection to %s failed: %s", self.url, exc)
            self._ready.clear()
            self.session = None
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30.0)

    async def call(self, name: str, args: dict) -> dict:
        for attempt in (1, 2):
            try:
                await asyncio.wait_for(self._ready.wait(), timeout=10)
            except asyncio.TimeoutError:
                raise ToolFailed("the Luma MCP server is not reachable") from None
            try:
                result = await asyncio.wait_for(self.session.call_tool(name, args), timeout=45)
            except (ToolFailed, asyncio.TimeoutError):
                raise
            except Exception as exc:  # noqa: BLE001
                log.warning("MCP call %s failed (attempt %d): %s", name, attempt, exc)
                self._ready.clear()
                self._broken.set()
                if attempt == 2:
                    raise ToolFailed("lost the connection to the Luma MCP server") from exc
                continue
            text = " ".join(getattr(c, "text", "") for c in result.content or []).strip()
            if result.is_error:
                raise ToolFailed(text.split(": ", 1)[-1] if text.startswith("Error executing tool") else text)
            if result.structured_content is not None:
                return result.structured_content
            try:
                return json.loads(text)
            except ValueError:
                return {"text": text}
        raise ToolFailed("the Luma MCP server is not reachable")


def create_app(*, brain: Brain, transcriber=None, link: Optional[McpLink] = None,
               voice_key: str = "") -> Starlette:

    def authorised(request: Request) -> bool:
        if not voice_key:
            return True
        return secrets.compare_digest(request.headers.get("X-Voice-Key", ""), voice_key)

    def from_owner(request: Request) -> bool:
        return request.headers.get("X-Voice-Owner") == "1"

    def deny() -> JSONResponse:
        return JSONResponse({"ok": False, "say": "Not allowed."}, status_code=403)

    async def voice(request: Request) -> JSONResponse:
        if not authorised(request):
            return deny()
        if transcriber is None:
            return JSONResponse({"ok": False, "say": "Speech recognition is not loaded."}, status_code=503)
        t0 = time.perf_counter()
        ctype = request.headers.get("content-type", "")
        if ctype.startswith("multipart/form-data"):
            form = await request.form(max_files=1, max_part_size=MAX_AUDIO)
            upload = form.get("audio")
            data = await upload.read() if upload is not None and hasattr(upload, "read") else b""
        else:
            data = await request.body()
        if not data or len(data) > MAX_AUDIO:
            return JSONResponse({"ok": False, "say": "I didn't get any audio."}, status_code=400)
        from .asr import decode_audio
        try:
            audio = await run_in_threadpool(decode_audio, data)
        except Exception as exc:  # noqa: BLE001 - corrupt or unsupported upload
            log.info("could not decode audio: %s", exc)
            return JSONResponse({"ok": False, "say": "I couldn't read that recording."}, status_code=400)
        text = await run_in_threadpool(transcriber.transcribe, audio)
        t1 = time.perf_counter()
        reply = (await brain.handle_text(text, from_owner(request))).to_dict()
        reply["timing_ms"] = {"speech": round((t1 - t0) * 1000), "total": round((time.perf_counter() - t0) * 1000),
                              "audio_seconds": round(audio.size / 16000, 2)}
        return JSONResponse(reply)

    async def voice_text(request: Request) -> JSONResponse:
        if not authorised(request):
            return deny()
        body = await _json(request)
        t0 = time.perf_counter()
        reply = (await brain.handle_text(str(body.get("text") or "")[:500], from_owner(request))).to_dict()
        reply["timing_ms"] = {"total": round((time.perf_counter() - t0) * 1000)}
        return JSONResponse(reply)

    async def voice_choice(request: Request) -> JSONResponse:
        if not authorised(request):
            return deny()
        body = await _json(request)
        req = body.get("request") if isinstance(body.get("request"), dict) else {}
        return JSONResponse((await brain.handle_choice(req, from_owner(request))).to_dict())

    async def health(request: Request) -> JSONResponse:
        return JSONResponse({
            "ok": True, "speech_loaded": transcriber is not None,
            "mcp_connected": bool(link and link.session),
            "titles": len(brain.rows_by_title), "rooms": brain.rooms,
        })

    @contextlib.asynccontextmanager
    async def lifespan(app):
        if link:
            await link.start()

        async def warm():
            # Keep trying until the library index loads (Luma or the MCP
            # server may start later than this service), then refresh it in
            # the background so a request never waits for a reload.
            delay = 5.0
            while True:
                try:
                    await brain.refresh(force=True)
                    delay = float(brain.refresh_seconds)
                except Exception as exc:  # noqa: BLE001
                    log.warning("library index not loaded yet: %s", exc)
                    delay = min(delay * 2, 60.0) if delay < brain.refresh_seconds else 5.0
                await asyncio.sleep(delay)

        task = asyncio.create_task(warm())
        try:
            yield
        finally:
            task.cancel()
            if link:
                await link.stop()

    return Starlette(routes=[
        Route("/voice", voice, methods=["POST"]),
        Route("/voice/text", voice_text, methods=["POST"]),
        Route("/voice/choice", voice_choice, methods=["POST"]),
        Route("/health", health, methods=["GET"]),
    ], lifespan=lifespan)


async def _json(request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return {}
    return body if isinstance(body, dict) else {}
