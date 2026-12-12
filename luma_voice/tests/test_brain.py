"""Voice brain against fake MCP tools: phrase -> tool calls -> reply."""

from __future__ import annotations

import asyncio
import datetime as dt
import io
import wave

import numpy as np
import pytest
from starlette.testclient import TestClient

from luma_voice.app import create_app
from luma_voice.brain import Brain, ToolFailed

LIBRARY = [
    {"rating_key": "91797", "title": "Bluey (2018)", "year": 2018, "media_type": "show"},
    {"rating_key": "1", "title": "The Pale Blue Eye", "year": 2022, "media_type": "movie"},
    {"rating_key": "2", "title": "Blue Jay", "year": 2016, "media_type": "movie"},
    {"rating_key": "3", "title": "Gattaca", "year": 1997, "media_type": "movie"},
    {"rating_key": "4", "title": "Alien³", "year": 1992, "media_type": "movie"},
    {"rating_key": "5", "title": "Paddington 2", "year": 2017, "media_type": "movie"},
    {"rating_key": "6", "title": "Severance", "year": 2022, "media_type": "show"},
]
ROOMS = {"rooms": [{"name": "Family Room"}, {"name": "Living Room"}, {"name": "Basement"}]}


class FakeTools:
    def __init__(self, **overrides):
        self.calls: list[tuple[str, dict]] = []
        self.responses = {
            "list_rooms": ROOMS,
            "play": {"success": True, "room": None},
            "request_download": {"success": True, "action": "added"},
            "find_title": {"results": []},
            "get_downloads": {"downloads": []},
            "get_watchlist": {"movies": [], "tv": []},
            "get_tv_calendar": {"episodes": []},
            "get_recently_added": {"results": []},
            **overrides,
        }

    async def __call__(self, name: str, args: dict) -> dict:
        self.calls.append((name, args))
        if name == "get_library_titles":
            off, lim = args.get("offset", 0), args.get("limit", 1000)
            page = {"titles": LIBRARY[off: off + lim], "total": len(LIBRARY)}
            if off + lim < len(LIBRARY):
                page["next_offset"] = off + lim
            return page
        r = self.responses[name]
        if isinstance(r, Exception):
            raise r
        return r(args) if callable(r) else r

    def called(self, name):
        return [a for n, a in self.calls if n == name]


def say(brain, text, owner=True):
    return asyncio.run(brain.handle_text(text, owner))


def choose(brain, req, owner=True):
    return asyncio.run(brain.handle_choice(req, owner))


def test_have_title_with_year_in_plex_title():
    r = say(Brain(FakeTools()), "Do we have Bluey?")
    assert r.say == "Yes, we have Bluey." and r.intent == "have"
    assert r.choices[0]["request"] == {"intent": "play", "title": "Bluey (2018)"}


def test_unsure_title_offers_choices_and_a_tap_resolves_it():
    tools = FakeTools()
    b = Brain(tools)
    r = say(b, "Do we have blue eye?")
    assert r.say == "Did you mean one of these?"
    labels = [c["label"] for c in r.choices]
    assert labels[0] == "Bluey (2018) · TV" and "The Pale Blue Eye (2022)" in labels
    r2 = choose(b, r.choices[1]["request"])
    assert r2.say == "Yes, we have The Pale Blue Eye."


def test_not_in_library_offers_download_from_tmdb():
    tools = FakeTools(find_title={"results": [
        {"tmdb_id": 126308, "media_type": "tv", "title": "Shōgun", "year": "2024"}]})
    r = say(Brain(tools), "Do we have Shogun?")
    assert r.say.startswith("No, Shōgun isn't in the library")
    assert r.choices[0]["request"] == {"intent": "download", "tmdb_id": 126308, "media_type": "tv",
                                       "title": "Shōgun", "year": "2024"}


def test_play_in_named_room_sends_rating_key():
    tools = FakeTools(play=lambda a: {"success": True, "room": a["room"]})
    r = say(Brain(tools), "Play Bluey in the family room")
    assert tools.called("play") == [{"rating_key": "91797", "shuffle": False, "resume": False,
                                     "room": "Family Room", "media_type": "tv"}]
    assert r.say == "Playing Bluey in the Family Room."


