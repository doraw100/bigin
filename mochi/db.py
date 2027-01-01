"""SQLite storage. Everything (family, face/voice features, memories, logs) stays on the robot."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np

SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS people (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'child',          -- child | parent | other
    age INTEGER,
    english_level TEXT NOT NULL DEFAULT 'beginner',
    interests TEXT NOT NULL DEFAULT '[]',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS embeddings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    person_id INTEGER NOT NULL REFERENCES people(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,                          -- face | voice
    vec BLOB NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    person_id INTEGER NOT NULL REFERENCES people(id) ON DELETE CASCADE,
    text TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    ended_at TEXT,
    summary TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS utterances (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    ts TEXT NOT NULL,
    speaker TEXT NOT NULL,                       -- robot | person | event
    person_id INTEGER,
    text TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    model TEXT NOT NULL,
    purpose TEXT NOT NULL,
    input_tokens INTEGER NOT NULL,
    cache_read_tokens INTEGER NOT NULL,
    cache_write_tokens INTEGER NOT NULL,
    output_tokens INTEGER NOT NULL,
    cost_usd REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS talk_time (
    person_id INTEGER NOT NULL REFERENCES people(id) ON DELETE CASCADE,
    day TEXT NOT NULL,
    seconds REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (person_id, day)
);

-- GPT-Live: how Mochi speaks to each person (parents can change it; it also grows slowly)
CREATE TABLE IF NOT EXISTS live_levels (
    person_id INTEGER PRIMARY KEY REFERENCES people(id) ON DELETE CASCADE,
    vocab INTEGER NOT NULL,
    speed INTEGER NOT NULL,
    english_pct INTEGER NOT NULL,
    auto_adjust INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL
);

-- GPT-Live: one row per conversation (what the person said, in numbers; the words are in utterances)
CREATE TABLE IF NOT EXISTS live_talks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER,
    person_id INTEGER NOT NULL REFERENCES people(id) ON DELETE CASCADE,
    started_at TEXT NOT NULL,
    seconds REAL NOT NULL DEFAULT 0,
    active_seconds REAL NOT NULL DEFAULT 0,
    standby_seconds REAL NOT NULL DEFAULT 0,
    turns INTEGER NOT NULL DEFAULT 0,
    english_words INTEGER NOT NULL DEFAULT 0,
    japanese_chars INTEGER NOT NULL DEFAULT 0,
    asked_again INTEGER NOT NULL DEFAULT 0,
    end_reason TEXT NOT NULL DEFAULT '',
    level_change TEXT NOT NULL DEFAULT ''
);

-- Things the parents should look at (a teenager's worrying words, a conversation stopped by the safety filter)
CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    person_id INTEGER,
    session_id INTEGER,
    kind TEXT NOT NULL,
    text TEXT NOT NULL,
    seen INTEGER NOT NULL DEFAULT 0
);
"""


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


