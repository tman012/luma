"""The request page follows the URL base (round 4, item 5)."""

import json
import re
from pathlib import Path

import pytest
from werkzeug.security import generate_password_hash

import app.main

ROOT = Path(__file__).resolve().parent.parent
WAN = {'REMOTE_ADDR': '203.0.113.9'}
PROXY = {'REMOTE_ADDR': '10.0.0.1'}


@pytest.fixture
def portal(test_app):
    app.main.settings.update({'request_portal': {
        'enabled': True, 'password_hash': generate_password_hash('letmein'), 'hostname': 'req.example.com'}})
    yield test_app
    app.main.settings.update({'request_portal': {'enabled': False, 'password_hash': '', 'hostname': ''}})
    test_app.config['URL_BASE'] = ''


def _set_cookie(resp, name):
    return next(c for c in resp.headers.getlist('Set-Cookie') if c.startswith(name + '='))