def test_play_without_room_asks_which_room_then_plays():
    tools = FakeTools(play=lambda a: {"success": True, "room": a["room"]})
    b = Brain(tools)
    r = say(b, "Shuffle Bluey")
    assert r.say == "Which room should I play Bluey in?" and not tools.called("play")
    assert [c["label"] for c in r.choices] == ["Family Room", "Living Room", "Basement"]
    r2 = choose(b, r.choices[2]["request"])
    assert tools.called("play")[0]["room"] == "Basement" and tools.called("play")[0]["shuffle"] is True
    assert r2.say == "Shuffling Bluey in the Basement."


def test_default_room_skips_the_question():
    tools = FakeTools(play=lambda a: {"success": True, "room": a["room"]})
    r = say(Brain(tools, default_room="Living Room"), "Play Paddington to")
    assert tools.called("play")[0]["rating_key"] == "5" and r.say == "Playing Paddington 2 in the Living Room."


def test_download_exact_title_with_season():
    tools = FakeTools(find_title={"results": [
        {"tmdb_id": 95396, "media_type": "tv", "title": "Severance", "year": "2022", "in_library": True}]})
    r = say(Brain(tools), "Download Severance season 2")
    assert tools.called("find_title")[0]["media_type"] == "tv"
    assert tools.called("request_download") == [{"media_type": "tv", "title": "Severance", "tmdb_id": 95396,
                                                 "year": 2022, "season": 2}]
    assert r.say == "Downloading Severance season 2."


def test_download_of_owned_movie_says_already_have_it():
    tools = FakeTools(find_title={"results": [
        {"tmdb_id": 782, "media_type": "movie", "title": "Gattaca", "year": "1997", "in_library": True}]})
    r = say(Brain(tools), "Download Gattaca")
    assert r.say == "We already have Gattaca." and not tools.called("request_download")


def test_download_ambiguous_asks_which():
    tools = FakeTools(find_title={"results": [
        {"tmdb_id": 438631, "media_type": "movie", "title": "Dune", "year": "2021"},
        {"tmdb_id": 841, "media_type": "movie", "title": "Dune", "year": "1984"}]})
    b = Brain(tools)
    r = say(b, "Download Dune")
    assert r.say == "Which one should I download?" and not tools.called("request_download")
    choose(b, r.choices[1]["request"])
    assert tools.called("request_download")[0]["tmdb_id"] == 841


def test_download_says_what_luma_did():
    tools = FakeTools(find_title={"results": [{"tmdb_id": 348, "media_type": "movie", "title": "Alien", "year": "1979"}]},
                      request_download={"success": True, "message": "Added Alien to the watchlist."})
    assert say(Brain(tools), "Download Alien").say == "Added Alien to the watchlist."
    tools.responses["request_download"] = {"success": False, "message": "No TV libraries"}
    r = say(Brain(tools), "Download Alien")
    assert r.ok is False and r.say == "I couldn't download Alien: No TV libraries."


def test_only_the_owner_can_download_or_is_offered_it():
    tools = FakeTools(find_title={"results": [
        {"tmdb_id": 126308, "media_type": "tv", "title": "Shōgun", "year": "2024"}]},
        get_title_details={"title": "Shōgun", "first_air_date": "2024-02-27", "overview": "A ship."})
    b = Brain(tools)
    r = say(b, "Download Shogun", owner=False)
    assert r.ok is False and "owner" in r.say and not tools.called("find_title")
    r = choose(b, {"intent": "download", "tmdb_id": 126308, "media_type": "tv", "title": "Shōgun"}, owner=False)
    assert r.ok is False and "owner" in r.say
    r = say(b, "Do we have Shogun?", owner=False)
    assert r.say == "No, Shōgun isn't in the library." and not r.choices
    r = say(b, "Tell me about Shogun", owner=False)
    assert r.say.startswith("Shōgun (2024)") and not r.choices
    assert say(b, "Tell me about Shogun").choices[0]["request"]["intent"] == "download"
    assert not tools.called("request_download")


