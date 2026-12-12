"""Luma AI in the frontend: no leftover diagnostics or old event names; the voice suggestion."""

from tests.frontend_ts import FRONTEND

SRC = FRONTEND / 'src'


def _read(rel):
    return (SRC / rel).read_text()


def test_no_diagnostics_or_old_event_names():
    for rel in ('contexts/AppModalHost.tsx', 'components/media/HeroSection.tsx'):
        src = _read(rel)
        assert '_appdiag' not in src and "'voice-search'" not in src
