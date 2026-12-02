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


@dataclass
class Face:
    box: tuple[int, int, int, int]  # x, y, w, h
    feature: np.ndarray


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
                result.append(Face((x, y, bw, bh), feature))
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
                 on_seen: Callable[[list[int]], None], device: int = 0, interval_s: float = 0.5) -> None:
        self.engine, self.identify, self.on_seen = engine, identify, on_seen
        self.device, self.interval_s = device, interval_s
        self.latest_frame: np.ndarray | None = None
        self.visible: list[int] = []
        self._stop = threading.Event()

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

    def _run(self) -> None:
        import cv2

        cap = cv2.VideoCapture(self.device)
        try:
            while not self._stop.is_set():
                ok, frame = cap.read()
                if not ok:
                    time.sleep(1)
                    continue
                self.latest_frame = frame
                ids = [pid for f in self.engine.faces(frame) if (pid := self.identify(f.feature))]
                self.visible = ids
                if ids:
                    self.on_seen(ids)
                time.sleep(self.interval_s)
        finally:
            cap.release()
