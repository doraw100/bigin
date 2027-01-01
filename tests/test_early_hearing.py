"""Words are recognized while the robot is still waiting to be sure the child finished."""

import numpy as np

from mochi.audio.mic import FRAME, Microphone
from mochi.llm import FakeChat
from mochi.robot import Robot


class CountingSTT:
    def __init__(self):
        self.calls = []

    def transcribe(self, audio):
        self.calls.append(len(audio))
        return "I like red."


def make(tmp_path):
    robot = Robot(tmp_path / "data", llm=FakeChat(["[happy] Yes! [curious] Red like an apple?"]),
                  model_dir=tmp_path / "models")
    robot.stt = CountingSTT()
    robot.mic = Microphone(lambda a: None, end_silence_ms=600, remote=True)
    return robot


def words(n_frames):
    return np.full(n_frames * FRAME, 0.2, dtype=np.float32)


def test_early_words_are_used_when_only_silence_followed(tmp_path):
    robot = make(tmp_path)
    early = words(40)
    robot._early(early)
    rest = (robot.mic.vad.end_frames - robot.mic.early_frames) * FRAME
    robot._on_audio(np.concatenate([early, np.zeros(rest, dtype=np.float32)]))
    assert robot.stt.calls == [len(early)]                 # recognized once, early
    assert robot.conversation.transcript[0].endswith("I like red.")


def test_child_kept_talking_after_the_pause(tmp_path):
    robot = make(tmp_path)
    early = words(40)
    robot._early(early)
    final = np.concatenate([early, words(30), np.zeros(20 * FRAME, dtype=np.float32)])
    robot._on_audio(final)
    assert robot.stt.calls == [len(early), len(final)]     # the early words were not enough


def test_mic_calls_early_after_a_short_pause():
    early, done = [], []
    mic = Microphone(done.append, end_silence_ms=600, remote=True)
    mic.vad.min_rms = 0.01
    mic.on_early = early.append
    frames = [np.full(FRAME, 0.2, dtype=np.float32)] * 20 + [np.zeros(FRAME, dtype=np.float32)] * 25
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
    assert len(early) == 1 and len(done) == 1
    assert len(done[0]) - len(early[0]) == (mic.vad.end_frames - mic.early_frames) * FRAME
    assert np.array_equal(done[0][:len(early[0])], early[0])
