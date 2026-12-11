"""The mic loop with simulated sound: the robot talks (quiet echo), the child talks over it."""

import sys
import threading
import types

import numpy as np

from mochi.audio.mic import FRAME, Microphone


def run_mic(frames, robot_speaking=True, barge=True):
    utterances, barges = [], []
    mic = Microphone(utterances.append, end_silence_ms=300)

    def on_barge_in():
        barges.append(len(barges))
        return barge

    mic.on_barge_in = on_barge_in
    if robot_speaking:
        mic.robot_speaking.set()
    for f in frames:
        mic._q.put(f)
    done = threading.Event()

    class FakeStream:
        def __init__(self, **kw): pass
        def __enter__(self): return self
        def __exit__(self, *a):
            return False

    real_get = mic._q.get

    def get(timeout=None):
        if mic._q.empty():
            mic._stop.set()
            done.set()
            raise __import__("queue").Empty
        return real_get(timeout=timeout)

    mic._q.get = get
    fake = types.SimpleNamespace(InputStream=FakeStream)
    old = sys.modules.get("sounddevice")
    sys.modules["sounddevice"] = fake
    try:
        mic._run()
    finally:
        if old is not None:
            sys.modules["sounddevice"] = old
        else:
            del sys.modules["sounddevice"]
    return mic, utterances, barges


def tone(level, n):
    t = np.arange(FRAME) / 16000
    return [(level * np.sin(2 * np.pi * 220 * t)).astype(np.float32) for _ in range(n)]


def test_child_words_said_over_the_robot_are_kept():
    frames = tone(0.002, 30) + tone(0.3, 25) + tone(0.0, 15)   # echo, child talks, silence
    mic, utterances, barges = run_mic(frames)
    assert barges == [0]
    assert not mic.robot_speaking.is_set()
    assert len(utterances) == 1
    # Starts with the frames heard before the robot stopped (~0.5 s kept), not just after.
    assert len(utterances[0]) >= 20 * FRAME


def test_quiet_echo_alone_does_not_stop_the_robot():
    _, utterances, barges = run_mic(tone(0.004, 60))
    assert barges == [] and utterances == []


def test_barge_in_turned_off_keeps_ignoring():
    mic, utterances, barges = run_mic(tone(0.002, 30) + tone(0.3, 20), barge=False)
    assert barges and utterances == [] and mic.robot_speaking.is_set()


def test_robot_echo_at_the_same_loudness_does_not_stop_it():
    # The robot's own voice comes back at 0.05 for a while; more of the same is still echo.
    _mic, _utts, barges = run_mic(tone(0.05, 60) + tone(0.05, 30))
    assert barges == []


def test_child_clearly_louder_than_the_echo_stops_it():
    _mic, _utts, barges = run_mic(tone(0.05, 60) + tone(0.2, 12))
    assert barges


def test_floor_ignores_small_sounds_when_the_echo_is_almost_gone():
    # Phone: echo canceller leaves ~0.001; a little leftover (0.05) must not stop the robot.
    def run(level):
        utterances, barges = [], []
        mic = Microphone(utterances.append, end_silence_ms=300, remote=True)
        mic.barge_min_rms = 0.15
        mic.on_barge_in = lambda: barges.append(1) or True
        mic.robot_speaking.set()
        for f in tone(0.001, 40) + tone(level, 12):
            mic._q.put(f)
        real_get = mic._q.get

        def get(timeout=None):
            if mic._q.empty():
                mic._stop.set()
                raise __import__("queue").Empty
            return real_get(timeout=timeout)

        mic._q.get = get
        mic._run()
        return barges

    assert run(0.05) == []
    assert run(0.35) == [1]
