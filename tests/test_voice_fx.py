"""The phone's child-like voice processor (mochi/admin/static/voice-fx.js), run with Node."""

import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
def test_voice_fx_raises_the_pitch_without_getting_quieter():
    script = Path(__file__).parent / "js" / "voice_fx_check.mjs"
    r = subprocess.run(["node", str(script)], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
