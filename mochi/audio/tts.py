"""Speech output. Sentences are queued and spoken one by one so the robot starts
talking before the whole reply is ready, and can be stopped instantly (barge-in)."""

from __future__ import annotations

import logging
import queue
import threading
from collections.abc import Callable
from dataclasses import dataclass

log = logging.getLogger(__name__)


class Voice:
    """Base class: implement `_say(text)`; `stop()` should interrupt it if possible."""

    def _say(self, text: str) -> None:  # pragma: no cover - interface
        raise NotImplementedError

    def prepare(self, text: str):
        """Do slow work (e.g. make the audio) ahead of time. Runs in its own thread.
        This voice can't show feelings, so [feeling] tags are just removed."""
        from ..text_utils import strip_feelings

        return strip_feelings(text)

    def play(self, prepared) -> None:
        """Say what `prepare` returned. Runs in the speaking thread."""
        self._say(prepared)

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


def glide_pitch(audio, start: float, end: float):
    """Like raise_pitch, but the pitch moves from `start` to `end` across the sentence
    (rising = excited/asking, falling = sad). Duration changes by the average factor."""
    import numpy as np

    if (start == 1.0 and end == 1.0) or len(audio) < 2:
        return audio
    if start == end:
        return raise_pitch(audio, start)
    n_est = int(len(audio) / ((start + end) / 2)) + 2
    steps = np.linspace(start, end, n_est)
    positions = np.concatenate([[0.0], np.cumsum(steps[:-1])])
    positions = positions[positions <= len(audio) - 1]
    return np.interp(positions, np.arange(len(audio)), audio).astype(np.float32)


def stronger(style: "Style", k: float) -> "Style":
    """Make the intonation `k` times stronger (1.0 = as designed): bigger rises and falls,
    a wider melody. Speed and loudness stay the same."""
    if k == 1.0:
        return style
    from dataclasses import replace

    return replace(style, pitch_start=1 + (style.pitch_start - 1) * k, pitch_end=1 + (style.pitch_end - 1) * k,
                   lift=style.lift * k, melody=max(0.5, 1 + (style.melody - 1) * k))


def melody_curve(audio, sample_rate: int = 24000):
    """The voice's own pitch movement, per sample, as log(pitch / usual pitch): + higher, - lower.
    Zero where it can't tell (silence, breath). None if librosa isn't installed."""
    try:
        import librosa
    except ImportError:
        return None
    import numpy as np

    hop = 240  # 10 ms
    if len(audio) < 2048 + hop:
        return None
    f0 = librosa.yin(audio, fmin=120, fmax=700, sr=sample_rate, frame_length=2048, hop_length=hop)
    rms = librosa.feature.rms(y=audio, frame_length=2048, hop_length=hop)[0][: len(f0)]
    f0 = f0[: len(rms)]
    voiced = rms > max(0.02, 0.15 * float(np.max(rms)))
    if voiced.sum() < 5:
        return None
    r = np.log(f0 / np.median(f0[voiced]))
    r = np.clip(np.where(voiced, r, 0.0), -0.4, 0.4)
    r = np.convolve(r, np.ones(5) / 5, mode="same")  # smooth: no warbles from tracking errors
    return np.interp(np.arange(len(audio)), np.arange(len(r)) * hop + 1024, r)


