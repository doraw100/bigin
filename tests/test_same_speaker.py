"""Short words ("Yes!") are too short to know the voice and the face is often out of view:
someone recognized a moment ago is taken to be still talking, so their level is used."""

import time

from mochi import robot as robot_module
from mochi.llm import FakeChat
from mochi.persona import build_context_note, describe_person
from mochi.robot import Robot


def test_unknown_speaker_is_the_one_just_recognized(tmp_path):
    robot = Robot(tmp_path / "data", llm=FakeChat([]), model_dir=tmp_path / "models")
    assert robot._same_speaker(None) is None              # nobody yet
    robot._last_speaker = (2, time.monotonic())
    assert robot._same_speaker(None) == 2                 # "Yes!": still the child
    assert robot._same_speaker(1) == 1                    # a recognized voice wins
    robot._last_speaker = (2, time.monotonic() - robot_module.SPEAKER_MEMORY_S - 1)
    assert robot._same_speaker(None) is None              # too long ago


def test_simple_talk_for_unknown_and_very_young():
    from datetime import datetime

    assert "beginner" in build_context_note(None, [], datetime(2026, 12, 6, 9))
    toddler = describe_person({"name": "Ken", "role": "child", "age": 3, "english_level": "beginner"}, [])
    assert "Very young" in toddler and "2-5" in toddler
    older = describe_person({"name": "Yui", "role": "child", "age": 7, "english_level": "beginner"}, [])
    assert "Very young" not in older
