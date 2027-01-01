"""Parent app backend. Runs on the robot; open http://<robot-ip>:8000 on a phone.

Protected by a parent PIN. Only meant for the home network.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, File, Header, HTTPException, UploadFile, WebSocket
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError

from ..robot import Robot

STATIC = Path(__file__).parent / "static"
USD_TO_JPY = 150


class PinIn(BaseModel):
    pin: str = Field(min_length=4, max_length=12, pattern=r"^\d+$")


class PinChange(BaseModel):
    old_pin: str
    new_pin: str = Field(min_length=4, max_length=12, pattern=r"^\d+$")


class PersonIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    role: Literal["child", "parent", "other"] = "child"
    age: int | None = Field(default=None, ge=0, le=120)
    english_level: Literal["beginner", "elementary", "intermediate"] = "beginner"
    interests: list[str] = Field(default_factory=list, max_length=20)
    notes: str = Field(default="", max_length=500)


class LevelIn(BaseModel):
    vocab: int = Field(ge=1, le=5)
    speed: int = Field(ge=1, le=5)
    english_pct: int = Field(ge=0, le=100)
    auto_adjust: bool = True


class LiveOffer(BaseModel):
    person_id: int
    sdp: str = Field(min_length=10, max_length=100_000)


def _hash(pin: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", pin.encode(), salt.encode(), 200_000).hex()


def create_app(robot: Robot) -> FastAPI:
    app = FastAPI(title="Mochi parent app")
    db = robot.db

    def tokens() -> set[str]:
        return set(json.loads(db.kv_get("tokens") or "[]"))

    def check_pin(pin: str) -> bool:
        stored = db.kv_get("pin")
        if not stored:
            return False
        salt, digest = stored.split(":")
        return hmac.compare_digest(_hash(pin, salt), digest)

    def set_pin(pin: str) -> None:
        salt = secrets.token_hex(8)
        db.kv_set("pin", f"{salt}:{_hash(pin, salt)}")

    def issue_token() -> str:
        token = secrets.token_urlsafe(24)
        db.kv_set("tokens", json.dumps(sorted(tokens() | {token})[-10:]))
        return token

    def auth(authorization: str = Header(default="")) -> None:
        token = authorization.removeprefix("Bearer ").strip()
        if not token or token not in tokens():
            raise HTTPException(401, "ログインしてください")

    def person_or_404(person_id: int) -> dict:
        person = db.get_person(person_id)
        if not person:
            raise HTTPException(404, "見つかりません")
        return person

    # -- login -------------------------------------------------------------
    @app.get("/api/setup")
    def setup_status():
        return {"pin_set": db.kv_get("pin") is not None, "robot_name": robot.settings().robot_name}

    @app.post("/api/setup")
    def setup(body: PinIn):
        if db.kv_get("pin"):
            raise HTTPException(409, "PIN はすでに設定されています")
        set_pin(body.pin)
        return {"token": issue_token()}

    failures: list[float] = []

    @app.post("/api/login")
    def login(body: PinIn):
        now = time.monotonic()
        failures[:] = [t for t in failures if now - t < 300]
        if len(failures) >= 5:
            raise HTTPException(429, "PIN を何度も間違えたため、5 分ほど待ってからお試しください")
        if not check_pin(body.pin):
            failures.append(now)
            raise HTTPException(401, "PIN が違います")
        return {"token": issue_token()}

    @app.post("/api/pin", dependencies=[Depends(auth)])
    def change_pin(body: PinChange):
        if not check_pin(body.old_pin):
            raise HTTPException(401, "今の PIN が違います")
        set_pin(body.new_pin)
        db.kv_set("tokens", "[]")
        return {"token": issue_token()}

    # -- status ------------------------------------------------------------
    @app.get("/api/status", dependencies=[Depends(auth)])
    def status():
        now = datetime.now()
        s = robot.settings()
        month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        today = now.date().isoformat()
        month_cost = db.cost_since(month_start.isoformat(timespec="seconds"))
        people = db.list_people()
        st = robot.status
        return {
            "robot_name": s.robot_name,
            "mic": st.mic, "camera": st.camera,
            "in_conversation": st.in_conversation,
            "current_person": st.current_person,
            "visible_people": st.visible_people,
            "last_heard": st.last_heard, "last_said": st.last_said,
            "latency": st.latency_summary(),
            "quiet_hours": s.in_quiet_hours(now),
            "month_cost_usd": round(month_cost, 4),
            "month_cost_jpy": round(month_cost * USD_TO_JPY),
            "budget_usd": s.monthly_budget_usd,
            "live": robot.live.report() if robot.live is not None else None,
            "unseen_alerts": sum(1 for a in db.alerts(100) if not a["seen"]),
            "talk_today": [
                {"person_id": p["id"], "name": p["name"],
                 "minutes": round(db.talk_seconds(p["id"], today) / 60, 1),
                 # with GPT-Live the limit is for the whole family (shown in its own card)
                 "limit": s.daily_limit_minutes if p["role"] == "child" and robot.live is None else 0}
                for p in people
            ],
        }

    # -- settings ----------------------------------------------------------
    @app.get("/api/settings", dependencies=[Depends(auth)])
    def get_settings():
        return robot.settings().model_dump()

    @app.put("/api/settings", dependencies=[Depends(auth)])
    def put_settings(changes: dict):
        try:
            s = robot.settings_store.update(changes)
        except (ValidationError, ValueError) as e:
            raise HTTPException(422, f"設定値が正しくありません: {e}") from e
        robot.apply_settings()
        return s.model_dump()

    # -- people ------------------------------------------------------------
    @app.get("/api/people", dependencies=[Depends(auth)])
    def list_people():
        return db.list_people()

    @app.post("/api/people", dependencies=[Depends(auth)], status_code=201)
    def add_person(body: PersonIn):
        return person_or_404(db.add_person(**body.model_dump()))

    @app.get("/api/people/{person_id}", dependencies=[Depends(auth)])
    def get_person(person_id: int):
        person = person_or_404(person_id)
        person["memories"] = db.memories(person_id, limit=50)
        person["face_count"] = sum(1 for pid, _ in db.embeddings("face") if pid == person_id)
        person["voice_count"] = sum(1 for pid, _ in db.embeddings("voice") if pid == person_id)
        return person

    @app.put("/api/people/{person_id}", dependencies=[Depends(auth)])
    def update_person(person_id: int, body: PersonIn):
        person_or_404(person_id)
        db.update_person(person_id, **body.model_dump())
        return person_or_404(person_id)

    @app.delete("/api/people/{person_id}", dependencies=[Depends(auth)])
    def delete_person(person_id: int):
        person_or_404(person_id)
        db.delete_person(person_id)  # also deletes face/voice features and memories
        return {"ok": True}

    def enroll(fn, *args):
        try:
            fn(*args)
        except (ValueError, RuntimeError, FileNotFoundError) as e:
            raise HTTPException(400, str(e)) from e
        return {"ok": True}

    @app.post("/api/people/{person_id}/face", dependencies=[Depends(auth)])
    async def add_face_photo(person_id: int, photo: UploadFile = File(...)):
        person_or_404(person_id)
        data = await photo.read()
        if len(data) > 15_000_000:
            raise HTTPException(413, "写真が大きすぎます")
        return enroll(robot.enroll_face_image, person_id, data)  # photo is not saved

    @app.post("/api/people/{person_id}/face/capture", dependencies=[Depends(auth)])
    def add_face_camera(person_id: int):
        person_or_404(person_id)
        return enroll(robot.enroll_face_camera, person_id)

    @app.post("/api/people/{person_id}/voice/record", dependencies=[Depends(auth)])
    def add_voice_robot_mic(person_id: int, seconds: float = 6.0):
        person_or_404(person_id)
        return enroll(robot.enroll_voice_mic, person_id, min(max(seconds, 3.0), 15.0))

    @app.post("/api/people/{person_id}/voice", dependencies=[Depends(auth)])
    async def add_voice_file(person_id: int, audio: UploadFile = File(...)):
        person_or_404(person_id)
        return enroll(robot.enroll_voice_wav, person_id, await audio.read())

    @app.delete("/api/people/{person_id}/{kind}", dependencies=[Depends(auth)])
    def clear_features(person_id: int, kind: Literal["face", "voice"]):
        person_or_404(person_id)
        db.clear_embeddings(person_id, kind)
        return {"ok": True}

    # -- GPT-Live: each person's way of speaking ------------------------------
    def level_out(person_id: int) -> dict:
        from ..live import levels, safety

        person = person_or_404(person_id)
        row = db.live_level(person_id)
        level = (levels.Level(row["vocab"], row["speed"], row["english_pct"], bool(row["auto_adjust"]),
                              row["updated_at"]) if row else levels.default_level(person))
        ok, why = safety.can_talk(person)
        return {"vocab": level.vocab, "speed": level.speed, "english_pct": level.english_pct,
                "auto_adjust": level.auto_adjust, "updated_at": level.updated_at, "saved": bool(row),
                "describe": level.describe(), "can_talk": ok, "why_not": why,
                "vocab_names": levels.VOCAB_NAMES, "speed_names": levels.SPEED_NAMES,
                "talks": db.live_talks(person_id, limit=10)}

    @app.get("/api/people/{person_id}/level", dependencies=[Depends(auth)])
    def get_level(person_id: int):
        return level_out(person_id)

    @app.put("/api/people/{person_id}/level", dependencies=[Depends(auth)])
    def put_level(person_id: int, body: LevelIn):
        person_or_404(person_id)
        db.set_live_level(person_id, body.vocab, body.speed, body.english_pct, body.auto_adjust)
        return level_out(person_id)

    # -- things the parents should look at --------------------------------------
    @app.get("/api/alerts", dependencies=[Depends(auth)])
    def alerts():
        return db.alerts(100)

    @app.post("/api/alerts/{alert_id}/seen", dependencies=[Depends(auth)])
    def alert_seen(alert_id: int):
        db.mark_alert_seen(alert_id)
        return {"ok": True}

    # -- GPT-Live: the phone's WebRTC offer -> OpenAI (the key stays on this PC) ----
    @app.post("/api/live/session", dependencies=[Depends(auth)])
    def live_session(body: LiveOffer):
        from ..live.openai_live import LiveError

        if robot.live is None:
            raise HTTPException(409, "Mochi が GPT-Live で起動していません")
        try:
            return {"sdp": robot.live.make_session(body.person_id, body.sdp)}
        except LiveError as e:
            raise HTTPException(409 if "ときではありません" in str(e) else 502, str(e)) from e

    @app.delete("/api/memories/{memory_id}", dependencies=[Depends(auth)])
    def delete_memory(memory_id: int):
        db.delete_memory(memory_id)
        return {"ok": True}

    # -- logs & costs --------------------------------------------------------
    @app.get("/api/sessions", dependencies=[Depends(auth)])
    def sessions(limit: int = 30):
        return db.list_sessions(min(limit, 200))

    @app.get("/api/sessions/{session_id}", dependencies=[Depends(auth)])
    def session(session_id: int):
        return db.session_utterances(session_id)

    @app.get("/api/usage", dependencies=[Depends(auth)])
    def usage(days: int = 31):
        since = (datetime.now() - timedelta(days=min(days, 366))).date().isoformat()
        rows = db.daily_costs(since)
        for r in rows:
            r["cost_jpy"] = round(r["cost_usd"] * USD_TO_JPY, 1)
        return {"usd_to_jpy": USD_TO_JPY, "days": rows}

    # -- robot actions -------------------------------------------------------
    @app.post("/api/robot/end-conversation", dependencies=[Depends(auth)])
    def end_conversation():
        robot.events.put(("end",))
        return {"ok": True}

    # -- the phone app itself ------------------------------------------------
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    # -- a phone as the robot (python -m mochi run --phone) -------------------
    @app.get("/phone")
    def phone_page():
        return FileResponse(STATIC / "phone.html")

    @app.websocket("/ws/phone")
    async def phone_socket(ws: WebSocket):
        await ws.accept()
        try:
            first = await ws.receive_json()
        except Exception:  # noqa: BLE001 - not our page
            await ws.close(code=4400)
            return
        if not isinstance(first, dict) or first.get("token") not in tokens():
            await ws.close(code=4401, reason="ログインしてください")
            return
        if robot.phone is None:
            await ws.close(code=4409, reason="Mochi がスマホモードで起動していません")
            return
        await robot.phone.serve(ws, getattr(robot.speaker.voice, "SAMPLE_RATE", 24000))

    @app.get("/manifest.webmanifest")
    def manifest():
        return FileResponse(STATIC / "manifest.webmanifest", media_type="application/manifest+json")

    return app
