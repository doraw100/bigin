"""Cloud voice: Azure Speech text-to-speech (e.g. en-US-AnaNeural, a child's voice).

The key and region are read from the AZURE_SPEECH_KEY / AZURE_SPEECH_REGION environment
variables (never stored in files). With a free (F0) Speech resource, 500,000 characters a
month cost nothing; past that Azure refuses and the offline voice speaks instead.

Audio comes back as raw 16-bit PCM at 24 kHz and goes through the same pipeline as Kokoro:
the same feeling-based intonation (`shape_pitch`), the same caches (reactions made at
start-up, sentences kept on disk), quick stop on barge-in.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable
from xml.sax.saxutils import escape

import numpy as np

from .tts import KokoroVoice, Style, shape_pitch, silence_edges, stronger, style_for, time_stretch

log = logging.getLogger(__name__)

API_URL = "https://{region}.tts.speech.microsoft.com/cognitiveservices/v1"
DEFAULT_VOICE = "en-US-AnaNeural"
MIN_RATE, MAX_RATE = 0.5, 2.0  # what SSML prosody rate accepts


class AzureVoice(KokoroVoice):
    """Same playback and caching as KokoroVoice; only where the audio comes from differs."""

    def __init__(self, voice: str = DEFAULT_VOICE, rate: float = 0.9, pitch: float = 1.0,
                 fallback: KokoroVoice | None = None, api_key: str | None = None,
                 region: str | None = None, expressive: bool = True, client=None) -> None:
        import threading

        self.voice = voice
        self.rate, self.pitch = rate, pitch
        self.expressive = expressive
        self.fallback = fallback
        self.on_usage: Callable[[str, int, float], None] | None = None  # (voice, chars, usd)
        self._key = api_key or os.environ.get("AZURE_SPEECH_KEY", "")
        self._region = (region or os.environ.get("AZURE_SPEECH_REGION", "")).strip().lower()
        self._client = client
        self.engine = None
        self._stream = None
        self._stop = threading.Event()

    @staticmethod
    def configured() -> bool:
        return bool(os.environ.get("AZURE_SPEECH_KEY") and os.environ.get("AZURE_SPEECH_REGION"))

    def _http(self):
        if self._client is None:
            import httpx2

            # One kept-alive connection: no TLS handshake on every sentence.
            self._client = httpx2.Client(timeout=httpx2.Timeout(10.0, connect=3.0))
        return self._client

    # A wrong key or region won't fix itself: after that, don't ask Azure again until restart
    # (every failed try would make the reply later).
    _refused = False

    def synthesize(self, text: str):
        if self._refused and self.fallback is not None:
            self.fallback.rate = self.rate
            return self.fallback.synthesize(text)
        try:
            return super().synthesize(text)  # cached; a failure is never cached
        except Exception as e:  # noqa: BLE001 - network, quota or key trouble: don't go silent
            if self.fallback is None:
                raise
            if str(e).startswith(("Azure 401", "Azure 403")):
                self._refused = True
                log.warning("Azure のキーか地域が違うため、今回はパソコンの声で話します（%s）。"
                            "set-azure-speech-key.cmd で登録し直してください。", str(e)[:12])
            else:
                log.warning("Azure の声が使えないため、パソコンの声で話します: %s", e)
            self.fallback.rate = self.rate
            return self.fallback.synthesize(text)

    def ssml(self, text: str, rate: float) -> str:
        percent = round((min(max(rate, MIN_RATE), MAX_RATE) - 1.0) * 100)
        lang = "-".join(self.voice.split("-")[:2]) or "en-US"
        return (f"<speak version='1.0' xmlns='http://www.w3.org/2001/10/synthesis' xml:lang='{lang}'>"
                f"<voice name='{self.voice}'><prosody rate='{percent:+d}%'>{escape(text)}</prosody>"
                f"</voice></speak>")

    def sing_word(self, word: str, hz: float) -> np.ndarray:
        """One word of a song, said at this pitch (Azure keeps the voice natural when the pitch
        changes, unlike shifting the sound afterwards). A single capital letter is said as a letter."""
        lang = "-".join(self.voice.split("-")[:2]) or "en-US"
        inner = (f"<say-as interpret-as='characters'>{escape(word)}</say-as>"
                 if len(word) == 1 and word.isupper() and word != "I" else escape(word))
        ssml = (f"<speak version='1.0' xmlns='http://www.w3.org/2001/10/synthesis' xml:lang='{lang}'>"
                f"<voice name='{self.voice}'><prosody pitch='{hz:.0f}Hz' rate='-10%'>{inner}</prosody>"
                f"</voice></speak>")
        r = self._http().post(API_URL.format(region=self._region), content=ssml.encode("utf-8"),
                              headers={"Ocp-Apim-Subscription-Key": self._key,
                                       "Content-Type": "application/ssml+xml",
                                       "X-Microsoft-OutputFormat": "raw-24khz-16bit-mono-pcm",
                                       "User-Agent": "mochi-robot"})
        if r.status_code != 200:
            raise RuntimeError(f"Azure {r.status_code}: {r.text[:200]}")
        if self.on_usage:
            self.on_usage(self.voice, len(word), 0.0)
        pcm = r.content
        audio = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype="<i2").astype(np.float32) / 32768.0
        return silence_edges(audio, self.SAMPLE_RATE)

    def _synthesize(self, text: str):
        from ..text_utils import split_feeling

        from .tts import fix_pronunciation

        feeling, text = split_feeling(text)
        if not text:
            return np.zeros(0, dtype=np.float32)
        style = style_for(text, feeling) if self.expressive else Style()
        style = stronger(style, getattr(self, "intonation", 1.0))
        rate = self.rate * style.speed
        spoken = fix_pronunciation(text)
        r = self._http().post(API_URL.format(region=self._region), content=self.ssml(spoken, rate).encode("utf-8"),
                              headers={"Ocp-Apim-Subscription-Key": self._key,
                                       "Content-Type": "application/ssml+xml",
                                       "X-Microsoft-OutputFormat": "raw-24khz-16bit-mono-pcm",
                                       "User-Agent": "mochi-robot"})
        if r.status_code != 200:
            raise RuntimeError(f"Azure {r.status_code}: {r.text[:200]}")
        if self.on_usage:
            self.on_usage(self.voice, len(spoken), 0.0)  # free tier (F0): counted, not charged
        pcm = r.content
        audio = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype="<i2").astype(np.float32) / 32768.0
        # The speed is already right (SSML). Intonation the same way as Kokoro, then keep the length.
        length = len(audio)
        audio = shape_pitch(audio, self.pitch, style, question=text.rstrip().endswith("?"),
                            sample_rate=self.SAMPLE_RATE)
        if len(audio) and abs(length / len(audio) - 1.0) > 0.01:
            audio = time_stretch(audio, length / len(audio), self.SAMPLE_RATE)
        if style.gain != 1.0 and len(audio):
            peak = float(np.max(np.abs(audio)))
            audio = audio * (min(style.gain, 0.95 / peak) if peak > 0 else 1.0)
        return silence_edges(audio, self.SAMPLE_RATE)
