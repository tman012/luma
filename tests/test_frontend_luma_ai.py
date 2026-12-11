"""Vibe Engine / Luma AI stays live: entry points, routes and the no-key fallback."""

from tests.frontend_ts import FRONTEND, needs_ts, run_ts

SRC = FRONTEND / 'src'


def _read(rel):
    return (SRC / rel).read_text()


def test_no_diagnostics_or_old_event_names():
    for rel in ('contexts/AppModalHost.tsx', 'hooks/useVoiceAssistant.ts', 'components/media/HeroSection.tsx'):
        src = _read(rel)
        assert '_appdiag' not in src and "'voice-search'" not in src


@needs_ts
def test_describe_hidden_without_openai():
    out = run_ts('''
import { availableModes } from '@src/services/vibeApi';
const cards = [{ id: 'feel' }, { id: 'pick' }, { id: 'describe' }] as const;
console.log(JSON.stringify({
  off: availableModes(cards, false).map((c) => c.id),
  on: availableModes(cards, true).map((c) => c.id),
}));
''')
    assert out == {'off': ['feel', 'pick'], 'on': ['feel', 'pick', 'describe']}


@needs_ts
def test_settings_read_ai_flag(tmp_path):
    out = run_ts('''
import { fetchVibeSettings } from '@src/services/vibeApi';
(globalThis as any).window = {};
let body: any = { ai_search_available: true };
(globalThis as any).fetch = async () => ({ ok: true, json: async () => body });
(async () => {
  const a = await fetchVibeSettings();
  console.log(JSON.stringify({ a: a.aiSearchAvailable }));
})();
''')
    assert out == {'a': True}


@needs_ts
def test_kiosk_voice_suggestion_uses_wake_word():
    out = run_ts('''
import { voiceSuggestion } from '@src/pages/DailyKioskPage';
console.log(JSON.stringify([voiceSuggestion('nova', 1), voiceSuggestion('', 0), voiceSuggestion('alfred', 11)]));
''')
    assert out == ['"Nova, play something funny"', '"What movies came out this week?"',
                   '"Alfred, play something funny"']


