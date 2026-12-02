"""Checks the request the real Claude client sends, using a mocked HTTP endpoint (no API key needed)."""

import json

import anthropic
import httpx2 as httpx

from mochi.llm import FALLBACK_BETA, ClaudeChat


def sse(events):
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()


def fake_stream(text, stop_reason="end_turn"):
    return sse([
        {"type": "message_start", "message": {
            "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-sonnet-5-5",
            "content": [], "stop_reason": None, "stop_sequence": None,
            "usage": {"input_tokens": 50, "output_tokens": 1, "cache_read_input_tokens": 900,
                      "cache_creation_input_tokens": 0}}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        *[{"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": t}}
          for t in text.split("|")],
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": stop_reason, "stop_sequence": None},
         "usage": {"output_tokens": 12}},
        {"type": "message_stop"},
    ])


def make(text, stop_reason="end_turn", fallback=True):
    seen = {}

    def handler(request: httpx.Request):
        seen["url"] = str(request.url)
        seen["headers"] = dict(request.headers)
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, headers={"content-type": "text/event-stream"},
                              content=fake_stream(text, stop_reason))

    client = anthropic.Anthropic(api_key="test", http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    return ClaudeChat("claude-sonnet-5-5", "low", 2048, fallback, client=client), seen


def test_streaming_request_shape_and_usage():
    chat, seen = make("Hi Yui! |Do you like cats?")
    messages = [{"role": "user", "content": "[Yui] hello"},
                {"role": "system", "content": "Context note: Yui is a child"}]
    pieces = []
    reply = chat.stream_reply("SYSTEM PROMPT", messages, pieces.append)

    assert "".join(pieces) == "Hi Yui! Do you like cats?"
    assert reply.text == "Hi Yui! Do you like cats?" and not reply.refused
    assert reply.usage.cache_read_tokens == 900 and reply.usage.output_tokens == 12

    body = seen["body"]
    assert body["model"] == "claude-sonnet-5-5"
    assert body["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert body["cache_control"] == {"type": "ephemeral"}
    assert body["thinking"] == {"type": "adaptive"}
    assert body["output_config"] == {"effort": "low"}
    assert body["fallbacks"] == "default"
    assert body["messages"][1]["role"] == "system"
    assert body["stream"] is True
    assert FALLBACK_BETA in seen["headers"].get("anthropic-beta", "")


def test_refusal_detected_without_fallback_beta():
    chat, seen = make("", stop_reason="refusal", fallback=False)
    reply = chat.stream_reply("S", [{"role": "user", "content": "[Yui] hi"}], lambda t: None)
    assert reply.refused
    assert "fallbacks" not in seen["body"] and "anthropic-beta" not in seen["headers"]