def shape_pitch(audio, base: float, style: "Style", question: bool = False, sample_rate: int = 24000):
    """Change the pitch over the sentence: the overall height (`base`), the style's glide and
    intonation shape, and a wider (or flatter) version of the voice's own melody.
    Works like raise_pitch with a factor that changes along the way; duration changes by the
    average factor (time_stretch fixes it afterwards)."""
    import numpy as np

    n = len(audio)
    if n < 2:
        return audio
    t = np.linspace(0.0, 1.0, n)
    factor = base * (style.pitch_start + (style.pitch_end - style.pitch_start) * t)
    lift = style.lift
    if style.shape == "arch":
        factor *= 1.0 + lift * np.sin(np.pi * np.clip(t * 1.15, 0, 1))  # peak a little early
    elif style.shape == "bounce":
        factor *= 1.0 + lift * np.sin(2 * np.pi * 2.0 * t) * np.sin(np.pi * t)
    if style.shape == "rise" or question:
        amount = lift if style.shape == "rise" else max(lift, 0.12)
        factor *= 1.0 + amount * np.clip((t - 0.6) / 0.4, 0, 1) ** 2
    if style.melody != 1.0:
        r = melody_curve(audio, sample_rate)
        if r is not None:
            factor *= np.exp(r * (style.melody - 1.0))
    if np.allclose(factor, 1.0):
        return audio
    # Output sample k reads the input where the running "output time" reaches k.
    out_time = np.concatenate([[0.0], np.cumsum(1.0 / factor[:-1])])
    positions = np.interp(np.arange(int(out_time[-1])), out_time, np.arange(n))
    return np.interp(positions, np.arange(n), audio).astype(np.float32)


@dataclass(frozen=True)
class Style:
    """How to say one sentence: pitch (and its glide), speed and loudness, relative to normal."""
    pitch_start: float = 1.0
    pitch_end: float = 1.0
    speed: float = 1.0
    gain: float = 1.0
    # Intonation: "arch" (up in the middle, like "Wo-o-ow!"), "bounce" (sing-song ups and downs),
    # "rise" (goes up at the end, like a question) or "" (just start -> end). `lift` is how much.
    shape: str = ""
    lift: float = 0.0
    # The voice's own melody (ups and downs between words): 1.0 as is, 1.5 = 50 % wider, <1 flatter.
    melody: float = 1.0


EXCITED_WORDS = ("wow", "whoa", "yay", "hooray", "woohoo", "awesome", "amazing", "cool", "great",
                 "yes", "fantastic", "super")
SAD_WORDS = ("oh no", "aww", "uh-oh", "uh oh", "sorry", "too bad", "sad")
FEELING_STYLES = {
    "happy": Style(1.02, 1.08, gain=1.1, shape="bounce", lift=0.06, melody=1.45),
    "playful": Style(1.05, 1.1, speed=1.05, gain=1.1, shape="bounce", lift=0.09, melody=1.55),
    "gentle": Style(0.97, 0.94, speed=0.92, gain=0.9, shape="arch", lift=0.03, melody=1.1),
    "sad": Style(0.95, 0.86, speed=0.88, gain=0.85, melody=0.8),
    "calm": Style(melody=1.1),
}


def style_for(text: str, feeling: str | None = None) -> Style:
    """How to say a sentence. Claude marks each sentence with a feeling ([excited] Wow!);
    without one, guess from the words and punctuation (the voice model has no emotion control).
    Short words ("Wow!", "Oh no.") are said at the same speed as the sentences around them
    (2026-12-04, the parent's choice): their feeling comes from the intonation only."""
    import re
    from dataclasses import replace

    style = _style_for(text, feeling)
    if len(re.findall(r"[a-z'-]+", text.lower())) <= 2 and style.speed != 1.0:
        style = replace(style, speed=1.0)
    return style


def _style_for(text: str, feeling: str | None = None) -> Style:
    import re

    t = text.lower().strip()
    words = re.findall(r"[a-z'-]+", t)
    if feeling:
        short = len(words) <= 2
        if feeling == "surprised":
            return (Style(1.0, 1.1, speed=0.75, gain=1.25, shape="arch", lift=0.3, melody=1.3) if short
                    else Style(1.03, 1.1, gain=1.15, shape="arch", lift=0.12, melody=1.6))
        if feeling == "excited":
            return (Style(1.0, 1.1, speed=0.8, gain=1.2, shape="arch", lift=0.25, melody=1.3) if short
                    else Style(1.03, 1.1, speed=1.05, gain=1.15, shape="bounce", lift=0.1, melody=1.65))
        if feeling == "curious":
            return Style(0.98, 1.0, shape="rise", lift=0.18, melody=1.35)
        if feeling in FEELING_STYLES:
            return FEELING_STYLES[feeling]
    if any(re.search(rf"\b{re.escape(w)}\b", t) for w in SAD_WORDS):
        return Style(0.95, 0.88, speed=0.88, gain=0.85)          # softer, falling, slower
    excited_word = any(w in EXCITED_WORDS for w in words)
    if t.endswith("!") and excited_word and len(words) <= 2:
        return Style(1.0, 1.25, speed=0.75, gain=1.25)           # "Wow!": drawn out, big rise
    if t.endswith("!") or excited_word:
        return Style(1.02, 1.14, speed=1.05, gain=1.15)          # excited sentence
    if t.endswith("?"):
        return Style(1.0, 1.08)                                  # question: rises at the end
    return Style()


