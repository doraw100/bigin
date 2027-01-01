"""A phone as Mochi's ears, mouth and eyes (for trying Mochi before the robot body exists).

The phone opens https://<this PC>:8443/phone in Chrome. Over one WebSocket:
  phone -> PC   binary, first byte 1: microphone, 16 kHz mono 16-bit PCM
                binary, first byte 2: a JPEG picture from the front camera
  PC -> phone   binary: Mochi's voice, 16-bit PCM at the rate given in "hello"
                text (JSON): {"type": "hello", ...} once, {"type": "stop"} to stop talking at once

With GPT-Live (`live` set, python -m mochi run --phone --brain live) the phone talks to OpenAI
directly over WebRTC and sends no microphone sound here; only the camera pictures come, and
  PC -> phone   {"type": "live_start" | "live_stop" | "live_append" | "voice_fx", ...}
  phone -> PC   {"type": "live_event", "event": {...}} (the session's events, see live.manager)

Everything else (hearing, thinking, making the voice) stays on the PC, so the phone only
needs a browser. Browsers allow the mic and camera only over https, hence a home-made
certificate (`ensure_certificate`); nothing goes through outside services.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import ipaddress
import json
import logging
import socket
import threading
import time
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)

MIC, PICTURE = 1, 2
# Send the next sentence this long before the phone finishes the current one: no gap
# between sentences even when Wi-Fi is a little slow.
LEAD_S = 0.15


class PhoneLink:
    """The one phone that is connected now (a new one replaces it)."""

    def __init__(self) -> None:
        self.mic = None      # Microphone(remote=True)
        self.camera = None   # Camera(device=None)
        self.live = None     # live.manager.LiveManager: GPT-Live instead of the turn-by-turn voice
        self.voice_fx = 0    # how much the phone raises GPT-Live's voice (0-100)
        self._ws = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._end = 0.0      # when (time.monotonic) the phone will have said everything sent
        self._lock = threading.Lock()
        self._playing = False      # the phone says its speaker is playing Mochi's voice now
        self._quiet_at = 0.0       # when it last said it stopped
        self._cleared = False      # barge-in: nothing more to say until the next sentence

    @property
    def connected(self) -> bool:
        return self._ws is not None

    # -- called from the WebSocket (server thread) ---------------------------
    async def serve(self, ws, sample_rate: int) -> None:
        old = self._ws
        self._ws, self._loop = ws, asyncio.get_running_loop()
        self._end = 0.0
        if old is not None:
            try:
                await old.close(code=4000, reason="別のスマホがつながりました")
            except Exception:  # noqa: BLE001 - the old one may be gone already
                pass
        await ws.send_text(json.dumps({"type": "hello", "rate": sample_rate,
                                       "camera": self.camera is not None, "live": self.live is not None,
                                       "voice_fx": self.voice_fx}))
        print("スマホがつながりました。スマホに話しかけてください。", flush=True)
        try:
            while True:
                msg = await ws.receive()
                if msg.get("type") == "websocket.disconnect":
                    break
                if msg.get("text"):
                    self._on_text(msg["text"])
                    continue
                data = msg.get("bytes")
                if not data:
                    continue
                if data[0] == MIC and self.mic is not None:
                    pcm = np.frombuffer(data[1:len(data) - (len(data) - 1) % 2], dtype="<i2")
                    self.mic.push(pcm.astype(np.float32) / 32768.0)
                elif data[0] == PICTURE and self.camera is not None:
                    self.camera.push_jpeg(data[1:])
        finally:
            if self._ws is ws:
                self._ws = None
                self._playing = False
                if self.live is not None:
                    self.live.phone_gone()
                print("スマホとの接続が切れました。スマホでページを開き直すと、またつながります。", flush=True)

    def _on_text(self, text: str) -> None:
        try:
            msg = json.loads(text)
        except ValueError:
            return
        if msg.get("type") == "live_event" and self.live is not None:
            if isinstance(msg.get("event"), dict):
                self.live.on_event(msg["event"])
            return
        if msg.get("type") == "playing":
            if msg.get("on"):
                self._playing = not self._cleared
            else:
                self._playing, self._quiet_at = False, time.monotonic()

    # -- for the microphone (mic thread) -------------------------------------
    # The phone's mic hears the phone's speaker a moment later (and the sound reaches the PC
    # later still): keep treating it as Mochi's voice for a short while after it stops.
    TAIL_S = 0.5

    def speaking(self) -> bool:
        """Is Mochi's voice coming out of the phone (or about to, or still echoing)?"""
        if self._ws is None or self._cleared:
            return False
        now = time.monotonic()
        return self._playing or now < self._quiet_at + self.TAIL_S or now < self._end + self.TAIL_S

    def echo_audible(self) -> bool:
        """Only these moments teach the mic how loud Mochi's own voice is (not the silence
        before the phone starts playing)."""
        return self._playing

    # -- called by the voice (speaker thread) --------------------------------
    def play(self, audio: np.ndarray, sample_rate: int) -> float:
        """Send a sentence. Returns the time.monotonic() at which to send the next one."""
        seconds = len(audio) / sample_rate
        now = time.monotonic()
        with self._lock:
            self._cleared = False
            start = max(now, self._end)
            self._end = start + seconds
            end = self._end
        pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype("<i2").tobytes()
        if not self._send(pcm):
            return now  # no phone: nobody to talk to, don't wait
        return end - LEAD_S

    def clear(self) -> None:
        """Barge-in: the phone throws away what it hasn't said yet."""
        with self._lock:
            self._end = 0.0
            self._cleared, self._playing = True, False
        self._send(json.dumps({"type": "stop"}))

    def notify(self, what: str) -> None:
        """Tell the phone's page something to show, e.g. "look" (Mochi looks at what it's shown)."""
        self._send(json.dumps({"type": what}))

    def send_json(self, message: dict) -> bool:
        return self._send(json.dumps(message, ensure_ascii=False))

    def set_voice_fx(self, strength: int) -> None:
        self.voice_fx = strength
        self.send_json({"type": "voice_fx", "strength": strength})

    def _send(self, payload: bytes | str) -> bool:
        ws, loop = self._ws, self._loop
        if ws is None or loop is None:
            return False
        send = ws.send_bytes(payload) if isinstance(payload, bytes) else ws.send_text(payload)
        try:
            asyncio.run_coroutine_threadsafe(send, loop)
        except RuntimeError:  # server shutting down
            send.close()
            return False
        return True