def test_downloads_summary():
    tools = FakeTools(get_downloads={"downloads": [
        {"title": "Alien", "progress_pct": 45.7, "eta": "20m", "status": "downloading"},
        {"title": "Jaws", "progress_pct": 3, "status": "stalled"}]})
    r = say(Brain(tools), "What's downloading?")
    assert r.say == "2 downloads. Alien is 46% done, 20m left and Jaws is 3% done (stalled)."


def test_nothing_downloading_and_unknown_phrase():
    b = Brain(FakeTools())
    assert say(b, "what's downloading").say == "Nothing is downloading right now."
    r = say(b, "something scary the kids can watch")
    assert r.ok is False and r.hints


def test_watchlist_names_only_upcoming_dates_soonest_first():
    today = dt.date.today()
    day = lambda n: (today + dt.timedelta(days=n)).isoformat()
    movies = [{"title": "Out Already", "digital_release_date": day(-3)},
              {"title": "Later", "digital_release_date": day(40)},
              {"title": "No Date", "digital_release_date": None},
              {"title": "Today", "digital_release_date": day(0)}]
    said = say(Brain(FakeTools(get_watchlist={"movies": movies, "tv": []})), "What's on the watchlist?").say
    assert said.startswith("You're waiting on 4 movies.")
    soonest = said.split("Coming soonest: ")[1]
    assert soonest.index("Today") < soonest.index("Later")
    assert "Out Already" not in soonest and "No Date" not in soonest
    past = say(Brain(FakeTools(get_watchlist={"movies": movies[:1], "tv": []})), "What's on the watchlist?").say
    assert past == "You're waiting on 1 movie."


def test_tool_failure_is_reported_not_raised():
    tools = FakeTools(get_watchlist=ToolFailed("Connect tmdb in Luma Settings first."))
    r = say(Brain(tools), "What's on the watchlist?")
    assert r.ok is False and r.say == "The watchlist needs a service connected in Luma's settings first."
    assert "Connect tmdb" in r.detail


def test_feature_turned_off_and_action_not_allowed_are_spoken_plainly():
    tools = FakeTools(get_tv_calendar=ToolFailed(
        "Luma GET /api/settings/tv/calendar failed (404): this route is not available on this Luma (is it ...)"),
        play=ToolFailed("Unknown tool: play"))
    b = Brain(tools, default_room="Basement")
    assert say(b, "What's on TV this week?").say == "The TV calendar isn't turned on in this Luma."
    assert say(b, "Play Gattaca").say == "Voice isn't allowed to do that here."


def test_tell_me_about_unsure_title_offers_library_choices_not_tmdb():
    tools = FakeTools()
    r = say(Brain(tools), "Tell me about Kitaka")
    assert not tools.called("find_title")
    assert r.say == "Did you mean one of these?" and r.choices[0]["request"]["title"] == "Gattaca"


def test_library_index_pages_and_is_cached():
    tools = FakeTools()
    b = Brain(tools)
    say(b, "Do we have Gattaca")
    say(b, "Do we have Alien three")
    assert len(tools.called("get_library_titles")) == 1 and len(b.rows_by_title) == len(LIBRARY)


# ---------------------------------------------------------------- HTTP service

class FakeTranscriber:
    def __init__(self, text):
        self.text, self.got = text, None

    def transcribe(self, audio):
        self.got = audio
        return self.text


def wav_bytes(seconds=1.0, rate=48000):
    t = np.linspace(0, seconds, int(rate * seconds), endpoint=False)
    pcm = (np.sin(2 * np.pi * 440 * t) * 8000).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate); w.writeframes(pcm.tobytes())
    return buf.getvalue()


def client(transcriber=None, key="k"):
    return TestClient(create_app(brain=Brain(FakeTools()), transcriber=transcriber, voice_key=key))


