from mochi.audio.tts import fix_pronunciation, raise_pitch

import numpy as np


def test_mochi_is_respelled_so_the_voice_says_moh_chee():
    assert fix_pronunciation("Hi! I'm Mochi.") == "Hi! I'm Mohchee."
    assert fix_pronunciation("MOCHI loves mochi!") == "Mohchee loves Mohchee!"


def test_other_words_are_left_alone():
    assert fix_pronunciation("Mochiko ate a mochila.") == "Mochiko ate a mochila."


def test_raise_pitch_shortens_audio_by_factor():
    audio = np.zeros(24000, dtype=np.float32)
    assert len(raise_pitch(audio, 1.25)) == 19200
    assert raise_pitch(audio, 1.0) is audio


# -- Speaker: prepare the next sentence while playing, and barge-in -----------
import threading
import time

from mochi.audio.tts import Speaker, Voice, time_stretch


class SlowVoice(Voice):
    def __init__(self):
        self.prepared, self.played = [], []
        self.stopped = threading.Event()

    def prepare(self, text):
        time.sleep(0.2)  # like generating audio
        self.prepared.append((text, time.monotonic()))
        return text

    def play(self, text):
        self.stopped.clear()
        end = time.monotonic() + 0.3
        while time.monotonic() < end and not self.stopped.is_set():
            time.sleep(0.01)
        self.played.append(text)

    def stop(self):
        self.stopped.set()


def test_next_sentence_is_prepared_while_current_one_plays():
    voice = SlowVoice()
    sp = Speaker(voice)
    start = time.monotonic()
    sp.say("One."); sp.say("Two."); sp.say("Three.")
    assert sp.wait(timeout=5)
    assert voice.played == ["One.", "Two.", "Three."]
    # one-by-one would take 3 * (0.2 + 0.3) = 1.5 s
    assert time.monotonic() - start < 1.3


def test_barge_in_during_wait_does_not_hang():
    voice = SlowVoice()
    sp = Speaker(voice)
    sp.say("A long sentence."); sp.say("Another one.")
    done = []
    t = threading.Thread(target=lambda: done.append(sp.wait(timeout=5)))
    t.start()
    time.sleep(0.3)
    sp.interrupt()
    t.join(2)
    assert done == [True]
    assert "Another one." not in voice.played


