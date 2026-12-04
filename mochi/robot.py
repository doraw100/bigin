"""Wires everything together: sensors -> conversation -> voice."""

from __future__ import annotations

import io
import logging
import queue
import threading
import time
import wave
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import numpy as np

from .audio.tts import ConsoleVoice, Speaker, Voice
from .conversation import Conversation
from .db import Database
from .llm import ChatModel, ClaudeChat, TurnCancelled
from .people import PeopleRegistry, resolve_speaker
from .proactive import ProactiveEngine, Trigger
from .settings import Settings, SettingsStore
from .text_utils import SentenceChunker, is_echo

log = logging.getLogger(__name__)


@dataclass
class Status:
    started_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    mic: bool = False
    camera: bool = False
    in_conversation: bool = False
    current_person: int | None = None
    visible_people: list[int] = field(default_factory=list)
    last_heard: str = ""
    last_said: str = ""
    last_latency: dict | None = None
    recent_latency: deque = field(default_factory=lambda: deque(maxlen=20))

    def latency_summary(self) -> dict | None:
        """Average over recent spoken turns, in seconds, for the parent app."""
        if not self.recent_latency:
            return None
        keys = self.recent_latency[0].keys()
        n = len(self.recent_latency)
        avg = {k: round(sum(t[k] for t in self.recent_latency) / n, 2) for k in keys}
        return {"last": self.last_latency, "average": avg, "turns": n}


@dataclass
class TurnTimer:
    """Measures where the waiting time goes between the child finishing and the robot speaking.

    wait  = silence the robot waits to be sure the child finished (setting)
    hear  = speech recognition (+ voice recognition)
    think = Claude, until the first full sentence is ready
    voice = speech synthesis, until the voice actually starts
    """
    wait: float = 0.0
    t_heard: float = field(default_factory=time.monotonic)
    t_text: float | None = None
    t_token: float | None = None  # the AI's first word arrived
    t_sentence: float | None = None
    t_voice: float | None = None

    def result(self) -> dict | None:
        if self.t_text is None or self.t_sentence is None or self.t_voice is None:
            return None
        parts = {
            "wait": self.wait,
            "hear": self.t_text - self.t_heard,
            "think": self.t_sentence - self.t_text,
            "voice": self.t_voice - self.t_sentence,
        }
        parts = {k: round(max(v, 0.0), 2) for k, v in parts.items()}
        parts["total"] = round(sum(parts.values()), 2)
        return parts


