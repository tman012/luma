"""Host comparisons ignore case, a trailing dot, a port and IPv6 brackets."""

from types import SimpleNamespace

import pytest

import app.main
import app.user_auth as user_auth
from app import access

PORTAL = 'requests.example.com'


def _req(host):
    return SimpleNamespace(headers={'Host': host})


