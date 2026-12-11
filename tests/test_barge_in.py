"""Talking over the robot: it stops at once, keeps the child's words, and says no more."""

import numpy as np

from mochi.audio import mic as micmod
from mochi.audio.mic import FRAME, EnergyVAD
from mochi.llm import FakeChat
from mochi.robot import Robot


def test_vad_reset_forgets_half_an_utterance():
    vad = EnergyVAD(end_silence_ms=300)
    loud = np.full(FRAME, 0.2, dtype=np.float32)
    for _ in range(5):
        vad.feed(loud)
    assert vad.speech_ms > 0
    vad.reset()
    assert vad.speech_ms == 0


def test_barge_in_drops_the_rest_of_the_reply(tmp_path):
    robot = Robot(tmp_path / "data", llm=FakeChat(), model_dir=tmp_path / "models")
    said = []
    robot.speaker.say = said.append
    robot.speaker.wait = lambda timeout=None: True

    def produce(out):
        out("[happy] Hello there! ")
        assert robot._barge_in() is True     # child talks over the first sentence
        out("[curious] What did you do today? ")
        return "Hello there! What did you do today?"

    robot._respond(produce, None)
    assert said == ["[happy] Hello there!"]


def test_barge_in_off_does_not_stop(tmp_path):
    robot = Robot(tmp_path / "data", llm=FakeChat(), model_dir=tmp_path / "models")
    robot.settings_store.save(robot.settings().model_copy(update={"barge_in": False}))
    assert robot._barge_in() is False
    assert not robot._barged


def test_window_needs_most_of_the_frames():
    assert micmod.BARGE_FRAMES <= micmod.BARGE_WINDOW
    assert micmod.BARGE_FRAMES * micmod.FRAME_MS <= 200  # reacts within about 0.2 s of speech
