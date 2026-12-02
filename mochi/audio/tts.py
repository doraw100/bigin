"""Speech output. Sentences are queued and spoken one by one so the robot starts
talking before the whole reply is ready, and can be stopped instantly (barge-in)."""

from __future__ import annotations

import logging
import queue
import threading
from collections.abc import Callable

log = logging.getLogger(__name__)


class Voice:
    """Base class: implement `_say(text)`; `stop()` should interrupt it if possible."""

    def _say(self, text: str) -> None:  # pragma: no cover - interface
        raise NotImplementedError

    def stop(self) -> None:
        pass


class ConsoleVoice(Voice):
    def __init__(self, robot_name: str = "Mochi") -> None:
        self.robot_name = robot_name

    def _say(self, text: str) -> None:
        print(f"{self.robot_name}: {text}", flush=True)


class Pyttsx3Voice(Voice):
    """Offline voice for macOS/Linux. Fine for testing; switch to a
    natural-sounding cloud voice for the real robot.

    The engine is created lazily in the thread that speaks (the Speaker thread):
    speech engines are not safe to create in one thread and use from another."""

    def __init__(self, rate: float = 0.9) -> None:
        self.rate = rate
        self.engine = None

    def _say(self, text: str) -> None:
        if self.engine is None:
            import pyttsx3

            self.engine = pyttsx3.init()
            self.engine.setProperty("rate", int(self.engine.getProperty("rate") * self.rate))
        self.engine.say(text)
        self.engine.runAndWait()

    def stop(self) -> None:
        if self.engine is not None:
            self.engine.stop()


class WindowsVoice(Voice):
    """Windows built-in voice (SAPI) used directly.

    pyttsx3 on Windows hangs when its engine is created on the main thread and used from
    the Speaker thread; after that the robot thinks it is still talking and stops listening.
    Here the voice object lives only in the Speaker thread, speaks asynchronously, and
    `stop()` (called from the mic thread on barge-in) just sets a flag that `_say` checks."""

    _ASYNC, _PURGE = 1, 2  # SpeechVoiceSpeakFlags

    def __init__(self, rate: float = 0.9) -> None:
        self.rate = rate
        self.sapi = None
        self._stop = threading.Event()

    def _voice(self):
        if self.sapi is None:
            import comtypes
            import comtypes.client

            comtypes.CoInitialize()
            self.sapi = comtypes.client.CreateObject("SAPI.SpVoice")
            self._pick_english_voice()
            # SAPI rate is -10..10 (0 = normal); 0.9x speed is roughly -1.
            self.sapi.Rate = max(-10, min(10, round((self.rate - 1.0) * 10)))
        return self.sapi

    def _pick_english_voice(self) -> None:
        """The robot only speaks English, but on Japanese Windows the default voice is
        Japanese and reads English like katakana. Prefer an English voice (e.g. Zira)."""
        for lang in ("409", "809", "c09", "1009"):  # en-US, en-GB, en-AU, en-CA
            try:
                voices = self.sapi.GetVoices(f"Language={lang}")
                if voices.Count:
                    self.sapi.Voice = voices.Item(0)
                    return
            except Exception:  # noqa: BLE001 - keep the default voice if SAPI refuses
                log.debug("could not select voice for language %s", lang, exc_info=True)
        log.warning("英語の声が見つかりません。Windows の設定で英語の音声を追加してください")

    def _say(self, text: str) -> None:
        voice = self._voice()
        self._stop.clear()
        voice.Speak(text, self._ASYNC)
        while not voice.WaitUntilDone(50):
            if self._stop.is_set():
                voice.Speak("", self._ASYNC | self._PURGE)
                voice.WaitUntilDone(500)
                break

    def stop(self) -> None:
        self._stop.set()


def raise_pitch(audio, factor: float):
    """Raise pitch (and the voice's apparent size) by `factor` by resampling.

    This also makes speech `factor` times faster, so generate it `factor` times slower first.
    About 1.2 turns an adult voice into a child-like one; much more sounds like a chipmunk."""
    import numpy as np

    if factor == 1.0 or len(audio) < 2:
        return audio
    n = int(len(audio) / factor)
    return np.interp(np.arange(n) * factor, np.arange(len(audio)), audio).astype(np.float32)


# Words the English voice reads wrongly, spelled the way they should sound.
# "Mochi" is otherwise read like "Mah-chai"; "Mohchee" gives "Moh-chee" (close to Japanese もち).
PRONUNCIATIONS = {
    "Mochi": "Mohchee",
}