class Database:
    def __init__(self, path: str | Path) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._lock = threading.RLock()
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._conn.commit()

    # -- helpers ---------------------------------------------------------
    def execute(self, sql: str, params: tuple | dict = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self._conn.execute(sql, params)
            self._conn.commit()
            return cur

    def query(self, sql: str, params: tuple | dict = ()) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self._conn.execute(sql, params).fetchall()]

    def query_one(self, sql: str, params: tuple | dict = ()) -> dict[str, Any] | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    # -- key/value -------------------------------------------------------
    def kv_get(self, key: str) -> str | None:
        row = self.query_one("SELECT value FROM kv WHERE key = ?", (key,))
        return row["value"] if row else None

    def kv_set(self, key: str, value: str) -> None:
        self.execute(
            "INSERT INTO kv(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    # -- people ----------------------------------------------------------
    def add_person(self, name: str, role: str = "child", age: int | None = None,
                   english_level: str = "beginner", interests: list[str] | None = None,
                   notes: str = "") -> int:
        cur = self.execute(
            "INSERT INTO people(name, role, age, english_level, interests, notes, created_at)"
            " VALUES(?, ?, ?, ?, ?, ?, ?)",
            (name, role, age, english_level, json.dumps(interests or [], ensure_ascii=False), notes, now_iso()),
        )
        return int(cur.lastrowid)

    def get_person(self, person_id: int) -> dict[str, Any] | None:
        row = self.query_one("SELECT * FROM people WHERE id = ?", (person_id,))
        return _person(row) if row else None

    def list_people(self) -> list[dict[str, Any]]:
        rows = self.query(
            "SELECT p.*,"
            " (SELECT COUNT(*) FROM embeddings e WHERE e.person_id = p.id AND e.kind = 'face') AS face_count,"
            " (SELECT COUNT(*) FROM embeddings e WHERE e.person_id = p.id AND e.kind = 'voice') AS voice_count"
            " FROM people p ORDER BY p.id"
        )
        return [_person(r) for r in rows]

    def update_person(self, person_id: int, **fields: Any) -> None:
        allowed = {"name", "role", "age", "english_level", "interests", "notes"}
        fields = {k: v for k, v in fields.items() if k in allowed}
        if "interests" in fields:
            fields["interests"] = json.dumps(fields["interests"] or [], ensure_ascii=False)
        if not fields:
            return
        cols = ", ".join(f"{k} = ?" for k in fields)
        self.execute(f"UPDATE people SET {cols} WHERE id = ?", (*fields.values(), person_id))

    def delete_person(self, person_id: int) -> None:
        self.execute("DELETE FROM people WHERE id = ?", (person_id,))

    # -- face / voice features ------------------------------------------
    def add_embedding(self, person_id: int, kind: str, vec: np.ndarray) -> None:
        data = np.asarray(vec, dtype=np.float32).tobytes()
        self.execute(
            "INSERT INTO embeddings(person_id, kind, vec, created_at) VALUES(?, ?, ?, ?)",
            (person_id, kind, data, now_iso()),
        )

    def embeddings(self, kind: str) -> list[tuple[int, np.ndarray]]:
        rows = self.query("SELECT person_id, vec FROM embeddings WHERE kind = ?", (kind,))
        return [(r["person_id"], np.frombuffer(r["vec"], dtype=np.float32)) for r in rows]

    def clear_embeddings(self, person_id: int, kind: str) -> None:
        self.execute("DELETE FROM embeddings WHERE person_id = ? AND kind = ?", (person_id, kind))

    # -- memories --------------------------------------------------------
    def add_memory(self, person_id: int, text: str) -> None:
        self.execute("INSERT INTO memories(person_id, text, created_at) VALUES(?, ?, ?)",
                     (person_id, text, now_iso()))

    def memories(self, person_id: int, limit: int = 20) -> list[dict[str, Any]]:
        return self.query(
            "SELECT * FROM memories WHERE person_id = ? ORDER BY id DESC LIMIT ?", (person_id, limit)
        )

    def delete_memory(self, memory_id: int) -> None:
        self.execute("DELETE FROM memories WHERE id = ?", (memory_id,))

    # -- sessions / transcripts ------------------------------------------
    def start_session(self) -> int:
        return int(self.execute("INSERT INTO sessions(started_at) VALUES(?)", (now_iso(),)).lastrowid)

    def end_session(self, session_id: int, summary: str) -> None:
        self.execute("UPDATE sessions SET ended_at = ?, summary = ? WHERE id = ?",
                     (now_iso(), summary, session_id))

    def add_utterance(self, session_id: int, speaker: str, text: str, person_id: int | None = None) -> None:
        self.execute(
            "INSERT INTO utterances(session_id, ts, speaker, person_id, text) VALUES(?, ?, ?, ?, ?)",
            (session_id, now_iso(), speaker, person_id, text),
        )

    def list_sessions(self, limit: int = 30) -> list[dict[str, Any]]:
        return self.query(
            "SELECT s.*, (SELECT COUNT(*) FROM utterances u WHERE u.session_id = s.id) AS turns"
            " FROM sessions s ORDER BY s.id DESC LIMIT ?", (limit,)
        )

    def session_utterances(self, session_id: int) -> list[dict[str, Any]]:
        return self.query(
            "SELECT u.*, p.name AS person_name FROM utterances u LEFT JOIN people p ON p.id = u.person_id"
            " WHERE u.session_id = ? ORDER BY u.id", (session_id,)
        )

    # -- usage / costs ---------------------------------------------------
    def add_usage(self, model: str, purpose: str, input_tokens: int, cache_read: int,
                  cache_write: int, output_tokens: int, cost_usd: float) -> None:
        self.execute(
            "INSERT INTO usage(ts, model, purpose, input_tokens, cache_read_tokens, cache_write_tokens,"
            " output_tokens, cost_usd) VALUES(?, ?, ?, ?, ?, ?, ?, ?)",
            (now_iso(), model, purpose, input_tokens, cache_read, cache_write, output_tokens, cost_usd),
        )

    def cost_since(self, since_iso: str) -> float:
        row = self.query_one("SELECT COALESCE(SUM(cost_usd), 0) AS c FROM usage WHERE ts >= ?", (since_iso,))
        return float(row["c"]) if row else 0.0

    def daily_costs(self, since_iso: str) -> list[dict[str, Any]]:
        return self.query(
            "SELECT substr(ts, 1, 10) AS day, SUM(cost_usd) AS cost_usd, COUNT(*) AS requests"
            " FROM usage WHERE ts >= ? GROUP BY day ORDER BY day", (since_iso,)
        )

    # -- talk time -------------------------------------------------------
    def add_talk_time(self, person_id: int, day: str, seconds: float) -> None:
        self.execute(
            "INSERT INTO talk_time(person_id, day, seconds) VALUES(?, ?, ?)"
            " ON CONFLICT(person_id, day) DO UPDATE SET seconds = seconds + excluded.seconds",
            (person_id, day, seconds),
        )

    def talk_seconds(self, person_id: int, day: str) -> float:
        row = self.query_one("SELECT seconds FROM talk_time WHERE person_id = ? AND day = ?", (person_id, day))
        return float(row["seconds"]) if row else 0.0

    # -- GPT-Live levels, talks, alerts ------------------------------------
    def live_level(self, person_id: int) -> dict[str, Any] | None:
        return self.query_one("SELECT * FROM live_levels WHERE person_id = ?", (person_id,))

    def set_live_level(self, person_id: int, vocab: int, speed: int, english_pct: int, auto_adjust: bool) -> None:
        self.execute(
            "INSERT INTO live_levels(person_id, vocab, speed, english_pct, auto_adjust, updated_at)"
            " VALUES(?, ?, ?, ?, ?, ?) ON CONFLICT(person_id) DO UPDATE SET vocab = excluded.vocab,"
            " speed = excluded.speed, english_pct = excluded.english_pct, auto_adjust = excluded.auto_adjust,"
            " updated_at = excluded.updated_at",
            (person_id, vocab, speed, english_pct, int(auto_adjust), now_iso()),
        )

    def add_live_talk(self, **row: Any) -> int:
        cols = ", ".join(row)
        marks = ", ".join("?" for _ in row)
        return int(self.execute(f"INSERT INTO live_talks({cols}) VALUES({marks})", tuple(row.values())).lastrowid)

    def live_talks(self, person_id: int, since_iso: str = "", limit: int = 20) -> list[dict[str, Any]]:
        rows = self.query(
            "SELECT * FROM live_talks WHERE person_id = ? AND started_at >= ? ORDER BY id DESC LIMIT ?",
            (person_id, since_iso, limit),
        )
        return rows[::-1]

    def live_seconds_since(self, since_iso: str) -> float:
        row = self.query_one("SELECT COALESCE(SUM(seconds), 0) AS s FROM live_talks WHERE started_at >= ?",
                             (since_iso,))
        return float(row["s"]) if row else 0.0

    def add_alert(self, kind: str, text: str, person_id: int | None = None, session_id: int | None = None) -> None:
        self.execute("INSERT INTO alerts(ts, person_id, session_id, kind, text) VALUES(?, ?, ?, ?, ?)",
                     (now_iso(), person_id, session_id, kind, text))

    def alerts(self, limit: int = 50) -> list[dict[str, Any]]:
        return self.query(
            "SELECT a.*, p.name AS person_name FROM alerts a LEFT JOIN people p ON p.id = a.person_id"
            " ORDER BY a.id DESC LIMIT ?", (limit,)
        )

    def mark_alert_seen(self, alert_id: int) -> None:
        self.execute("UPDATE alerts SET seen = 1 WHERE id = ?", (alert_id,))


def _person(row: dict[str, Any]) -> dict[str, Any]:
    row = dict(row)
    row["interests"] = json.loads(row.get("interests") or "[]")
    return row
