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
