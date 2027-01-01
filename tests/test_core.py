from datetime import datetime, timedelta

import numpy as np
import pytest

from mochi.audio.mic import FRAME, EnergyVAD
from mochi.conversation import BUDGET_LINE, LIMIT_LINE, REDIRECT_LINE, Conversation
from mochi.costs import Usage
from mochi.db import Database
from mochi.llm import FakeChat
from mochi.people import Match, PeopleRegistry, resolve_speaker
from mochi.proactive import ProactiveEngine
from mochi.settings import Settings, SettingsStore
from mochi.text_utils import SentenceChunker, redact_personal_info


class Clock:
    def __init__(self, t: datetime) -> None:
        self.t = t

    def __call__(self) -> datetime:
        return self.t


@pytest.fixture
def db():
    return Database(":memory:")


@pytest.fixture
def family(db):
    return {
        "dad": db.add_person("Ken", role="parent", age=40),
        "mom": db.add_person("Aya", role="parent", age=38),
        "yui": db.add_person("Yui", role="child", age=6, interests=["dinosaurs"]),
        "sora": db.add_person("Sora", role="child", age=4),
    }


# -- text helpers ---------------------------------------------------------
def test_sentence_chunker_streams_sentences():
    out = []
    c = SentenceChunker(out.append, first_clause=False)
    for piece in ["Wow", ", a dino", "saur! What ", "color is it? It's", " big"]:
        c.feed(piece)
    assert out == ["Wow, a dinosaur!", "What color is it?"]
    c.flush()
    assert out[-1] == "It's big"


def test_sentence_chunker_sends_short_opening_first():
    out = []
    c = SentenceChunker(out.append)
    for piece in ["Oh", " wow", ", a dino", "saur! Big, ", "right? "]:
        c.feed(piece)
    assert out == ["Oh wow,", "a dinosaur!", "Big, right?"]  # only the reply's opening is split


def test_sentence_chunker_keeps_long_first_sentence_whole():
    out = []
    c = SentenceChunker(out.append)
    c.feed("I really like big friendly dinosaurs, do you? ")
    assert out == ["I really like big friendly dinosaurs, do you?"]


def test_redacts_phone_and_email():
    text = redact_personal_info("call 090-1234-5678 or mail me@example.com")
    assert "1234" not in text and "example" not in text


def test_cost_calculation():
    u = Usage(input_tokens=1_000_000, output_tokens=100_000, cache_read_tokens=1_000_000)
    assert u.cost_usd("claude-sonnet-5-5") == pytest.approx(2.0 + 1.0 + 0.10)


# -- people ---------------------------------------------------------------
def test_face_matching_and_threshold(db, family):
    reg = PeopleRegistry(db)
    rng = np.random.default_rng(0)
    yui_face, sora_face = rng.normal(size=128), rng.normal(size=128)
    db.add_embedding(family["yui"], "face", yui_face)
    db.add_embedding(family["sora"], "face", sora_face)
    m = reg.match("face", yui_face + rng.normal(scale=0.1, size=128), threshold=0.4)
    assert m and m.person_id == family["yui"]
    assert reg.match("face", rng.normal(size=128), threshold=0.4) is None  # stranger


def test_resolve_speaker_prefers_voice_then_single_face():
    assert resolve_speaker(Match(2, 0.9), [Match(1, 1.0)]) == 2
    assert resolve_speaker(None, [Match(1, 1.0)]) == 1
    assert resolve_speaker(None, [Match(1, 1.0), Match(3, 1.0)]) is None
    assert resolve_speaker(None, []) is None


def test_delete_person_removes_everything(db, family):
    db.add_embedding(family["yui"], "face", np.ones(128))
    db.add_memory(family["yui"], "Likes T-rex")
    db.delete_person(family["yui"])
    assert db.embeddings("face") == [] and db.memories(family["yui"]) == []


# -- settings -------------------------------------------------------------
def test_quiet_hours_across_midnight():
    s = Settings(quiet_hours_start="20:30", quiet_hours_end="07:00")
    assert s.in_quiet_hours(datetime(2026, 1, 1, 22, 0))
    assert s.in_quiet_hours(datetime(2026, 1, 1, 6, 59))
    assert not s.in_quiet_hours(datetime(2026, 1, 1, 12, 0))


def test_settings_store_rejects_bad_values(db):
    store = SettingsStore(db)
    store.update({"robot_name": "Moko"})
    assert store.load().robot_name == "Moko"
    with pytest.raises(ValueError):
        store.update({"quiet_hours_start": "late"})
    with pytest.raises(ValueError):
        store.update({"daily_limit_minutes": -5})


# -- conversation ---------------------------------------------------------
def make_conv(db, llm, **settings):
    store = SettingsStore(db)
    store.update(settings)
    clock = Clock(datetime(2026, 12, 2, 16, 0))
    return Conversation(db, llm, store.load, clock=clock), clock


def test_speaker_tag_and_context_note_placement(db, family):
    llm = FakeChat(["Hi Yui! Do you like dinosaurs?", "Hello Ken!", "Yay!"])
    conv, _ = make_conv(db, llm)
    out = []
    conv.hear("Hello Mochi", family["yui"], out.append)
    first = llm.calls[0]
    assert first[0] == {"role": "user", "content": "[Yui] Hello Mochi"}
    assert first[1]["role"] == "system" and "Yui is a child, age 6" in first[1]["content"]
    assert "dinosaurs" in first[1]["content"]

    conv.hear("Hi", family["dad"], out.append)  # speaker changed -> new context note
    assert llm.calls[1][-1]["role"] == "system" and "Ken is a parent" in llm.calls[1][-1]["content"]

    conv.hear("Again", family["dad"], out.append)  # same speaker -> no new note
    assert llm.calls[2][-1] == {"role": "user", "content": "[Ken] Again"}
    roles = [m["role"] for m in llm.calls[2]]
    assert roles == ["user", "system", "assistant", "user", "system", "assistant", "user"]


