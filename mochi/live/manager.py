"""When to talk with GPT-Live, with whom, and what to keep afterwards.

- A registered person (13 or older) comes into the camera's view -> the phone is told to
  connect ("live_start"); its WebRTC offer comes back through the parent-app server
  (`make_session`), which asks OpenAI with this PC's key.
- Silence: the session itself goes to standby (wake_policy / idle_timeout_s).
- Nobody who is in the conversation seen for `live_leave_minutes` -> hang up ("live_stop").
- A registered child under 13 in view -> hang up, and no new session while they are there.
- A daily limit for the whole family; the monthly budget is shared with the other AI costs.
- The phone forwards the session's events (transcripts, standby, usage, closed) as
  {"type": "live_event", "event": {...}}; the words are kept like the other conversations,
  and each person's level is adjusted after the conversation (`levels.adjust`).
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import datetime
from typing import Callable

from . import levels, safety
from .openai_live import MODEL, START_SECONDS, LiveError, build_session, cost_usd, create_session

log = logging.getLogger(__name__)

START_TIMEOUT_S = 40     # the phone didn't connect in time: give up this try
CLOSE_TIMEOUT_S = 10     # the phone didn't confirm the close: count it as closed
COOLDOWN_S = 30          # after a conversation ends, wait before starting another (every start is billed)
GOODBYE_S = 12           # time to say goodbye before hanging up at the daily limit
TURN_GAP_MS = 2500       # the same side talking again after this long starts a new line in the log
GOODBYE = ("Read the following exactly, then stop talking: <say>That's all for today. "
           "Thank you for talking with me. See you tomorrow!</say>")


class LiveManager:
    def __init__(self, db, settings: Callable, phone, status=None, clock: Callable[[], float] = time.monotonic,
                 create: Callable = create_session) -> None:
        self.db, self.settings, self.phone, self.status = db, settings, phone, status
        self.clock, self._create = clock, create
        self._lock = threading.RLock()
        self.last_seen: dict[int, float] = {}
        self.blocked: dict[int, str] = {}   # people in view Mochi won't talk to, and why
        self.error = ""                     # the last problem, for the parent app
        self._closed_at = -1e9
        self._reset()

    def _reset(self) -> None:
        self.state = "idle"                 # idle | starting | live | closing
        self.person_id: int | None = None
        self.present: set[int] = set()
        self.live_id = ""
        self.db_session: int | None = None
        self._t_start = self._t_change = self._t_state = 0.0
        self._active = False
        self.active_s = self.standby_s = 0.0
        self.billed_s = 0.0
        self.stats = levels.TalkStats()
        self._buf: list[str] = []
        self._buf_speaker = ""
        self._buf_ms = -1
        self._goodbye_at = 0.0
        self._end_reason = ""
        self._started_at_iso = ""

    @property
    def talking(self) -> bool:
        return self.state in ("starting", "live", "closing")

    # -- faces (robot main thread) ------------------------------------------------
    def seen(self, ids: list[int]) -> None:
        now = self.clock()
        with self._lock:
            people = {pid: p for pid in ids if (p := self.db.get_person(pid))}
            for pid in people:
                self.last_seen[pid] = now
            self.blocked = {}
            eligible = []
            for pid, person in people.items():
                ok, why = safety.can_talk(person)
                (eligible.append(pid) if ok else self.blocked.__setitem__(pid, why))
            young = [pid for pid, p in people.items() if p.get("age") is not None and p["age"] < safety.MIN_AGE]
            if young:
                if self.talking:
                    self.stop("child")
                return
            if self.state == "live":
                for pid in eligible:
                    if pid not in self.present:
                        self._join(pid)
                return
            if self.state == "idle" and eligible and self._may_start(now):
                self._start(eligible[0])

    def _may_start(self, now: float) -> bool:
        s = self.settings()
        if not self.phone.connected or now - self._closed_at < COOLDOWN_S:
            return False
        today = datetime.now()
        if s.in_quiet_hours(today):
            self.error = "おやすみ時間なので話しかけません"
            return False
        if s.live_daily_minutes and self.used_today_s() >= s.live_daily_minutes * 60:
            self.error = f"今日の会話の上限（{s.live_daily_minutes} 分）に達しました"
            return False
        month = today.replace(day=1, hour=0, minute=0, second=0, microsecond=0).isoformat(timespec="seconds")
        if s.monthly_budget_usd and self.db.cost_since(month) >= s.monthly_budget_usd:
            self.error = "今月の AI 利用料の上限に達しました"
            return False
        return True

    def used_today_s(self) -> float:
        today = datetime.now().date().isoformat()
        running = self.clock() - self._t_start if self.state in ("live", "closing") and self._t_start else 0.0
        return self.db.live_seconds_since(today) + running

    def _start(self, pid: int) -> None:
        person = self.db.get_person(pid)
        self.state, self.person_id, self.present = "starting", pid, {pid}
        self._t_state = self.clock()
        self.error = ""
        self.phone.send_json({"type": "live_start", "person_id": pid, "name": person["name"]})
        log.info("live: starting with %s", person["name"])

    def _join(self, pid: int) -> None:
        person = self.db.get_person(pid)
        self.present.add(pid)
        level = self.level(pid)
        text = (f"{person['name']}{_age(person)} has just joined you. Greet them briefly by name. "
                f"When you talk to {person['name']}: {levels.instructions_for(level)}")
        if safety.is_minor(person):
            text += " " + safety.TEEN.format(age=person["age"])
        self._append(text)

    def _append(self, content: str) -> None:
        self.phone.send_json({"type": "live_append", "content": content})

    # -- the phone's offer (parent-app server thread) -------------------------------
    def make_session(self, pid: int, sdp: str) -> str:
        with self._lock:
            if self.state != "starting" or pid != self.person_id:
                raise LiveError("今は会話を始めるときではありません")
            person = self.db.get_person(pid)
            s = self.settings()
            level = self.level(pid)
            first = not self.db.live_talks(pid, limit=1)
            greeting = None
            if first:
                greeting = safety.DISCLOSURE.format(name=person["name"])
            elif s.live_greet:
                greeting = (f"{person['name']} has just come into view. Greet {person['name']} by name now, "
                            "warmly and briefly, then ask one easy question and listen.")
            session = build_session(self.instructions(person, level), s.live_voice, s.live_idle_timeout_s,
                                    greeting, s.live_wait_for_speech)
        try:
            live_id, answer = self._create(sdp, session)
        except LiveError as e:
            with self._lock:
                self.error = str(e)
                self._reset()
                self._closed_at = self.clock()
            raise
        with self._lock:
            now = self.clock()
            stopped = self.state != "starting"
            self.state, self.live_id = "live", live_id
            self.person_id, self.present = pid, self.present or {pid}
            self._t_start = self._t_change = now
            self._active = not s.live_wait_for_speech
            self._started_at_iso = datetime.now().isoformat(timespec="seconds")
            self.db_session = self.db.start_session()
            self.db.add_utterance(self.db_session, "event", f"GPT-Live で {person['name']} さんと話し始めました")
            if self.status is not None:
                self.status.in_conversation, self.status.current_person = True, pid
            if stopped:  # told to stop while OpenAI was answering: hang up right away
                self.stop(self._end_reason or "stopped")
        return answer

    def instructions(self, person: dict, level: levels.Level) -> str:
        s = self.settings()
        name = person["name"]
        parts = [
            f"You are {s.robot_name}, {s.robot_character}. You live with a family in Japan and are their "
            "friendly English conversation partner. Talk like a real friend: short turns (one to three "
            "sentences), one question at a time, react to what they say, and let them talk more than you. "
            "Short backchannels like \"uh-huh\" or \"I see\" while they talk are welcome. When they make an "
            "English mistake, don't point it out; use the correct English naturally in your reply.",
            f"You are talking with {name}{_age(person)}.",
        ]
        if person.get("interests"):
            parts.append(f"{name} likes: {', '.join(person['interests'])}.")
        if person.get("notes"):
            parts.append(f"A note from the family: {person['notes']}")
        memories = [m["text"] for m in self.db.memories(person["id"], limit=5)]
        if memories:
            parts.append("Things you remember about them: " + " ".join(memories))
        parts.append(f"How to speak with {name}: {levels.instructions_for(level)}")
        parts.append(safety.ALWAYS)
        if safety.is_minor(person):
            parts.append(safety.TEEN.format(age=person["age"]))
        parts.append("If they say goodbye or want to stop, say a short goodbye.")
        return "\n\n".join(parts)

    def level(self, pid: int) -> levels.Level:
        row = self.db.live_level(pid)
        if row:
            return levels.Level(row["vocab"], row["speed"], row["english_pct"], bool(row["auto_adjust"]),
                                row["updated_at"])
        return levels.default_level(self.db.get_person(pid) or {})

    # -- the phone's events (phone WebSocket thread) --------------------------------
    def on_event(self, ev: dict) -> None:
        kind = ev.get("type", "")
        with self._lock:
            if self.state not in ("live", "closing"):
                return
            if kind == "session.resumed":
                self._switch(True)
            elif kind == "session.paused":
                self._switch(False)
            elif kind == "session.usage.updated":
                self.billed_s = float((ev.get("usage") or {}).get("seconds") or 0)
            elif kind == "session.input_transcript.delta":
                self._text("person", ev.get("delta", ""), ev.get("start_ms"))
            elif kind == "session.output_transcript.delta":
                self._text("robot", ev.get("delta", ""), ev.get("start_ms"))
            elif kind == "session.closed":
                self._finish(ev.get("reason") or self._end_reason or "closed")
            elif kind == "phone.failed":
                self.error = f"スマホと OpenAI の接続が切れました（{ev.get('detail', '')}）"
                self._finish("connection_lost")
            elif kind == "error":
                err = ev.get("error") or {}
                message = f"{err.get('code', '')} {err.get('message', '')}".strip()
                log.warning("live error: %s", message)
                if any(w in message.lower() for w in ("moderation", "safety", "content")):
                    self.db.add_alert("filter", f"安全のための仕組みで Mochi の声が途中で止まりました（{message}）",
                                      self.person_id, self.db_session)

    def _switch(self, active: bool) -> None:
        now = self.clock()
        if self._active:
            self.active_s += now - self._t_change
        else:
            self.standby_s += now - self._t_change
        self._active, self._t_change = active, now

    def _text(self, speaker: str, delta: str, start_ms) -> None:
        if not delta:
            return
        ms = start_ms if isinstance(start_ms, (int, float)) else -1
        gap = ms >= 0 and self._buf_ms >= 0 and ms - self._buf_ms > TURN_GAP_MS
        if speaker != self._buf_speaker or gap:
            self._flush()
            self._buf_speaker = speaker
        self._buf.append(delta)
        if ms >= 0:
            self._buf_ms = ms

    def _flush(self) -> None:
        text = "".join(self._buf).strip()
        speaker, self._buf, self._buf_ms = self._buf_speaker, [], -1
        if not text or self.db_session is None:
            return
        if self.settings().save_transcripts:
            self.db.add_utterance(self.db_session, speaker, text, self.person_id if speaker == "person" else None)
        if speaker == "robot":
            if self.status is not None:
                self.status.last_said = text
            return
        if self.status is not None:
            self.status.last_heard = text
        self.stats.add(text)
        person = self.db.get_person(self.person_id) if self.person_id else None
        if person and safety.is_minor(person):
            word = safety.concern(text)
            if word:
                self.db.add_alert("concern", f"「{word}」という言葉がありました：{text}", self.person_id,
                                  self.db_session)

    # -- every second (robot main thread) -------------------------------------------
    def tick(self) -> None:
        now = self.clock()
        with self._lock:
            s = self.settings()
            if self.state == "starting" and now - self._t_state > START_TIMEOUT_S:
                self.error = "スマホから OpenAI につながりませんでした"
                self._reset()
                self._closed_at = now
            elif self.state == "live":
                last = max((self.last_seen.get(pid, 0.0) for pid in self.present), default=0.0)
                if now - last > s.live_leave_minutes * 60:
                    self.stop("left")
                elif self._goodbye_at and now - self._goodbye_at > GOODBYE_S:
                    self.stop("daily_limit")
                elif (not self._goodbye_at and s.live_daily_minutes
                      and self.used_today_s() >= s.live_daily_minutes * 60):
                    self._goodbye_at = now
                    self._append(GOODBYE)
            elif self.state == "closing" and now - self._t_state > CLOSE_TIMEOUT_S:
                self._finish(self._end_reason or "close_timeout")

    def stop(self, reason: str) -> None:
        with self._lock:
            self._end_reason = reason
            if self.state == "starting" and not self.live_id:
                # no session yet: tell the phone, and refuse its offer if it still comes
                self.phone.send_json({"type": "live_stop"})
                self._reset()
                self._closed_at = self.clock()
                return
            if self.state != "live":
                return
            self.state, self._t_state = "closing", self.clock()
            if not self.phone.send_json({"type": "live_stop"}):
                self._finish(reason)

    def phone_gone(self) -> None:
        with self._lock:
            if self.state == "starting":
                self._reset()
            elif self.state in ("live", "closing"):
                self._finish("phone_gone")

    def _finish(self, reason: str) -> None:
        if self.state not in ("live", "closing"):
            return
        now = self.clock()
        self._flush()
        self._switch(self._active)
        seconds = now - self._t_start
        cost = cost_usd(self.active_s, self.standby_s)
        cost = max(cost, cost_usd(START_SECONDS, 0))  # starting is billed even if it ends at once
        self.db.add_usage(MODEL, "live", 0, 0, 0, 0, cost)
        pid = self.person_id
        self.stats.seconds = seconds
        change = ""
        if pid and self.db.get_person(pid):
            self.db.add_talk_time(pid, datetime.now().date().isoformat(), seconds)
            level = self.level(pid)
            since = level.updated_at if self.db.live_level(pid) else ""
            recent = self.db.live_talks(pid, since_iso=since, limit=levels.WINDOW - 1)
            stats = self.stats
            row = dict(session_id=self.db_session, person_id=pid, started_at=self._started_at_iso,
                       seconds=round(seconds, 1), active_seconds=round(self.active_s, 1),
                       standby_seconds=round(self.standby_s, 1), turns=stats.turns,
                       english_words=stats.english_words, japanese_chars=stats.japanese_chars,
                       asked_again=stats.asked_again, end_reason=reason)
            new, change = levels.adjust(level, [*recent, row])
            row["level_change"] = change
            self.db.add_live_talk(**row)
            if change:
                self.db.set_live_level(pid, new.vocab, new.speed, new.english_pct, new.auto_adjust)
                self.db.add_utterance(self.db_session, "event", f"話し方のレベル：{change}（{new.describe()}）")
            if reason == "content":
                self.db.add_alert("filter", "安全のための仕組みで会話が終了しました", pid, self.db_session)
        if self.db_session is not None:
            minutes = seconds / 60
            name = (self.db.get_person(pid) or {}).get("name", "") if pid else ""
            self.db.end_session(self.db_session, f"GPT-Live・{name}・{minutes:.1f} 分（{_REASONS.get(reason, reason)}）"
                                + (f"・{change}" if change else ""))
        if self.status is not None:
            self.status.in_conversation, self.status.current_person = False, None
        log.info("live: closed (%s) after %.0f s, about $%.3f", reason, seconds, cost)
        self._reset()
        self._closed_at = now

    # -- for the parent app ---------------------------------------------------------
    def report(self) -> dict:
        s = self.settings()
        with self._lock:
            name = (self.db.get_person(self.person_id) or {}).get("name") if self.person_id else None
            return {
                "state": self.state, "person": name, "standby": self.state == "live" and not self._active,
                "minutes_today": round(self.used_today_s() / 60, 1), "limit_minutes": s.live_daily_minutes,
                "error": self.error,
                "blocked": [{"person_id": pid, "why": why} for pid, why in self.blocked.items()],
            }


_REASONS = {"left": "いなくなった", "child": "13 歳未満の人が見えた", "daily_limit": "今日の上限",
            "close_requested": "終了", "content": "安全のための停止", "expired": "時間切れ",
            "remote_hangup": "相手側で終了", "connection_lost": "接続が切れた", "phone_gone": "スマホが閉じた",
            "close_timeout": "終了", "stopped": "終了", "parent": "保護者アプリで終了"}


def _age(person: dict) -> str:
    return f" (age {person['age']})" if person.get("age") is not None else ""
