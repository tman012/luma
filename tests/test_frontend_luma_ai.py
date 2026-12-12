"""Luma AI in the frontend: no leftover diagnostics or old event names; the voice suggestion."""

from tests.frontend_ts import FRONTEND, needs_ts, run_ts

SRC = FRONTEND / 'src'


def _read(rel):
    return (SRC / rel).read_text()


def test_no_diagnostics_or_old_event_names():
    for rel in ('contexts/AppModalHost.tsx', 'components/media/HeroSection.tsx'):
        src = _read(rel)
        assert '_appdiag' not in src and "'voice-search'" not in src


@needs_ts
def test_kiosk_voice_suggestion_uses_wake_word():
    out = run_ts('''
import { voiceSuggestion } from '@src/pages/DailyKioskPage';
console.log(JSON.stringify([voiceSuggestion('nova', 1), voiceSuggestion('', 0), voiceSuggestion('alfred', 11)]));
''')
    assert out == ['"Nova, play something funny"', '"What movies came out this week?"',
                   '"Alfred, play something funny"']


