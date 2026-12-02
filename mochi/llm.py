"""Talking to Claude: streaming replies with prompt caching, plus a fake model for offline tests."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from pydantic import BaseModel

from .costs import Usage

log = logging.getLogger(__name__)

FALLBACK_BETA = "server-side-fallback-2026-07-01"


@dataclass
class Reply:
    text: str
    content: Any  # assistant content blocks to send back unchanged next turn
    usage: Usage = field(default_factory=Usage)
    model: str = ""
    refused: bool = False


class PersonNotes(BaseModel):
    name: str
    new_facts: list[str]


class SessionSummary(BaseModel):
    summary: str
    people: list[PersonNotes]


class ChatModel(Protocol):
    def stream_reply(self, system: str, messages: list[dict], on_text: Callable[[str], None]) -> Reply: ...

    def summarize(self, transcript: str, names: list[str]) -> tuple[SessionSummary, Usage, str]: ...


class ClaudeChat:
    def __init__(self, model: str, effort: str = "low", max_tokens: int = 2048,
                 refusal_fallback: bool = True, client: Any = None) -> None:
        import anthropic

        self.client = client or anthropic.Anthropic()
        self.model = model
        self.effort = effort
        self.max_tokens = max_tokens
        self.refusal_fallback = refusal_fallback

    def _request(self, system: str, messages: list[dict]) -> dict:
        return dict(
            model=self.model,
            max_tokens=self.max_tokens,
            # Frozen system prompt gets its own breakpoint; the top-level cache_control
            # caches the growing conversation, so each turn only pays full price for new words.
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            cache_control={"type": "ephemeral"},
            thinking={"type": "adaptive"},
            output_config={"effort": self.effort},
            messages=messages,
        )

    def stream_reply(self, system: str, messages: list[dict], on_text: Callable[[str], None]) -> Reply:
        kwargs = self._request(system, messages)
        if self.refusal_fallback:
            ctx = self.client.beta.messages.stream(**kwargs, betas=[FALLBACK_BETA], fallbacks="default")
        else:
            ctx = self.client.messages.stream(**kwargs)
        with ctx as stream:
            for text in stream.text_stream:
                on_text(text)
            final = stream.get_final_message()
        text = "".join(b.text for b in final.content if getattr(b, "type", "") == "text").strip()
        return Reply(
            text=text,
            content=final.content,
            usage=_usage(final.usage),
            model=getattr(final, "model", self.model) or self.model,
            refused=final.stop_reason == "refusal",
        )

    def summarize(self, transcript: str, names: list[str]) -> tuple[SessionSummary, Usage, str]:
        response = self.client.messages.parse(
            model=self.model,
            max_tokens=4000,
            output_config={"effort": "low"},
            system=(
                "You keep a friendly robot's memory of conversations with a family. From the transcript, "
                "write a one-sentence summary and, for each named person, up to 3 short new facts worth "
                "remembering next time (interests, events, words they learned or struggled with). "
                "Never record addresses, school names, phone numbers or other identifying details."
            ),
            messages=[{
                "role": "user",
                "content": f"People: {', '.join(names) or 'unknown'}\n\nTranscript:\n{transcript}",
            }],
            output_format=SessionSummary,
        )
        return response.parsed_output, _usage(response.usage), getattr(response, "model", self.model)


def _usage(u: Any) -> Usage:
    return Usage(
        input_tokens=getattr(u, "input_tokens", 0) or 0,
        cache_read_tokens=getattr(u, "cache_read_input_tokens", 0) or 0,
        cache_write_tokens=getattr(u, "cache_creation_input_tokens", 0) or 0,
        output_tokens=getattr(u, "output_tokens", 0) or 0,
    )


class FakeChat:
    """Offline stand-in for Claude (for tests and trying the app without an API key)."""

    def __init__(self, replies: list[str] | None = None, refuse: bool = False) -> None:
        self.replies = list(replies or [])
        self.refuse = refuse
        self.calls: list[list[dict]] = []

    def stream_reply(self, system: str, messages: list[dict], on_text: Callable[[str], None]) -> Reply:
        self.calls.append([dict(m) for m in messages])
        if self.refuse:
            return Reply(text="", content=[], refused=True, model="fake")
        text = self.replies.pop(0) if self.replies else "Wow, that sounds fun! What's your favorite color?"
        for word in text.split(" "):
            on_text(word + " ")
        return Reply(text=text, content=[{"type": "text", "text": text}],
                     usage=Usage(input_tokens=100, output_tokens=20), model="fake")

    def summarize(self, transcript: str, names: list[str]) -> tuple[SessionSummary, Usage, str]:
        people = [PersonNotes(name=n, new_facts=[f"Talked with {n} today."]) for n in names]
        return SessionSummary(summary="A short, happy chat.", people=people), Usage(), "fake"
