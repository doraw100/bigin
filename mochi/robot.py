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

from .audio.mic import FRAME
from .audio.tts import ConsoleVoice, Speaker, Voice
from .conversation import Conversation
from .db import Database
from .llm import ChatModel, ClaudeChat, TurnCancelled
from .people import PeopleRegistry, resolve_speaker
from .proactive import ProactiveEngine, Trigger
from .settings import Settings, SettingsStore
from .text_utils import SentenceChunker, is_echo, is_filler, is_showing, strip_feelings

log = logging.getLogger(__name__)

# Short words ("Yes!", "Hello!") are too short to know the voice, and the face is often out of
# view: someone recognized this recently is most likely still the one talking.
SPEAKER_MEMORY_S = 120.0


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
    last_level: float = 0.0  # loudness of the latest thing heard (to tune voice_floor)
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
    audio_s: float = 0.0  # how long the child's words were (long words take longer to hear)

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
        self.phone = None  # PhoneLink when a phone is the robot's ears, mouth and eyes
        self.live = None   # live.manager.LiveManager: GPT-Live does the talking (--brain live)
        self.singer = None  # audio.singing.Singer: nursery rhymes in the robot's voice
        self._hear_lock = threading.Lock()
        self._early_job: dict | None = None
        self._stop = threading.Event()
        self._timer: TurnTimer | None = None
        # "Keep talking" handling: if the child starts talking again while the robot is still
        # thinking (no voice yet), the reply is cancelled and made again with all their words.
        self._thinking = threading.Event()
        self._cancel = threading.Event()
        self._voice_started = False
        self._barged = False  # the child talked over this reply: keep the rest in _held
        self._pending: tuple[str, int | None, float] | None = None  # (words so far, person, when)
        # Stopped because someone talked over the robot: what it had not said yet. If they only
        # said "Huh?" / "Mochi?" (or said again what it is answering), it goes on with this.
        self._held: list | None = None
        self._held_at = 0.0
        # Someone started talking while the robot was still thinking: its sentences wait here
        # until their words show whether they need a new answer.
        self._holding = False
        self._hold_since = 0.0
        self._waiting: list = []
        self._hold_lock = threading.Lock()
        self._side_jobs: list[dict] = []  # words recognized while the robot was still thinking
        self._away_noted = False
        # Sounds whose loudest part is quieter than this are not listened to (0 = off).
        self.voice_floor = 0.0

    def settings(self) -> Settings:
        return self.settings_store.load()

    def _make_llm(self) -> ChatModel:
        s = self.settings()
        return ClaudeChat(s.model, s.effort, s.max_reply_tokens, s.refusal_fallback, s.quick_reply)

    def apply_settings(self) -> None:
        """Called after parents change settings in the app."""
        if self.live is not None and self.phone is not None:
            strength = self.settings().child_voice_strength
            if strength != self.phone.voice_fx:
                self.phone.set_voice_fx(strength)  # the phone changes the voice at once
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
    def enable_microphone(self, stt_model: str = "small", device=None, language: str | None = "en",
                          remote: bool = False, cloud: bool = False) -> None:
        """cloud=True: hear with Gemini (English and Japanese), Whisper only when it can't."""
        from .audio.mic import Microphone
        from .audio.stt import WhisperSTT

        self.stt = WhisperSTT(stt_model, language=language)
        if cloud:
            from .audio.gemini_stt import GeminiSTT

            self.stt = GeminiSTT(fallback=self.stt)
            # Gemini learns the words when it connects: tell them now, or the first sentence
            # waits for a new connection.
            self.stt.hotwords = self.family_words()
        self.stt.warm_up()  # the first one is slow
        self.mic = Microphone(self._utterance,
                              end_silence_ms=self.settings().end_of_turn_silence_ms, device=device,
                              remote=remote)
        self.mic.on_barge_in = self._barge_in
        self.mic.on_speech_start = self._speech_started
        self.mic.on_early = self._early
        if hasattr(self.stt, "begin"):
            self.mic.stream = self.stt  # Gemini hears the words while they are being said
        try:
            from .audio.speaker_id import VoiceID

            self.voice_id = VoiceID()
        except ImportError:
            log.warning("resemblyzer not installed: voices won't be recognized (faces still work)")
        self.mic.start()
        self.status.mic = True

    def enable_camera(self, device: int | None = 0) -> None:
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
        elif kind == "seen" and self.live is not None:
            self.status.visible_people = list(event[1])
            self.live.seen(list(event[1]))
        elif kind == "seen":
            self.status.visible_people = list(event[1])
            for pid in event[1]:
                trigger = self.proactive.person_seen(pid, self.conversation.active)
                if trigger:
                    self._fire(trigger)
        elif kind == "end" and self.live is not None:
            self.live.stop("parent")
        elif kind == "end":
            self.conversation.end_session()
        elif kind == "call":
            event[1]()

    def _tick(self) -> None:
        if self.live is not None:
            self.live.tick()
            return
        c = self.conversation
        trigger = self.proactive.tick(c.active, c.seconds_since_robot_question(), c.nudged,
                                      self.status.current_person)
        if trigger:
            c.nudged = True
            self._fire(trigger)
        c.check_idle()
        self.status.in_conversation = c.active
        # Stopped for someone talking over it, but no words came (a noise): go on talking.
        if (self._held is not None and self.events.empty()
                and (not self.mic or self.mic.vad.speech_ms == 0)
                and time.monotonic() - self._held_at > 1.5):
            held = self._take_held()
            if held:
                self._resume(held, "物音だった")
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
        if self.phone is not None:
            self.phone.notify("thinking")  # the phone shows "heard you, thinking" at once
        timer = TurnTimer(wait=s.end_of_turn_silence_ms / 1000, audio_s=len(audio) / 16000)
        side = next((j for j in self._side_jobs if j["audio"] is audio), None)
        if side is not None:  # already heard while the robot was thinking
            self._side_jobs.remove(side)
            side["done"].wait()
            if side.get("ignore"):
                return
            text, vec = side.get("result") or self._recognize(audio)
        else:
            text, vec = self._recognize(audio)
        voice_vec = [vec] if vec is not None else []
        timer.t_text = time.monotonic()
        echo_ref, self._echo_ref = getattr(self, "_echo_ref", None), None
        if text and echo_ref and time.monotonic() - echo_ref[1] < 20 and is_echo(text, echo_ref[0]):
            log.info("heard the robot's own voice, ignored: %r", text)
            print(f"（Mochi 自身の声を拾ったので無視しました: {text}）", flush=True)
            self._resume(self._take_held(), "自分の声だった")
            return
        # The end of its own reply, heard just after it finished (a long sentence, word for word):
        # not the child. Short answers that repeat its words ("Apple!") are kept.
        if (text and time.monotonic() - getattr(self, "_spoke_at", 0.0) < 4.0
                and len(text.split()) >= 5 and is_echo(text, self.status.last_said or "", share=0.9)):
            log.info("heard the end of its own reply, ignored: %r", text)
            print(f"（Mochi 自身の声を拾ったので無視しました: {text}）", flush=True)
            self._resume(self._take_held(), "自分の声だった")
            return
        voice_match = None
        if voice_vec and voice_vec[0] is not None:
            voice_match = self.registry.match("voice", voice_vec[0], s.voice_match_threshold)
        person_id = resolve_speaker(voice_match, self._visible_matches())
        held = self._take_held()
        if held:
            if self._no_new_answer(text):
                self._resume(held, f"「{text or '…'}」だった")
                return
            print("（新しいお話なので、さっきの続きはやめて答えます）", flush=True)
        if self._pending:  # the child kept talking: put their words back together
            before, before_person, _ = self._pending
            self._pending = None
            text = f"{before} {text}".strip()
            person_id = person_id or before_person
        if not text:
            return
        self._answer(text, self._same_speaker(person_id), timer)

    def _utterance(self, audio: np.ndarray) -> None:
        """Mic thread: someone finished saying something."""
        if self._holding:
            # The robot is still thinking and holding its answer: find out now whether these
            # words need a new answer, so it can go on (or start again) without waiting.
            job = {"audio": audio, "done": threading.Event()}
            self._side_jobs.append(job)
            threading.Thread(target=self._judge, args=(job,), name="judge", daemon=True).start()
        self.events.put(("utterance", audio))

    def _judge(self, job: dict) -> None:
        try:
            text, vec = self._recognize(job["audio"])
            job["result"] = (text, vec)
            if self._no_new_answer(text):
                job["ignore"] = True
                print(f"（「{text or '…'}」だったので、そのまま答えます）", flush=True)
                self._release_hold()
            else:
                self._cancel.set()  # new words: think again with everything they said
        except Exception:  # noqa: BLE001 - the main loop will hear it again
            log.exception("hearing while thinking failed")
        finally:
            job["done"].set()

    def _no_new_answer(self, text: str) -> bool:
        """"Huh?", "Mochi?", or the same words again: no new answer needed."""
        return is_filler(text, self.status.last_heard or "", (self.settings().robot_name,))

    def _looking_away(self) -> bool:
        """The camera clearly shows the person talking is turned away (talking to someone else)."""
        cam = self.camera
        if cam is None or not hasattr(cam, "looking_away") or not self.settings().ignore_side_talk:
            return False
        if not cam.looking_away():
            return False
        if not self._away_noted:
            self._away_noted = True
            print("（こちらを見ずに話しているので、Mochi に話しかけたのではないと判断しました）", flush=True)
        return True

    def _take_held(self) -> list | None:
        with self._hold_lock:
            held, self._held = self._held, None
        if held is not None and time.monotonic() - self._held_at > 20:
            return None  # too long ago to go on with
        return held

    def _resume(self, units: list | None, why: str) -> None:
        """Go on with what it was saying when it was interrupted (from the cut-off sentence)."""
        if not units:
            return
        print(f"（{why}ので、さっきの続きを話します）", flush=True)
        self._barged = False
        self._away_noted = False
        self._reply_said = [u for u in units if isinstance(u, str)]
        for unit in units:
            self.speaker.say(unit)
        self.speaker.wait(timeout=120)
        self.conversation.robot_finished_speaking()

    def _release_hold(self) -> None:
        """The words while it was thinking needed no new answer: say the held sentences."""
        with self._hold_lock:
            if not self._holding:
                return
            self._holding = False
            waiting, self._waiting = self._waiting, []
            for unit in waiting:
                self.speaker.say(unit)

    def _drop_hold(self) -> None:
        with self._hold_lock:
            self._holding, self._waiting = False, []

    def _wait_for_hold(self) -> None:
        """The reply is complete but held: wait until the child's words are judged."""
        end_s = self.settings().end_of_turn_silence_ms / 1000
        while self._holding:
            if self._cancel.is_set():
                # New words, but the AI had already finished: they get their own answer next.
                with self._hold_lock:
                    self._holding, self._waiting = False, []
                self._barged = True
                return
            busy = any(not j["done"].is_set() for j in self._side_jobs)
            quiet = not self.mic or self.mic.vad.speech_ms == 0
            waited = time.monotonic() - self._hold_since
            if (not busy and quiet and waited > end_s + 0.6) or waited > 10:
                self._release_hold()  # only a noise, or they talk on and on: answer now
                return
            time.sleep(0.03)

    def _recognize(self, audio: np.ndarray) -> tuple[str, object]:
        job, self._early_job = getattr(self, "_early_job", None), None
        level = loudness(audio)
        self.status.last_level = level
        if level < self.voice_floor:
            log.info("too quiet to be someone talking to the robot: %.3f", level)
            print(f"（小さな音なので聞き取りませんでした。音の大きさ {level:.3f} / 基準 {self.voice_floor:.2f}）",
                  flush=True)
            return "", None
        mic = self.mic
        if (job is not None and mic is not None
                and len(audio) - job["n"] == (mic.vad.end_frames - mic.early_frames) * FRAME):
            # Already being recognized since the child went quiet (only silence came after).
            job["done"].wait()
            return job.get("result") or self._hear(audio)
        return self._hear(audio)

    def _early(self, audio: np.ndarray) -> None:
        """Mic thread: the child went quiet. Start recognizing now; if they stay quiet, the
        finished utterance is this plus silence and the words are (nearly) ready."""
        job = {"n": len(audio), "done": threading.Event()}
        self._early_job = job

        def run() -> None:
            try:
                job["result"] = self._hear(audio)
            except Exception:  # noqa: BLE001 - the normal path will try again
                log.exception("early recognition failed")
            finally:
                job["done"].set()

        threading.Thread(target=run, name="early-hearing", daemon=True).start()

    def _hear(self, audio: np.ndarray) -> tuple[str, object]:
        """Words (speech recognition) and who (voice), at the same time."""
        with self._hear_lock:
            if self.camera is not None and hasattr(self.camera, "hold"):
                self.camera.hold.set()
            try:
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
            finally:
                if self.camera is not None and hasattr(self.camera, "hold"):
                    self.camera.hold.clear()
        return text, (voice_vec[0] if voice_vec else None)

    def _answer(self, text: str, person_id: int | None, timer: TurnTimer) -> None:
        try:
            image = self._look(text)
            self._respond(lambda out: self.conversation.hear(text, person_id, out,
                                                             should_stop=self._cancel.is_set, image=image),
                          person_id, heard=text, timer=timer, cancellable=True)
        except TurnCancelled:
            self._drop_hold()
            self.speaker.interrupt()  # drop sentences made but not yet spoken
            self._timer = None
            self._pending = (text, person_id, time.monotonic())
            log.info("child kept talking; waiting for the rest: %r", text)

    def _look(self, text: str) -> bytes | None:
        """"What's this?": the camera's picture right now, sent with the child's words."""
        if not self.camera or not self.settings().show_and_tell or not is_showing(text):
            return None
        image = self.camera.snapshot()
        if image is None:
            return None
        log.info("showing something: sending the camera picture (%d KB)", len(image) // 1024)
        print("（カメラに見せた物を見ています）", flush=True)
        if self.phone is not None:
            self.phone.notify("look")
        return image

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
        if self.phone is not None:
            self.phone.notify("listening")
        if self._thinking.is_set() and not self._voice_started:
            if self._looking_away():
                return  # talking to someone else: answer as planned
            # Don't throw the answer away yet: hold it until their words are heard.
            with self._hold_lock:
                if not self._holding:
                    self._holding, self._hold_since, self._waiting = True, time.monotonic(), []
        elif hasattr(self.llm, "warm"):
            self.llm.warm()  # open the connection to the AI while the child is still talking

    def _same_speaker(self, person_id: int | None) -> int | None:
        """Unknown speaker: the person recognized a moment ago, if any (see SPEAKER_MEMORY_S)."""
        if person_id is not None:
            return person_id
        last = getattr(self, "_last_speaker", None)
        if last and time.monotonic() - last[1] < SPEAKER_MEMORY_S:
            log.info("speaker not recognized; assuming person %s is still talking", last[0])
            return last[0]
        return None

    def _visible_matches(self):
        from .people import Match

        return [Match(pid, 1.0) for pid in (self.camera.visible if self.camera else [])]

    def _respond(self, produce: Callable[[Callable[[str], None]], str], person_id: int | None,
                 heard: str = "", timer: TurnTimer | None = None, cancellable: bool = False) -> None:
        self.status.current_person = person_id
        if person_id is not None:
            self._last_speaker = (person_id, time.monotonic())
        if heard:
            self.status.last_heard = heard
        self._timer = timer
        self._voice_started = False
        self._barged = False
        self._away_noted = False
        self._cancel.clear()
        self._reply_said: list[str] = []
        with self._hold_lock:
            self._held, self._holding, self._waiting = None, False, []

        def say(sentence: str) -> None:
            if LISTEN_TAG in sentence.lower():
                # Said to someone else ("Say hello to Mochi!"): stay quiet, wait for the child.
                print("（ほかの人への言葉なので、話しかけられるのを待ちます）", flush=True)
                if self.phone is not None:
                    self.phone.notify("listening")
                sentence = sentence.replace(LISTEN_TAG, "").replace("[Listen]", "").strip()
                if not strip_feelings(sentence):
                    return
            if timer and timer.t_sentence is None:
                timer.t_sentence = time.monotonic()
            self._reply_said.append(sentence)
            units = self._units(sentence)
            with self._hold_lock:
                if self._barged:  # the child interrupted: keep the rest, in case it goes on
                    if self._held is not None:
                        self._held += units
                    return
                if self._holding:  # the child started talking while it was thinking
                    self._waiting += units
                    return
            for unit in units:
                self.speaker.say(unit)

        from .persona import LISTEN_TAG, REACTIONS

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
        self._wait_for_hold()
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
                  f"（声 {timer.audio_s:.1f} 秒分・大きさ {self.status.last_level:.2f}）"
                  f" + 考える {result['think']:.2f}{first} + 声 {result['voice']:.2f}", flush=True)

    def _say_or_sing(self, sentence: str) -> None:
        for unit in self._units(sentence):
            self.speaker.say(unit)

    def _units(self, sentence: str) -> list:
        """What to give the speaker for a sentence: a [sing:song] tag becomes the song, in its place."""
        from .audio.singing import SING_TAG, SONGS

        units: list = []
        pos = 0
        for m in SING_TAG.finditer(sentence):
            before = sentence[pos:m.start()].strip()
            if before:
                units.append(before)
            key = m.group(1).lower()
            if self.singer is not None and key in SONGS:
                units.append(SongRequest(self.singer, key, m.group(2)))
                print(f"（歌います: {SONGS[key][0]}）", flush=True)
            pos = m.end()
        rest = sentence[pos:].strip()
        if rest:
            units.append(rest)
        return units

    def _barge_in(self) -> bool:
        """Mic thread: someone is talking over the robot. Stop talking and listen."""
        if not self.settings().barge_in:
            return False
        if self.speaker.singing:
            return False  # the child is singing along
        if self._looking_away():
            return False  # talking to someone else, not to the robot: keep talking
        with self._hold_lock:
            self._barged, self._held, self._held_at = True, [], time.monotonic()
            # Still holding sentences from the thinking time? They are not said yet either.
            waiting, self._holding, self._waiting = self._waiting, False, []
        # What it was saying: if the "interruption" turns out to be its own voice, ignore it.
        self._echo_ref = (" ".join(getattr(self, "_reply_said", [])), time.monotonic())
        if self.phone is not None:
            self.phone.clear()  # at once: the mic must stop treating the sound as Mochi's voice
        unsaid = self.speaker.interrupt()
        with self._hold_lock:
            self._held[:0] = unsaid + waiting
        log.info("barge-in: stopped talking to listen")
        mic = self.mic
        print(f"（話しかけられたと判断して止まりました。音の大きさ {getattr(mic, 'last_barge_rms', 0):.3f}"
              f" / Mochi の声の大きさ {getattr(mic, 'last_echo_level', 0):.3f}）", flush=True)
        return True

    def _speaking_started(self) -> None:
        self._voice_started = True  # from now on, talking over the robot is a normal barge-in
        timer = self._timer
        if timer and timer.t_voice is None:
            timer.t_voice = time.monotonic()
        if self.mic:
            self.mic.robot_speaking.set()

    def _speaking_done(self) -> None:
        self._spoke_at = time.monotonic()
        if self.mic:
            self.mic.robot_speaking.clear()


class SongRequest:
    """A song to sing; made (or taken from the cache) by the speaker's preparing thread."""

    def __init__(self, singer, key: str, arg: str | None) -> None:
        self.singer, self.key, self.arg = singer, key, arg

    def render(self):
        return self.singer.render(self.key, self.arg)


def loudness(audio: np.ndarray, frame: int = FRAME) -> float:
    """How loud the loudest part is: the 90th percentile of the frames' loudness."""
    n = len(audio) // frame
    if n == 0:
        return float(np.sqrt(np.mean(audio ** 2))) if len(audio) else 0.0
    frames = np.asarray(audio[: n * frame], dtype=np.float32).reshape(n, frame)
    return float(np.percentile(np.sqrt(np.mean(frames ** 2, axis=1)), 90))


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
