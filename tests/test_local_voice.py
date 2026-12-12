"""Tests for app/local_voice.py: the signed-in proxy to the local voice service."""

import io
from unittest.mock import Mock, patch

import pytest
import requests
from flask import Flask, jsonify

from app import local_voice


@pytest.fixture
def voice_env(monkeypatch):
    monkeypatch.setenv("LUMA_LOCAL_VOICE_URL", "http://luma-voice:8766/")
    monkeypatch.setenv("LUMA_LOCAL_VOICE_KEY", "shared-key")


def make_client(signed_in=True, owner=True):
    app = Flask(__name__)
    app.config["TESTING"] = True

    def require_auth():
        return None if signed_in else (jsonify({"error": "Authentication required"}), 401)

    local_voice.register_local_voice_routes(app, require_auth, lambda: owner)
    return app.test_client()


def upstream(status=200, body=None):
    resp = Mock(status_code=status)
    resp.json.return_value = body if body is not None else {"ok": True, "say": "Yes, we have Bluey."}
    return resp


def test_enabled_needs_both_url_and_key(monkeypatch):
    monkeypatch.delenv("LUMA_LOCAL_VOICE_URL", raising=False)
    monkeypatch.delenv("LUMA_LOCAL_VOICE_KEY", raising=False)
    assert local_voice.enabled() is False
    monkeypatch.setenv("LUMA_LOCAL_VOICE_URL", "http://x")
    assert local_voice.enabled() is False
    monkeypatch.setenv("LUMA_LOCAL_VOICE_KEY", "k")
    assert local_voice.enabled() is True


def test_requires_sign_in(voice_env):
    with patch("app.local_voice.requests.post") as post:
        r = make_client(signed_in=False).post("/api/voice/local/text", json={"text": "do we have bluey"})
    assert r.status_code == 401 and not post.called


def test_not_configured_is_404(monkeypatch):
    monkeypatch.delenv("LUMA_LOCAL_VOICE_URL", raising=False)
    with patch("app.local_voice.requests.post") as post:
        r = make_client().post("/api/voice/local/text", json={"text": "hi"})
    assert r.status_code == 404 and r.get_json()["ok"] is False and not post.called


def test_text_is_forwarded_with_shared_key(voice_env):
    with patch("app.local_voice.requests.post", return_value=upstream()) as post:
        r = make_client().post("/api/voice/local/text", json={"text": "x" * 600})
    assert r.status_code == 200 and r.get_json()["say"] == "Yes, we have Bluey."
    url = post.call_args.args[0]
    assert url == "http://luma-voice:8766/voice/text"
    assert post.call_args.kwargs["headers"] == {"X-Voice-Key": "shared-key", "X-Voice-Owner": "1"}
    assert post.call_args.kwargs["json"] == {"text": "x" * 500}


def test_voice_service_is_told_who_is_not_the_owner(voice_env):
    with patch("app.local_voice.requests.post", return_value=upstream()) as post:
        c = make_client(owner=False)
        c.post("/api/voice/local/text", json={"text": "hi", "owner": True}, headers={"X-Voice-Owner": "1"})
        c.post("/api/voice/local/choice", json={"request": {"intent": "download"}})
        c.post("/api/voice/local", data={"audio": (io.BytesIO(b"x"), "a.webm", "audio/webm")},
               content_type="multipart/form-data")
    assert [k.kwargs["headers"]["X-Voice-Owner"] for k in post.call_args_list] == ["0", "0", "0"]


def test_audio_is_forwarded_as_multipart(voice_env):
    with patch("app.local_voice.requests.post", return_value=upstream()) as post:
        r = make_client().post("/api/voice/local", data={
            "audio": (io.BytesIO(b"webm-bytes"), "speech.webm", "audio/webm")},
            content_type="multipart/form-data")
    assert r.status_code == 200
    assert post.call_args.args[0] == "http://luma-voice:8766/voice"
    assert post.call_args.kwargs["files"]["audio"] == ("speech.webm", b"webm-bytes", "audio/webm")


def test_audio_missing_or_too_big(voice_env, monkeypatch):
    monkeypatch.setattr(local_voice, "MAX_AUDIO_BYTES", 8)
    with patch("app.local_voice.requests.post") as post:
        c = make_client()
        assert c.post("/api/voice/local", data={}, content_type="multipart/form-data").status_code == 400
        r = c.post("/api/voice/local", data={"audio": (io.BytesIO(b"x" * 9), "a.webm", "audio/webm")},
                   content_type="multipart/form-data")
    assert r.status_code == 400 and not post.called


def test_choice_only_forwards_a_dict(voice_env):
    with patch("app.local_voice.requests.post", return_value=upstream()) as post:
        make_client().post("/api/voice/local/choice", json={"request": "nope"})
        make_client().post("/api/voice/local/choice", json={"request": {"intent": "have", "title": "Bluey"}})
    assert post.call_args_list[0].kwargs["json"] == {"request": {}}
    assert post.call_args_list[1].kwargs["json"] == {"request": {"intent": "have", "title": "Bluey"}}


@pytest.mark.parametrize("exc,status,say", [
    (requests.ConnectionError("refused"), 503, "The voice service isn't running."),
    (requests.Timeout("slow"), 504, "That took too long. Try again."),
])
def test_service_down_or_slow(voice_env, exc, status, say):
    with patch("app.local_voice.requests.post", side_effect=exc):
        r = make_client().post("/api/voice/local/text", json={"text": "hi"})
    assert r.status_code == status and r.get_json() == {"ok": False, "say": say}


def test_key_mismatch_is_reported(voice_env):
    with patch("app.local_voice.requests.post", return_value=upstream(403, {"ok": False, "say": "Not allowed."})):
        r = make_client().post("/api/voice/local/text", json={"text": "hi"})
    assert r.status_code == 502 and "key mismatch" in r.get_json()["say"]


def test_status_reports_enabled(voice_env):
    r = make_client().get("/api/voice/local/status")
    assert r.status_code == 200 and r.get_json() == {"enabled": True, "engine": "local"}


def test_status_requires_sign_in(voice_env):
    assert make_client(signed_in=False).get("/api/voice/local/status").status_code == 401


def test_minimal_mode_allows_only_the_voice_routes_and_methods():
    from app import minimal
    assert minimal.path_allowed("/api/voice/local/status", "GET")
    assert not minimal.path_allowed("/api/voice/local/status", "POST")
    for p in ("/api/voice/local", "/api/voice/local/text", "/api/voice/local/choice"):
        assert minimal.path_allowed(p, "POST") and not minimal.path_allowed(p, "GET")
    assert not minimal.path_allowed("/api/voice/command", "POST")
    assert not minimal.path_allowed("/api/kiosk/settings", "POST")
