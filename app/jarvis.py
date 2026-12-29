"""Jarvis: the microphone on Home (owner only). Home Assistant's own voice assistant answers, the one SmartHome uses.

GET  /api/jarvis   {ready}: a Home Assistant address and token are saved
POST /api/jarvis   16 kHz mono 16-bit PCM in, {ok, heard, say, conversation, listen, audio, audio_type} out

One recording is one run of Home Assistant's preferred Assist pipeline (speech to text, the assistant, text to speech)
over its websocket. The assistant can work anything Home Assistant exposes to it (locks included), so only the owner may
use it. The access token never leaves the server and what was said is not logged.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import re
from typing import Any, Callable, Dict, Tuple

import aiohttp
from flask import Blueprint, jsonify, request

from app.route_helpers import no_store, throttled

logger = logging.getLogger(__name__)

bp = Blueprint('jarvis', __name__)
_cfg: Dict[str, Any] = {}
_asks: Dict[Tuple[Any, str], list] = {}

RATE = 16000
MAX_PCM = RATE * 2 * 20           # 20 seconds; the page stops sooner
CHUNK = 4096
RUN_TIMEOUT_S = 60                # starting a film on a TV that is off takes a while
MAX_SPEECH = 5 * 1024 * 1024
_TTS_PATH = re.compile(r'/api/tts_proxy/[A-Za-z0-9_-][A-Za-z0-9._-]{0,180}')
_CONVERSATION = re.compile(r'[A-Za-z0-9_.:-]{1,128}')

NOT_HEARD = "I didn't catch that."
FAILED = "Home Assistant couldn't answer."
UNREACHABLE = "Can't reach Home Assistant."


class AssistError(Exception):
    """Home Assistant refused or ended the run; the message is one of ours, safe to show."""


def init(*, settings, owner_or_error: Callable) -> None:
    _cfg.update(settings=settings, owner_or_error=owner_or_error)


def _home_assistant() -> Tuple[str, str]:
    url, token = (_cfg['settings'].get(f'homeassistant.{k}') or '' for k in ('url', 'access_token'))
    return url.strip().rstrip('/'), token.strip()


async def _run(ws, token: str, pcm: bytes, conversation: str) -> Dict[str, Any]:
    """One pipeline run on a fresh connection: what was heard, the answer, and where its speech is."""
    await ws.receive_json()                                             # auth_required
    await ws.send_json({'type': 'auth', 'access_token': token})
    if (await ws.receive_json()).get('type') != 'auth_ok':
        raise AssistError('Home Assistant refused the saved access token.')
    await ws.send_json({
        'id': 1, 'type': 'assist_pipeline/run', 'start_stage': 'stt', 'end_stage': 'tts',
        'input': {'sample_rate': RATE}, 'timeout': RUN_TIMEOUT_S,
        **({'conversation_id': conversation} if conversation else {}),
    })
    out: Dict[str, Any] = {'heard': '', 'say': '', 'conversation': '', 'listen': False, 'speech': ''}
    while True:
        msg = await ws.receive_json()
        if msg.get('type') == 'result' and not msg.get('success'):
            logger.warning('Jarvis: Home Assistant refused the run (%s)', (msg.get('error') or {}).get('code'))
            raise AssistError(FAILED)
        event = msg.get('event') or {}
        kind, data = event.get('type'), event.get('data') or {}
        if kind == 'run-start':
            handler = bytes([data['runner_data']['stt_binary_handler_id']])
            for i in range(0, len(pcm), CHUNK):
                await ws.send_bytes(handler + pcm[i:i + CHUNK])
            await ws.send_bytes(handler)                                # nothing after the id: end of the recording
        elif kind == 'stt-end':
            out['heard'] = data['stt_output']['text'].strip()
        elif kind == 'intent-end':
            answer = data['intent_output']
            out['say'] = ((answer['response'].get('speech') or {}).get('plain') or {}).get('speech') or ''
            out['conversation'] = answer.get('conversation_id') or ''
            out['listen'] = answer.get('continue_conversation') is True
        elif kind == 'tts-end':
            out['speech'] = data['tts_output'].get('url') or ''
        elif kind == 'error':
            code = data.get('code')
            if code == 'stt-no-text-recognized':
                raise AssistError(NOT_HEARD)
            logger.warning('Jarvis: the voice pipeline failed (%s)', code)
            raise AssistError(FAILED)
        elif kind == 'run-end':
            return out


async def _speech(session, url: str, path: str) -> Tuple[str, str]:
    """(base64 audio, its type) of the spoken answer; empty when it can't be had, as the text still shows."""
    if not _TTS_PATH.fullmatch(path):
        return '', ''
    try:
        async with session.get(url + path) as resp:
            resp.raise_for_status()
            audio = await resp.content.read(MAX_SPEECH + 1)
            while len(audio) <= MAX_SPEECH and (more := await resp.content.read(MAX_SPEECH + 1)):
                audio += more
            if len(audio) > MAX_SPEECH:
                raise ValueError('too large')
            return base64.b64encode(audio).decode(), resp.content_type
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
        logger.warning('Jarvis: no speech for the answer (%s)', type(exc).__name__)
        return '', ''


async def _ask(url: str, token: str, pcm: bytes, conversation: str) -> Dict[str, Any]:
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as session:
        async with asyncio.timeout(RUN_TIMEOUT_S + 5):
            async with session.ws_connect(re.sub('^http', 'ws', url) + '/api/websocket') as ws:
                out = await _run(ws, token, pcm, conversation)
        out['audio'], out['audio_type'] = await _speech(session, url, out.pop('speech'))
        return out


@bp.route('/api/jarvis', methods=['GET'])
def jarvis_ready():
    _user, err = _cfg['owner_or_error']()
    if err:
        return err
    return no_store(jsonify({'ready': all(_home_assistant())}))


@bp.route('/api/jarvis', methods=['POST'])
def jarvis_ask():
    user, err = _cfg['owner_or_error']()
    if err:
        return err

    def failed(say: str, status: int):
        return no_store(jsonify({'ok': False, 'say': say}), status)

    url, token = _home_assistant()
    if not (url and token):
        return failed("Home Assistant isn't connected.", 409)
    if (request.content_length or 0) > MAX_PCM:
        return failed('That was too long.', 413)
    pcm = request.stream.read(MAX_PCM + 1)
    if not pcm or len(pcm) % 2 or len(pcm) > MAX_PCM:
        return failed(NOT_HEARD, 400)
    conversation = request.args.get('conversation', '')
    if not _CONVERSATION.fullmatch(conversation):
        conversation = ''
    if throttled(_asks, user.get('id'), 'ask'):
        return failed('Too many questions at once. Try again in a minute.', 429)
    try:
        return no_store(jsonify({'ok': True, **asyncio.run(_ask(url, token, pcm, conversation))}))
    except AssistError as exc:
        return failed(str(exc), 502)
    except asyncio.TimeoutError:
        logger.warning('Jarvis: no answer from Home Assistant in time')
        return failed('That took too long.', 504)
    except (aiohttp.ClientError, OSError) as exc:
        logger.warning("Jarvis: can't reach Home Assistant (%s)", type(exc).__name__)
        return failed(UNREACHABLE, 502)
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        # receive_json raises TypeError when the connection closes, the others are an answer in a shape we don't know
        logger.warning('Jarvis: unexpected answer from Home Assistant (%s)', type(exc).__name__)
        return failed(FAILED, 502)
