"""Cloud voice: ElevenLabs text-to-speech (richer, more emotional than the offline Kokoro voice).

The API key is read from the ELEVENLABS_API_KEY environment variable (never stored in files).
Audio comes back as raw 16-bit PCM at 24 kHz, so it plays through the same pipeline as Kokoro:
the next sentence is fetched while the current one plays, and barge-in stops it at once.
If the cloud can't be reached, the sentence is spoken with the offline voice instead.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable

import numpy as np

from .tts import KokoroVoice, Style, glide_pitch, silence_edges, style_for, time_stretch

log = logging.getLogger(__name__)

API_URL = "https://api.elevenlabs.io/v1/text-to-speech/{voice_id}/stream"
DEFAULT_MODEL = "eleven_v4_turbo"  # most emotive real-time model (~100 ms), understands audio tags
# Models that read [excited]-style audio tags; others get the tag removed.
TAG_MODELS = {"eleven_v4_turbo", "eleven_v4", "eleven_v3_conversational", "eleven_v3"}
# Pay-as-you-go price per 1,000 characters (USD), for the monthly budget estimate.
PRICE_PER_1K = {"eleven_v4_turbo": 0.04, "eleven_v3_conversational": 0.04, "eleven_flash_v2_5": 0.04,
                "eleven_flash_v2": 0.04}
API_MIN_SPEED, API_MAX_SPEED = 0.7, 1.2  # what the API's voice_settings.speed accepts


class ElevenLabsVoice(KokoroVoice):
    """Same playback as KokoroVoice (one open 24 kHz stream, quick stop); only the audio
    source differs. `rate` 0.6 is below what the API allows, so the rest is slowed down here."""

    def __init__(self, voice_id: str, model: str = DEFAULT_MODEL, rate: float = 0.9,
                 pitch: float = 1.0, fallback: KokoroVoice | None = None, api_key: str | None = None,
                 tags: bool = True, stability: float = 0.35, client=None) -> None:
        import threading

        self.voice = voice_id
        self.model = model
        self.rate, self.pitch = rate, pitch
        self.expressive = True
        self.tags = tags and model in TAG_MODELS
        self.stability = stability  # lower = more emotional range
        self.fallback = fallback
        self.on_usage: Callable[[str, int, float], None] | None = None  # (model, chars, usd)
        self._key = api_key or os.environ.get("ELEVENLABS_API_KEY", "")
        self._client = client
        self.engine = None
        self._stream = None
        self._stop = threading.Event()

    @staticmethod
    def configured() -> bool:
        return bool(os.environ.get("ELEVENLABS_API_KEY"))

    def _http(self):
        if self._client is None:
            import httpx2

            # One client = one kept-alive connection: saves the TLS handshake on every sentence.
            self._client = httpx2.Client(timeout=httpx2.Timeout(10.0, connect=3.0))
        return self._client

    def synthesize(self, text: str):
        from ..text_utils import split_feeling

        from .tts import fix_pronunciation

        feeling, text = split_feeling(text)
        if not text:
            return np.zeros(0, dtype=np.float32)
        try:
            return self._cloud(feeling, fix_pronunciation(text))
        except Exception as e:  # noqa: BLE001 - network or account trouble: don't go silent
            if self.fallback is None:
                raise
            log.warning("クラウドの声が使えないため、パソコンの声で話します: %s", e)
            self.fallback.rate = self.rate
            return self.fallback.synthesize(f"[{feeling}] {text}" if feeling else text)

    def _cloud(self, feeling: str | None, text: str):
        style = style_for(text, feeling) if not self.tags else Style(speed=style_for(text, feeling).speed)
        rate = self.rate * style.speed
        api_speed = min(max(rate, API_MIN_SPEED), API_MAX_SPEED)
        spoken = f"[{feeling}] {text}" if (self.tags and feeling) else text
        body = {
            "text": spoken,
            "model_id": self.model,
            "voice_settings": {"stability": self.stability, "similarity_boost": 0.75, "style": 0.0,
                               "use_speaker_boost": False, "speed": api_speed},  # boost adds delay
        }
        with self._http().stream("POST", API_URL.format(voice_id=self.voice),
                                 params={"output_format": f"pcm_{self.SAMPLE_RATE}"},
                                 headers={"xi-api-key": self._key}, json=body) as r:
            if r.status_code != 200:
                r.read()
                raise RuntimeError(f"ElevenLabs {r.status_code}: {r.text[:200]}")
            pcm = b"".join(r.iter_bytes())
        if self.on_usage:
            self.on_usage(self.model, len(spoken), len(spoken) / 1000 * PRICE_PER_1K.get(self.model, 0.08))
        audio = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype="<i2").astype(np.float32) / 32768.0
        # Slower than the API allows, and/or a higher pitch: change it here (same as Kokoro).
        pitch_start, pitch_end = self.pitch * style.pitch_start, self.pitch * style.pitch_end
        target_len = len(audio) * api_speed / rate
        if (pitch_start, pitch_end) != (1.0, 1.0):
            audio = glide_pitch(audio, pitch_start, pitch_end)
        if len(audio) and abs(target_len / len(audio) - 1.0) > 0.01:
            audio = time_stretch(audio, target_len / len(audio), self.SAMPLE_RATE)
        if style.gain != 1.0 and len(audio):
            peak = float(np.max(np.abs(audio)))
            audio = audio * (min(style.gain, 0.95 / peak) if peak > 0 else 1.0)
        return silence_edges(audio, self.SAMPLE_RATE)