def fix_pronunciation(text: str) -> str:
    import re

    for word, spoken in PRONUNCIATIONS.items():
        text = re.sub(rf"\b{re.escape(word)}\b", spoken, text, flags=re.IGNORECASE)
    return text


KOKORO_MODEL = "kokoro-v1.0.int8.onnx"
KOKORO_VOICES = "voices-v1.0.bin"


class KokoroVoice(Voice):
    """Natural offline voice (Kokoro, via kokoro-onnx). Free and nothing leaves the robot.

    Model files go in the models folder (`python scripts/download_models.py --voice`).
    Each sentence is generated, then played; `stop()` cuts playback short (barge-in).
    Like the other voices, the engine is created in the Speaker thread on first use."""

    def __init__(self, model_dir, voice: str = "af_heart", rate: float = 0.9, pitch: float = 1.0) -> None:
        from pathlib import Path

        self.model = Path(model_dir) / KOKORO_MODEL
        self.voices = Path(model_dir) / KOKORO_VOICES
        self.voice, self.rate, self.pitch = voice, rate, pitch
        self.engine = None
        self._stop = threading.Event()

    SAMPLE_RATE = 24000

    def synthesize(self, text: str):
        """Make the sentence's audio (float32, 24 kHz) without playing it."""
        if self.engine is None:
            from kokoro_onnx import Kokoro

            self.engine = Kokoro(str(self.model), str(self.voices))
        lang = "en-gb" if self.voice.startswith("b") else "en-us"
        # Raising the pitch speeds speech up, so generate it slower to keep `rate`.
        audio, sr = self.engine.create(fix_pronunciation(text), voice=self.voice, speed=self.rate / self.pitch, lang=lang)
        assert sr == self.SAMPLE_RATE
        return raise_pitch(audio, self.pitch)

    @classmethod
    def available(cls, model_dir) -> bool:
        from importlib.util import find_spec
        from pathlib import Path

        return (find_spec("kokoro_onnx") is not None and (Path(model_dir) / KOKORO_MODEL).exists()
                and (Path(model_dir) / KOKORO_VOICES).exists())

    def _say(self, text: str) -> None:
        import time

        import sounddevice as sd

        self._stop.clear()
        audio = self.synthesize(text)
        sample_rate = self.SAMPLE_RATE
        if self._stop.is_set() or len(audio) == 0:
            return
        sd.play(audio, sample_rate)
        end = time.monotonic() + len(audio) / sample_rate + 0.1
        while time.monotonic() < end:
            if self._stop.is_set():
                sd.stop()
                return
            time.sleep(0.03)
        sd.wait()

    def stop(self) -> None:
        self._stop.set()


def default_voice(rate: float = 0.9, model_dir="models", voice: str = "af_heart",
                  pitch: float = 1.0) -> Voice:
    """The robot's offline voice for this computer: Kokoro if installed, else the system voice."""
    import sys

    if KokoroVoice.available(model_dir):
        return KokoroVoice(model_dir, voice, rate, pitch)
    log.warning("Kokoro の声が入っていないため、パソコンの声で話します")
    return WindowsVoice(rate) if sys.platform == "win32" else Pyttsx3Voice(rate)


class Speaker:
    """Speaks queued sentences in a background thread."""

    def __init__(self, voice: Voice, on_start: Callable[[], None] | None = None,
                 on_done: Callable[[], None] | None = None) -> None:
        self.voice = voice
        self.on_start, self.on_done = on_start, on_done
        self._q: queue.Queue[str | None] = queue.Queue()
        self._idle = threading.Event()
        self._idle.set()
        threading.Thread(target=self._run, name="speaker", daemon=True).start()

    def say(self, sentence: str) -> None:
        self._idle.clear()
        self._q.put(sentence)

    def interrupt(self) -> None:
        """Child started talking: drop everything queued and stop speaking."""
        try:
            while True:
                self._q.get_nowait()
        except queue.Empty:
            pass
        self.voice.stop()

    def wait(self, timeout: float | None = None) -> bool:
        self._q.put(None)  # marker: becomes idle once everything before it is spoken
        return self._idle.wait(timeout)

    def _run(self) -> None:
        while True:
            item = self._q.get()
            if item is None:
                if self._q.empty():
                    self._idle.set()
                    if self.on_done:
                        self.on_done()
                continue
            if self.on_start:
                self.on_start()
            try:
                self.voice._say(item)
            except Exception:
                log.exception("speech failed")
