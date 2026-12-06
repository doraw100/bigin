"""'What's this?': the camera's picture goes to the AI with the child's question."""

import base64
import time

import numpy as np
import pytest

from mochi.llm import FakeChat
from mochi.robot import Robot
from mochi.text_utils import is_showing
from mochi.vision.faces import Camera


@pytest.mark.parametrize("text", ["What's this?", "what is that", "Look!", "Mochi, look at my car.",
                                  "Can you see it?", "This is my dog.", "Guess what!", "How many fingers?",
                                  "What color is it?"])
def test_showing_words(text):
    assert is_showing(text)


@pytest.mark.parametrize("text", ["I like apples.", "Yes!", "My name is Yui.", "I went to the park."])
def test_ordinary_words(text):
    assert not is_showing(text)


class FakeCamera:
    def __init__(self, picture=b"\xff\xd8jpeg"):
        self.picture, self.visible = picture, []

    def snapshot(self):
        return self.picture


@pytest.fixture
def robot(tmp_path):
    r = Robot(tmp_path / "data", llm=FakeChat(["[happy] A red apple! Can you say apple?"]),
              model_dir=tmp_path / "models")
    r.camera = FakeCamera()
    return r


def last_user(robot):
    return [m for m in robot.llm.calls[-1] if m["role"] == "user"][-1]["content"]


def test_picture_goes_with_whats_this(robot):
    robot._answer("What's this?", None, None)
    content = last_user(robot)
    assert content[0]["type"] == "text" and "What's this?" in content[0]["text"] and "<image>" in content[0]["text"]
    assert content[1]["type"] == "image" and content[1]["source"]["media_type"] == "image/jpeg"
    assert base64.b64decode(content[1]["source"]["data"]) == b"\xff\xd8jpeg"


def test_no_picture_for_ordinary_talk(robot):
    robot._answer("I like apples.", None, None)
    assert isinstance(last_user(robot), str)


def test_parents_can_turn_it_off(robot):
    s = robot.settings()
    robot.settings_store.save(s.model_copy(update={"show_and_tell": False}))
    robot._answer("What's this?", None, None)
    assert isinstance(last_user(robot), str)


def test_pictures_are_not_saved(robot):
    robot._answer("What's this?", None, None)
    rows = robot.db.query("select text from utterances")
    assert [r["text"] for r in rows] == ["What's this?", "A red apple! Can you say apple?"]


def test_phone_picture_is_used_only_while_fresh():
    cam = Camera(engine=None, identify=lambda f: None, on_seen=lambda ids: None, device=None)
    import cv2

    ok, jpg = cv2.imencode(".jpg", np.zeros((48, 64, 3), dtype=np.uint8))
    cam.push_jpeg(jpg.tobytes())
    assert cam.snapshot() == jpg.tobytes()
    cam.latest_at = time.monotonic() - 5
    assert cam.snapshot() is None
