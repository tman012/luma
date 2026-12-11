"""Host comparisons ignore case, a trailing dot, a port and IPv6 brackets."""

from types import SimpleNamespace

import pytest

import app.main
import app.user_auth as user_auth
from app import access, dev_guard

PORTAL = 'requests.example.com'


def _req(host):
    return SimpleNamespace(headers={'Host': host})


def test_dev_guard_ignores_trailing_dot_and_case():
    targets = dev_guard._parse_targets('http://prod.example:8080/api')
    assert dev_guard._matches('http://PROD.example.:8080/api/x', targets)
    assert not dev_guard._matches('http://other.example:8080/api/x', targets)


