"""Phone mode: the phone's mic, speaker and camera stand in for the robot's."""

import json
import threading
import time

import numpy as np
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from mochi.admin.api import create_app
from mochi.audio.mic import FRAME, Microphone
from mochi.audio.tts import KokoroVoice
from mochi.llm import FakeChat
from mochi.phone import LEAD_S, MIC, PhoneLink, ensure_certificate
from mochi.robot import Robot


def test_sound_from_the_phone_is_cut_into_mic_frames():
    mic = Microphone(lambda a: None, remote=True)
    mic.push(np.ones(FRAME + 100, dtype=np.float32))
    mic.push(np.ones(FRAME - 100, dtype=np.float32))
    assert mic._q.qsize() == 2 and all(len(mic._q.get()) == FRAME for _ in range(2))


def test_voice_registration_records_from_the_phone():
    mic = Microphone(lambda a: None, remote=True)
    mic.start()
    try:
        result = {}
        t = threading.Thread(target=lambda: result.setdefault("audio", mic.record(0.3)))
        t.start()
        time.sleep(0.05)
        mic.push(np.full(FRAME * 5, 0.5, dtype=np.float32))
        t.join()
        assert len(result["audio"]) == FRAME * 5
    finally:
        mic.stop()


class FakeWS:
    def __init__(self):
        self.sent = []

    async def send_bytes(self, b):
        self.sent.append(b)

    async def send_text(self, t):
        self.sent.append(t)


@pytest.fixture
def link():
    import asyncio

    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()
    phone = PhoneLink()
    phone._ws, phone._loop = FakeWS(), loop
    yield phone
    loop.call_soon_threadsafe(loop.stop)


def test_sentences_queue_up_on_the_phone(link):
    now = time.monotonic()
    first = link.play(np.zeros(24000, dtype=np.float32), 24000)   # 1 s
    second = link.play(np.zeros(12000, dtype=np.float32), 24000)  # 0.5 s, after the first
    assert first == pytest.approx(now + 1.0 - LEAD_S, abs=0.05)
    assert second == pytest.approx(now + 1.5 - LEAD_S, abs=0.05)
    time.sleep(0.05)
    assert [len(b) for b in link._ws.sent] == [48000, 24000]
    link.clear()
    time.sleep(0.05)
    assert json.loads(link._ws.sent[-1]) == {"type": "stop"}
    assert link.play(np.zeros(2400, dtype=np.float32), 24000) < now + 1.0  # starts again right away


def test_no_phone_means_no_waiting():
    now = time.monotonic()
    assert PhoneLink().play(np.zeros(48000, dtype=np.float32), 24000) <= now + 0.01


def test_voice_goes_to_the_phone_and_barge_in_stops_it():
    class Sink:
        cleared = False

        def play(self, audio, rate):
            self.audio = audio
            return time.monotonic() + 5.0

        def clear(self):
            self.cleared = True

    v = KokoroVoice.__new__(KokoroVoice)
    v._stop, v.sink = threading.Event(), Sink()
    threading.Timer(0.1, v.stop).start()
    start = time.monotonic()
    v.play(np.ones(24000, dtype=np.float32))
    assert time.monotonic() - start < 1.0 and v.sink.cleared and len(v.sink.audio) == 24000


def test_certificate_is_made_once(tmp_path):
    cert, key = ensure_certificate(tmp_path, ["192.168.1.20"])
    made = cert.read_bytes()
    assert ensure_certificate(tmp_path, ["192.168.1.20"])[0].read_bytes() == made
    assert ensure_certificate(tmp_path, ["192.168.1.21"])[0].read_bytes() != made  # address changed


@pytest.fixture
def robot(tmp_path):
    return Robot(tmp_path / "data", llm=FakeChat(), model_dir=tmp_path / "models")


def test_phone_socket_needs_the_pin(robot):
    robot.phone = PhoneLink()
    c = TestClient(create_app(robot))
    assert c.get("/phone").status_code == 200
    with c.websocket_connect("/ws/phone") as ws:
        ws.send_json({"token": "wrong"})
        with pytest.raises(WebSocketDisconnect) as e:
            ws.receive_text()
    assert e.value.code == 4401


def test_phone_socket_carries_the_mic(robot):
    heard = []
    robot.phone = PhoneLink()
    robot.phone.mic = type("Mic", (), {"push": lambda self, a: heard.append(a)})()
    c = TestClient(create_app(robot))
    token = c.post("/api/setup", json={"pin": "1234"}).json()["token"]
    with c.websocket_connect("/ws/phone") as ws:
        ws.send_json({"token": token})
        hello = json.loads(ws.receive_text())
        assert hello["type"] == "hello" and hello["camera"] is False
        assert robot.phone.connected
        ws.send_bytes(bytes([MIC]) + (np.full(960, 16384, dtype="<i2")).tobytes())
        for _ in range(50):
            if heard:
                break
            time.sleep(0.01)
    assert len(heard) == 1 and heard[0][0] == pytest.approx(0.5)


def test_phone_says_when_mochi_is_really_talking(link):
    assert not link.speaking()
    link.play(np.zeros(2400, dtype=np.float32), 24000)        # sent, about to play
    assert link.speaking() and not link.echo_audible()         # not audible yet: not echo
    link._on_text('{"type": "playing", "on": true}')
    assert link.speaking() and link.echo_audible()
    link._end = 0.0
    link._on_text('{"type": "playing", "on": false}')
    assert link.speaking()                                     # still echoing for a moment
    link._quiet_at -= 1.0
    assert not link.speaking()


def test_barge_in_stops_the_phone_at_once(link):
    link.play(np.zeros(24000, dtype=np.float32), 24000)
    link._on_text('{"type": "playing", "on": true}')
    link.clear()
    assert not link.speaking()
    link._on_text('{"type": "playing", "on": true}')            # late message from before the stop
    assert not link.speaking()


def test_mic_listens_for_barge_in_while_the_phone_plays():
    import tests.test_barge_in_mic as m

    playing = {"on": True}
    frames = m.tone(0.002, 30) + m.tone(0.3, 25) + m.tone(0.0, 15)
    utterances, barges = [], []
    mic = Microphone(utterances.append, end_silence_ms=300, remote=True)
    mic.speaking_now = lambda: playing["on"]

    def barge():
        barges.append(1)
        playing["on"] = False
        return True

    mic.on_barge_in = barge
    for f in frames:
        mic._q.put(f)
    real_get = mic._q.get

    def get(timeout=None):
        if mic._q.empty():
            mic._stop.set()
            raise __import__("queue").Empty
        return real_get(timeout=timeout)

    mic._q.get = get
    mic._run()
    assert barges == [1] and len(utterances) == 1
