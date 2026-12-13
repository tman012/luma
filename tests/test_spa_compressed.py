"""Scripts and stylesheets go out compressed when the build made a compressed copy and the browser takes it."""
import gzip

import pytest

BODY = b'console.log("luma");' * 50


@pytest.fixture
def client(test_app, monkeypatch, tmp_path):
    (tmp_path / 'assets').mkdir()
    (tmp_path / 'assets' / 'app-1.js').write_bytes(BODY)
    (tmp_path / 'assets' / 'app-1.js.gz').write_bytes(gzip.compress(BODY))
    (tmp_path / 'assets' / 'logo-1.svg').write_bytes(b'<svg/>')
    monkeypatch.setitem(test_app.config, 'SPA_DIR', str(tmp_path))
    return test_app.test_client()


def test_compressed_copy_is_sent_as_the_script_itself(client):
    r = client.get('/assets/app-1.js', headers={'Accept-Encoding': 'gzip, deflate, br'})
    assert r.status_code == 200 and r.headers['Content-Encoding'] == 'gzip'
    assert 'javascript' in r.mimetype and gzip.decompress(r.data) == BODY
    assert r.headers['Vary'] == 'Accept-Encoding'
    assert r.headers['Cache-Control'] == 'public, max-age=31536000, immutable'


@pytest.mark.parametrize('accept', [{}, {'Accept-Encoding': 'br'}, {'Accept-Encoding': 'gzip;q=0'}])
def test_a_client_that_does_not_take_gzip_gets_the_plain_file(client, accept):
    r = client.get('/assets/app-1.js', headers=accept)
    assert r.data == BODY and 'Content-Encoding' not in r.headers
    assert r.headers['Vary'] == 'Accept-Encoding'                # a cache must not mix the two up


def test_a_file_without_a_compressed_copy_and_a_missing_one(client):
    r = client.get('/assets/logo-1.svg', headers={'Accept-Encoding': 'gzip'})
    assert r.data == b'<svg/>' and 'Content-Encoding' not in r.headers
    assert 'immutable' in r.headers['Cache-Control']
    assert client.get('/assets/gone-1.js', headers={'Accept-Encoding': 'gzip'}).status_code == 404
    assert client.get('/assets/../../etc/passwd').status_code == 404
