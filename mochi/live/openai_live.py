"""Creating a GPT-Live session (server side of the WebRTC connection).

Checked against the OpenAI docs on 2026-12-17
(https://developers.openai.com/api/docs/guides/live-conversations, .../voice-latency-cost,
.../models/gpt-live-1.1):
- The browser makes the WebRTC offer (mic track + data channel "oai-events") and sends it to
  this server. The server, with the project API key, calls POST /v1/live/sessions with
  {"session": {...}, "transport": {"type": "webrtc", "sdp": offer}} and gets HTTP 201 with
  {"session": {"id": ...}, "transport": {"type": "webrtc", "sdp": answer}}. No key reaches the phone.
- "audio.format" must be left out for WebRTC. Delegation left out = no backend model.
- session.wake_policy.type = "speech": inference waits for speech. session.idle_timeout_s
  (5-60): back to standby after that many seconds without speech (session.paused / .resumed).
- Price: active $0.05/min, standby $0.02/min, billed per second; creating a WebRTC session
  bills 15 s while it starts (credited once it runs). Closing (session.close) stops billing.
"""

from __future__ import annotations

import os
from typing import Any

API_URL = "https://api.openai.com/v1/live/sessions"
MODEL = "gpt-live-1.1"
ACTIVE_USD_PER_MIN = 0.05
STANDBY_USD_PER_MIN = 0.02
START_SECONDS = 15  # billed when a session is created (credited once it runs)
# The built-in voices (API names) listed for GPT-Live on 2026-12-17.
VOICES = ("vesper", "ripple", "willow", "brise", "nira", "harema", "pearl", "quartz", "halo", "stone",
          "gleam", "meridian", "bossa", "tempo", "beacon", "delta", "cinder", "calandria", "compas",
          "hornero", "luciernaga", "destello", "nuri", "juni", "flitz", "sillage", "shida", "noeul")


class LiveError(RuntimeError):
    """OpenAI refused or could not be reached. The message is for the parents (Japanese)."""


def configured() -> bool:
    return bool(os.environ.get("OPENAI_API_KEY"))


def cost_usd(active_s: float, standby_s: float) -> float:
    return active_s / 60 * ACTIVE_USD_PER_MIN + standby_s / 60 * STANDBY_USD_PER_MIN


def build_session(instructions: str, voice: str, idle_timeout_s: int, greeting: str | None = None,
                  wait_for_speech: bool = True) -> dict[str, Any]:
    session: dict[str, Any] = {
        "model": MODEL,
        "instructions": instructions,
        "audio": {"output": {"voice": voice}},
        "idle_timeout_s": int(min(60, max(5, idle_timeout_s))),
    }
    if wait_for_speech:
        session["wake_policy"] = {"type": "speech"}
    if greeting:
        # The docs: startup instructions make the model greet, but don't guarantee it speaks.
        session["input"] = [{"type": "message", "role": "developer",
                             "content": [{"type": "input_text", "text": greeting}]}]
    return session


def create_session(sdp: str, session: dict[str, Any], client=None, timeout: float = 20.0) -> tuple[str, str]:
    """Send the phone's offer; returns (session id, SDP answer for the phone)."""
    import httpx

    key = os.environ.get("OPENAI_API_KEY")
    if not key:
        raise LiveError("OpenAI の API キーが登録されていません（set-openai-key.cmd で登録）")
    body = {"session": session, "transport": {"type": "webrtc", "sdp": sdp}}
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    try:
        if client is None:
            with httpx.Client(timeout=timeout) as c:
                r = c.post(API_URL, json=body, headers=headers)
        else:
            r = client.post(API_URL, json=body, headers=headers)
    except httpx.HTTPError as e:
        raise LiveError(f"OpenAI につながりませんでした（{type(e).__name__}）") from e
    if r.status_code not in (200, 201):
        try:
            message = r.json().get("error", {}).get("message", "")
        except ValueError:
            message = r.text[:200]
        hint = {401: "キーが正しくありません", 403: "このキーでは使えません", 429: "使いすぎか、同時に使える数を超えました"}
        raise LiveError(f"OpenAI が会話を始めませんでした（{r.status_code} {hint.get(r.status_code, '')}）: {message}")
    data = r.json()
    try:
        return data["session"]["id"], data["transport"]["sdp"]
    except (KeyError, TypeError) as e:
        raise LiveError("OpenAI の返事の形が想定と違いました") from e