def test_time_stretch_keeps_pitch_and_changes_length():
    sr = 24000
    tone = np.sin(2 * np.pi * 220 * np.arange(sr) / sr).astype(np.float32)
    out = time_stretch(tone, 1.4, sr)
    assert abs(len(out) - int(1.4 * sr)) <= 1
    spectrum = np.abs(np.fft.rfft(out[sr // 4: sr // 4 + 8192]))
    peak_hz = np.argmax(spectrum) * sr / 8192
    assert abs(peak_hz - 220) < 10


# -- feelings ----------------------------------------------------------------
from mochi.audio.tts import Style, glide_pitch, style_for


def test_style_follows_the_feeling_of_the_sentence():
    wow = style_for("Wow!")
    assert wow.pitch_end > wow.pitch_start and wow.speed == 1  # big rise, same speed as the rest
    excited = style_for("I love dinosaurs!")
    assert excited.pitch_end > 1 and excited.gain > 1
    sad = style_for("Oh no, that's sad.")
    assert sad.pitch_end < 1 and sad.speed < 1
    assert style_for("Do you like cats?").pitch_end > 1
    assert style_for("I like cats.") == Style()


def test_glide_pitch_length_follows_average_factor():
    audio = np.zeros(24000, dtype=np.float32)
    assert abs(len(glide_pitch(audio, 1.0, 1.5)) - 24000 / 1.25) < 50


# -- feeling tags from Claude ----------------------------------------------------
from mochi.text_utils import split_feeling, strip_feelings


def test_feeling_tag_is_used_by_the_voice_but_never_spoken():
    assert split_feeling("[surprised] Wow!") == ("surprised", "Wow!")
    assert split_feeling("What is it?") == (None, "What is it?")
    assert split_feeling("[shouting] Hi!") == (None, "Hi!")  # unknown tag: dropped, not read aloud
    assert strip_feelings("[happy] Yay! [curious] What color is it?") == "Yay! What color is it?"


def test_tagged_feeling_wins_over_guessing():
    assert style_for("I see.", "sad").pitch_end < 1
    wow = style_for("Wow!", "surprised")
    assert wow.shape == "arch" and wow.lift >= 0.2 and wow.pitch_end > 1.0  # big "Wo-o-ow!" curve
    assert style_for("A dog.", "calm").lift == 0


def test_intonation_shapes():
    import numpy as np

    from mochi.audio.tts import shape_pitch

    audio = np.sin(np.arange(24000) * 0.05).astype(np.float32)
    plain = shape_pitch(audio, 1.0, Style())
    assert len(plain) == len(audio)
    # Arch: the middle is sung higher (read faster) than the ends -> shorter overall.
    arch = shape_pitch(audio, 1.0, Style(shape="arch", lift=0.3))
    assert len(arch) < len(audio) * 0.9
    # A question rises only at the end: the first half is untouched.
    asked = shape_pitch(audio, 1.0, Style(), question=True)
    assert np.allclose(asked[:10000], audio[:10000], atol=1e-4)
    assert len(asked) < len(audio)


def test_lone_tag_is_skipped_not_spoken():
    class Echo(Voice):
        def __init__(self):
            self.said = []

        def play(self, text):
            self.said.append(text)

    voice = Echo()
    sp = Speaker(voice)
    sp.say("[happy]"); sp.say("[happy] Yay!")
    assert sp.wait(timeout=2)
    assert voice.said == ["Yay!"]


def test_short_phrases_are_made_once(tmp_path):
    import numpy as np

    from mochi.audio.tts import KokoroVoice

    v = KokoroVoice(tmp_path, rate=0.7)
    made = []
    v._synthesize = lambda text: made.append(text) or np.ones(5, dtype=np.float32)
    v.synthesize("[surprised] Wow!")
    v.synthesize("[surprised] Wow!")
    v.synthesize("[happy] That is a really big red fire truck!")
    v.synthesize("[happy] That is a really big red fire truck!")
    assert made.count("[surprised] Wow!") == 1          # kept
    assert made.count("[happy] That is a really big red fire truck!") == 2  # long: not kept
    v.rate = 0.6
    v.synthesize("[surprised] Wow!")
    assert made.count("[surprised] Wow!") == 2          # new speed: made again


def test_every_ready_made_reaction_is_in_the_prompt():
    from mochi.persona import REACTIONS, build_system_prompt
    from mochi.settings import Settings

    prompt = build_system_prompt(Settings())
    assert all(f'"{r}"' in prompt for r in REACTIONS)


def test_made_voices_are_kept_on_disk(tmp_path):
    import numpy as np

    from mochi.audio.tts import KokoroVoice

    made = []

    def fresh():
        v = KokoroVoice(tmp_path, rate=0.7)
        v.cache_dir = tmp_path / "cache"
        v._synthesize = lambda text: made.append(text) or np.full(100, 0.5, dtype=np.float32)
        return v

    long_line = "[happy] That is a really big red fire truck!"
    fresh().synthesize(long_line)
    audio = fresh().synthesize(long_line)        # "after a restart": read from disk
    assert made == [long_line]
    assert abs(float(audio[0]) - 0.5) < 1e-3


def test_short_words_keep_the_normal_speed():
    from mochi.persona import REACTIONS
    from mochi.text_utils import split_feeling

    for phrase in REACTIONS:
        feeling, text = split_feeling(phrase)
        assert style_for(text, feeling).speed == 1.0, phrase
    assert style_for("Wow!", "surprised").lift > 0          # the feeling stays in the intonation
