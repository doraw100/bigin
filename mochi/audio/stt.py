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
    def __init__(self, model_size: str = "small", device: str = "cpu", compute_type: str = "int8") -> None:
        from faster_whisper import WhisperModel

        self.model = WhisperModel(model_size, device=device, compute_type=compute_type)

    def transcribe(self, audio: np.ndarray) -> str:
        segments, _info = self.model.transcribe(
            audio, beam_size=1, vad_filter=False,
            without_timestamps=True, condition_on_previous_text=False,  # faster, fine for short turns
            initial_prompt="A child talking to a friendly robot, in English or Japanese.",
        )
        return " ".join(s.text.strip() for s in segments).strip()
