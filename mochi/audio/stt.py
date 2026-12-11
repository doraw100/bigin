"""Speech recognition. Default: faster-whisper running on the robot (free, private).

A multilingual model is used because children mix Japanese and English.
A cloud recognizer can be plugged in later by implementing `transcribe`.
"""

from __future__ import annotations

from typing import Protocol

import numpy as np


class SpeechToText(Protocol):
    """The robot's "ears". Any recognizer (local or cloud) just needs this one method."""

    def transcribe(self, audio: np.ndarray) -> str: ...


class WhisperSTT:
    """language="en" (default): always hear English. It is about twice as fast (no language
    detection) and never turns English with a Japanese accent into Japanese text.
    Use an English-only model such as "base.en" with it. language=None detects the language."""

    def __init__(self, model_size: str = "small", device: str = "cpu", compute_type: str = "int8",
                 language: str | None = "en") -> None:
        from faster_whisper import WhisperModel

        import os

        # Half the cores (up to 8): a little faster than the default on a many-core PC.
        threads = min(8, max(1, (os.cpu_count() or 4) // 2))
        self.model = WhisperModel(model_size, device=device, compute_type=compute_type, cpu_threads=threads)
        self.language = language
        # What the robot just said. A child's answer usually reuses its words ("Is Pochi big or
        # small?" -> "Small!"), so giving it as a hint cuts mishearing a lot.
        self.context = ""
        # Words this family uses (names, pets, favorite things): heard correctly more often.
        self.hotwords = ""

    def warm_up(self) -> None:
        """Run both parts once now (the voice finder and Whisper itself): the first real
        sentence was ~3 s slow otherwise. Silence alone skips Whisper (nothing to hear)."""
        quiet = np.zeros(16000, dtype=np.float32)
        list(self.model.transcribe(quiet, language=self.language or "en", beam_size=1, vad_filter=False,
                                   without_timestamps=True)[0])
        self.transcribe(quiet)

    def transcribe(self, audio: np.ndarray) -> str:
        prompt = ("A child talking to a friendly robot named Mochi in English." if self.language == "en"
                  else "A child talking to a friendly robot named Mochi, in English or Japanese.")
        if self.context:
            prompt += f" Mochi: {self.context[-200:]} Child:"
        segments, _info = self.model.transcribe(
            audio, language=self.language, beam_size=1,
            # Cut out the parts without a voice first (noise, a door, the robot's echo tail):
            # given only noise, Whisper tends to "hear" a made-up sentence.
            vad_filter=True, vad_parameters={"min_silence_duration_ms": 300, "speech_pad_ms": 200},
            without_timestamps=True, condition_on_previous_text=False,  # faster, fine for short turns
            initial_prompt=prompt, hotwords=self.hotwords or None,
        )
        return " ".join(s.text.strip() for s in segments
                        if not made_up(s) and not repeats_hint(s.text)).strip()


HINT_WORDS = ("a child talking to a friendly robot named mochi in english or japanese "
              "i'm talking to")


def repeats_hint(text: str) -> bool:
    """Speech Whisper can't make out (Japanese said to someone else, mumbling) sometimes comes
    back as the hint sentence itself: "A child talking to a friendly robot named Mochi." """
    import re

    words = re.findall(r"[a-z']+", text.lower())
    hint = set(HINT_WORDS.split())
    return len(words) >= 4 and sum(w in hint for w in words) / len(words) >= 0.8         and "child" in words and "robot" in words


def made_up(segment) -> bool:
    """Whisper's own sign that a piece is probably not real speech: it thinks there was no
    voice, and it isn't sure of the words either."""
    return (getattr(segment, "no_speech_prob", 0.0) > 0.6
            and getattr(segment, "avg_logprob", 0.0) < -0.8)
