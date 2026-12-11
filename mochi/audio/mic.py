"""Microphone input with a simple voice-activity detector tuned for children.

Children pause a lot while thinking, so the end-of-turn silence is longer than for adults.
For real barge-in (talking over the robot) use a mic array with echo cancellation,
e.g. a ReSpeaker USB array, so the robot doesn't hear its own voice.
"""

from __future__ import annotations

import contextlib
import logging
import queue
import time
import threading
from collections.abc import Callable

import numpy as np

log = logging.getLogger(__name__)

SAMPLE_RATE = 16000
FRAME_MS = 30
FRAME = SAMPLE_RATE * FRAME_MS // 1000
# Barge-in: stop the robot when 6 of the last 8 frames (about 0.2 s of a 0.25 s window) are
# speech. Short gaps between a child's words don't reset it.
BARGE_WINDOW = 8
BARGE_FRAMES = 6
KEEP_FRAMES = 20  # ~0.6 s of what the child said while the robot was still talking
# The mic also hears the robot's own voice from the speaker. To count as someone talking over
# it, a frame must be this many times louder than the usual loudness of that echo.
ECHO_MARGIN = 1.6
ECHO_FRAMES = 400  # remember ~12 s of the echo's loudness (over several replies)


class EnergyVAD:
    """Turns a stream of audio frames into utterances. Pure logic, testable without a mic."""

    def __init__(self, end_silence_ms: int = 1200, min_speech_ms: int = 180,
                 max_utterance_s: float = 15.0, sensitivity: float = 3.0, min_rms: float = 0.01) -> None:
        self.end_frames = max(1, end_silence_ms // FRAME_MS)
        self.min_frames = max(1, min_speech_ms // FRAME_MS)
        self.max_frames = int(max_utterance_s * 1000 / FRAME_MS)
        self.sensitivity = sensitivity
        self.min_rms = min_rms
        self.noise = min_rms / 2
        self._frames: list[np.ndarray] = []
        self._speech = 0
        self._silence = 0
        self._pre: list[np.ndarray] = []

    @property
    def speech_ms(self) -> int:
        """How much speech the utterance being collected has so far (0 = nobody talking)."""
        return self._speech * FRAME_MS if self._frames else 0

    @property
    def silence_frames(self) -> int:
        """Quiet frames since the last speech in the utterance being collected."""
        return self._silence if self._frames else 0

    @property
    def enough_speech(self) -> bool:
        return bool(self._frames) and self._speech >= self.min_frames

    def collected(self) -> np.ndarray:
        """The utterance so far (the finished one will start with exactly this)."""
        return np.concatenate(self._frames).astype(np.float32)

    def reset(self) -> None:
        """Forget any half-collected utterance."""
        self._frames, self._pre, self._speech, self._silence = [], [], 0, 0

    def is_speech(self, frame: np.ndarray) -> bool:
        rms = float(np.sqrt(np.mean(frame.astype(np.float32) ** 2)))
        speech = rms > max(self.min_rms, self.noise * self.sensitivity)
        if not speech:  # slowly follow background noise
            self.noise = 0.95 * self.noise + 0.05 * rms
        return speech

    def feed(self, frame: np.ndarray) -> np.ndarray | None:
        """Returns a finished utterance (float32, 16 kHz) or None."""
        speech = self.is_speech(frame)
        if not self._frames:
            self._pre = (self._pre + [frame])[-10:]  # keep ~300 ms before speech starts
            if speech:
                self._frames = list(self._pre)
                self._speech, self._silence = 1, 0
            return None
        self._frames.append(frame)
        if speech:
            self._speech += 1
            self._silence = 0
        else:
            self._silence += 1
        if self._silence >= self.end_frames or len(self._frames) >= self.max_frames:
            frames, enough = self._frames, self._speech >= self.min_frames
            self._frames, self._pre, self._speech, self._silence = [], [], 0, 0
            if enough:
                return np.concatenate(frames).astype(np.float32)
        return None


class Microphone:
    """Background thread that delivers utterances and barge-in signals."""

    def __init__(self, on_utterance: Callable[[np.ndarray], None], end_silence_ms: int = 1200,
                 device: int | str | None = None, remote: bool = False) -> None:
        self.on_utterance = on_utterance
        # remote: the sound comes from a phone (push()), not from this computer's mic.
        self.remote = remote
        self._rest = np.zeros(0, dtype=np.float32)
        self._recording: list[np.ndarray] | None = None
        # Called when someone talks over the robot. Return True if the robot stopped talking:
        # the mic then listens to them right away (keeping the words already said).
        self.on_barge_in: Callable[[], bool] | None = None
        # Called once when someone starts talking (robot not speaking), e.g. to stop the robot
        # from answering half a sentence while the child is still going.
        self.on_speech_start: Callable[[], None] | None = None
        # Called when the child has been quiet for EARLY_MS (they have probably finished): the
        # words can be recognized while still waiting to be sure, so the answer comes sooner.
        self.on_early: Callable[[np.ndarray], None] | None = None
        # A recognizer that can take the voice while the child is still talking (begin, add,
        # cancel; Gemini): when they stop, only the last bit is left to send.
        self.stream = None
        self._streamed: list | None = None  # the VAD's frame list being sent
        self._sent = 0  # frames of it already sent
        self.robot_speaking = threading.Event()
        # With a phone as the speaker, the phone knows best when the voice is really coming out
        # (Wi-Fi and the phone's own delay): "is it talking now?" and "is the echo audible now?".
        self.speaking_now: Callable[[], bool] | None = None
        self.echo_now: Callable[[], bool] | None = None
        # How the echo's usual loudness is measured: 50 = median. The phone's echo canceller
        # leaves a quiet echo with loud bursts, so the phone mode uses a high percentile.
        self.echo_percentile = 50
        # Talking over the robot must also be at least this loud. The phone's echo canceller
        # removes Mochi's voice almost completely (echo ~0.00), so without a floor a small leftover
        # of its voice or a little noise (~0.03-0.08) stopped it; a voice near the phone is ~0.4.
        self.barge_min_rms = 0.0
        self.paused = threading.Event()
        self.vad = EnergyVAD(end_silence_ms=end_silence_ms)
        self.device = device
        self._q: queue.Queue[np.ndarray] = queue.Queue()
        self._stop = threading.Event()

    def start(self) -> None:
        threading.Thread(target=self._run, name="mic", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    EARLY_MS = 300

    @property
    def early_frames(self) -> int:
        return max(1, self.EARLY_MS // FRAME_MS)

    def push(self, samples: np.ndarray) -> None:
        """Sound from a phone (16 kHz mono float32), in any chunk size."""
        buf = np.concatenate([self._rest, np.asarray(samples, dtype=np.float32)])
        whole = len(buf) // FRAME * FRAME
        for i in range(0, whole, FRAME):
            self._q.put(buf[i:i + FRAME])
        self._rest = buf[whole:]

    def record(self, seconds: float) -> np.ndarray:
        """Record a fixed-length clip (used for voice registration)."""
        if self.remote:
            self._recording = []
            self.paused.set()
            try:
                time.sleep(seconds)
                frames = self._recording
            finally:
                self._recording = None
                self.paused.clear()
            if not frames:
                raise RuntimeError("スマホから音が届いていません。スマホで Mochi のページを開いてください")
            return np.concatenate(frames)
        import sounddevice as sd

        self.paused.set()
        try:
            audio = sd.rec(int(seconds * SAMPLE_RATE), samplerate=SAMPLE_RATE, channels=1,
                           dtype="float32", device=self.device)
            sd.wait()
            return audio[:, 0]
        finally:
            self.paused.clear()

    def _follow(self, utterance: np.ndarray | None) -> None:
        """Send the utterance to the recognizer as it is being said (see `stream`)."""
        frames = self.vad._frames
        if utterance is not None:  # finished: the rest goes with transcribe()
            self._streamed, self._sent = None, 0
            return
        if not frames:  # dropped (too short): it was only a noise
            if self._streamed is not None:
                self.stream.cancel()
                self._streamed, self._sent = None, 0
            return
        if frames is not self._streamed:
            if not self.vad.enough_speech:
                return  # wait until it is clearly a voice (a click would only cost a turn)
            self._streamed, self._sent = frames, 0  # a new utterance
            self.stream.begin()
        if len(frames) > self._sent:
            self.stream.add(np.concatenate(frames[self._sent:]).astype(np.float32))
            self._sent = len(frames)

    def _run(self) -> None:
        def callback(indata, frames, t, status):  # noqa: ARG001
            self._q.put(indata[:, 0].copy())

        recent: list[bool] = []          # speech / not, for the last BARGE_WINDOW frames
        echo: list[float] = []           # loudness of the mic while the robot talks
        heard: list[np.ndarray] = []     # audio while the robot talks, to keep the child's words
        started = False
        if self.remote:
            source = contextlib.nullcontext()
        else:
            import sounddevice as sd

            source = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32", blocksize=FRAME,
                                    device=self.device, callback=callback)
        with source:
            while not self._stop.is_set():
                try:
                    frame = self._q.get(timeout=0.5)
                except queue.Empty:
                    continue
                if self.paused.is_set():
                    if self._recording is not None:
                        self._recording.append(frame)
                    continue
                if self.robot_speaking.is_set() or (self.speaking_now is not None and self.speaking_now()):
                    # Child starts talking while the robot talks -> stop the robot (barge-in).
                    rms = float(np.sqrt(np.mean(frame ** 2)))
                    if self.echo_now is None or self.echo_now():
                        echo = (echo + [rms])[-ECHO_FRAMES:]
                    # Until ~1 s of the echo has been heard, its loudness isn't known yet: no barge-in.
                    self.last_echo_level = float(np.percentile(echo, self.echo_percentile)) if echo else 0.0
                    loud = (self.vad.is_speech(frame) and len(echo) >= 30
                            and rms > max(ECHO_MARGIN * self.last_echo_level, self.barge_min_rms))
                    recent = (recent + [loud])[-BARGE_WINDOW:]
                    heard = (heard + [frame])[-KEEP_FRAMES:]
                    if sum(recent) >= BARGE_FRAMES and self.on_barge_in:
                        recent = []
                        self.last_barge_rms = rms
                        if self.on_barge_in():
                            # Robot stopped: listen now, starting with what the child already said.
                            self.robot_speaking.clear()
                            self.vad.reset()
                            for f in heard:
                                self.vad.feed(f)
                            heard = []
                            started = True  # the robot isn't thinking: nothing to cancel
                    continue
                recent, heard = [], []
                utterance = self.vad.feed(frame)
                if self.stream is not None:
                    self._follow(utterance)
                if (utterance is None and self.on_early is not None and self.vad.enough_speech
                        and self.vad.silence_frames == self.early_frames < self.vad.end_frames):
                    self.on_early(self.vad.collected())
                if not started and self.vad.speech_ms >= 250:
                    started = True
                    if self.on_speech_start:
                        self.on_speech_start()
                if self.vad.speech_ms == 0:
                    started = False
                if utterance is not None:
                    self.on_utterance(utterance)
