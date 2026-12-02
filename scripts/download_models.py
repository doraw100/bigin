"""Download the face detection / recognition models (OpenCV Zoo) into ./models.

With --voice, also download the Kokoro voice (natural offline speech, about 115 MB)."""

from __future__ import annotations

import sys
import urllib.request
from pathlib import Path

BASE = "https://github.com/opencv/opencv_zoo/raw/main/models/"
FILES = {
    "face_detection_yunet_2023mar.onnx": BASE + "face_detection_yunet/face_detection_yunet_2023mar.onnx",
    "face_recognition_sface_2021dec.onnx": BASE + "face_recognition_sface/face_recognition_sface_2021dec.onnx",
}
KOKORO = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
VOICE_FILES = {
    "kokoro-v1.0.int8.onnx": KOKORO + "kokoro-v1.0.int8.onnx",
    "voices-v1.0.bin": KOKORO + "voices-v1.0.bin",
}


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    target = Path(args[0] if args else "models")
    target.mkdir(parents=True, exist_ok=True)
    files = dict(FILES)
    if "--voice" in sys.argv:
        files.update(VOICE_FILES)
    for name, url in files.items():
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