def test_refusal_is_dropped_and_redirected(db, family):
    llm = FakeChat(refuse=True)
    conv, _ = make_conv(db, llm)
    out = []
    reply = conv.hear("something odd", family["yui"], out.append)
    assert reply == REDIRECT_LINE and conv.messages == []


def test_budget_and_daily_limit(db, family):
    llm = FakeChat()
    conv, clock = make_conv(db, llm, daily_limit_minutes=1, monthly_budget_usd=1.0)
    db.add_talk_time(family["yui"], clock().date().isoformat(), 61)
    out = []
    assert conv.hear("play!", family["yui"], out.append) == LIMIT_LINE
    assert conv.hear("play!", family["yui"], out.append) == ""  # said goodbye once already
    assert conv.hear("hi", family["dad"], out.append) != LIMIT_LINE  # parents unlimited
    db.add_usage("claude-sonnet-5-5", "chat", 0, 0, 0, 0, 2.0)
    assert conv.hear("hi", family["dad"], out.append) == BUDGET_LINE


def test_idle_session_ends_and_saves_memories(db, family):
    conv, clock = make_conv(db, FakeChat())
    conv.hear("I saw a T-rex at the museum", family["yui"], lambda t: None)
    assert conv.active
    clock.t += timedelta(minutes=10)
    conv.check_idle()
    assert not conv.active
    assert db.memories(family["yui"])[0]["text"] == "Talked with Yui today."
    session = db.list_sessions()[0]
    assert session["summary"] and session["turns"] == 2


def test_unknown_speaker(db):
    llm = FakeChat()
    conv, _ = make_conv(db, llm)
    conv.hear("hello", None, lambda t: None)
    assert llm.calls[0][0]["content"] == "[unknown] hello"
    assert "not recognized" in llm.calls[0][1]["content"]


# -- robot-initiated talk -------------------------------------------------
def test_greets_after_absence_with_cooldown_and_quiet_hours(db, family):
    store = SettingsStore(db)
    store.update({"absence_before_greeting_minutes": 60, "proactive_cooldown_minutes": 30})
    clock = Clock(datetime(2026, 12, 2, 16, 0))
    eng = ProactiveEngine(db, store.load, clock)
    db.add_memory(family["yui"], "Yui has a soccer game on Saturday.")

    t = eng.person_seen(family["yui"], conversation_active=False)
    assert t and "Yui just came up" in t.description and "soccer" in t.description
    clock.t += timedelta(minutes=1)
    assert eng.person_seen(family["yui"], False) is None  # still here, no repeat greeting
    clock.t += timedelta(hours=2)
    assert eng.person_seen(family["sora"], conversation_active=True) is None  # don't interrupt
    clock.t = datetime(2026, 12, 2, 22, 0)
    assert eng.person_seen(family["sora"], False) is None  # quiet hours


def test_silence_nudge_once(db):
    store = SettingsStore(db)
    eng = ProactiveEngine(db, store.load, Clock(datetime(2026, 12, 2, 16, 0)))
    assert eng.tick(True, 12.0, False, None) is not None
    assert eng.tick(True, 12.0, True, None) is None
    assert eng.tick(True, 3.0, False, None) is None


# -- voice activity detection ----------------------------------------------
def test_vad_finds_utterance_after_child_pause():
    vad = EnergyVAD(end_silence_ms=600)
    silence = np.zeros(FRAME, dtype=np.float32)
    rng = np.random.default_rng(1)
    voice = (rng.normal(scale=0.2, size=FRAME)).astype(np.float32)
    frames = [silence] * 20 + [voice] * 20 + [silence] * 10 + [voice] * 10 + [silence] * 30
    results = [r for f in frames if (r := vad.feed(f)) is not None]
    assert len(results) == 1  # a 300 ms thinking pause doesn't cut the sentence
    assert len(results[0]) >= 30 * FRAME


def test_question_timer_starts_when_robot_finishes_speaking(db, family):
    # A slow voice can take 10+ s to say the reply; the child's thinking time starts after that.
    conv, clock = make_conv(db, FakeChat(["Do you like cats?"]))
    conv.hear("Hello", family["yui"], lambda _: None)
    clock.t += timedelta(seconds=11)  # still speaking the question
    conv.robot_finished_speaking()
    assert conv.seconds_since_robot_question() == 0


def test_feeling_tags_are_kept_for_claude_but_not_logged(db, family):
    conv, _ = make_conv(db, FakeChat(["[surprised] Wow! [curious] Is it big?"]))
    spoken = []
    reply = conv.hear("I have a dog", family["yui"], spoken.append)
    assert reply == "Wow! Is it big?"                       # what parents see
    assert "[surprised]" in "".join(spoken)                 # the voice gets the feelings
    assert "[surprised]" in str(conv.messages[-1]["content"])  # Claude sees its own style
    assert all("[" not in line for line in conv.transcript if line.startswith("Mochi"))
