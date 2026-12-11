"""The child pauses, the robot starts thinking, the child keeps talking:
the reply is cancelled and made again with all of the child's words (unless the new words
were only "Huh?" or the like: then the reply goes on, see test_resume.py)."""

import threading
import time

import numpy as np

from mochi.llm import FakeChat, Reply, TurnCancelled
from mochi.robot import Robot


class SlowChat(FakeChat):
    """Takes a while to 'think' and honours should_stop like the real client."""

    def __init__(self):
        super().__init__(["[happy] Yay! [curious] What color is your dog?"])
        self.thinking = threading.Event()

    def stream_reply(self, system, messages, on_text, should_stop=None):
        self.calls.append([dict(m) for m in messages])
        self.thinking.set()
        for _ in range(100):  # up to 1 s of thinking
            if should_stop and should_stop():
                raise TurnCancelled(model="fake")
            time.sleep(0.01)
        text = self.replies.pop(0) if self.replies else "OK!"
        on_text(text)
        return Reply(text=text, content=[{"type": "text", "text": text}], model="fake")


class Words:
    def __init__(self, *texts):
        self.texts = list(texts)

    def transcribe(self, audio):
        return self.texts.pop(0)


def make_robot(tmp_path, llm, *texts):
    robot = Robot(tmp_path / "data", llm=llm, model_dir=tmp_path / "models")
    robot.stt = Words(*texts)
    return robot


def test_child_keeps_talking_while_robot_thinks(tmp_path):
    llm = SlowChat()
    robot = make_robot(tmp_path, llm, "I have a dog", "and his name is Pochi")
    audio = np.zeros(1600, dtype=np.float32)

    t = threading.Thread(target=robot._on_audio, args=(audio,))
    t.start()
    assert llm.thinking.wait(1)
    robot._speech_started()          # child starts talking again before the robot speaks
    rest = np.zeros(1600, dtype=np.float32)
    robot._utterance(rest)           # their new words: not "Huh?", so think again
    t.join(2)
    assert robot._pending and robot._pending[0] == "I have a dog"
    assert robot.conversation.messages == []  # the cancelled turn left nothing behind

    robot._on_audio(robot.events.get_nowait()[1])  # the main loop takes the rest of the sentence
    last_user = [m for m in llm.calls[-1] if m["role"] == "user"][-1]["content"]
    assert last_user.endswith("I have a dog and his name is Pochi")
    assert robot._pending is None
    assert robot.status.last_said == "Yay! What color is your dog?"


def test_talking_after_the_robot_started_speaking_does_not_cancel(tmp_path):
    robot = make_robot(tmp_path, SlowChat(), "Hi")
    robot._voice_started = True
    robot._thinking.set()
    robot._speech_started()
    assert not robot._cancel.is_set()


def test_noise_only_still_gets_an_answer(tmp_path):
    llm = FakeChat(["[happy] Nice!"])
    robot = make_robot(tmp_path, llm)
    robot._pending = ("I like trains", None, time.monotonic() - 10)
    robot._tick()
    assert robot._pending is None
    assert robot.status.last_said == "Nice!"


def test_robot_gives_its_last_words_as_a_hearing_hint(tmp_path):
    robot = make_robot(tmp_path, FakeChat(["[happy] Okay!"]), "Small")
    robot.stt.context = ""
    robot.status.last_said = "Is Pochi big or small?"
    robot._on_audio(np.zeros(1600, dtype=np.float32))
    assert robot.stt.context == "Is Pochi big or small?"


def test_family_words_for_the_ears(tmp_path):
    robot = make_robot(tmp_path, FakeChat())
    ken = robot.db.add_person("Ken", age=5, interests=["dinosaurs", "trains", "いちご"])
    robot.db.add_person("けんじ")  # Japanese letters: not useful to an English recognizer
    robot.db.add_memory(ken, "Ken has a dog named Pochi and loves Thomas.")
    words = robot.family_words().split()
    assert {"Mochi", "Ken", "dinosaurs", "trains", "Pochi", "Thomas"} <= set(words)
    assert "いちご" not in words and "has" not in words


def test_opener_is_said_before_its_punctuation_arrives():
    from mochi.persona import REACTIONS
    from mochi.text_utils import SentenceChunker

    said = []
    c = SentenceChunker(said.append, openers=REACTIONS)
    c.feed("[surprised] Wow")
    assert said == ["[surprised] Wow!"]          # no waiting for the "!"
    for piece in ["! [exc", "ited] A big dog? [", "curious] What color", " was it?"]:
        c.feed(piece)
    c.flush()
    assert said == ["[surprised] Wow!", "[excited] A big dog?", "[curious] What color was it?"]


def test_opener_split_in_small_pieces_and_other_starts():
    from mochi.persona import REACTIONS
    from mochi.text_utils import SentenceChunker

    said = []
    c = SentenceChunker(said.append, openers=REACTIONS)
    for piece in ["[exc", "ited] Yay! [happ", "y] Pizza is yummy!"]:
        c.feed(piece)
    c.flush()
    assert said == ["[excited] Yay!", "[happy] Pizza is yummy!"]

    said.clear()
    c = SentenceChunker(said.append, openers=REACTIONS)
    c.feed("[happy] Hello there! How are you?")
    c.flush()
    assert said[0].startswith("[happy] Hello") and "How are you?" in said[-1]

    said.clear()
    c = SentenceChunker(said.append, openers=REACTIONS)
    c.feed("[surprised] Oh")                       # "Oh!" vs "Oh no." have different tags
    assert said == ["[surprised] Oh!"]
    c.feed(", a cat! ")
    c.flush()
    assert said == ["[surprised] Oh!", "a cat!"]   # "Oh, a cat!" -> "Oh!" then "a cat!"


def test_opener_written_with_a_comma_uses_the_prepared_phrase():
    from mochi.persona import REACTIONS
    from mochi.text_utils import SentenceChunker

    for pieces, first, second in [
        (["[curious] Hmm, that's okay, Ken. Is it mom?"], "[curious] Hmm.", "that's okay, Ken."),
        (["[curious] Ooh", ", hi again, Ken! ", "Bye."], "[curious] Ooh!", "hi again, Ken!"),
        (["[excited] Great job, Ken! Go now."], "[excited] Great job!", "Ken!"),
        (["[happy] Okay! Nice to meet you! "], "[happy] Okay!", "Nice to meet you!"),
    ]:
        said = []
        c = SentenceChunker(said.append, openers=REACTIONS)
        for piece in pieces:
            c.feed(piece)
        c.flush()
        assert said[0] == first and said[1] == second, said


def test_echo_of_the_robots_own_words_is_recognized():
    from mochi.text_utils import is_echo

    said = "[playful] Ha ha! [gentle] No rush, Genfeko. [curious] Do you like apples?"
    assert is_echo("Ha ha!", said)
    assert is_echo("No rush.", said)
    assert not is_echo("Stop! I want to play.", said)
    assert not is_echo("", said)
    assert not is_echo("happy", said)          # the feeling tags aren't words it said


def test_made_up_words_from_noise_are_dropped():
    from types import SimpleNamespace

    from mochi.audio.stt import made_up

    assert made_up(SimpleNamespace(no_speech_prob=0.8, avg_logprob=-1.1, text="I can do it."))
    assert not made_up(SimpleNamespace(no_speech_prob=0.1, avg_logprob=-0.3, text="Yes!"))
    assert not made_up(SimpleNamespace(no_speech_prob=0.7, avg_logprob=-0.2, text="Salmon."))
