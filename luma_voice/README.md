# Luma local voice

Voice for Luma Test's expanded mode (the orb, bottom right). The speech recognition runs on this server,
and Luma is reached only through the Luma MCP server. It needs no OpenAI,
ElevenLabs or other cloud API.

```
orb (browser) ──► Luma /api/voice/local  (signed-in users only)
                    └─► luma-voice  ── Parakeet speech-to-text (this CPU)
                                    ── fixed phrases + library title matching
                                    └─► Luma MCP server tools ──► Luma
reply text ◄── spoken by the device's built-in voice
```

## What you can say

| Say | Does |
| --- | --- |
| "Do we have Bluey?" · "Is Dune in the library?" | Checks the library and offers Play, or Download if you don't have it |
| "Play / Shuffle / Resume Bluey (in the family room)" | Plays on that room's TV (asks which room if you didn't say) |
| "Download Severance (season 2)" | Not on Luma Test yet: it says so (the MCP download tool uses the bot download route, which minimal mode closes) |
| "Tell me about Gattaca" | Plot, director, whether you own it |
| "What's downloading?" | Progress and time left |
| "What's on the watchlist?" | Not on Luma Test yet: its watchlist needs a signed-in user, not the service key |
| "What's on TV this week?" · "What's new?" | Luma's own TV calendar (Sonarr's on other builds) · recently added |

Titles are matched against your library by spelling **and** sound ("Kataka"
finds *Gattaca*), spoken numbers ("Paddington to" finds *Paddington 2*) and
stylised titles (*Se7en*, *WALL·E*, *Alien³*). If Luma is sure, it acts
straight away. If it isn't, it shows up to three "Did you mean" choices to tap.
Anything outside these phrases gets "Sorry, I didn't catch that" plus examples.
There's no AI here, by design.

## Privacy

- Audio goes from the browser to Luma, then to luma-voice, all on this server.
  It is never stored.
- In local mode Luma doesn't use Chrome's speech recognition for the wake word,
  because that sends audio to Google. In a browser you tap the orb instead.
  The kiosk app's on-device wake word (Vosk) still works.
- Replies are spoken by the device's own voice (`speechSynthesis`), preferring
  an on-device voice.

## Running it with Luma Test

```sh
printf 'LUMA_VOICE_KEY=%s\n' "$(python3 -c 'import secrets;print(secrets.token_urlsafe(32))')" > luma_voice/.env
chmod 600 luma_voice/.env
docker compose -p luma-voice -f luma_voice/docker-compose.yml --env-file luma_voice/.env up -d --build
```

`luma-voice` joins Luma Test's Docker network (`luma-test_default`) and
publishes no port. Give Luma Test:

```
LUMA_LOCAL_VOICE_URL=http://luma-voice:8766
LUMA_LOCAL_VOICE_KEY=<the same LUMA_VOICE_KEY>
```

Then `GET /api/voice/local/status` reports `enabled: true`, and expanded mode
(768 px and wider, signed in) shows the orb. Minimal mode allows exactly these
routes: `GET /api/voice/local/status`, and `POST /api/voice/local`, `/text`
and `/choice`. The orb needs the MCP server (`luma_mcp/docker-compose.yml`),
and the browser needs HTTPS (or localhost, or the kiosk app) for the microphone.

| Variable | Default | |
| --- | --- | --- |
| `LUMA_VOICE_KEY` | (required) | Shared secret. Luma sends it as `X-Voice-Key` |
| `LUMA_MCP_URL` | `http://192.168.1.62:8765/mcp` | The Luma MCP server |
| `LUMA_VOICE_DEFAULT_ROOM` | (none) | Room to play in when none is said. Otherwise Luma asks |
| `LUMA_VOICE_THREADS` | `6` | CPU threads for speech recognition |

## Speed (i5-8500, no GPU)

Speech recognition takes about 0.8–2 s for a 2–3 s command. Matching takes
about 3 ms, and MCP tool calls 25–100 ms. Whisper was benchmarked and rejected
for this machine: it always processes a 30 s window, so even `small.en` took
about 5 s per command.

## Tests

```sh
pip install -r luma_voice/requirements.txt pytest
python -m pytest luma_voice/tests
```

These use fake MCP tools and a fake transcriber, so they run without Luma or
the model.
