"""Mochi sings nursery rhymes in its own voice."""

import numpy as np
import pytest

from mochi.audio.singing import ANIMALS, BPM, SING_TAG, SONGS, Singer, clean_name, pitch_track, song_notes
from mochi.audio.tts import SongSound, Speaker
from mochi.llm import FakeChat
from mochi.robot import Robot, SongRequest


@pytest.mark.parametrize("key", list(SONGS))
def test_every_song_has_a_note_for_every_syllable(key):
    for arg in ([None] if key not in ("farm", "birthday") else (list(ANIMALS) if key == "farm" else ["Ken"])):
        assert song_notes(key, arg)  # raises if syllables and notes don't match


def test_names_and_animals_are_filled_in():
    words = [n.word for n in song_notes("birthday", "Ken")]
    assert "Ken" in words and "friend" not in words
    words = [n.word for n in song_notes("farm", "duck")]
    assert "duck" in words and "quack" in words and "moo" not in words
    assert clean_name("<script>") == "Script" and clean_name("") == "friend"


class ToneVoice:
    """Says every word as a 0.3 s hum at 250 Hz."""
    rate, pitch, voice = 1.0, 1.0, "tone"

    def synthesize(self, text):
        t = np.arange(int(0.3 * 24000)) / 24000
        return (0.3 * np.sin(2 * np.pi * 250 * t)).astype(np.float32)


def test_song_follows_the_melody_and_rhythm(tmp_path):
    singer = Singer(ToneVoice(), tmp_path)
    song = singer.render("mary")
    notes = song_notes("mary")
    beat = 60 / BPM
    assert len(song) / 24000 == pytest.approx(sum(n.beats for n in notes) * beat + 0.3, abs=0.05)
    # The first three notes go down (E, D, C): so must the sung pitch.
    pos, heard = 0, []
    for n in notes[:3]:
        seg = song[pos: pos + int(n.beats * beat * 24000)]
        pos += len(seg)
        heard.append(float(np.median(pitch_track(seg[len(seg) // 4: len(seg) * 3 // 4]))))
    assert heard[0] > heard[1] > heard[2]
    assert 12 * np.log2(heard[0] / heard[2]) == pytest.approx(4, abs=0.7)  # E -> C is 4 semitones
    assert list(tmp_path.glob("song-mary-*.npy"))                         # kept for next time


def test_sing_tag():
    m = SING_TAG.search("[excited] Yay! [sing:farm:duck] [curious] Fun?")
    assert m.group(1) == "farm" and m.group(2) == "duck"


@pytest.fixture
def robot(tmp_path):
    r = Robot(tmp_path / "data", llm=FakeChat(), model_dir=tmp_path / "models")
    r.singer = Singer(ToneVoice(), tmp_path)
    said = []
    r.speaker.say = said.append
    r.said = said
    return r


def test_tag_becomes_the_song_between_sentences(robot):
    robot._say_or_sing("[sing:twinkle] [curious] Did you like it?")
    assert isinstance(robot.said[0], SongRequest) and robot.said[0].key == "twinkle"
    assert robot.said[1] == "[curious] Did you like it?"


def test_unknown_song_is_not_read_aloud(robot):
    robot._say_or_sing("[sing:frozen] [happy] Okay!")
    assert robot.said == ["[happy] Okay!"]


def test_singing_along_does_not_stop_the_song(robot):
    robot.speaker.singing = True
    assert robot._barge_in() is False


def test_speaker_plays_a_song():
    played = []

    class V:
        def prepare(self, text):
            return np.ones(10, np.float32)

        def play(self, audio):
            played.append(len(audio))

        def stop(self):
            pass

    sp = Speaker(V())
    sp.say(type("Song", (), {"render": lambda self: np.ones(500, np.float32)})())
    sp.wait(5)
    assert played == [500]
    assert SongSound(np.ones(3)).__len__() == 3
