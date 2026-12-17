"""GPT-Live: when Mochi connects, what it tells the model, what it keeps, and each person's level.

OpenAI is never called: `create` is a fake, and so are the phone and the clock.
"""

import json
import time

import pytest
from fastapi.testclient import TestClient

from mochi.admin.api import create_app
from mochi.db import Database
from mochi.live import levels, safety
from mochi.live.manager import COOLDOWN_S, GOODBYE_S, LiveManager
from mochi.live.openai_live import API_URL, LiveError, build_session, create_session
from mochi.llm import FakeChat
from mochi.phone import PhoneLink
from mochi.robot import Robot
from mochi.settings import SettingsStore


class FakePhone:
    def __init__(self):
        self.connected = True
        self.sent = []

    def send_json(self, message):
        self.sent.append(message)
        return self.connected

    def kinds(self):
        return [m["type"] for m in self.sent]


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class FakeOpenAI:
    def __init__(self, fail=None):
        self.calls = []
        self.fail = fail

    def __call__(self, sdp, session):
        self.calls.append((sdp, session))
        if self.fail:
            raise LiveError(self.fail)
        return "live_123", "answer-sdp"


@pytest.fixture
def world():
    db = Database(":memory:")
    store = SettingsStore(db)
    store.update({"quiet_hours_start": "00:00", "quiet_hours_end": "00:00"})  # never quiet in tests
    phone, clock, openai = FakePhone(), Clock(), FakeOpenAI()
    manager = LiveManager(db, store.load, phone, clock=clock, create=openai)
    ids = {
        "dad": db.add_person("Ken", role="parent", age=40, interests=["coffee"]),
        "teen": db.add_person("Rin", role="child", age=14, english_level="elementary"),
        "kid": db.add_person("Yui", role="child", age=6),
        "noage": db.add_person("Guest", role="other"),
    }
    return type("World", (), dict(db=db, store=store, phone=phone, clock=clock, openai=openai, m=manager, ids=ids))


def start(w, who="dad"):
    w.m.seen([w.ids[who]])
    assert w.phone.sent[-1]["type"] == "live_start"
    return w.m.make_session(w.ids[who], "offer-sdp")


# -- the request to OpenAI ------------------------------------------------------------
def test_session_body_follows_the_docs():
    s = build_session("Be kind.", "vesper", 20, greeting="Say hi.")
    assert s["model"] == "gpt-live-1.1" and s["instructions"] == "Be kind."
    assert s["audio"] == {"output": {"voice": "vesper"}} and "format" not in s["audio"]
    assert s["wake_policy"] == {"type": "speech"} and s["idle_timeout_s"] == 20
    assert s["input"] == [{"type": "message", "role": "developer",
                           "content": [{"type": "input_text", "text": "Say hi."}]}]
    assert "delegation" not in s  # no backend model
    assert build_session("x", "vesper", 200)["idle_timeout_s"] == 60
    assert "wake_policy" not in build_session("x", "vesper", 20, wait_for_speech=False)


