"""settings-unmask: the /api backstop masks passkey=/token= inside ordinary settings strings
(a private RSS feed URL). Saving that masked value back must keep the stored secret."""
import json

import pytest

import app.main
from app import user_auth
from app.err_text import unmask, redact

LAN = {'REMOTE_ADDR': '192.168.1.50'}
FEED = 'https://tracker.example/rss?passkey=abc&cat=1'


ADMIN = {'id': 1, 'name': 'admin', 'is_admin': True, 'status': 'active'}


@pytest.fixture
def client(test_app, monkeypatch):
    monkeypatch.setattr(app.main, '_get_current_user', lambda: ADMIN)
    return test_app.test_client()


def _stored():
    return json.loads(open(app.main.settings._path).read())


def _put(client, url):
    r = client.put('/api/settings', json={'radarr': {'url': url}}, environ_base=LAN)
    assert r.status_code == 200, r.get_data(as_text=True)


def test_unmask_nested_and_ambiguous():
    old = {'a': [{'u': FEED}], 'b': 'x?token=t1&apikey=k1', 'c': 'plain'}
    new = {'a': [{'u': redact(FEED)}], 'b': 'y?token=***', 'c': 'plain2', 'd': 'z?passkey=***'}
    out = unmask(new, old)
    assert out['a'][0]['u'] == FEED
    assert out['b'] == old['b']                  # 1 mask vs 2 stored secrets: ambiguous, keep stored
    assert out['c'] == 'plain2' and out['d'] == 'z?passkey='    # nothing stored: marker dropped
    assert '***' not in json.dumps(out)