def time_stretch(audio, factor: float, sample_rate: int = 24000):
    """Make speech `factor` times longer without changing its pitch (WSOLA).

    Used for slow speech: asking the voice model itself to talk very slowly makes the
    start of sentences sound breathy/noisy, so it talks at a normal pace and we slow it here."""
    import numpy as np

    if abs(factor - 1.0) < 0.01 or len(audio) < sample_rate // 10:
        return audio
    n = int(0.03 * sample_rate)            # 30 ms frames
    hop_out = n // 2
    hop_in = hop_out / factor
    tol = int(0.01 * sample_rate)          # search ±10 ms for the best-matching frame
    window = np.hanning(n).astype(np.float32)
    x = np.concatenate([np.zeros(tol, np.float32), audio.astype(np.float32), np.zeros(3 * n + tol, np.float32)])
    frames = int(len(audio) / hop_in) + 2  # enough to cover the very end
    out = np.zeros(frames * hop_out + n, np.float32)
    norm = np.zeros_like(out)
    prev = tol  # where the previous frame was taken from (in x)
    for k in range(frames):
        ideal = tol + int(k * hop_in)
        if k == 0:
            pos = ideal
        else:
            # Pick the frame near `ideal` that best continues the previous one.
            natural = x[prev + hop_out: prev + hop_out + n]
            lo, hi = max(ideal - tol, 0), min(ideal + tol, len(x) - n)
            region = x[lo: hi + n]
            corr = np.correlate(region, natural, mode="valid")
            pos = lo + int(np.argmax(corr))
        out[k * hop_out: k * hop_out + n] += x[pos: pos + n] * window
        norm[k * hop_out: k * hop_out + n] += window
        prev = pos
    norm[norm < 1e-3] = 1.0
    return (out / norm)[: int(len(audio) * factor)]