def test_service_requires_key():
    with client() as c:
        assert c.post("/voice/text", json={"text": "do we have bluey"}).status_code == 403
        r = c.post("/voice/text", json={"text": "do we have bluey"}, headers={"X-Voice-Key": "k"})
        assert r.status_code == 200 and r.json()["say"] == "Yes, we have Bluey."


def test_service_lets_only_a_marked_owner_download():
    req = {"request": {"intent": "download", "tmdb_id": 1, "media_type": "movie", "title": "Alien"}}
    for headers, ok in (({}, False), ({"X-Voice-Owner": "0"}, False), ({"X-Voice-Owner": "1"}, True)):
        with client() as c:
            r = c.post("/voice/choice", json=req, headers={"X-Voice-Key": "k", **headers})
        assert r.json()["ok"] is ok


def test_service_audio_is_decoded_to_16k_mono_and_transcribed():
    tr = FakeTranscriber("Do we have Gattaca")
    with client(tr) as c:
        r = c.post("/voice", files={"audio": ("a.wav", wav_bytes(), "audio/wav")}, headers={"X-Voice-Key": "k"})
    body = r.json()
    assert r.status_code == 200 and body["say"] == "Yes, we have Gattaca." and body["transcript"] == "Do we have Gattaca"
    assert abs(tr.got.size - 16000) < 400 and tr.got.dtype == np.float32
    assert set(body["timing_ms"]) == {"speech", "total", "audio_seconds"}


def test_service_rejects_garbage_audio():
    with client(FakeTranscriber("x")) as c:
        r = c.post("/voice", files={"audio": ("a.webm", b"not audio", "audio/webm")}, headers={"X-Voice-Key": "k"})
    assert r.status_code == 400 and r.json()["ok"] is False


def test_service_choice_round_trip():
    with client() as c:
        r = c.post("/voice/choice", json={"request": {"intent": "have", "title": "Severance"}},
                   headers={"X-Voice-Key": "k"})
    assert r.json()["say"] == "Yes, we have Severance."


def test_unreachable_library_gives_a_spoken_reply():
    async def down(name, args):
        raise ToolFailed("the Luma MCP server is not reachable")
    r = say(Brain(down), "Do we have Bluey?")
    assert r.ok is False and "can't reach your library" in r.say


def test_same_name_titles_ask_instead_of_guessing():
    from luma_voice import match
    idx = match.TitleIndex(["The Office", "The Office (US)", "Office Space (1999)"])
    kind, picks = match.decide(idx.candidates("the office"))
    assert kind == "ask" and set(picks) == {"The Office", "The Office (US)"}
    kind, picks = match.decide(idx.candidates("the office us"))
    assert kind == "act" and picks == ["The Office (US)"]


def test_shuffle_the_office_asks_which_then_plays_and_closes(monkeypatch):
    import luma_voice.tests.test_brain as t
    monkeypatch.setattr(t, "LIBRARY", LIBRARY + [
        {"rating_key": "37946", "title": "The Office", "year": 2001, "media_type": "show"},
        {"rating_key": "37955", "title": "The Office (US)", "year": 2005, "media_type": "show"},
    ])
    tools = FakeTools(play=lambda a: {"success": True, "room": a["room"]})
    b = Brain(tools)
    r = say(b, "Shuffle the office in the family room")
    assert r.say == "Did you mean one of these?" and not tools.called("play")
    assert [c["label"] for c in r.choices] == ["The Office (2001) · TV", "The Office (US) (2005) · TV"]
    r2 = choose(b, r.choices[1]["request"])
    assert tools.called("play")[0]["rating_key"] == "37955" and tools.called("play")[0]["shuffle"] is True
    assert r2.done is True and not r2.items
    assert r2.to_dict()["done"] is True