def test_create_session_posts_the_offer_with_the_pc_key(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    sent = {}

    class Client:
        def post(self, url, json, headers):
            sent.update(url=url, body=json, headers=headers)
            return type("R", (), {"status_code": 201,
                                  "json": lambda self: {"session": {"id": "live_9"},
                                                        "transport": {"type": "webrtc", "sdp": "ANSWER"}}})()

    assert create_session("OFFER", {"model": "gpt-live-1.1"}, client=Client()) == ("live_9", "ANSWER")
    assert sent["url"] == API_URL
    assert sent["body"]["transport"] == {"type": "webrtc", "sdp": "OFFER"}
    assert sent["headers"]["Authorization"] == "Bearer sk-test"


def test_create_session_explains_a_refusal(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-bad")

    class Client:
        def post(self, url, json, headers):
            return type("R", (), {"status_code": 401, "text": "",
                                  "json": lambda self: {"error": {"message": "Incorrect API key"}}})()

    with pytest.raises(LiveError, match="401.*Incorrect API key"):
        create_session("OFFER", {}, client=Client())
    monkeypatch.delenv("OPENAI_API_KEY")
    with pytest.raises(LiveError, match="キー"):
        create_session("OFFER", {}, client=Client())


# -- who Mochi talks to -----------------------------------------------------------------
def test_a_registered_adult_in_view_starts_a_conversation(world):
    w = world
    assert start(w) == "answer-sdp"
    assert w.m.state == "live"
    _, session = w.openai.calls[0]
    text = session["instructions"]
    assert "Ken (age 40)" in text and "coffee" in text and "You are an AI" in text
    assert "teenager" not in text
    assert "first time" in session["input"][0]["content"][0]["text"]  # first talk: says it is an AI


def test_nobody_under_13_and_nobody_without_an_age(world):
    w = world
    w.m.seen([w.ids["kid"]])
    w.m.seen([w.ids["noage"]])
    assert w.phone.sent == [] and w.m.state == "idle"
    assert "13" in w.m.blocked[w.ids["noage"]] or "年齢" in w.m.blocked[w.ids["noage"]]
    # an adult next to a young child: still no conversation
    w.m.seen([w.ids["dad"], w.ids["kid"]])
    assert w.phone.sent == []


def test_a_young_child_coming_into_view_ends_the_conversation(world):
    w = world
    start(w)
    w.m.seen([w.ids["dad"], w.ids["kid"]])
    assert w.phone.kinds()[-1] == "live_stop" and w.m.state == "closing"
    w.m.on_event({"type": "session.closed", "reason": "close_requested"})
    assert w.m.state == "idle"
    talk = w.db.live_talks(w.ids["dad"])[-1]
    assert talk["end_reason"] == "close_requested"


def test_teenagers_get_the_teen_rules_and_parents_see_worrying_words(world):
    w = world
    start(w, "teen")
    text = w.openai.calls[0][1]["instructions"]
    assert "teenager" in text and "0120-0-78310" in text
    w.m.on_event({"type": "session.input_transcript.delta", "delta": "最近いじめられて", "start_ms": 100})
    w.m.on_event({"type": "session.output_transcript.delta", "delta": "I'm sorry to hear that.", "start_ms": 900})
    alerts = w.db.alerts()
    assert len(alerts) == 1 and alerts[0]["kind"] == "concern" and "いじめ" in alerts[0]["text"]
    assert alerts[0]["person_name"] == "Rin"


def test_adults_words_are_not_reported(world):
    w = world
    start(w)
    w.m.on_event({"type": "session.input_transcript.delta", "delta": "I watched a film about drugs.", "start_ms": 0})
    w.m.on_event({"type": "session.output_transcript.delta", "delta": "Oh, how was it?", "start_ms": 500})
    assert w.db.alerts() == []


def test_someone_joining_is_greeted_with_their_own_level(world):
    w = world
    start(w)
    w.m.seen([w.ids["dad"], w.ids["teen"]])
    append = w.phone.sent[-1]
    assert append["type"] == "live_append" and "Rin (age 14)" in append["content"]
    assert "teenager" in append["content"]
    w.m.seen([w.ids["dad"], w.ids["teen"]])
    assert w.phone.kinds().count("live_append") == 1  # only once


# -- the conversation's record and cost -----------------------------------------------
def test_words_standby_and_cost_are_kept(world):
    w = world
    start(w)
    sid = w.m.db_session
    for delta, ms in (("Hi ", 0), ("Mochi!", 300)):
        w.m.on_event({"type": "session.input_transcript.delta", "delta": delta, "start_ms": ms})
    w.m.on_event({"type": "session.resumed"})
    w.m.on_event({"type": "session.output_transcript.delta", "delta": "Hi Ken! How are you?", "start_ms": 900})
    w.clock.t += 60
    w.m.on_event({"type": "session.paused"})
    w.clock.t += 120
    w.m.on_event({"type": "session.closed", "reason": "close_requested"})
    lines = [(u["speaker"], u["text"]) for u in w.db.session_utterances(sid)]
    assert ("person", "Hi Mochi!") in lines and ("robot", "Hi Ken! How are you?") in lines
    talk = w.db.live_talks(w.ids["dad"])[-1]
    assert talk["active_seconds"] == pytest.approx(60) and talk["standby_seconds"] == pytest.approx(120)
    cost = w.db.cost_since("2000-01-01")
    assert cost == pytest.approx(0.05 + 2 * 0.02)
    assert w.db.talk_seconds(w.ids["dad"], time.strftime("%Y-%m-%d")) == pytest.approx(180)


def test_hangs_up_when_nobody_is_seen_for_three_minutes(world):
    w = world
    start(w)
    w.clock.t += 170
    w.m.tick()
    assert w.m.state == "live"
    w.clock.t += 20
    w.m.tick()
    assert w.phone.kinds()[-1] == "live_stop"
    w.clock.t += 11  # the phone never confirmed: counted as closed anyway
    w.m.tick()
    assert w.m.state == "idle"


def test_waits_a_little_before_starting_again(world):
    w = world
    start(w)
    w.m.on_event({"type": "session.closed", "reason": "remote_hangup"})
    w.phone.sent.clear()
    w.m.seen([w.ids["dad"]])
    assert w.phone.sent == []
    w.clock.t += COOLDOWN_S
    w.m.seen([w.ids["dad"]])
    assert w.phone.kinds() == ["live_start"]
    assert "Greet Ken" in (w.m.make_session(w.ids["dad"], "o") and w.openai.calls[-1][1]["input"][0]["content"][0]["text"])


def test_daily_limit_says_goodbye_then_hangs_up(world):
    w = world
    w.store.update({"live_daily_minutes": 1})
    start(w)
    w.m.seen([w.ids["dad"]])
    w.clock.t += 61
    w.m.seen([w.ids["dad"]])
    w.m.tick()
    assert w.phone.sent[-1]["type"] == "live_append" and "<say>" in w.phone.sent[-1]["content"]
    w.clock.t += GOODBYE_S + 1
    w.m.seen([w.ids["dad"]])
    w.m.tick()
    assert w.phone.kinds()[-1] == "live_stop"
    w.m.on_event({"type": "session.closed", "reason": "close_requested"})
    w.clock.t += COOLDOWN_S + 1
    w.phone.sent.clear()
    w.m.seen([w.ids["dad"]])
    assert w.phone.sent == [] and "上限" in w.m.error


def test_a_refused_session_is_reported_and_retried_later(world):
    w = world
    w.openai.fail = "OpenAI が会話を始めませんでした（429）"
    w.m.seen([w.ids["dad"]])
    with pytest.raises(LiveError):
        w.m.make_session(w.ids["dad"], "offer")
    assert w.m.state == "idle" and "429" in w.m.error
    with pytest.raises(LiveError):  # an offer nobody asked for
        w.m.make_session(w.ids["dad"], "offer")


def test_phone_closing_ends_the_conversation(world):
    w = world
    start(w)
    w.m.phone_gone()
    assert w.m.state == "idle" and w.db.live_talks(w.ids["dad"])[-1]["end_reason"] == "phone_gone"


# -- levels -------------------------------------------------------------------------------
def talk(words, turns=10, ja=0, again=0, seconds=300):
    return {"seconds": seconds, "turns": turns, "english_words": words, "japanese_chars": ja, "asked_again": again}


def test_level_goes_up_only_after_three_good_talks():
    level = levels.Level(2, 2, 70)
    assert levels.adjust(level, [talk(70), talk(70)]) == (level, "")
    new, note = levels.adjust(level, [talk(70), talk(70), talk(70)])
    assert (new.vocab, new.speed) == (3, 3) and "語彙" in note
    assert new.english_pct == 75  # all English: a little more English from Mochi too


def test_short_talks_do_not_count_and_auto_can_be_off():
    level = levels.Level(2, 2, 70)
    assert levels.adjust(level, [talk(70, seconds=30)] * 3)[1] == ""
    assert levels.adjust(levels.Level(2, 2, 70, auto_adjust=False), [talk(70)] * 3)[1] == ""


def test_lost_learners_get_slower_and_more_japanese():
    new, note = levels.adjust(levels.Level(3, 3, 85), [talk(20, ja=60, again=4)] * 3)
    assert new.speed == 2 and new.vocab == 3 and new.english_pct == 80 and "聞き返し" in note


def test_talk_stats_count_english_japanese_and_asking_again():
    s = levels.TalkStats()
    for line in ("I like dogs.", "犬が好き", "What?", "もう一回言って", "What is this?"):
        s.add(line)
    assert s.turns == 5 and s.english_words == 7 and s.asked_again == 2
    assert 0 < s.english_share < 1


def test_default_levels_and_instructions():
    assert levels.default_level({"role": "parent", "age": 40}).vocab == 4
    assert levels.default_level({"role": "child", "age": 14, "english_level": "beginner"}).english_pct == 50
    assert "Speak only English" in levels.instructions_for(levels.Level(4, 4, 100))
    assert "About 70% of what you say should be English" in levels.instructions_for(levels.Level(2, 2, 70))


def test_level_is_saved_after_the_third_conversation(world):
    w = world
    for _ in range(3):
        w.clock.t += COOLDOWN_S + 1
        start(w, "teen")
        for i in range(8):
            w.m.on_event({"type": "session.input_transcript.delta",
                          "delta": "I went to the park with my friends yesterday afternoon.", "start_ms": i * 5000})
            w.m.on_event({"type": "session.output_transcript.delta", "delta": "Nice!", "start_ms": i * 5000 + 2000})
        w.clock.t += 200
        w.m.on_event({"type": "session.closed", "reason": "close_requested"})
    row = w.db.live_level(w.ids["teen"])
    assert row and row["vocab"] == 3 and row["english_pct"] == 75
    assert w.db.live_talks(w.ids["teen"])[-1]["level_change"]


def test_safety_helpers():
    assert safety.can_talk({"age": 13})[0] and not safety.can_talk({"age": 12})[0]
    assert not safety.can_talk({"age": None})[0]
    assert safety.concern("I want to die") == "want to die" and safety.concern("I love dogs") is None


# -- the parent app and the phone ---------------------------------------------------------
@pytest.fixture
def app(tmp_path):
    robot = Robot(tmp_path / "data", llm=FakeChat(), model_dir=tmp_path / "models")
    robot.settings_store.update({"quiet_hours_start": "00:00", "quiet_hours_end": "00:00"})
    robot.phone = PhoneLink()
    openai = FakeOpenAI()
    robot.live = LiveManager(robot.db, robot.settings, robot.phone, robot.status, create=openai)
    robot.phone.live = robot.live
    c = TestClient(create_app(robot))
    token = c.post("/api/setup", json={"pin": "1234"}).json()["token"]
    c.headers["Authorization"] = f"Bearer {token}"
    return robot, c, token, openai


def test_phone_offer_goes_through_the_pc(app):
    robot, c, token, openai = app
    pid = robot.db.add_person("Ken", role="parent", age=40)
    with c.websocket_connect("/ws/phone") as ws:
        ws.send_json({"token": token})
        hello = json.loads(ws.receive_text())
        assert hello["live"] is True and hello["voice_fx"] == 0
        robot.live.seen([pid])
        assert json.loads(ws.receive_text()) == {"type": "live_start", "person_id": pid, "name": "Ken"}
        r = c.post("/api/live/session", json={"person_id": pid, "sdp": "v=0 offer sdp"})
        assert r.status_code == 200 and r.json() == {"sdp": "answer-sdp"}
        assert openai.calls[0][0] == "v=0 offer sdp"
        ws.send_text(json.dumps({"type": "live_event",
                                 "event": {"type": "session.input_transcript.delta", "delta": "Hello!", "start_ms": 0}}))
        ws.send_text(json.dumps({"type": "live_event", "event": {"type": "session.closed", "reason": "close_requested"}}))
        for _ in range(100):
            if robot.live.state == "idle":
                break
            time.sleep(0.01)
    assert robot.live.state == "idle"
    assert c.post("/api/live/session", json={"person_id": pid, "sdp": "v=0 offer again"}).status_code == 409
    assert c.get("/api/status").json()["live"]["state"] == "idle"


def test_levels_and_alerts_in_the_parent_app(app):
    robot, c, _, _ = app
    pid = c.post("/api/people", json={"name": "Rin", "role": "child", "age": 14}).json()["id"]
    l = c.get(f"/api/people/{pid}/level").json()
    assert l["can_talk"] and not l["saved"] and l["vocab"] == 1
    r = c.put(f"/api/people/{pid}/level", json={"vocab": 3, "speed": 2, "english_pct": 80, "auto_adjust": False})
    assert r.json()["saved"] and r.json()["english_pct"] == 80 and r.json()["auto_adjust"] is False
    assert c.put(f"/api/people/{pid}/level", json={"vocab": 9, "speed": 2, "english_pct": 80}).status_code == 422
    kid = c.post("/api/people", json={"name": "Yui", "role": "child", "age": 6}).json()["id"]
    assert c.get(f"/api/people/{kid}/level").json()["can_talk"] is False
    robot.db.add_alert("concern", "test", pid)
    assert c.get("/api/status").json()["unseen_alerts"] == 1
    aid = c.get("/api/alerts").json()[0]["id"]
    c.post(f"/api/alerts/{aid}/seen")
    assert c.get("/api/status").json()["unseen_alerts"] == 0


def test_voice_strength_setting_reaches_the_phone(app):
    robot, c, token, _ = app
    with c.websocket_connect("/ws/phone") as ws:
        ws.send_json({"token": token})
        json.loads(ws.receive_text())
        assert c.put("/api/settings", json={"child_voice_strength": 70}).status_code == 200
        assert json.loads(ws.receive_text()) == {"type": "voice_fx", "strength": 70}