# -- https -------------------------------------------------------------------
def lan_addresses() -> list[str]:
    """This PC's addresses on the home network (what the phone types in)."""
    found: list[str] = []
    try:  # the address used to reach the internet = the Wi-Fi / LAN one
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 80))  # no packet is sent
            found.append(s.getsockname()[0])
    except OSError:
        pass
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            if ip not in found and not ip.startswith("127."):
                found.append(ip)
    except OSError:
        pass
    return found


def ensure_certificate(folder: Path, addresses: list[str]) -> tuple[Path, Path]:
    """A self-made certificate for https at home. Made again when the PC's address changed."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    folder.mkdir(parents=True, exist_ok=True)
    cert_path, key_path = folder / "phone-cert.pem", folder / "phone-key.pem"
    wanted = {ipaddress.ip_address(a) for a in [*addresses, "127.0.0.1"]}
    if cert_path.exists() and key_path.exists():
        cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        if wanted <= set(san.get_values_for_type(x509.IPAddress)) and \
                cert.not_valid_after_utc > dt.datetime.now(dt.UTC) + dt.timedelta(days=7):
            return cert_path, key_path
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Mochi (home)")])
    now = dt.datetime.now(dt.UTC)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=825))
            .add_extension(x509.SubjectAlternativeName(
                [x509.DNSName("localhost"), *(x509.IPAddress(ip) for ip in sorted(wanted, key=str))]),
                critical=False)
            .sign(key, hashes.SHA256()))
    key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return cert_path, key_path