def test_same_title_different_years_asks_which_version(monkeypatch):
    import luma_voice.tests.test_brain as t
    monkeypatch.setattr(t, "LIBRARY", LIBRARY + [
        {"rating_key": "70", "title": "Dune", "year": 1984, "media_type": "movie"},
        {"rating_key": "71", "title": "Dune", "year": 2021, "media_type": "movie"},
    ])
    tools = FakeTools(play=lambda a: {"success": True, "room": a["room"]})
    b = Brain(tools)
    r = say(b, "Play Dune in the basement")
    assert r.say == "Which one?" and not tools.called("play")
    r2 = choose(b, r.choices[1]["request"])
    assert tools.called("play")[0]["rating_key"] == "71" and r2.done


OPP = [
    {"rating_key": "84382", "title": "Oppenheimer", "year": 2023, "media_type": "movie", "tmdb_id": 872585,
     "section_name": "4K Movies"},
    {"rating_key": "27", "title": "Oppenheimer", "year": 2023, "media_type": "movie", "tmdb_id": 872585,
     "section_name": "Recently Released"},
]
OPP_VERSIONS = {"versions": [
    {"rating_key": "84382", "library": "4K Movies", "quality": "4K remux · HDR", "remux": True, "size_gb": 89.1},
    {"rating_key": "27", "library": "Recently Released", "quality": "1080p encode", "remux": False, "size_gb": 5.9},
]}


def _opp_brain(monkeypatch):
    import luma_voice.tests.test_brain as t
    monkeypatch.setattr(t, "LIBRARY", LIBRARY + OPP)
    tools = FakeTools(play=lambda a: {"success": True, "room": a["room"]}, get_versions=OPP_VERSIONS)
    return Brain(tools), tools


def test_play_movie_with_versions_asks_which_version(monkeypatch):
    b, tools = _opp_brain(monkeypatch)
    r = say(b, "Play Oppenheimer in the family room")
    assert not tools.called("play")
    assert r.say == "Which version of Oppenheimer: 4K remux · HDR · 89 GB or 1080p encode · 6 GB?"
    assert [c["label"] for c in r.choices] == ["4K remux · HDR · 89 GB", "1080p encode · 6 GB"]
    r2 = choose(b, r.choices[1]["request"])
    assert tools.called("play")[0]["rating_key"] == "27" and r2.done


def test_saying_4k_picks_that_version(monkeypatch):
    b, tools = _opp_brain(monkeypatch)
    r = say(b, "Play Oppenheimer in 4K in the family room")
    assert tools.called("play")[0]["rating_key"] == "84382"
    assert r.say == "Playing Oppenheimer in the Family Room." and r.done


def test_version_then_room(monkeypatch):
    b, tools = _opp_brain(monkeypatch)
    r = say(b, "Play Oppenheimer")
    r2 = choose(b, r.choices[0]["request"])
    assert r2.say == "Which room should I play Oppenheimer in?" and not tools.called("play")
    choose(b, r2.choices[0]["request"])
    assert tools.called("play")[0]["rating_key"] == "84382"
    assert len(tools.called("get_versions")) == 1


def test_have_lists_versions(monkeypatch):
    b, _ = _opp_brain(monkeypatch)
    r = say(b, "Do we have Oppenheimer?")
    assert r.say == "Yes, we have Oppenheimer in 4K remux · HDR and 1080p encode."
    assert r.choices[0]["request"]["rating_key"] == "84382" and r.choices[0]["request"]["versioned"]


def test_two_spellings_of_one_movie_are_versions_not_a_question(monkeypatch):
    import luma_voice.tests.test_brain as t
    monkeypatch.setattr(t, "LIBRARY", LIBRARY + [
        {"rating_key": "41068", "title": "The Lego Movie", "year": 2014, "media_type": "movie", "tmdb_id": 137106},
        {"rating_key": "18768", "title": "The LEGO Movie", "year": 2014, "media_type": "movie", "tmdb_id": 137106},
    ])
    tools = FakeTools(get_versions={"versions": [
        {"rating_key": "41068", "quality": "4K remux", "size_gb": 60},
        {"rating_key": "18768", "quality": "1080p encode", "size_gb": 4}]})
    r = say(Brain(tools), "Play the lego movie in the basement")
    assert r.say.startswith("Which version of The") and len(r.choices) == 2
