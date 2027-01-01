"""Gemini speech recognition, with a pretend Gemini (no network, no key)."""

from types import SimpleNamespace

import numpy as np
import pytest

pytest.importorskip("google.genai")

from mochi.audio.gemini_stt import CHUNK, GeminiSTT  # noqa: E402


def message(text=None, finished=False, turn_complete=False, generation_complete=False, interim=None):
    heard = SimpleNamespace(text=text, finished=finished) if text is not None or finished else None
    return SimpleNamespace(server_content=SimpleNamespace(
        input_transcription=heard, turn_complete=turn_complete, generation_complete=generation_complete,
        interim_input_transcription=SimpleNamespace(text=interim) if interim else None))


def activity(kind):
    return SimpleNamespace(server_content=None,
                           voice_activity=SimpleNamespace(voice_activity_type=SimpleNamespace(value=kind)))


class FakeSession:
    def __init__(self, replies):
        self.sent = []
        self.replies = list(replies)

    async def send_realtime_input(self, **kw):
        self.sent.append(kw)

    async def receive(self):
        turn = self.replies.pop(0)
        if isinstance(turn, Exception):
            raise turn
        for m in turn:
            yield m


class FakeClient:
    def __init__(self, *sessions, fail=None):
        self.sessions = list(sessions)
        self.configs = []
        self.fail = fail
        self.aio = SimpleNamespace(live=SimpleNamespace(connect=self.connect))

    def connect(self, model, config):
        client = self

        class CM:
            async def __aenter__(self):
                if client.fail:
                    raise client.fail
                client.configs.append(config)
                return client.sessions.pop(0)

            async def __aexit__(self, *a):
                return False

        return CM()


class FakeWhisper:
    def __init__(self):
        self.calls = 0
        self.hotwords = ""

    def transcribe(self, audio):
        self.calls += 1
        return "from whisper"


def test_sends_one_turn_and_returns_the_words():
    session = FakeSession([[message("ぼくは"), message("dog がすき", finished=True)]])
    stt = GeminiSTT(api_key="x", client=FakeClient(session))
    audio = np.zeros(CHUNK * 3 + 10, dtype=np.float32)
    assert stt.transcribe(audio) == "ぼくは dog がすき"
    kinds = [next(iter(kw)) for kw in session.sent]
    assert kinds[0] == "activity_start" and kinds[-1] == "activity_end"
    assert kinds.count("audio") == 4  # 100 ms pieces
    assert session.sent[1]["audio"].mime_type == "audio/pcm;rate=16000"


def test_the_real_order_final_words_then_generation_complete():
    # What Gemini actually sent on 2026-12-11 (no "finished" mark, no turn_complete).
    session = FakeSession([[message("I like dogs."), message(generation_complete=True), message("late")]])
    stt = GeminiSTT(api_key="x", client=FakeClient(session))
    assert stt.transcribe(np.zeros(1600, dtype=np.float32)) == "I like dogs."


def test_a_knock_with_no_words_ends_at_once():
    # What Gemini sent for noise on 2026-12-11: start and end marks, no words, no "complete".
    session = FakeSession([[activity("ACTIVITY_END"), activity("ACTIVITY_START"), activity("ACTIVITY_END"),
                            message("never")]])
    stt = GeminiSTT(api_key="x", client=FakeClient(session))
    assert stt.transcribe(np.zeros(1600, dtype=np.float32)) == ""


def test_the_end_mark_waits_for_words_already_on_their_way():
    session = FakeSession([[activity("ACTIVITY_START"), message(interim="I"), activity("ACTIVITY_END"),
                            message("I like dogs."), message(generation_complete=True)]])
    stt = GeminiSTT(api_key="x", client=FakeClient(session))
    assert stt.transcribe(np.zeros(1600, dtype=np.float32)) == "I like dogs."


def test_connection_is_reused_and_family_words_are_taught():
    session = FakeSession([[message("Hi", finished=True)], [message("Yes", turn_complete=True)]])
    client = FakeClient(session)
    stt = GeminiSTT(api_key="x", client=client)
    stt.hotwords = "Mochi Pochi"
    assert stt.transcribe(np.zeros(1600, dtype=np.float32)) == "Hi"
    assert stt.transcribe(np.zeros(1600, dtype=np.float32)) == "Yes"
    assert len(client.configs) == 1
    config = client.configs[0].input_audio_transcription
    assert config.custom_vocabulary == ["Mochi", "Pochi"]
    assert config.language_codes == ["en-US", "ja-JP"]


