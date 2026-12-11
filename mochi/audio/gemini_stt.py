"""Speech recognition in the cloud: Google's Gemini Transcribe Live 1.

Hears English and Japanese (and the two mixed) without slowing down, unlike Whisper on the
robot, where also hearing Japanese took about twice as long (2026-12-11).

One connection is kept open and reused (opening one takes a moment); a connection may stay
open for 10 minutes, so a fresh one is made before that. Each utterance is one "turn" (the
robot's own microphone code decides where it starts and ends). The microphone sends the voice
while the child is still talking (begin / add), so when they stop only the last bit is left to
send and the words come back sooner. If Gemini can't be reached, the words come from the
fallback recognizer (Whisper) instead.

The API key comes from the GEMINI_API_KEY environment variable (set-gemini-key.cmd); it is
never written to a file. With the free tier, Google may use the audio to improve its products
(the user accepted this on 2026-12-11).
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import time

import numpy as np

log = logging.getLogger(__name__)

MODEL = "gemini-transcribe-live-1"
RATE = 16000
CHUNK = RATE // 10  # 100 ms per message, as the documentation recommends
SESSION_S = 9 * 60  # a connection lasts at most 10 minutes: replace it a little before


def pcm16(audio: np.ndarray) -> bytes:
    return (np.clip(audio, -1.0, 1.0) * 32767).astype("<i2").tobytes()


def tidy(parts: list[str]) -> str:
    """Join the pieces; drop a stray "。" or "," at the start (seen once: "。もち、こんにちは。")."""
    return " ".join(p for p in parts if p).strip().lstrip("。、,. ").strip()


END, CANCEL = "end", "cancel"
HEAD = 160  # first 10 ms: enough to tell whether an audio is the one being sent


class _Turn:
    """One utterance on its way to Gemini."""

    def __init__(self) -> None:
        self.queue: asyncio.Queue = asyncio.Queue()
        self.samples = 0
        self.head: np.ndarray | None = None
        self.closed = False
        self.future = None


class GeminiSTT:
    """Same interface as WhisperSTT: transcribe(audio) -> text."""

    def __init__(self, api_key: str | None = None, languages: tuple[str, ...] = ("en-US", "ja-JP"),
                 fallback=None, timeout: float = 5.0, client=None) -> None:
        self._key = api_key or os.environ.get("GEMINI_API_KEY", "")
        self.languages = list(languages)
        self.fallback = fallback
        self.timeout = timeout
        self._client = client
        self._vocab: list[str] = []
        self.context = ""  # Whisper's hint; Gemini has no use for it (kept for the fallback)
        self._session = None
        self._cm = None
        self._opened = 0.0
        self._refused = False
        self._lock: asyncio.Lock | None = None  # made on the loop's own thread
        self._turn: _Turn | None = None  # the utterance being sent right now
        self._turn_lock = threading.Lock()
        self._loop = asyncio.new_event_loop()
        threading.Thread(target=self._loop.run_forever, name="gemini-stt", daemon=True).start()

    @staticmethod
    def configured() -> bool:
        return bool(os.environ.get("GEMINI_API_KEY"))

    # Words this family uses (names, pets): spelled right when heard. Changing them needs a
    # new connection, which happens on the next utterance.
    @property
    def hotwords(self) -> str:
        return " ".join(self._vocab)

    @hotwords.setter
    def hotwords(self, words: str) -> None:
        vocab = (words or "").split()[:1000]
        if vocab != self._vocab:
            self._vocab = vocab
            self._opened = 0.0  # reconnect before the next utterance
        if self.fallback is not None and hasattr(self.fallback, "hotwords"):
            self.fallback.hotwords = words

    # -- connection ----------------------------------------------------------
    def _genai(self):
        if self._client is None:
            from google import genai

            self._client = genai.Client(api_key=self._key, http_options={"api_version": "v1beta"})
        return self._client

    def _config(self):
        from google.genai import types

        return types.LiveConnectConfig(
            response_modalities=["TEXT"],
            input_audio_transcription=types.AudioTranscriptionConfig(
                language_codes=self.languages, custom_vocabulary=self._vocab or None),
            # The robot decides where speech starts and ends; Gemini shouldn't guess again.
            realtime_input_config=types.RealtimeInputConfig(
                automatic_activity_detection=types.AutomaticActivityDetection(disabled=True)),
        )

    async def _close(self) -> None:
        cm, self._cm, self._session = self._cm, None, None
        if cm is not None:
            try:
                await cm.__aexit__(None, None, None)
            except Exception:  # noqa: BLE001 - it is being thrown away anyway
                pass

    async def _ready(self):
        if self._session is None or time.monotonic() - self._opened > SESSION_S:
            await self._close()
            self._cm = self._genai().aio.live.connect(model=MODEL, config=self._config())
            self._session = await self._cm.__aenter__()
            self._opened = time.monotonic()
        return self._session

    async def _run_turn(self, turn: "_Turn") -> str:
        """Send one utterance (as it arrives) and return the words Gemini heard in it."""
        from google.genai import types

        if self._lock is None:
            self._lock = asyncio.Lock()
        async with self._lock:  # one turn at a time on the connection
            try:
                session = await self._ready()
                await session.send_realtime_input(activity_start=types.ActivityStart())
                while True:
                    item = await turn.queue.get()
                    if isinstance(item, str):
                        break
                    data = pcm16(item)
                    for i in range(0, len(data), CHUNK * 2):
                        await session.send_realtime_input(
                            audio=types.Blob(data=data[i:i + CHUNK * 2], mime_type=f"audio/pcm;rate={RATE}"))
                await session.send_realtime_input(activity_end=types.ActivityEnd())
                # Read the answer even for a cancelled turn, or it would be taken for the next one.
                text = await asyncio.wait_for(self._receive(session), self.timeout)
            except BaseException:
                await self._close()  # its state is unknown now: start fresh next time
                raise
        return "" if item == CANCEL else text

    async def _receive(self, session) -> str:
        parts: list[str] = []
        started = interim = False
        while True:
            async for message in session.receive():
                # Gemini marks where it heard the voice start and end. With no words at all
                # (a knock, a hum) the end mark is all that comes: nothing was said. An end
                # mark before this turn's start mark belongs to the previous turn.
                activity = getattr(getattr(message, "voice_activity", None), "voice_activity_type", None)
                kind = str(getattr(activity, "value", activity) or "")
                if kind == "ACTIVITY_START":
                    started = True
                elif kind == "ACTIVITY_END" and started and not parts and not interim:
                    return ""
                content = message.server_content
                if content is None:
                    continue
                if getattr(content, "interim_input_transcription", None) is not None:
                    interim = True
                heard = content.input_transcription
                if heard is not None and heard.text:
                    parts.append(heard.text.strip())
                # The final words come first, then "generation_complete" (seen 2026-12-11).
                if ((heard is not None and heard.finished) or content.turn_complete
                        or getattr(content, "generation_complete", False)):
                    return tidy(parts)
            if parts:  # the turn ended without a "finished" mark
                return tidy(parts)

    def _run(self, coro, timeout: float):
        future = asyncio.run_coroutine_threadsafe(coro, self._loop)
        try:
            return future.result(timeout)
        except BaseException:
            future.cancel()  # don't leave it waiting on the connection
            raise

    # -- sending while the child talks (called from the microphone thread) ----------
    def _start(self) -> "_Turn":
        turn = _Turn()
        turn.future = asyncio.run_coroutine_threadsafe(self._run_turn(turn), self._loop)
        return turn

    def _put(self, turn: "_Turn", item) -> None:
        self._loop.call_soon_threadsafe(turn.queue.put_nowait, item)

    def _finish(self, turn: "_Turn", how: str) -> None:
        if not turn.closed:
            turn.closed = True
            self._put(turn, how)

    def begin(self) -> None:
        """Someone started talking: open a turn (a half-said one before it is dropped)."""
        if self._refused:
            return
        with self._turn_lock:
            old, self._turn = self._turn, self._start()
        if old is not None:
            self._finish(old, CANCEL)

    def add(self, audio: np.ndarray) -> None:
        """More of what they are saying."""
        turn = self._turn
        if turn is None or turn.closed or not len(audio):
            return
        if turn.head is None:
            turn.head = np.array(audio[:HEAD], dtype=np.float32)
        turn.samples += len(audio)
        self._put(turn, np.array(audio, dtype=np.float32))

    def cancel(self) -> None:
        """It was only a noise: drop the open turn."""
        with self._turn_lock:
            turn, self._turn = self._turn, None
        if turn is not None:
            self._finish(turn, CANCEL)

    # -- the interface ---------------------------------------------------------
    def warm_up(self) -> None:
        """Open the connection now, so the first sentence isn't slower."""
        if self.fallback is not None and hasattr(self.fallback, "warm_up"):
            self.fallback.warm_up()
        try:
            self._run(self._ready(), self.timeout)
        except Exception as e:  # noqa: BLE001 - reported once here; transcribe() falls back
            self._note_failure(e)

    def transcribe(self, audio: np.ndarray) -> str:
        if not self._refused:
            with self._turn_lock:
                turn, self._turn = self._turn, None
            # Use the turn already being sent only if it is the start of this very audio.
            if turn is not None and (turn.closed or turn.samples > len(audio) or (
                    turn.head is not None and not np.array_equal(turn.head, audio[:len(turn.head)]))):
                self._finish(turn, CANCEL)
                turn = None
            if turn is None:
                turn = self._start()
            self.add_to(turn, audio[turn.samples:])
            self._finish(turn, END)
            try:
                return turn.future.result(self.timeout)
            except Exception as e:  # noqa: BLE001 - network, quota or key trouble: don't go deaf
                turn.future.cancel()
                self._note_failure(e)
        if self.fallback is None:
            return ""
        if hasattr(self.fallback, "context"):
            self.fallback.context = self.context
        return self.fallback.transcribe(audio)

    def add_to(self, turn: "_Turn", audio: np.ndarray) -> None:
        if len(audio):
            turn.samples += len(audio)
            self._put(turn, np.array(audio, dtype=np.float32))

    def _note_failure(self, e: Exception) -> None:
        text = str(e)
        if any(s in text for s in ("API_KEY_INVALID", "API key not valid", "PERMISSION_DENIED", "1008")):
            # A wrong key won't fix itself: stop asking until restart (each try adds delay).
            self._refused = True
            log.warning("Gemini のキーが使えないため、今回はパソコンの聞き取り（Whisper）を使います。"
                        "set-gemini-key.cmd で登録し直してください。")
        else:
            log.warning("Gemini の聞き取りが使えなかったため、パソコンの聞き取りを使います: %s",
                        text[:200] or type(e).__name__)
