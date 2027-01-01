"""List ElevenLabs voices and make short samples to compare (needs ELEVENLABS_API_KEY).

    python scripts/elevenlabs_voices.py                  # list voices you can use
    python scripts/elevenlabs_voices.py VOICE_ID ...     # save samples to data/samples/cloud-*.wav
"""

import os
import sys
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
if sys.platform == "win32" and not os.environ.get("ELEVENLABS_API_KEY"):
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
        try:
            os.environ["ELEVENLABS_API_KEY"] = winreg.QueryValueEx(k, "ELEVENLABS_API_KEY")[0]
        except FileNotFoundError:
            pass
sys.stdout.reconfigure(encoding="utf-8")

import httpx2  # noqa: E402
import numpy as np  # noqa: E402

key = os.environ.get("ELEVENLABS_API_KEY")
if not key:
    sys.exit("ELEVENLABS_API_KEY がありません。「ElevenLabsのキーを登録」で登録してください。")

if len(sys.argv) == 1:
    r = httpx2.get("https://api.elevenlabs.io/v2/voices", headers={"xi-api-key": key},
                   params={"page_size": 100}, timeout=20)
    r.raise_for_status()
    for v in r.json()["voices"]:
        labels = ", ".join(f"{k}={x}" for k, x in (v.get("labels") or {}).items())
        print(f"{v['voice_id']}  {v['name']:<28} {v.get('category', '')}  {labels}")
    sys.exit()

from mochi.audio.cloud_tts import ElevenLabsVoice  # noqa: E402

out = Path("data/samples")
out.mkdir(parents=True, exist_ok=True)
lines = ["[excited] Wow! You have a dog?", "[curious] What is his name?", "[happy] I love dogs. Let's play!"]
for voice_id in sys.argv[1:]:
    v = ElevenLabsVoice(voice_id, rate=0.6, api_key=key)
    gap = np.zeros(int(0.2 * 24000), np.float32)
    audio = np.concatenate([np.concatenate([v.synthesize(t), gap]) for t in lines])
    path = out / f"cloud-{voice_id}.wav"
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(24000)
        w.writeframes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())
    print(path)
