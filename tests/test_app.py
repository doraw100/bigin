import io
import wave

import numpy as np
import pytest
from fastapi.testclient import TestClient

from mochi.admin.api import create_app
from mochi.llm import FakeChat
from mochi.robot import Robot, wav_to_16k


@pytest.fixture
def robot(tmp_path):
    return Robot(tmp_path / "data", llm=FakeChat(), model_dir=tmp_path / "models")


@pytest.fixture
def client(robot):
    c = TestClient(create_app(robot))
    assert c.get("/api/setup").json()["pin_set"] is False
    token = c.post("/api/setup", json={"pin": "1234"}).json()["token"]
    c.headers["Authorization"] = f"Bearer {token}"
    return c


def test_requires_login(robot):
    c = TestClient(create_app(robot))
    assert c.get("/api/people").status_code == 401
    assert c.get("/").status_code == 200  # the app page itself is public


def test_pin_login_and_lockout(client):
    anon = TestClient(client.app)
    assert anon.post("/api/setup", json={"pin": "9999"}).status_code == 409
    assert anon.post("/api/login", json={"pin": "1234"}).status_code == 200
    for _ in range(5):
        assert anon.post("/api/login", json={"pin": "0000"}).status_code == 401
    assert anon.post("/api/login", json={"pin": "1234"}).status_code == 429


def test_family_crud(client):
    names = [("Ken", "parent"), ("Aya", "parent"), ("Yui", "child"), ("Sora", "child")]
    ids = [client.post("/api/people", json={"name": n, "role": r}).json()["id"] for n, r in names]
    assert [p["name"] for p in client.get("/api/people").json()] == ["Ken", "Aya", "Yui", "Sora"]

    # adding a new person later (grandma visiting often)
    gid = client.post("/api/people", json={"name": "Grandma", "role": "other", "age": 70}).json()["id"]
    r = client.put(f"/api/people/{ids[2]}", json={"name": "Yui", "role": "child", "age": 6,
                                                   "english_level": "elementary", "interests": ["cats"]})
    assert r.json()["interests"] == ["cats"]
    assert client.get(f"/api/people/{ids[2]}").json()["face_count"] == 0
    assert client.delete(f"/api/people/{gid}").status_code == 200
    assert client.get(f"/api/people/{gid}").status_code == 404
    assert client.post("/api/people", json={"name": ""}).status_code == 422


def test_settings_update_and_validation(client, robot):
    r = client.put("/api/settings", json={"robot_name": "Moko", "daily_limit_minutes": 30})
    assert r.status_code == 200 and robot.settings().robot_name == "Moko"
    assert client.put("/api/settings", json={"quiet_hours_end": "nope"}).status_code == 422
    assert client.put("/api/settings", json={"effort": "extreme"}).status_code == 422


def test_status_usage_and_logs(client, robot):
    pid = client.post("/api/people", json={"name": "Yui"}).json()["id"]
    robot.conversation.hear("Hello!", pid, lambda t: None)
    s = client.get("/api/status").json()
    assert s["talk_today"][0]["name"] == "Yui"
    sessions = client.get("/api/sessions").json()
    rows = client.get(f"/api/sessions/{sessions[0]['id']}").json()
    assert [r["speaker"] for r in rows] == ["person", "robot"] and rows[0]["person_name"] == "Yui"
    assert client.get("/api/usage").json()["days"][0]["requests"] == 1


def test_face_enroll_reports_missing_models(client):
    pid = client.post("/api/people", json={"name": "Yui"}).json()["id"]
    r = client.post(f"/api/people/{pid}/face", files={"photo": ("a.jpg", b"xx", "image/jpeg")})
    assert r.status_code == 400 and "download_models" in r.json()["detail"]
    r = client.post(f"/api/people/{pid}/voice/record")
    assert r.status_code == 400


def test_wav_decoding_resamples():
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(48000)
        w.writeframes((np.zeros((48000, 2)) + 1000).astype(np.int16).tobytes())
    audio = wav_to_16k(buf.getvalue())
    assert len(audio) == 16000 and audio.dtype == np.float32


def test_latency_is_measured_and_reported(client, robot):
    import time as _t

    from mochi.robot import TurnTimer

    pid = client.post("/api/people", json={"name": "Yui"}).json()["id"]
    assert client.get("/api/status").json()["latency"] is None
    timer = TurnTimer(wait=1.2)
    _t.sleep(0.05)
    timer.t_text = _t.monotonic()
    robot._respond(lambda out: robot.conversation.hear("I like cats.", pid, out), pid, heard="hi", timer=timer)
    lat = client.get("/api/status").json()["latency"]
    assert lat["turns"] == 1
    last = lat["last"]
    assert set(last) == {"wait", "hear", "think", "voice", "total"}
    assert last["wait"] == 1.2 and last["hear"] >= 0.04
    assert last["total"] == pytest.approx(sum(v for k, v in last.items() if k != "total"), abs=0.02)
