"""Robot settings. Parents change these from the phone app; they are stored in the database."""

from __future__ import annotations

from datetime import datetime, time
from typing import Literal

from pydantic import BaseModel, Field


class Settings(BaseModel):
    # Character
    robot_name: str = "Mochi"
    robot_character: str = "a small, fluffy, cheerful teddy bear who loves to play and learn"

    # AI model ("fast and smart": Sonnet 5.5 with low effort keeps replies quick)
    model: str = "claude-sonnet-5-5"
    effort: Literal["low", "medium", "high"] = "low"
    refusal_fallback: bool = True
    # Answer without extended thinking (Sonnet 5.5 only): a faster first word. Effort still applies.
    quick_reply: bool = True
    max_reply_tokens: int = Field(default=2048, ge=256, le=16000)

    # Voice
    speech_rate: float = Field(default=0.9, ge=0.5, le=1.5)
    end_of_turn_silence_ms: int = Field(default=1200, ge=400, le=4000)
    barge_in: bool = True
    # Someone talking while clearly turned away from the robot (to a parent, a sibling) does not
    # stop it. Only when the camera sees every face in view turned away.
    ignore_side_talk: bool = True
    # "What's this?": when the child asks about something, the camera's picture goes to the AI
    # (only for that question; pictures are never saved)
    show_and_tell: bool = True

    # Robot-initiated talk
    proactive_enabled: bool = True
    proactive_cooldown_minutes: int = Field(default=30, ge=1, le=24 * 60)
    absence_before_greeting_minutes: int = Field(default=60, ge=1, le=24 * 60)
    idle_invite_minutes: int = Field(default=0, ge=0, le=24 * 60)  # 0 = off
    silence_nudge_seconds: int = Field(default=10, ge=0, le=120)  # 0 = off

    # Limits and safety
    quiet_hours_start: str = "20:30"
    quiet_hours_end: str = "07:00"
    daily_limit_minutes: int = Field(default=45, ge=0, le=24 * 60)  # per child, 0 = no limit
    session_idle_minutes: int = Field(default=5, ge=1, le=120)
    monthly_budget_usd: float = Field(default=33.0, ge=0)  # about 5,000 yen
    save_transcripts: bool = True

    # GPT-Live (one OpenAI model hears, thinks and speaks; used when started with --brain live)
    live_voice: str = "vesper"
    # Wait for speech before the model starts (no charge for the first silence). Turn off if
    # Mochi doesn't greet first: then it starts at once (the first silence is charged).
    live_wait_for_speech: bool = True
    live_greet: bool = True  # Mochi speaks first when it sees someone
    live_idle_timeout_s: int = Field(default=20, ge=5, le=60)  # silent this long -> standby
    live_leave_minutes: float = Field(default=3.0, ge=0.5, le=30)  # face not seen this long -> hang up
    live_daily_minutes: int = Field(default=30, ge=0, le=24 * 60)  # whole family per day, 0 = no limit
    # Raise the pitch and formants of the voice on the phone to sound like a child (0 = as is).
    child_voice_strength: int = Field(default=50, ge=0, le=100)

    # Recognition thresholds (cosine similarity)
    face_match_threshold: float = Field(default=0.40, ge=0.0, le=1.0)
    voice_match_threshold: float = Field(default=0.75, ge=0.0, le=1.0)

    def in_quiet_hours(self, now: datetime) -> bool:
        start, end = _parse_hhmm(self.quiet_hours_start), _parse_hhmm(self.quiet_hours_end)
        t = now.time()
        if start == end:
            return False
        if start < end:
            return start <= t < end
        return t >= start or t < end  # spans midnight


def _parse_hhmm(value: str) -> time:
    h, m = value.split(":")
    return time(int(h), int(m))


class SettingsStore:
    """Loads and saves Settings in the key-value table."""

    KEY = "settings"

    def __init__(self, db) -> None:
        self._db = db

    def load(self) -> Settings:
        raw = self._db.kv_get(self.KEY)
        if not raw:
            return Settings()
        return Settings.model_validate_json(raw)

    def save(self, settings: Settings) -> None:
        self._db.kv_set(self.KEY, settings.model_dump_json())

    def update(self, changes: dict) -> Settings:
        merged = self.load().model_dump() | changes
        settings = Settings.model_validate(merged)
        for key in ("quiet_hours_start", "quiet_hours_end"):
            _parse_hhmm(getattr(settings, key))  # raises ValueError if malformed
        self.save(settings)
        return settings