def silence_edges(audio, sample_rate: int = 24000, threshold: float = 0.02):
    """Make the quiet breath/hiss before the voice starts (and after it ends) fully silent.

    Kokoro often puts a faint breathy sound before words that start with a vowel ("I like...");
    after raising the pitch it is heard as noise at the start of a sentence. Timing is kept:
    the noise is replaced by silence, with a 10 ms fade into the voice."""
    import numpy as np

    frame = sample_rate // 100  # 10 ms
    n = len(audio) // frame
    if n < 3:
        return audio
    rms = np.sqrt((audio[: n * frame].reshape(n, frame) ** 2).mean(axis=1))
    loud = np.flatnonzero(rms > threshold)
    if len(loud) == 0:
        return audio
    out = np.asarray(audio, dtype=np.float32).copy()
    start = max(loud[0] - 1, 0) * frame  # keep one frame before the voice, faded in
    end = min((loud[-1] + 2) * frame, len(out))
    out[:start] = 0.0
    out[end:] = 0.0
    fade = min(frame, end - start)
    out[start:start + fade] *= np.linspace(0.0, 1.0, fade, dtype=np.float32)
    return out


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

    def __init__(self, model_dir, voice: str = "af_heart", rate: float = 0.9, pitch: float = 1.0,
                 expressive: bool = True) -> None:
        from pathlib import Path

        self.model = Path(model_dir) / KOKORO_MODEL
        self.voices = Path(model_dir) / KOKORO_VOICES
        self.voice, self.rate, self.pitch = voice, rate, pitch
        self.expressive = expressive  # change pitch/speed/loudness with the sentence's feeling
        self.engine = None
        self._stream = None
        self._stop = threading.Event()

    SAMPLE_RATE = 24000
    MIN_MODEL_SPEED = 0.8

    def synthesize(self, text: str):
        """Make the sentence's audio (float32, 24 kHz) without playing it.
        Short phrases ("[surprised] Wow!") are kept, so saying them again is instant."""
        import threading

        lock = self.__dict__.setdefault("_lock", threading.Lock())
        cache = self.__dict__.setdefault("_cache", {})
        key = (text.strip(), self.voice, self.rate, self.pitch, self.expressive, getattr(self, "intonation", 1.0))
        short = len(text.split()) <= 4
        if short and key in cache:
            return cache[key]
        audio = self._from_disk(key)
        if audio is None:
            with lock:  # the model and espeak are used by one thread at a time
                audio = self._synthesize(text)
            self._to_disk(key, audio)
        if short:
            if len(cache) > 300:
                cache.clear()
            cache[key] = audio
        return audio

    # Sentences already made are kept on disk (`cache_dir`), so they are instant next time,
    # even after a restart. Changing the voice code makes them again (the key includes it).
    cache_dir = None
    MAX_DISK_CACHE = 800  # about 100 MB

    def _disk_path(self, key):
        import hashlib
        from pathlib import Path

        if not self.cache_dir:
            return None
        import inspect

        code = Path(__file__).read_bytes()
        own = Path(inspect.getfile(type(self)))
        if own.resolve() != Path(__file__).resolve():
            code += own.read_bytes()  # e.g. the Azure voice: its code changes make them again too
        digest = hashlib.sha1(repr(key).encode("utf-8") + code).hexdigest()[:24]
        return Path(self.cache_dir) / f"{digest}.npy"

    def _from_disk(self, key):
        import numpy as np

        path = self._disk_path(key)
        if path is None or not path.exists():
            return None
        try:
            path.touch()  # recently used: keep it when the cache is trimmed
            return np.load(path).astype(np.float32) / 32767.0
        except Exception:  # noqa: BLE001 - a broken file: just make it again
            return None

    def _to_disk(self, key, audio) -> None:
        import numpy as np

        path = self._disk_path(key)
        if path is None or len(audio) == 0:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            np.save(path, (np.clip(audio, -1, 1) * 32767).astype(np.int16))
            files = sorted(path.parent.glob("*.npy"), key=lambda f: f.stat().st_mtime)
            for old in files[: max(0, len(files) - self.MAX_DISK_CACHE)]:
                old.unlink(missing_ok=True)
        except OSError:
            log.warning("could not keep the voice on disk", exc_info=True)

    def prepare_phrases(self, phrases) -> None:
        """Make these short phrases now, in the background, so they play instantly later."""
        import threading

        def work() -> None:
            for phrase in phrases:
                try:
                    self.synthesize(phrase)
                except Exception:  # noqa: BLE001 - only a speed-up
                    log.exception("could not prepare %r", phrase)
        threading.Thread(target=work, name="voice-phrases", daemon=True).start()

    def _synthesize(self, text: str):
        if self.engine is None:
            from kokoro_onnx import Kokoro

            self.engine = Kokoro(str(self.model), str(self.voices))
        lang = "en-gb" if self.voice.startswith("b") else "en-us"
        from ..text_utils import split_feeling

        feeling, text = split_feeling(text)
        if not text:
            import numpy as np

            return np.zeros(0, dtype=np.float32)
        style = style_for(text, feeling) if self.expressive else Style()
        style = stronger(style, getattr(self, "intonation", 1.0))
        rate = self.rate * style.speed
        pitch_start, pitch_end = self.pitch * style.pitch_start, self.pitch * style.pitch_end
        # Raising the pitch also speeds speech up. Very slow generation sounds noisy at the
        # start of sentences, so don't go below MIN_MODEL_SPEED and slow down afterwards instead.
        model_speed = max(rate / ((pitch_start + pitch_end) / 2), self.MIN_MODEL_SPEED)
        audio, sr = self.engine.create(self._phonemes(fix_pronunciation(text), lang), voice=self.voice,
                                       speed=model_speed, lang=lang, is_phonemes=True)
        assert sr == self.SAMPLE_RATE
        target_len = len(audio) * model_speed / rate  # how long it should last at `rate`
        audio = shape_pitch(audio, self.pitch, style, question=text.rstrip().endswith("?"), sample_rate=sr)
        if len(audio):
            audio = time_stretch(audio, target_len / len(audio), sr)
        if style.gain != 1.0:
            import numpy as np

            peak = float(np.max(np.abs(audio))) if len(audio) else 0.0
            gain = min(style.gain, 0.95 / peak) if peak > 0 else 1.0  # never clip
            audio = audio * gain
        return silence_edges(audio, sr)

    def _phonemes(self, text: str, lang: str) -> str:
        """Text -> pronunciation symbols. kokoro-onnx reloads espeak for every sentence (~0.15 s);
        keeping one espeak per language makes this instant."""
        from kokoro_onnx.tokenizer import Tokenizer
        from phonemizer.backend import EspeakBackend

        backends = self.__dict__.setdefault("_espeak", {})
        if lang not in backends:
            backends[lang] = EspeakBackend(lang, preserve_punctuation=True, with_stress=True)
        phonemes = backends[lang].phonemize([Tokenizer.normalize_text(text)])[0]
        vocab = self.engine.tokenizer.vocab
        return "".join(c for c in phonemes if c in vocab).strip()

    def warm_up(self) -> None:
        """Load the model now, so the first reply isn't 2-4 seconds late."""
        self.synthesize("[happy] Hi!")

    @classmethod
    def available(cls, model_dir) -> bool:
        from importlib.util import find_spec
        from pathlib import Path

        return (find_spec("kokoro_onnx") is not None and (Path(model_dir) / KOKORO_MODEL).exists()
                and (Path(model_dir) / KOKORO_VOICES).exists())

    def prepare(self, text: str):
        return self.synthesize(text)

    def _say(self, text: str) -> None:
        self.play(self.synthesize(text))

    # Where the sound goes instead of this computer's speaker, e.g. a phone (mochi/phone.py).
    sink = None

    def play(self, audio) -> None:
        """Play through one output stream that stays open, in small blocks so barge-in is quick.
        Opening a new stream for every sentence adds delay and can click at the start."""
        import time

        import numpy as np

        self._stop.clear()
        if len(audio) == 0:
            return
        audio = np.asarray(audio, dtype=np.float32).copy()
        fade = min(len(audio) // 2, self.SAMPLE_RATE // 200)  # 5 ms fade in/out: no clicks
        if fade:
            ramp = np.linspace(0.0, 1.0, fade, dtype=np.float32)
            audio[:fade] *= ramp
            audio[-fade:] *= ramp[::-1]
        if self.sink is not None:
            self._play_remote(audio)
            return
        stream = self._output()
        block = self.SAMPLE_RATE // 20  # 50 ms
        for start in range(0, len(audio), block):
            if self._stop.is_set():
                # Barge-in: also throw away what is already queued in the sound card,
                # so the voice stops at once instead of ~0.2 s later.
                try:
                    stream.abort()
                    stream.start()
                except Exception:  # noqa: BLE001 - a broken stream is reopened next time
                    self._stream = None
                return
            stream.write(audio[start:start + block].reshape(-1, 1))
        time.sleep(stream.latency)  # let the last block actually come out of the speaker

    def _play_remote(self, audio) -> None:
        """Send the sentence to the phone, then wait about as long as it takes to say it,
        so barge-in and "the robot is talking" work as with the computer's speaker."""
        import time

        until = self.sink.play(audio, self.SAMPLE_RATE)  # time.monotonic() to return at
        while time.monotonic() < until:
            if self._stop.is_set():
                self.sink.clear()
                return
            time.sleep(0.02)

    def _output(self):
        if self._stream is None:
            import sounddevice as sd

            self._stream = sd.OutputStream(samplerate=self.SAMPLE_RATE, channels=1, dtype="float32")
            self._stream.start()
        return self._stream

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
    """Speaks queued sentences in the background.

    Two threads: one prepares the next sentence (`voice.prepare`, e.g. generating audio)
    while the other plays the current one (`voice.play`), so there is no silent gap
    between sentences while the next one is being made."""

    def __init__(self, voice: Voice, on_start: Callable[[], None] | None = None,
                 on_done: Callable[[], None] | None = None) -> None:
        self.voice = voice
        self.on_start, self.on_done = on_start, on_done
        self._q: queue.Queue[str | None] = queue.Queue()
        self._ready: queue.Queue[tuple[int, object]] = queue.Queue(maxsize=2)
        self._generation = 0  # bumped on interrupt; prepared audio from before is thrown away
        self._current = None  # the sentence being said now (as given to say())
        self._preparing = None  # the sentence whose sound is being made now
        self._idle = threading.Event()
        self._idle.set()
        threading.Thread(target=self._prepare_loop, name="speaker-prepare", daemon=True).start()
        threading.Thread(target=self._play_loop, name="speaker", daemon=True).start()

    def say(self, sentence) -> None:
        """A sentence to say, or a song (an object with `render()` that gives its sound)."""
        self._idle.clear()
        self._q.put(sentence)

    # True while a song is playing (children sing along: that is not talking over the robot).
    singing = False

    def interrupt(self) -> list:
        """Child started talking: drop everything queued and stop speaking.
        Returns what was not said yet (the sentence cut off first), to say later if wanted."""
        self._generation += 1
        unsaid = [self._current] if self._current is not None else []
        ready: list = []
        queued: list = []
        # Keep the "done" markers that wait() is waiting for; drop only sentences.
        if _drain(self._ready, keep=lambda item: item[1] is None, into=ready):
            self._ready.put((self._generation, None, None))
        if _drain(self._q, keep=lambda item: item is None, into=queued):
            self._q.put(None)
        unsaid += [orig for _, item, orig in ready if item is not None]
        if self._preparing is not None:
            unsaid.append(self._preparing)  # being made right now
        unsaid += [item for item in queued if item is not None]
        self.voice.stop()
        return unsaid

    def wait(self, timeout: float | None = None) -> bool:
        self._q.put(None)  # marker: becomes idle once everything before it is spoken
        return self._idle.wait(timeout)

    def _prepare_loop(self) -> None:
        while True:
            item = self._q.get()
            generation, original = self._generation, item
            if item is not None:
                self._preparing = item
                try:
                    item = SongSound(item.render()) if hasattr(item, "render") else self.voice.prepare(item)
                except Exception:
                    log.exception("speech failed")
                    continue
                finally:
                    self._preparing = None
                if generation != self._generation:
                    continue  # interrupted while it was being made (interrupt() kept it)
                if len(item) == 0:
                    continue  # e.g. a lone [feeling] tag: nothing to say
            self._ready.put((generation, item, original))

    def _play_loop(self) -> None:
        while True:
            generation, item, original = self._ready.get()
            if item is None:
                if self._q.empty() and self._ready.empty():
                    self._idle.set()
                    if self.on_done:
                        self.on_done()
                continue
            if generation != self._generation:
                continue  # made before the child interrupted
            if self.on_start:
                self.on_start()
            song = isinstance(item, SongSound)
            self.singing, self._current = song, original
            try:
                self.voice.play(item.audio if song else item)
            except Exception:
                log.exception("speech failed")
            finally:
                self.singing, self._current = False, None


class SongSound:
    """A song made and ready to play (played like a sentence, but long)."""

    def __init__(self, audio) -> None:
        self.audio = audio

    def __len__(self) -> int:
        return len(self.audio)


def _drain(q: queue.Queue, keep: Callable[[object], bool], into: list | None = None) -> bool:
    """Empty the queue (into `into`, if given); return True if any item matching `keep` was in it."""
    kept = False
    try:
        while True:
            item = q.get_nowait()
            if into is not None:
                into.append(item)
            kept = keep(item) or kept
    except queue.Empty:
        return kept
