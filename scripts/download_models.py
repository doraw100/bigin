"""Download the face detection / recognition models (OpenCV Zoo) into ./models."""

from __future__ import annotations

import sys
import urllib.request
from pathlib import Path

BASE = "https://github.com/opencv/opencv_zoo/raw/main/models/"
FILES = {
    "face_detection_yunet_2023mar.onnx": BASE + "face_detection_yunet/face_detection_yunet_2023mar.onnx",
    "face_recognition_sface_2021dec.onnx": BASE + "face_recognition_sface/face_recognition_sface_2021dec.onnx",
}


def main() -> int:
    target = Path(sys.argv[1] if len(sys.argv) > 1 else "models")
    target.mkdir(parents=True, exist_ok=True)
    for name, url in FILES.items():
        path = target / name
        if path.exists() and path.stat().st_size > 100_000:
            print(f"ok      {path}")
            continue
        print(f"get     {url}")
        urllib.request.urlretrieve(url, path)
        if path.stat().st_size < 100_000:
            path.unlink()
            print(f"failed  {name} (download was blocked or incomplete)")
            return 1
    print("done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
