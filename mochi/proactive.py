"""When should the robot start talking by itself?

Rules keep it friendly but not pushy: quiet hours, cooldowns, daily limits,
and it never starts a conversation with people it doesn't know.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from .db import Database
from .persona import time_of_day
from .settings import Settings


@dataclass
class Trigger:
    person_id: int | None
    description: str  # sent to the AI as an <event>


class ProactiveEngine:
    def __init__(self, db: Database, settings_loader: Callable[[], Settings],
                 clock: Callable[[], datetime] = datetime.now) -> None:
        self.db = db
        self.load_settings = settings_loader
        self.clock = clock
        self.last_seen: dict[int, datetime] = {}
        self.last_proactive: dict[int, datetime] = {}

    # -- inputs from sensors ---------------------------------------------
    def person_seen(self, person_id: int, conversation_active: bool) -> Trigger | None:
        """Camera recognized someone. Greet them if they've been away for a while."""
        now = self.clock()
        previous = self.last_seen.get(person_id)
        self.last_seen[person_id] = now
        s = self.load_settings()
        away = previous is None or now - previous >= timedelta(minutes=s.absence_before_greeting_minutes)
        if not away or conversation_active or not self._allowed(s, person_id, now):
            return None
        person = self.db.get_person(person_id)
        if not person:
            return None
        self.last_proactive[person_id] = now
        memories = self.db.memories(person_id, limit=3)
        recent = f" Last time you remembered: {memories[0]['text']}" if memories else ""
        return Trigger(person_id, (
            f"{person['name']} just came up to you. It is {time_of_day(now)}. "
            f"Greet them by name and start a short, fun chat.{recent}"
        ))

    def tick(self, conversation_active: bool, seconds_since_question: float | None,
             already_nudged: bool, current_person: int | None) -> Trigger | None:
        """Called every second or so from the main loop."""
        s = self.load_settings()
        now = self.clock()
        # Child went quiet after the robot asked something: help once.
        if conversation_active and s.silence_nudge_seconds and not already_nudged \
                and seconds_since_question is not None and seconds_since_question >= s.silence_nudge_seconds:
            return Trigger(current_person, (
                "The child has been quiet for a while after your question. Gently help: give a hint, "
                "offer two choices, or ask an easier question. Keep it very short."
            ))
        # Someone is around but nobody has talked for a while: invite them to play.
        if not conversation_active and s.idle_invite_minutes:
            for pid, seen in self.last_seen.items():
                if now - seen > timedelta(minutes=2):
                    continue  # not here any more
                last = self.last_proactive.get(pid)
                if last and now - last < timedelta(minutes=s.idle_invite_minutes):
                    continue
                if not self._allowed(s, pid, now):
                    continue
                person = self.db.get_person(pid)
                if not person or person["role"] != "child":
                    continue
                self.last_proactive[pid] = now
                return Trigger(pid, (
                    f"{person['name']} is nearby but you haven't talked for a while. "
                    "Invite them to a quick English game in one short sentence."
                ))
        return None

    # -- rules -------------------------------------------------------------
    def _allowed(self, s: Settings, person_id: int, now: datetime) -> bool:
        if not s.proactive_enabled or s.in_quiet_hours(now):
            return False
        last = self.last_proactive.get(person_id)
        if last and now - last < timedelta(minutes=s.proactive_cooldown_minutes):
            return False
        person = self.db.get_person(person_id)
        if person and person["role"] == "child" and s.daily_limit_minutes > 0:
            if self.db.talk_seconds(person_id, now.date().isoformat()) >= s.daily_limit_minutes * 60:
                return False
        return True