def test_new_family_words_open_a_new_connection():
    first = FakeSession([[message("Hi", finished=True)]])
    second = FakeSession([[message("Ken", finished=True)]])
    client = FakeClient(first, second)
    stt = GeminiSTT(api_key="x", client=client)
    stt.transcribe(np.zeros(1600, dtype=np.float32))
    stt.hotwords = "Ken"
    assert stt.transcribe(np.zeros(1600, dtype=np.float32)) == "Ken"
    assert len(client.configs) == 2


def test_trouble_falls_back_to_whisper():
    whisper = FakeWhisper()
    stt = GeminiSTT(api_key="x", client=FakeClient(FakeSession([RuntimeError("network down")])),
                    fallback=whisper)
    assert stt.transcribe(np.zeros(1600, dtype=np.float32)) == "from whisper"


def test_a_wrong_key_is_not_tried_again():
    whisper = FakeWhisper()
    client = FakeClient(fail=RuntimeError("1008 API key not valid"))
    stt = GeminiSTT(api_key="x", client=client, fallback=whisper)
    stt.warm_up()
    client.fail = None
    stt.transcribe(np.zeros(1600, dtype=np.float32))
    assert whisper.calls == 1 and client.configs == []


# -- sending while the child talks ----------------------------------------------------------
def test_words_sent_while_talking_are_not_sent_again():
    session = FakeSession([[message("I like dogs.", finished=True)]])
    stt = GeminiSTT(api_key="x", client=FakeClient(session))
    audio = np.linspace(-0.5, 0.5, CHUNK * 3, dtype=np.float32)
    stt.begin()
    stt.add(audio[:CHUNK * 2])  # said so far
    assert stt.transcribe(audio) == "I like dogs."
    sent = [kw["audio"].data for kw in session.sent if "audio" in kw]
    assert sum(len(d) for d in sent) == len(audio) * 2  # every sample once (16-bit)


def test_a_different_audio_does_not_use_the_open_turn():
    # The open turn is dropped (its answer read and thrown away); the audio is sent whole.
    session = FakeSession([[message("noise", finished=True)], [message("Hello", finished=True)]])
    stt = GeminiSTT(api_key="x", client=FakeClient(session))
    stt.begin()
    stt.add(np.full(CHUNK, 0.3, dtype=np.float32))
    assert stt.transcribe(np.full(CHUNK * 2, -0.3, dtype=np.float32)) == "Hello"


def test_a_noise_turn_is_cancelled_and_the_next_one_works():
    session = FakeSession([[message("", finished=True)], [message("Yes", finished=True)]])
    stt = GeminiSTT(api_key="x", client=FakeClient(session))
    stt.begin()
    stt.add(np.full(CHUNK, 0.3, dtype=np.float32))
    stt.cancel()
    audio = np.full(CHUNK, 0.2, dtype=np.float32)
    stt.begin()
    stt.add(audio)
    assert stt.transcribe(audio) == "Yes"


class Recorder:
    def __init__(self):
        self.log = []

    def begin(self):
        self.log.append("begin")

    def add(self, audio):
        self.log.append(len(audio))

    def cancel(self):
        self.log.append("cancel")


def run_mic(frames, stream):
    from mochi.audio.mic import Microphone

    done = []
    mic = Microphone(done.append, end_silence_ms=300, remote=True)
    mic.stream = stream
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
    return done


def test_mic_sends_the_voice_as_it_comes():
    from mochi.audio.mic import FRAME

    loud, quiet = np.full(FRAME, 0.2, dtype=np.float32), np.zeros(FRAME, dtype=np.float32)
    rec = Recorder()
    done = run_mic([loud] * 15 + [quiet] * 12, rec)
    assert len(done) == 1 and rec.log[0] == "begin" and "cancel" not in rec.log
    # Everything but the last frame went out while talking; transcribe() sends the rest.
    assert sum(n for n in rec.log[1:]) == len(done[0]) - FRAME


def test_mic_drops_a_click():
    from mochi.audio.mic import FRAME

    loud, quiet = np.full(FRAME, 0.2, dtype=np.float32), np.zeros(FRAME, dtype=np.float32)
    rec = Recorder()
    run_mic([quiet] * 5 + [loud] * 2 + [quiet] * 12, rec)
    assert rec.log == []  # too short to be a voice: nothing sent
