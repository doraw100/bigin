"""Talked over, the robot stops and listens. "Huh?" / "Mochi?" / the same words again: it goes
on with what it was saying. New words: it answers them. Someone clearly turned away (talking
to someone else) does not stop it at all."""

import threading
import time

import numpy as np

from mochi.audio.tts import Speaker
from mochi.llm import FakeChat
from mochi.robot import Robot
from mochi.text_utils import is_filler
from mochi.vision.faces import Camera, Face, head_turn


def test_fillers_calls_and_repeats():
    for heard in ["Huh?", "Are?", "Hmm.", "Mochi?", "Hello?", "Mochi, are you there?", "", "What?"]:
        assert is_filler(heard, "I like red.", ("Mochi",)), heard
    assert is_filler("Mochi, I like red.", "I like red.", ("Mochi",))     # said again
    for heard in ["Wait!", "Stop!", "I like blue.", "Mochi, sing a song!", "What is it?", "A dog!"]:
        assert not is_filler(heard, "I like red.", ("Mochi",)), heard


class SlowVoice:
    """Each sentence takes 0.2 s to say; records what was said (to the end) and what was cut."""

    def __init__(self):
        self.said, self.started = [], []
        self._stop = threading.Event()

    def prepare(self, text):
        return text

    def play(self, text):
        self.started.append(text)
        self._stop.clear()
        if not self._stop.wait(0.2):
            self.said.append(text)

    def stop(self):
        self._stop.set()


def test_interrupt_gives_back_what_was_not_said():
    voice = SlowVoice()
    sp = Speaker(voice)
    for s in ["One.", "Two.", "Three."]:
        sp.say(s)
    time.sleep(0.05)                     # "One." is being said
    unsaid = sp.interrupt()
    assert unsaid == ["One.", "Two.", "Three."]
    assert sp.wait(2)
    assert voice.said == []


class Words:
    def __init__(self, *texts):
        self.texts = list(texts)

    def transcribe(self, audio):
        return self.texts.pop(0)


def make(tmp_path, *texts, replies=("[happy] Okay!",)):
    robot = Robot(tmp_path / "data", llm=FakeChat(list(replies)), model_dir=tmp_path / "models")
    robot.stt = Words(*texts)
    robot.speaker = Speaker(SlowVoice(), on_start=robot._speaking_started, on_done=robot._speaking_done)
    return robot


def talked_over(robot, sentences):
    """The robot is saying `sentences` when someone talks over it."""
    robot.status.last_heard = "I like red."
    for s in sentences:
        robot.speaker.say(s)
    time.sleep(0.05)
    assert robot._barge_in()
    robot.speaker.wait(2)


def test_huh_goes_on_from_the_cut_off_sentence(tmp_path):
    robot = make(tmp_path, "Huh?")
    talked_over(robot, ["[happy] Red is nice.", "[curious] Do you like apples?"])
    robot._on_audio(np.zeros(1600, dtype=np.float32))
    assert robot.speaker.voice.said == ["[happy] Red is nice.", "[curious] Do you like apples?"]
    assert robot.llm.calls == []                     # no new answer was made


def test_new_words_get_a_new_answer(tmp_path):
    robot = make(tmp_path, "I like blue too.", replies=["[happy] Blue is pretty!"])
    talked_over(robot, ["[happy] Red is nice.", "[curious] Do you like apples?"])
    robot._on_audio(np.zeros(1600, dtype=np.float32))
    assert robot.speaker.voice.said == ["[happy] Blue is pretty!"]


def test_a_noise_with_no_words_goes_on_by_itself(tmp_path):
    robot = make(tmp_path)
    talked_over(robot, ["[happy] Red is nice."])
    robot._held_at -= 5                              # a while ago, and nobody is talking
    robot._tick()
    assert robot.speaker.voice.said == ["[happy] Red is nice."]


