"""Face detection + recognition with OpenCV (YuNet detector, SFace recognizer).

Light enough for a Raspberry Pi 5. Only the face *features* (128 numbers) are stored,
never the photos. Run `python scripts/download_models.py` once to get the model files.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)

DETECTOR_FILE = "face_detection_yunet_2023mar.onnx"
RECOGNIZER_FILE = "face_recognition_sface_2021dec.onnx"


# How far the head may turn before "not looking at the robot": the nose's distance from the
# middle of the eyes, in eye-widths. About 0 face-on, about 0.35 at 30 degrees, about 0.6 at 45.
TURNED_AWAY = 0.45


@dataclass
class Face:
    box: tuple[int, int, int, int]  # x, y, w, h
    feature: np.ndarray
    turn: float = 0.0  # how far the head is turned to the side (see TURNED_AWAY)

    @property
    def facing(self) -> bool:
        return abs(self.turn) < TURNED_AWAY


def head_turn(landmarks) -> float:
    """From YuNet's 5 points (right eye, left eye, nose tip, mouth corners: x, y each)."""
    rx, ry, lx, ly, nx, ny = (float(v) for v in landmarks[:6])
    eye_dist = max(np.hypot(lx - rx, ly - ry), 1.0)
    return (nx - (rx + lx) / 2) / eye_dist


class FaceEngine:
    def __init__(self, model_dir: str | Path) -> None:
        import cv2

        model_dir = Path(model_dir)
        det, rec = model_dir / DETECTOR_FILE, model_dir / RECOGNIZER_FILE
        if not det.exists() or not rec.exists():
            raise FileNotFoundError(f"Face models missing in {model_dir}. Run scripts/download_models.py")
        self.cv2 = cv2
        self.detector = cv2.FaceDetectorYN.create(str(det), "", (320, 320), 0.8)
        self.recognizer = cv2.FaceRecognizerSF.create(str(rec), "")
        self._lock = threading.Lock()

    def faces(self, frame: np.ndarray) -> list[Face]:
        with self._lock:
            h, w = frame.shape[:2]
            self.detector.setInputSize((w, h))
            _, detections = self.detector.detect(frame)
            result = []
            for d in detections if detections is not None else []:
                aligned = self.recognizer.alignCrop(frame, d)
                feature = self.recognizer.feature(aligned).flatten().astype(np.float32)
                x, y, bw, bh = (int(v) for v in d[:4])
                result.append(Face((x, y, bw, bh), feature, head_turn(d[4:14])))
            return result

    def feature_from_image(self, data: bytes) -> np.ndarray:
        """Feature of the largest face in an uploaded photo (for registration)."""
        frame = self.cv2.imdecode(np.frombuffer(data, np.uint8), self.cv2.IMREAD_COLOR)
        if frame is None:
            raise ValueError("画像を読み込めませんでした")
        scale = 960 / max(frame.shape[:2])
        if scale < 1:
            frame = self.cv2.resize(frame, None, fx=scale, fy=scale)
        faces = self.faces(frame)
        if not faces:
            raise ValueError("顔が見つかりませんでした。明るい場所で正面から撮ってください")
        return max(faces, key=lambda f: f.box[2] * f.box[3]).feature


class Camera:
    """Background loop: grabs frames, recognizes faces, reports who is in view."""

    def __init__(self, engine: FaceEngine, identify: Callable[[np.ndarray], int | None],
                 on_seen: Callable[[list[int]], None], device: int | None = 0, interval_s: float = 0.5) -> None:
        # device None: pictures come from a phone (push_jpeg()), not from a camera on this computer.
        self.engine, self.identify, self.on_seen = engine, identify, on_seen
        self.device, self.interval_s = device, interval_s
        self.latest_frame: np.ndarray | None = None
        self.visible: list[int] = []
        self._stop = threading.Event()
        self._incoming: np.ndarray | None = None
        self._new = threading.Event()
        # Set while the robot is recognizing speech: face finding waits (it slows hearing down).
        self.hold = threading.Event()
        self._jpeg: bytes | None = None   # the phone's latest picture as it came
        self.latest_at = 0.0              # time.monotonic() of latest_frame
        # Which way the faces in view were turned, and when (to tell talk to the robot from
        # talk to someone else).
        self.facing: list[bool] = []
        self.facing_at = 0.0

    def start(self) -> None:
        threading.Thread(target=self._run, name="camera", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def capture_feature(self) -> np.ndarray:
        frame = self.latest_frame
        if frame is None:
            raise ValueError("カメラの映像がありません")
        faces = self.engine.faces(frame)
        if not faces:
            raise ValueError("顔が見つかりませんでした。ロボットの正面に立ってください")
        return max(faces, key=lambda f: f.box[2] * f.box[3]).feature

    def push_jpeg(self, data: bytes) -> None:
        """A picture from the phone's camera."""
        import cv2

        frame = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
        if frame is not None:
            self._incoming, self._jpeg = frame, data
            self.latest_frame, self.latest_at = frame, time.monotonic()
            self._new.set()

    def snapshot(self, max_age_s: float = 2.0) -> bytes | None:
        """What the camera sees now, as a JPEG (for "What's this?"). None if no recent picture."""
        if self.latest_frame is None or time.monotonic() - self.latest_at > max_age_s:
            return None
        if self.device is None and self._jpeg is not None:
            return self._jpeg
        import cv2

        frame = self.latest_frame
        scale = 768 / max(frame.shape[:2])
        if scale < 1:
            frame = cv2.resize(frame, None, fx=scale, fy=scale)
        ok, data = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
        return data.tobytes() if ok else None

    def looking_away(self, max_age_s: float = 1.5) -> bool:
        """True only when it is clear: faces are in view right now and every one of them is
        turned away from the robot. No face in view (or no fresh picture) is not clear: False."""
        if time.monotonic() - self.facing_at > max_age_s:
            return False
        return bool(self.facing) and not any(self.facing)

    def _see(self, frame) -> None:
        if self.device is not None:
            self.latest_frame, self.latest_at = frame, time.monotonic()
        if self.hold.is_set():
            return
        faces = self.engine.faces(frame)
        self.facing, self.facing_at = [f.facing for f in faces], time.monotonic()
        ids = [pid for f in faces if (pid := self.identify(f.feature))]
        self.visible = ids
        if ids:
            self.on_seen(ids)

    def _run(self) -> None:
        if self.device is None:
            while not self._stop.is_set():
                if not self._new.wait(1.0):
                    self.visible = []  # no pictures (phone closed): nobody in view
                    continue
                self._new.clear()
                self._see(self._incoming)
                time.sleep(self.interval_s)
            return
        import cv2

        cap = cv2.VideoCapture(self.device)
        try:
            while not self._stop.is_set():
                ok, frame = cap.read()
                if not ok:
                    time.sleep(1)
                    continue
                self._see(frame)
                time.sleep(self.interval_s)
        finally:
            cap.release()
