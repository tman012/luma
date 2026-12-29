"""Jarvis on Home: owner only, one Home Assistant voice run per recording, the token stays on the server."""

import asyncio
import base64
import threading

import pytest
from aiohttp import web

import app.main
from app import jarvis
from tests.test_home_rails import REMOTE, _client

HDR = {'Origin': 'http://localhost', 'Host': 'localhost'}
API = '/api/jarvis'
TOKEN = 'ha-test-token-abcdefghij'        # test-only placeholder
PCM = bytes(range(250)) * 40


class FakeHA:
    """A Home Assistant that answers one Assist run, on a local port."""

    def __init__(self):
        self.runs, self.audio, self.error, self.refuse = [], b'', None, False
        self.tts = '/api/tts_proxy/answer.mp3'
        self.loop = asyncio.new_event_loop()
        started = threading.Event()

        async def start():
            server = web.Application()
            server.router.add_get('/api/websocket', self.socket)
            server.router.add_get('/api/tts_proxy/answer.mp3', self.speech)
            self.runner = web.AppRunner(server)
            await self.runner.setup()
            site = web.TCPSite(self.runner, '127.0.0.1', 0)
            await site.start()
            self.url = f'http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}'
            started.set()

        def serve():
            self.loop.run_until_complete(start())
            self.loop.run_forever()

        self.thread = threading.Thread(target=serve, daemon=True)
        self.thread.start()
        assert started.wait(5)

    def close(self):
        asyncio.run_coroutine_threadsafe(self.runner.cleanup(), self.loop).result(5)
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(5)
        self.loop.close()

    async def speech(self, _request):
        return web.Response(body=b'mp3-bytes', content_type='audio/mpeg')

    async def socket(self, request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await ws.send_json({'type': 'auth_required'})
        if (await ws.receive_json())['access_token'] != TOKEN or self.refuse:
            await ws.send_json({'type': 'auth_invalid'})
            return ws
        await ws.send_json({'type': 'auth_ok'})
        self.runs.append(await ws.receive_json())

        async def event(kind, **data):
            await ws.send_json({'id': 1, 'type': 'event', 'event': {'type': kind, 'data': data}})

        await ws.send_json({'id': 1, 'type': 'result', 'success': True})
        await event('run-start', runner_data={'stt_binary_handler_id': 7})
        while (frame := await ws.receive_bytes()) != b'\x07':
            assert frame[0] == 7
            self.audio += frame[1:]
        if self.error:
            await event('error', code=self.error, message='secret detail')
            return ws
        await event('stt-end', stt_output={'text': ' Play Heat '})
        await event('intent-end', intent_output={'conversation_id': 'c1', 'continue_conversation': True,
                                                 'response': {'speech': {'plain': {'speech': 'In which room?'}}}})
        await event('tts-end', tts_output={'url': self.tts})
        await event('run-end')
        return ws


@pytest.fixture
def ha(test_app, monkeypatch):
    from app import start_flow
    monkeypatch.setattr(start_flow, '_load_state', lambda: {})
    before = {k: app.main.settings.get(f'homeassistant.{k}') or '' for k in ('url', 'access_token')}
    fake = FakeHA()
    app.main.settings.update({'homeassistant': {'url': fake.url, 'access_token': TOKEN}})
    yield fake
    app.main.settings.update({'homeassistant': before})
    jarvis._asks.clear()
    fake.close()


def _ask(c, data=PCM, query=''):
    return c.post(API + query, data=data, content_type='application/octet-stream', headers=HDR, environ_base=REMOTE)


def test_a_recording_becomes_one_run_and_its_answer(test_app, ha, caplog):
    caplog.set_level('DEBUG')
    r = _ask(_client(test_app), query='?conversation=c0')
    assert r.status_code == 200, r.get_json()
    assert r.get_json() == {'ok': True, 'heard': 'Play Heat', 'say': 'In which room?', 'conversation': 'c1', 'listen': True,
                            'audio': base64.b64encode(b'mp3-bytes').decode(), 'audio_type': 'audio/mpeg'}
    assert ha.audio == PCM
    [run] = ha.runs
    assert (run['start_stage'], run['end_stage'], run['input'], run['conversation_id']) == (
        'stt', 'tts', {'sample_rate': 16000}, 'c0')
    assert TOKEN not in caplog.text + r.get_data(as_text=True)
    assert 'Play Heat' not in caplog.text


def test_the_text_still_comes_when_the_speech_does_not(test_app, ha):
    ha.tts = '/api/states'                                             # anything but a speech file is never fetched
    body = _ask(_client(test_app)).get_json()
    assert (body['say'], body['audio']) == ('In which room?', '')


@pytest.mark.parametrize('code, say', [('stt-no-text-recognized', jarvis.NOT_HEARD), ('intent-failed', jarvis.FAILED)])
def test_a_failed_run_says_so_without_the_details(test_app, ha, code, say):
    ha.error = code
    r = _ask(_client(test_app))
    assert (r.status_code, r.get_json()) == (502, {'ok': False, 'say': say})


def test_a_refused_token_and_an_unreachable_home_assistant(test_app, ha):
    c = _client(test_app)
    ha.refuse = True
    assert 'access token' in _ask(c).get_json()['say']
    app.main.settings.update({'homeassistant': {'url': 'http://127.0.0.1:9', 'access_token': TOKEN}})
    assert _ask(c).get_json()['say'] == jarvis.UNREACHABLE


def test_only_the_owner(test_app, ha):
    owner, other = _client(test_app), _client(test_app, admin=False, name='guest')
    assert owner.get(API, headers=HDR, environ_base=REMOTE).get_json() == {'ready': True}
    for c, status in ((other, 403), (test_app.test_client(), 401)):
        assert c.get(API, headers=HDR, environ_base=REMOTE).status_code == status
        assert _ask(c).status_code == status
    assert ha.runs == []


def test_not_ready_without_home_assistant(test_app, ha):
    app.main.settings.update({'homeassistant': {'url': '', 'access_token': ''}})
    c = _client(test_app)
    assert c.get(API, headers=HDR, environ_base=REMOTE).get_json() == {'ready': False}
    assert _ask(c).status_code == 409


@pytest.mark.parametrize('data, status', [(b'', 400), (b'abc', 400), (bytes(jarvis.MAX_PCM + 2), 413)])
def test_only_a_short_recording_is_sent_on(test_app, ha, data, status):
    assert _ask(_client(test_app), data=data).status_code == status
    assert ha.runs == []
