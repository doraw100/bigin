"""Azure voice: request shape (SSML, speed, escaping), caching, and falling back."""

import httpx2
import numpy as np

from mochi.audio.azure_tts import AzureVoice


def pcm(seconds=1.0):
    t = np.arange(int(24000 * seconds)) / 24000
    return (0.3 * np.sin(2 * np.pi * 200 * t) * 32767).astype("<i2").tobytes()


def make(status=200):
    seen = {"calls": 0}

    def handler(request):
        seen["calls"] += 1
        seen["url"] = str(request.url)
        seen["headers"] = request.headers
        seen["body"] = request.content.decode("utf-8")
        return httpx2.Response(status, content=pcm() if status == 200 else b"quota")

    return seen, httpx2.Client(transport=httpx2.MockTransport(handler))


def test_request_shape():
    seen, client = make()
    v = AzureVoice("en-US-AnaNeural", rate=0.7, api_key="k", region="japaneast", client=client)
    used = []
    v.on_usage = lambda voice, chars, usd: used.append((voice, chars, usd))
    audio = v.synthesize("[calm] Tom & Jerry <3")
    assert seen["url"] == "https://japaneast.tts.speech.microsoft.com/cognitiveservices/v1"
    assert seen["headers"]["Ocp-Apim-Subscription-Key"] == "k"
    assert seen["headers"]["X-Microsoft-OutputFormat"] == "raw-24khz-16bit-mono-pcm"
    body = seen["body"]
    assert "<voice name='en-US-AnaNeural'>" in body and "xml:lang='en-US'" in body
    assert "rate='-30%'" in body                      # speed 0.7
    assert "Tom &amp; Jerry &lt;3" in body and "[calm]" not in body
    assert len(audio) > 0 and used == [("en-US-AnaNeural", len("Tom & Jerry <3"), 0.0)]


def test_short_phrases_are_cached(tmp_path):
    seen, client = make()
    v = AzureVoice(rate=1.0, api_key="k", region="eastus", client=client)
    v.cache_dir = tmp_path
    v.synthesize("[happy] Hi!")
    v.synthesize("[happy] Hi!")
    assert seen["calls"] == 1
    v2 = AzureVoice(rate=1.0, api_key="k", region="eastus", client=client)
    v2.cache_dir = tmp_path
    v2.synthesize("[happy] Hi!")                    # kept on disk: no new request
    assert seen["calls"] == 1


class Offline:
    rate = 1.0

    def synthesize(self, text):
        self.said = text
        return np.ones(10, dtype=np.float32)


def test_falls_back_and_does_not_cache_the_failure(tmp_path):
    seen, client = make(status=429)
    off = Offline()
    v = AzureVoice(rate=0.7, api_key="k", region="eastus", fallback=off, client=client)
    v.cache_dir = tmp_path
    audio = v.synthesize("[happy] Hello!")
    assert len(audio) == 10 and off.said == "[happy] Hello!" and off.rate == 0.7
    assert not list(tmp_path.glob("*.npy"))


def test_wrong_key_stops_asking_azure():
    seen, client = make(status=401)
    v = AzureVoice(rate=1.0, api_key="bad", region="eastus", fallback=Offline(), client=client)
    v.synthesize("[happy] One.")
    v.synthesize("[happy] Two.")
    assert seen["calls"] == 1