def test_huh_while_thinking_keeps_the_answer(tmp_path):
    robot = make(tmp_path, "Huh?", replies=["[happy] Okay! [curious] Red or blue?"])

    def think(out):
        robot._speech_started()                      # someone talks while it's thinking
        assert robot._holding
        out("[happy] Okay! [curious] Red or blue?")
        return "Okay! Red or blue?"

    def answer():
        robot._respond(think, None, cancellable=True)

    t = threading.Thread(target=answer)
    t.start()
    time.sleep(0.1)
    assert robot.speaker.voice.started == []        # held while their words are heard
    audio = np.zeros(1600, dtype=np.float32)
    robot._utterance(audio)
    t.join(3)
    assert robot.speaker.voice.said == ["[happy] Okay!", "[curious] Red or blue?"]
    robot._on_audio(robot.events.get_nowait()[1])  # the "Huh?" itself gets no answer
    assert robot.llm.calls == []


class FakeEngine:
    def __init__(self, turns):
        self.turns = turns

    def faces(self, frame):
        return [Face((0, 0, 10, 10), np.zeros(128, np.float32), t) for t in self.turns]


def camera(turns):
    cam = Camera(FakeEngine(turns), lambda f: None, lambda ids: None, device=None)
    cam._see(np.zeros((10, 10, 3), np.uint8))
    return cam


def test_head_turn_from_face_points():
    # eyes at x=40 and 60, nose in the middle: face-on. Nose near one eye: turned.
    assert abs(head_turn([40, 50, 60, 50, 50, 60])) < 0.1
    assert head_turn([40, 50, 60, 50, 62, 60]) > 0.45


def test_looking_away_only_when_every_face_is_turned():
    assert camera([0.7]).looking_away()
    assert not camera([0.7, 0.1]).looking_away()     # someone is facing the robot
    assert not camera([]).looking_away()             # nobody in view: not clear
    cam = camera([0.7])
    cam.facing_at -= 5
    assert not cam.looking_away()                    # old picture: not clear


def test_talking_to_someone_else_does_not_stop_the_robot(tmp_path):
    robot = make(tmp_path)
    robot.camera = camera([-0.8])
    robot.speaker.say("[happy] Red is nice.")
    time.sleep(0.05)
    assert robot._barge_in() is False
    robot.speaker.wait(2)
    assert robot.speaker.voice.said == ["[happy] Red is nice."]

    robot.camera = camera([0.0])                     # facing the robot: it stops as before
    robot.speaker.say("[happy] Red is nice.")
    time.sleep(0.05)
    assert robot._barge_in() is True


def test_words_for_someone_else_get_no_voice(tmp_path):
    """"Say hello to Mochi!" (a parent to the child): Mochi stays quiet and waits for the child."""
    robot = make(tmp_path, "This is Mochi! Try talking to it.", replies=["[listen]"])
    robot._on_audio(np.zeros(1600, dtype=np.float32))
    robot.speaker.wait(2)
    assert robot.speaker.voice.started == []
    # It waits as after a question: if the child stays quiet, it gently helps once.
    assert robot.conversation.seconds_since_robot_question() is not None


def test_too_quiet_sounds_are_not_listened_to(tmp_path):
    robot = make(tmp_path, "Banana!", replies=["[happy] Yes!"])
    robot.voice_floor = 0.1
    robot._on_audio(np.full(16000, 0.05, dtype=np.float32))
    assert robot.stt.texts == ["Banana!"]            # not even sent to the ears
    assert robot.llm.calls == []
    robot._on_audio(np.full(16000, 0.3, dtype=np.float32))
    assert robot.llm.calls                           # a normal voice is answered


def test_hint_sentence_heard_back_is_dropped():
    from mochi.audio.stt import repeats_hint

    assert repeats_hint("A child talking to a friendly robot named Mochi.")
    assert not repeats_hint("Mochi is a friendly robot!")
    assert not repeats_hint("I like red apples.")
