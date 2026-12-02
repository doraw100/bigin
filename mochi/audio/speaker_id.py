"""Who is speaking, from the voice alone (works while the robot is hugged and sees nothing)."""

from __future__ import annotations

import numpy as np


class VoiceID:
    def __init__(self) -> None:
        from resemblyzer import VoiceEncoder

        self.encoder = VoiceEncoder("cpu")

    def embed(self, audio: np.ndarray, sample_rate: int = 16000) -> np.ndarray | None:
        from resemblyzer import preprocess_wav

        if len(audio) < sample_rate:  # under 1 s is too short to tell voices apart
            return None
        wav = preprocess_wav(audio.astype(np.float32), source_sr=sample_rate)
        if len(wav) < sample_rate // 2:
            return None
        return self.encoder.embed_utterance(wav)
