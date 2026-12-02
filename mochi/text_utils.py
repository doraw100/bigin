"""Helpers for streaming speech: speak each sentence as soon as it is complete."""

from __future__ import annotations

import re
from collections.abc import Callable

_SENTENCE_END = re.compile(r"([.!?]+[\"')\]]*)(\s+)")


class SentenceChunker:
    """Collects streamed text and calls `on_sentence` for every finished sentence.

    Speaking sentence by sentence lets the robot start talking ~1 second after the
    child stops, instead of waiting for the whole reply.
    """

    def __init__(self, on_sentence: Callable[[str], None], min_chars: int = 2) -> None:
        self._buf = ""
        self._on_sentence = on_sentence
        self._min_chars = min_chars

    def feed(self, text: str) -> None:
        self._buf += text
        while True:
            m = _SENTENCE_END.search(self._buf)
            if not m:
                return
            sentence = self._buf[: m.end(1)].strip()
            self._buf = self._buf[m.end():]
            if len(sentence) >= self._min_chars:
                self._on_sentence(sentence)

    def flush(self) -> None:
        rest = self._buf.strip()
        self._buf = ""
        if rest:
            self._on_sentence(rest)


_PHONE = re.compile(r"(?:\+?\d[\d\- ]{8,}\d)")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")


def redact_personal_info(text: str) -> str:
    """Remove phone numbers and e-mail addresses before anything leaves the robot."""
    text = _EMAIL.sub("[email]", text)
    return _PHONE.sub("[number]", text)
