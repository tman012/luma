"""Local voice: proxy signed-in users' voice requests to the Luma voice service.

The voice service (luma_voice/) runs speech recognition on this machine and
acts only through the Luma MCP server; no cloud speech or AI APIs. The
browser never talks to it directly: these routes require a Luma sign-in, then
forward to LUMA_LOCAL_VOICE_URL with the shared LUMA_LOCAL_VOICE_KEY. The voice
service acts with Luma's service key, so X-Voice-Owner tells it whether the
person speaking is the signed-in owner: only they may download.

  POST /api/voice/local          multipart 'audio' -> reply
  POST /api/voice/local/text     {"text": ...}     -> reply
  POST /api/voice/local/choice   {"request": ...}  -> reply
"""

from __future__ import annotations

import logging
import os
from typing import Callable, Optional

import requests
from flask import Flask, Response, jsonify, request

logger = logging.getLogger(__name__)

MAX_AUDIO_BYTES = 10 * 1024 * 1024
TIMEOUT = (3, 60)   # connect, read: speech + MCP calls finish well inside this


def voice_url() -> str:
    return os.environ.get("LUMA_LOCAL_VOICE_URL", "").strip().rstrip("/")


def enabled() -> bool:
    return bool(voice_url() and os.environ.get("LUMA_LOCAL_VOICE_KEY", "").strip())


def _unavailable(say: str, status: int = 503) -> tuple[Response, int]:
    return jsonify({"ok": False, "say": say}), status


def _forward(path: str, owner: bool, **kwargs) -> tuple[Response, int]:
    headers = {"X-Voice-Key": os.environ.get("LUMA_LOCAL_VOICE_KEY", "").strip(),
               "X-Voice-Owner": "1" if owner else "0"}
    try:
        resp = requests.post(f"{voice_url()}{path}", headers=headers, timeout=TIMEOUT, **kwargs)
    except requests.Timeout:
        return _unavailable("That took too long. Try again.", 504)
    except requests.RequestException as exc:
        logger.warning("local voice service unreachable at %s: %s", voice_url(), exc)
        return _unavailable("The voice service isn't running.")
    try:
        body = resp.json()
    except ValueError:
        logger.warning("local voice service returned non-JSON (%s)", resp.status_code)
        return _unavailable("The voice service sent a bad reply.", 502)
    if resp.status_code == 403:
        logger.error("local voice service rejected LUMA_LOCAL_VOICE_KEY")
        return _unavailable("Voice isn't set up correctly (key mismatch).", 502)
    return jsonify(body), resp.status_code


def register_local_voice_routes(app: Flask, require_auth: Callable[[], Optional[tuple]],
                                is_owner: Callable[[], bool]) -> None:

    def gate():
        err = require_auth()
        if err:
            return err
        if not enabled():
            return _unavailable("Local voice isn't set up on this Luma.", 404)
        return None

    @app.route("/api/voice/local/status", methods=["GET"])
    def local_voice_status():
        # Signed-in users only. The SPA reads this to show the orb: minimal
        # mode closes /api/kiosk/settings, so voice can't be found there.
        err = require_auth()
        if err:
            return err
        return jsonify({"enabled": enabled(), "engine": "local" if enabled() else None})

    @app.route("/api/voice/local", methods=["POST"])
    def local_voice_audio():
        err = gate()
        if err:
            return err
        if request.content_length and request.content_length > MAX_AUDIO_BYTES + 4096:
            return _unavailable("That recording is too long.", 413)
        upload = request.files.get("audio")
        if upload is None:
            return _unavailable("No recording was sent.", 400)
        data = upload.read(MAX_AUDIO_BYTES + 1)
        if not data or len(data) > MAX_AUDIO_BYTES:
            return _unavailable("That recording is empty or too long.", 400)
        mimetype = upload.mimetype or "application/octet-stream"
        return _forward("/voice", is_owner(), files={"audio": (upload.filename or "speech", data, mimetype)})

    @app.route("/api/voice/local/text", methods=["POST"])
    def local_voice_text():
        err = gate()
        if err:
            return err
        body = request.get_json(silent=True) or {}
        return _forward("/voice/text", is_owner(), json={"text": str(body.get("text") or "")[:500]})

    @app.route("/api/voice/local/choice", methods=["POST"])
    def local_voice_choice():
        err = gate()
        if err:
            return err
        body = request.get_json(silent=True) or {}
        choice = body.get("request") if isinstance(body.get("request"), dict) else {}
        return _forward("/voice/choice", is_owner(), json={"request": choice})