class Robot:
    def __init__(self, data_dir: str | Path = "data", llm: ChatModel | None = None,
                 voice: Voice | None = None, model_dir: str | Path = "models") -> None:
        self.data_dir = Path(data_dir)
        self.model_dir = Path(model_dir)
        self.db = Database(self.data_dir / "mochi.db")
        self.settings_store = SettingsStore(self.db)
        self.registry = PeopleRegistry(self.db)
        self.llm = llm or self._make_llm()
        self.conversation = Conversation(self.db, self.llm, self.settings)
        if hasattr(self.llm, "on_usage"):  # warm-up requests count toward the monthly budget too
            self.llm.on_usage = lambda model, usage: self.conversation._record_usage(model, "warmup", usage)
        self.proactive = ProactiveEngine(self.db, self.settings)
        self.status = Status()
        self.events: queue.Queue[tuple] = queue.Queue()
        self.speaker = Speaker(voice or ConsoleVoice(self.settings().robot_name),
                               on_start=self._speaking_started, on_done=self._speaking_done)
        self.mic = self.stt = self.voice_id = self.faces = self.camera = None
        self._stop = threading.Event()
        self._timer: TurnTimer | None = None
        # "Keep talking" handling: if the child starts talking again while the robot is still
        # thinking (no voice yet), the reply is cancelled and made again with all their words.
        self._thinking = threading.Event()
        self._cancel = threading.Event()
        self._voice_started = False
        self._barged = False  # the child talked over this reply: say no more of it
        self._pending: tuple[str, int | None, float] | None = None  # (words so far, person, when)

    def settings(self) -> Settings:
        return self.settings_store.load()

    def _make_llm(self) -> ChatModel:
        s = self.settings()
        return ClaudeChat(s.model, s.effort, s.max_reply_tokens, s.refusal_fallback, s.quick_reply)

    def apply_settings(self) -> None:
        """Called after parents change settings in the app."""
        if isinstance(self.llm, ClaudeChat):
            s = self.settings()
            self.llm.model, self.llm.effort = s.model, s.effort
            self.llm.max_tokens, self.llm.refusal_fallback = s.max_reply_tokens, s.refusal_fallback
            self.llm.quick_reply = s.quick_reply
        if self.mic:
            self.mic.vad.end_frames = max(1, self.settings().end_of_turn_silence_ms // 30)
        voice = self.speaker.voice
        if hasattr(voice, "rate") and voice.rate != self.settings().speech_rate:
            voice.rate = self.settings().speech_rate  # "話す速さ" applies from the next sentence
            if hasattr(voice, "prepare_phrases"):
                from .persona import REACTIONS

                voice.prepare_phrases(REACTIONS)  # remake the ready-made reactions at the new speed

    # -- optional hardware -------------------------------------------------
    def enable_microphone(self, stt_model: str = "small", device=None, language: str | None = "en") -> None:
        from .audio.mic import Microphone
        from .audio.stt import WhisperSTT

        self.stt = WhisperSTT(stt_model, language=language)
        self.stt.transcribe(np.zeros(8000, dtype=np.float32))  # warm up: the first one is slow
        self.mic = Microphone(lambda audio: self.events.put(("utterance", audio)),
                              end_silence_ms=self.settings().end_of_turn_silence_ms, device=device)
        self.mic.on_barge_in = self._barge_in
        self.mic.on_speech_start = self._speech_started
        try:
            from .audio.speaker_id import VoiceID

            self.voice_id = VoiceID()
        except ImportError:
            log.warning("resemblyzer not installed: voices won't be recognized (faces still work)")
        self.mic.start()
        self.status.mic = True

    def enable_camera(self, device: int = 0) -> None:
        from .vision.faces import Camera, FaceEngine

        self.faces = FaceEngine(self.model_dir)
        self.camera = Camera(self.faces, self._identify_face,
                             lambda ids: self.events.put(("seen", ids)), device=device)
        self.camera.start()
        self.status.camera = True

    def _identify_face(self, feature: np.ndarray) -> int | None:
        m = self.registry.match("face", feature, self.settings().face_match_threshold)
        return m.person_id if m else None

    # -- registration (used by the parent app) -----------------------------
    def enroll_face_image(self, person_id: int, image: bytes) -> None:
        if not self.faces:
            from .vision.faces import FaceEngine

            self.faces = FaceEngine(self.model_dir)
        self.db.add_embedding(person_id, "face", self.faces.feature_from_image(image))

    def enroll_face_camera(self, person_id: int) -> None:
        if not self.camera:
            raise RuntimeError("カメラが有効になっていません")
        self.db.add_embedding(person_id, "face", self.camera.capture_feature())

    def enroll_voice_mic(self, person_id: int, seconds: float = 6.0) -> None:
        if not self.mic or not self.voice_id:
            raise RuntimeError("マイクまたは声の認識機能が有効になっていません")
        self._enroll_voice(person_id, self.mic.record(seconds))

    def enroll_voice_wav(self, person_id: int, data: bytes) -> None:
        if not self.voice_id:
            raise RuntimeError("声の認識機能が有効になっていません")
        self._enroll_voice(person_id, wav_to_16k(data))

    def _enroll_voice(self, person_id: int, audio: np.ndarray) -> None:
        vec = self.voice_id.embed(audio)
        if vec is None:
            raise ValueError("声が短すぎるか、小さすぎます。もう一度ゆっくり話してください")
        self.db.add_embedding(person_id, "voice", vec)

    # -- main loop -----------------------------------------------------------
    def run(self) -> None:
        while not self._stop.is_set():
            try:
                event = self.events.get(timeout=1.0)
            except queue.Empty:
                event = None
            try:
                if event:
                    self._handle(event)
                self._tick()
            except Exception:
                log.exception("error in main loop")

    def stop(self) -> None:
        self._stop.set()
        self.conversation.end_session()

    def _handle(self, event: tuple) -> None:
        kind = event[0]
        if kind == "utterance":
            self._on_audio(event[1])
        elif kind == "text":
            timer = TurnTimer()
            timer.t_text = timer.t_heard
            self._respond(lambda out: self.conversation.hear(event[1], event[2], out), event[2],
                          heard=event[1], timer=timer)
        elif kind == "seen":
            self.status.visible_people = list(event[1])
            for pid in event[1]:
                trigger = self.proactive.person_seen(pid, self.conversation.active)
                if trigger:
                    self._fire(trigger)
        elif kind == "end":
            self.conversation.end_session()
        elif kind == "call":
            event[1]()

    def _tick(self) -> None:
        c = self.conversation
        trigger = self.proactive.tick(c.active, c.seconds_since_robot_question(), c.nudged,
                                      self.status.current_person)
        if trigger:
            c.nudged = True
            self._fire(trigger)
        c.check_idle()
        self.status.in_conversation = c.active
        # Cancelled because the child seemed to keep talking, but no new words came (a cough,
        # a noise): answer what they said before.
        if self._pending and (not self.mic or self.mic.vad.speech_ms == 0):
            text, person_id, since = self._pending
            if time.monotonic() - since > self.settings().end_of_turn_silence_ms / 1000 + 2.5:
                self._pending = None
                self._answer(text, person_id, TurnTimer())

    def _fire(self, trigger: Trigger) -> None:
        self._respond(lambda out: self.conversation.event(trigger.description, trigger.person_id, out),
                      trigger.person_id)
        self.conversation.nudged = True  # don't nudge right after the robot itself started talking

    def _on_audio(self, audio: np.ndarray) -> None:
        s = self.settings()
        timer = TurnTimer(wait=s.end_of_turn_silence_ms / 1000)
        # Recognize *who* (voice) at the same time as *what* (words) so it adds no delay.
        voice_vec: list = []
        voice_thread = None
        if self.voice_id:
            voice_thread = threading.Thread(target=lambda: voice_vec.append(self.voice_id.embed(audio)))
            voice_thread.start()
        if self.stt and hasattr(self.stt, "context"):
            self.stt.context = self.status.last_said or ""  # the robot's last words: a hint
        if self.stt and hasattr(self.stt, "hotwords"):
            self.stt.hotwords = self.family_words()
        text = self.stt.transcribe(audio) if self.stt else ""
        if voice_thread:
            voice_thread.join()
        timer.t_text = time.monotonic()
        echo_ref, self._echo_ref = getattr(self, "_echo_ref", None), None
        if text and echo_ref and time.monotonic() - echo_ref[1] < 20 and is_echo(text, echo_ref[0]):
            log.info("heard the robot's own voice, ignored: %r", text)
            print(f"（Mochi 自身の声を拾ったので無視しました: {text}）", flush=True)
            return
        voice_match = None
        if voice_vec and voice_vec[0] is not None:
            voice_match = self.registry.match("voice", voice_vec[0], s.voice_match_threshold)
        person_id = resolve_speaker(voice_match, self._visible_matches())
        if self._pending:  # the child kept talking: put their words back together
            before, before_person, _ = self._pending
            self._pending = None
            text = f"{before} {text}".strip()
            person_id = person_id or before_person
        if not text:
            return
        self._answer(text, person_id, timer)

    def _answer(self, text: str, person_id: int | None, timer: TurnTimer) -> None:
        try:
            self._respond(lambda out: self.conversation.hear(text, person_id, out,
                                                             should_stop=self._cancel.is_set),
                          person_id, heard=text, timer=timer, cancellable=True)
        except TurnCancelled:
            self.speaker.interrupt()  # drop sentences made but not yet spoken
            self._timer = None
            self._pending = (text, person_id, time.monotonic())
            log.info("child kept talking; waiting for the rest: %r", text)

    def family_words(self, limit: int = 30) -> str:
        """Names and favorite things from the parent app, plus names in the robot's memories
        (a pet called Pochi...), for the speech recognizer. English letters only."""
        import re

        words: list[str] = [self.settings().robot_name]
        texts: list[str] = []
        for person in self.db.list_people():
            texts.append(person.get("name") or "")
            texts += person.get("interests") or []
            for memory in self.db.memories(person["id"], limit=20):
                # Capitalized words in the middle of a memory are usually names.
                words += re.findall(r"(?<=[a-z,] )[A-Z][a-z]+", memory["text"])
        for text in texts:
            words += re.findall(r"[A-Za-z][A-Za-z'-]+", text)
        seen: dict[str, None] = {}
        for w in words:
            if w.lower() not in {k.lower() for k in seen}:
                seen[w] = None
        return " ".join(list(seen)[:limit])

    def _speech_started(self) -> None:
        """Mic thread: someone started talking while the robot is not speaking."""
        if self._thinking.is_set() and not self._voice_started:
            self._cancel.set()
        elif hasattr(self.llm, "warm"):
            self.llm.warm()  # open the connection to the AI while the child is still talking

    def _visible_matches(self):
        from .people import Match

        return [Match(pid, 1.0) for pid in (self.camera.visible if self.camera else [])]

    def _respond(self, produce: Callable[[Callable[[str], None]], str], person_id: int | None,
                 heard: str = "", timer: TurnTimer | None = None, cancellable: bool = False) -> None:
        self.status.current_person = person_id
        if heard:
            self.status.last_heard = heard
        self._timer = timer
        self._voice_started = False
        self._barged = False
        self._cancel.clear()
        self._reply_said: list[str] = []

        def say(sentence: str) -> None:
            if self._barged:
                return  # the child interrupted: drop the rest of this reply
            if timer and timer.t_sentence is None:
                timer.t_sentence = time.monotonic()
            self._reply_said.append(sentence)
            self.speaker.say(sentence)

        from .persona import REACTIONS

        chunker = SentenceChunker(say, openers=REACTIONS)

        def feed(piece: str) -> None:
            if timer and timer.t_token is None:
                timer.t_token = time.monotonic()
            chunker.feed(piece)

        if cancellable:
            self._thinking.set()
        try:
            reply = produce(feed)
        finally:
            self._thinking.clear()
        chunker.flush()
        self.status.last_said = reply
        self.speaker.wait(timeout=120)
        self.conversation.robot_finished_speaking()
        self._timer = None
        result = timer.result() if timer else None
        if result:
            self.status.last_latency = result
            self.status.recent_latency.append(result)
            log.info("latency %s", result)
            first = f"（AI の最初の文字まで {timer.t_token - timer.t_text:.2f} 秒）"                 if timer.t_token and timer.t_text else ""
            print(f"返事の速さ {result['total']:.2f} 秒 = 待つ {result['wait']:.2f} + 聞き取り {result['hear']:.2f}"
                  f" + 考える {result['think']:.2f}{first} + 声 {result['voice']:.2f}", flush=True)

    def _barge_in(self) -> bool:
        """Mic thread: someone is talking over the robot. Stop talking and listen."""
        if not self.settings().barge_in:
            return False
        self._barged = True
        # What it was saying: if the "interruption" turns out to be its own voice, ignore it.
        self._echo_ref = (" ".join(getattr(self, "_reply_said", [])), time.monotonic())
        self.speaker.interrupt()
        log.info("barge-in: stopped talking to listen")
        return True

    def _speaking_started(self) -> None:
        self._voice_started = True  # from now on, talking over the robot is a normal barge-in
        timer = self._timer
        if timer and timer.t_voice is None:
            timer.t_voice = time.monotonic()
        if self.mic:
            self.mic.robot_speaking.set()

    def _speaking_done(self) -> None:
        if self.mic:
            self.mic.robot_speaking.clear()


def wav_to_16k(data: bytes) -> np.ndarray:
    """Decode a PCM WAV file to mono float32 at 16 kHz."""
    with wave.open(io.BytesIO(data)) as w:
        rate, channels, width = w.getframerate(), w.getnchannels(), w.getsampwidth()
        raw = w.readframes(w.getnframes())
    if width != 2:
        raise ValueError("16-bit PCM の WAV ファイルにしてください")
    audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        audio = audio.reshape(-1, channels).mean(axis=1)
    if rate != 16000 and len(audio):
        n = int(len(audio) * 16000 / rate)
        audio = np.interp(np.linspace(0, len(audio) - 1, n), np.arange(len(audio)), audio).astype(np.float32)
    return audio
