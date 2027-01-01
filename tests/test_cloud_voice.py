"""ElevenLabs voice: request shape, slowing below the API's minimum speed, and falling back."""

import json

import httpx2
import numpy as np

from mochi.audio.cloud_tts import ElevenLabsVoice


def pcm(seconds=1.0):
    t = np.arange(int(24000 * seconds)) / 24000
    return (0.3 * np.sin(2 * np.pi * 200 * t) * 32767).astype("<i2").tobytes()


def make(status=200):
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["key"] = request.headers.get("xi-api-key")
        seen["body"] = json.loads(request.content)
        return httpx2.Response(status, content=pcm() if status == 200 else b'{"detail":"quota"}')

    client = httpx2.Client(transport=httpx2.MockTransport(handler))
    return seen, client


def test_request_and_speed():
    seen, client = make()
    v = ElevenLabsVoice("VOICE1", rate=0.6, api_key="k", client=client)
    used = []
    v.on_usage = lambda model, chars, usd: used.append((model, chars, usd))
    audio = v.synthesize("[happy] Hi there!")
    assert "/v1/text-to-speech/VOICE1/stream" in seen["url"] and "output_format=pcm_24000" in seen["url"]
    assert seen["key"] == "k"
    body = seen["body"]
    assert body["model_id"] == "eleven_v4_turbo"
    assert body["text"] == "[happy] Hi there!"          # v4 turbo reads audio tags
    assert body["voice_settings"]["speed"] == 0.7        # API minimum; the rest is done locally
    assert len(audio) / 24000 > 1.1                        # 1 s at 0.7 -> ~1.17 s at 0.6
    assert used and used[0][1] == len("[happy] Hi there!")


def test_tags_removed_for_models_without_them():
    seen, client = make()
    v = ElevenLabsVoice("V", model="eleven_flash_v2_5", rate=1.0, api_key="k", client=client)
    v.synthesize("[excited] Wow!")
    assert seen["body"]["text"] == "Wow!"


class Offline:
    rate = 1.0

    def synthesize(self, text):
        self.said = text
        return np.ones(10, dtype=np.float32)


def test_falls_back_to_the_offline_voice():
    _, client = make(status=401)
    off = Offline()
    v = ElevenLabsVoice("V", rate=0.6, api_key="bad", client=client, fallback=off)
    audio = v.synthesize("[sad] Oh no.")
    assert len(audio) == 10 and off.said == "[sad] Oh no." and off.rate == 0.6
