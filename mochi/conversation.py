"""Conversation manager: history, who is talking, limits, memories."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from datetime import datetime, timedelta

from .db import Database
from .llm import ChatModel, Reply, TurnCancelled
from .persona import build_context_note, build_system_prompt
from .settings import Settings
from .text_utils import redact_personal_info, strip_feelings

log = logging.getLogger(__name__)

MAX_MESSAGES = 300  # start a fresh session (after saving memories) if a chat runs very long

BUDGET_LINE = "I'm a little sleepy now. Let's talk again another day! Bye-bye!"
LIMIT_LINE = "That was so much fun! I need a little rest now. Let's play again tomorrow, okay?"
REDIRECT_LINE = "Hmm, let's talk about something else! What's your favorite animal?"


class Conversation:
    """One robot's ongoing conversation. Call from a single thread (the robot's main loop)."""

    def __init__(self, db: Database, llm: ChatModel, settings_loader: Callable[[], Settings],
                 clock: Callable[[], datetime] = datetime.now) -> None:
        self.db = db
        self.llm = llm
        self.load_settings = settings_loader
        self.clock = clock
        self._lock = threading.RLock()
        self._reset()

    # -- state -----------------------------------------------------------
    def _reset(self) -> None:
        self.messages: list[dict] = []
        self.session_id: int | None = None
        self.last_activity: datetime | None = None
        self.last_robot_question_at: datetime | None = None
        self.nudged = False
        self.speaker_context: int | None | str = "none"  # last person we sent a context note for
        self.participants: set[int] = set()
        self.limit_announced: set[int] = set()
        self.transcript: list[str] = []

    @property
    def active(self) -> bool:
        return bool(self.messages)

    # -- public API ------------------------------------------------------
    def hear(self, text: str, person_id: int | None, on_text: Callable[[str], None],
             should_stop: Callable[[], bool] | None = None, image: bytes | None = None) -> str:
        """A person said something. Streams the robot's reply into `on_text`, returns the full reply.
        If `should_stop()` turns true while thinking, the turn is undone and TurnCancelled raised."""
        text = redact_personal_info(text.strip())
        if not text:
            return ""
        person = self.db.get_person(person_id) if person_id else None
        label = person["name"] if person else "unknown"
        return self._turn(f"[{label}] {text}", person, on_text, log_speaker="person", log_text=text,
                          should_stop=should_stop, image=image)

    def event(self, description: str, person_id: int | None, on_text: Callable[[str], None]) -> str:
        """Something happened (someone arrived, long silence...). The robot may start talking."""
        person = self.db.get_person(person_id) if person_id else None
        return self._turn(f"<event>{description}</event>", person, on_text,
                          log_speaker="event", log_text=description)

    def check_idle(self) -> None:
        """End the session after a quiet period, saving memories."""
        s = self.load_settings()
        if self.active and self.last_activity and \
                self.clock() - self.last_activity > timedelta(minutes=s.session_idle_minutes):
            self.end_session()

    def end_session(self) -> None:
        with self._lock:
            if not self.active:
                return
            summary = ""
            names = {pid: (self.db.get_person(pid) or {}).get("name") for pid in self.participants}
            names = {pid: n for pid, n in names.items() if n}
            try:
                result, usage, model = self.llm.summarize("\n".join(self.transcript), list(names.values()))
                self._record_usage(model, "memory", usage)
                summary = result.summary
                by_name = {n.lower(): pid for pid, n in names.items()}
                for notes in result.people:
                    pid = by_name.get(notes.name.lower())
                    for fact in notes.new_facts[:3]:
                        if pid:
                            self.db.add_memory(pid, redact_personal_info(fact))
            except Exception:  # memory is nice-to-have; never crash the robot over it
                log.exception("could not summarize session")
            if self.session_id is not None:
                self.db.end_session(self.session_id, summary)
            self._reset()

    def robot_finished_speaking(self) -> None:
        """The reply has been spoken out loud. Count the child's thinking time from now,
        not from when the text was ready (slow voices can take 10+ seconds to say it)."""
        if self.last_robot_question_at is not None:
            self.last_robot_question_at = self.clock()

    def seconds_since_robot_question(self) -> float | None:
        if self.last_robot_question_at is None:
            return None
        return (self.clock() - self.last_robot_question_at).total_seconds()

    # -- internals ---------------------------------------------------------
    def _turn(self, user_text: str, person: dict | None, on_text: Callable[[str], None],
              log_speaker: str, log_text: str, should_stop: Callable[[], bool] | None = None,
              image: bytes | None = None) -> str:
        with self._lock:
            s = self.load_settings()
            now = self.clock()
            person_id = person["id"] if person else None

            if self._over_budget(s, now):
                on_text(BUDGET_LINE)
                return BUDGET_LINE
            if person and self._over_daily_limit(s, person, now):
                if person_id in self.limit_announced:
                    return ""
                self.limit_announced.add(person_id)
                on_text(LIMIT_LINE)
                return LIMIT_LINE

            if len(self.messages) > MAX_MESSAGES:
                self.end_session()
            if self.session_id is None:
                self.session_id = self.db.start_session()

            started = time.monotonic()
            content: str | list = user_text
            if image is not None:
                import base64

                # Kept in the conversation like any other turn (the history is never edited),
                # never saved anywhere.
                content = [{"type": "text", "text": f"{user_text}\n<image>What your camera sees right now.</image>"},
                           {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                        "data": base64.b64encode(image).decode("ascii")}}]
            added = [{"role": "user", "content": content}]
            if self.speaker_context != person_id:
                memories = self.db.memories(person_id) if person_id else []
                added.append({"role": "system", "content": build_context_note(person, memories, now)})
            self.messages.extend(added)

            try:
                if should_stop:
                    reply: Reply = self.llm.stream_reply(build_system_prompt(s), self.messages, on_text,
                                                         should_stop=should_stop)
                else:
                    reply = self.llm.stream_reply(build_system_prompt(s), self.messages, on_text)
            except TurnCancelled as cancelled:
                # The child kept talking: forget this turn; it is asked again with all their words.
                del self.messages[-len(added):]
                self._record_usage(cancelled.model or s.model, "chat", cancelled.usage)
                raise
            except Exception:
                del self.messages[-len(added):]
                raise
            self._record_usage(reply.model or s.model, "chat", reply.usage)

            if reply.refused or not reply.text:
                # Drop this unanswered turn and steer somewhere fun.
                del self.messages[-len(added):]
                on_text(REDIRECT_LINE)
                text = REDIRECT_LINE
            else:
                self.messages.append({"role": "assistant", "content": reply.content})
                self.speaker_context = person_id
                text = strip_feelings(reply.text)  # tags are for the voice only, not for logs

            if person_id:
                self.participants.add(person_id)
                # Engaged time: the gap since the previous turn (capped), plus this reply.
                gap = (now - self.last_activity).total_seconds() if self.last_activity else 10.0
                seconds = min(max(gap, 0.0), 60.0) + (time.monotonic() - started)
                self.db.add_talk_time(person_id, now.date().isoformat(), seconds)
            if s.save_transcripts:
                self.db.add_utterance(self.session_id, log_speaker, log_text, person_id)
                self.db.add_utterance(self.session_id, "robot", text)
            label = person["name"] if person else ("event" if log_speaker == "event" else "unknown")
            self.transcript += [f"{label}: {log_text}", f"{s.robot_name}: {text}"]
            self.last_activity = self.clock()
            waiting = not text and "[listen]" in (reply.text or "")
            # [listen]: the words were for someone else. Wait for the child as if the robot had
            # asked something (if they stay quiet, it gently helps once, as after a question).
            self.last_robot_question_at = (self.last_activity if waiting or text.rstrip().endswith("?")
                                           else None)
            self.nudged = False
            return text

    def _record_usage(self, model: str, purpose: str, usage) -> None:
        self.db.add_usage(model, purpose, usage.input_tokens, usage.cache_read_tokens,
                          usage.cache_write_tokens, usage.output_tokens, usage.cost_usd(model))

    def _over_budget(self, s: Settings, now: datetime) -> bool:
        if s.monthly_budget_usd <= 0:
            return False
        month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        return self.db.cost_since(month_start.isoformat(timespec="seconds")) >= s.monthly_budget_usd

    def _over_daily_limit(self, s: Settings, person: dict, now: datetime) -> bool:
        if person.get("role") != "child" or s.daily_limit_minutes <= 0:
            return False
        return self.db.talk_seconds(person["id"], now.date().isoformat()) >= s.daily_limit_minutes * 60
