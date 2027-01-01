"""Talking to Claude: streaming replies with prompt caching, plus a fake model for offline tests."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx2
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


class TurnCancelled(Exception):
    """The child started talking again while the robot was still thinking. `usage` is what the
    partial request cost so far (so the monthly budget stays right)."""

    def __init__(self, usage: Usage | None = None, model: str = "") -> None:
        super().__init__("turn cancelled")
        self.usage = usage or Usage()
        self.model = model


class ChatModel(Protocol):
    def stream_reply(self, system: str, messages: list[dict], on_text: Callable[[str], None],
                     should_stop: Callable[[], bool] | None = None) -> Reply: ...

    def summarize(self, transcript: str, names: list[str]) -> tuple[SessionSummary, Usage, str]: ...


class ClaudeChat:
    def __init__(self, model: str, effort: str = "low", max_tokens: int = 2048,
                 refusal_fallback: bool = True, quick_reply: bool = False, client: Any = None) -> None:
        import anthropic

        # Keep the connection to the API open between turns (the default closes it after 5 s
        # idle, and a child's turn is longer than that): saves a new secure handshake each time.
        self.client = client or anthropic.Anthropic(http_client=anthropic.DefaultHttpxClient(
            limits=httpx2.Limits(max_connections=1000, max_keepalive_connections=100, keepalive_expiry=120)))
        self._last_warm = 0.0
        self._last_request = 0.0  # when the AI was last asked (its memory of the prompt lasts 5 min)
        self._system = ""
        self.on_usage: Callable[[str, Usage], None] | None = None  # for warm-up requests
        self.model = model
        self.effort = effort
        self.max_tokens = max_tokens
        self.refusal_fallback = refusal_fallback
        self.quick_reply = quick_reply
        # If the first word hasn't come after this many seconds, ask once more in parallel and
        # use whichever answers first (the server is sometimes slow to start). None = off.
        self.hedge_after: float | None = 1.0

    def _request(self, system: str, messages: list[dict]) -> dict:
        return dict(
            model=self.model,
            max_tokens=self.max_tokens,
            # Frozen system prompt gets its own breakpoint; the top-level cache_control
            # caches the growing conversation, so each turn only pays full price for new words.
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            cache_control={"type": "ephemeral"},
            thinking=self._thinking(),
            output_config={"effort": self.effort},
            messages=messages,
        )

    def warm(self) -> None:
        """Someone started talking: get the AI ready before the question is sent. At most every 20 s.
        If it was asked something in the last ~4.5 minutes, it still remembers the long instructions
        (prompt cache): just make sure a connection is open (a free request that lists models).
        Otherwise have it read the instructions now (`prewarm`), so the answer starts sooner."""
        if time.monotonic() - self._last_warm < 20:
            return
        self._last_warm = time.monotonic()
        if self._system and time.monotonic() - self._last_request > 270:
            self.prewarm(self._system)
            return

        def ping() -> None:
            try:
                self.client.models.list(limit=1)
            except Exception:  # noqa: BLE001 - only a speed-up
                pass
        threading.Thread(target=ping, name="llm-warm", daemon=True).start()

    def prewarm(self, system: str, wait: bool = False) -> None:
        """Have the AI read (and cache) the system prompt without answering anything: max_tokens=0.
        Costs a cache write of the prompt (well under 1 yen); the next real answer starts sooner."""
        self._system = system
        self._last_request = time.monotonic()

        def run() -> None:
            try:
                r = self.client.messages.create(
                    model=self.model,
                    max_tokens=0,
                    # Same settings as real requests, or the cached copy wouldn't match them.
                    thinking=self._thinking(),
                    output_config={"effort": self.effort},
                    system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                    messages=[{"role": "user", "content": "warmup"}],
                )
                if self.on_usage:
                    self.on_usage(getattr(r, "model", self.model) or self.model, _usage(r.usage))
            except Exception:  # noqa: BLE001 - only a speed-up
                log.warning("AI warm-up failed", exc_info=True)

        if wait:
            run()
        else:
            threading.Thread(target=run, name="llm-prewarm", daemon=True).start()

    def _thinking(self) -> dict:
        # "Answer without thinking first", the way each model takes it:
        # Sonnet 5.5: "between_tools" (other models reject it; a server-side fallback to
        # Sonnet 5 runs it as "disabled"). Haiku 5.5: "disabled" (fine with effort up to high).
        if self.quick_reply and self.model == "claude-sonnet-5-5":
            return {"type": "between_tools"}
        if self.quick_reply and self.model == "claude-haiku-5-5" and self.effort not in ("xhigh", "max"):
            return {"type": "disabled"}
        return {"type": "adaptive"}

    def stream_reply(self, system: str, messages: list[dict], on_text: Callable[[str], None],
                     should_stop: Callable[[], bool] | None = None) -> Reply:
        """Stream the reply into `on_text`. If `should_stop()` becomes true (the child kept
        talking), the request is closed right away and TurnCancelled is raised.
        If the first word is late (`hedge_after`), the same request is sent once more and the
        one that starts first is used; the other is closed at once."""
        import queue

        kwargs = self._request(system, messages)
        self._system, self._last_request = system, time.monotonic()
        events: queue.Queue = queue.Queue()
        streams: dict[int, Any] = {}
        stops: dict[int, threading.Event] = {}
        alive: set[int] = set()

        def attempt(i: int) -> None:
            stop = stops[i]
            try:
                if self.refusal_fallback:
                    ctx = self.client.beta.messages.stream(**kwargs, betas=[FALLBACK_BETA], fallbacks="default")
                else:
                    ctx = self.client.messages.stream(**kwargs)
                with ctx as stream:
                    streams[i] = stream
                    if stop.is_set():
                        return
                    for event in stream:
                        if stop.is_set():
                            return
                        if event.type == "content_block_delta" and event.delta.type == "text_delta":
                            events.put((i, "text", event.delta.text))
                    if not stop.is_set():
                        events.put((i, "done", stream.get_final_message()))
            except Exception as e:  # noqa: BLE001 - handed to the caller below
                if not stop.is_set():
                    events.put((i, "error", e))

        def start(i: int) -> None:
            stops[i] = threading.Event()
            alive.add(i)
            threading.Thread(target=attempt, args=(i,), name=f"llm-reply-{i}", daemon=True).start()

        def close(i: int) -> None:
            stops[i].set()
            stream = streams.get(i)
            if stream is not None:
                try:
                    stream.close()
                except Exception:  # noqa: BLE001
                    pass

        def cancelled(i: int | None) -> TurnCancelled:
            usage = self._partial_usage(streams[i]) if i is not None and i in streams else Usage()
            for j in stops:
                close(j)
            return TurnCancelled(usage, self.model)

        t0 = time.monotonic()
        start(0)
        winner: int | None = None
        while True:
            if should_stop and should_stop():
                raise cancelled(winner)
            try:
                i, kind, payload = events.get(timeout=0.05)
            except queue.Empty:
                if (winner is None and self.hedge_after is not None and len(stops) == 1
                        and time.monotonic() - t0 > self.hedge_after):
                    log.info("AI is slow to start: asking once more")
                    start(1)
                continue
            if winner is None:
                if kind == "error":
                    alive.discard(i)
                    if alive:
                        continue  # the other request may still answer
                    raise payload
                winner = i
                for j in stops:
                    if j != i:
                        close(j)
            if i != winner:
                continue
            if kind == "text":
                on_text(payload)
            elif kind == "error":
                if should_stop and should_stop():
                    raise cancelled(winner) from None
                raise payload
            else:
                final = payload
                break
        if should_stop and should_stop():
            raise cancelled(winner)
        text = "".join(b.text for b in final.content if getattr(b, "type", "") == "text").strip()
        return Reply(
            text=text,
            content=final.content,
            usage=_usage(final.usage),
            model=getattr(final, "model", self.model) or self.model,
            refused=final.stop_reason == "refusal",
        )

    @staticmethod
    def _partial_usage(stream: Any) -> Usage:
        try:
            return _usage(stream.current_message_snapshot.usage)
        except Exception:  # noqa: BLE001 - nothing received yet
            return Usage()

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

    def stream_reply(self, system: str, messages: list[dict], on_text: Callable[[str], None],
                     should_stop: Callable[[], bool] | None = None) -> Reply:
        if should_stop and should_stop():
            raise TurnCancelled(model="fake")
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
