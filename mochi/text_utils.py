"""Helpers for streaming speech: speak each sentence as soon as it is complete."""

from __future__ import annotations

import re
from collections.abc import Callable

_SENTENCE_END = re.compile(r"([.!?]+[\"')\]]*)(\s+)")
# A short opening like "Wow," or "Oh no," (up to 4 words) at the start of a reply.
_FIRST_CLAUSE = re.compile(r"\s*((?:[^\s,.!?]+\s){0,3}[^\s,.!?]+,)\s+")


class SentenceChunker:
    """Collects streamed text and calls `on_sentence` for every finished sentence.

    Speaking sentence by sentence lets the robot start talking ~1 second after the
    child stops, instead of waiting for the whole reply.
    """

    def __init__(self, on_sentence: Callable[[str], None], min_chars: int = 2,
                 first_clause: bool = True, openers: tuple[str, ...] = ()) -> None:
        self._buf = ""
        # Fixed phrases a reply starts with ("[surprised] Wow!"). The AI's text often arrives as
        # "[surprised] Wow" and the "!" ~0.5 s later: say the phrase as soon as it is certain.
        self._openers = tuple(openers)
        self._skip_end = ""  # the opener's own "!" / "." still to come: don't say it again
        self._on_sentence = on_sentence
        self._min_chars = min_chars
        # Send the reply's opening words ("Wow," / "Oh no,") before the sentence is finished,
        # so the robot starts talking sooner. Only for the first piece of each reply.
        self._first_clause = first_clause

    def _opener(self) -> None:
        """The reply starts with a fixed phrase, maybe written differently ("[curious] Hmm, that's
        okay" for "[curious] Hmm."): say the prepared phrase as soon as it is certain."""
        start = self._buf.lstrip()
        if not start:
            return
        for phrase in self._openers:
            stem = phrase.rstrip("!.?")
            if not start.startswith(stem):
                continue
            rest = start[len(stem):]
            if not rest:
                if any(o != phrase and o.startswith(stem) for o in self._openers):
                    return  # "[excited] Yay" could still become something longer: wait
            elif rest[0].isalnum() or rest[0] in "'-":
                continue  # "Ohh", "Oh-oh": a different word
            self._openers = ()
            self._first_clause = False
            self._buf = rest
            self._skip_end = phrase[len(stem):] or " "
            self._on_sentence(phrase)
            return
        if not any(o.startswith(start) for o in self._openers):
            self._openers = ()  # the reply starts some other way

    def feed(self, text: str) -> None:
        self._buf += text
        if self._openers:
            self._opener()
            if self._openers:
                return  # could still be an opener: wait for more
        if self._skip_end:
            if not self._buf:
                return
            self._buf = self._buf.lstrip("!.?,;:")  # its own "!" or a comma: "Wow!" was already said
            self._skip_end = ""
        if self._first_clause:
            m = _FIRST_CLAUSE.match(self._buf)
            if m:
                self._first_clause = False
                self._buf = self._buf[m.end():]
                self._on_sentence(m.group(1).strip())
            elif _SENTENCE_END.search(self._buf) or len(self._buf) > 40:
                self._first_clause = False  # no short opening clause; split by sentence
        while True:
            m = _SENTENCE_END.search(self._buf)
            if not m:
                return
            sentence = self._buf[: m.end(1)].strip()
            self._buf = self._buf[m.end():]
            if len(sentence) >= self._min_chars:
                self._on_sentence(sentence)

    def flush(self) -> None:
        if self._openers:
            self._openers = ()
        rest = self._buf.strip()
        if self._skip_end:
            rest = rest.lstrip("!.?, ")
            self._skip_end = ""
        self._buf = ""
        if rest:
            self._on_sentence(rest)


FEELINGS = ("excited", "surprised", "happy", "curious", "playful", "gentle", "sad", "calm")
_FEELING_TAG = re.compile(r"\s*\[(\w+)\]\s*")


def split_feeling(sentence: str) -> tuple[str | None, str]:
    """"[excited] Wow!" -> ("excited", "Wow!"). The voice uses the feeling; the tag is never spoken.
    Unknown tags are dropped too, so nothing in square brackets is ever read aloud."""
    feeling = None
    m = _FEELING_TAG.match(sentence)
    if m and m.group(1).lower() in FEELINGS:
        feeling = m.group(1).lower()
    return feeling, strip_feelings(sentence)


def strip_feelings(text: str) -> str:
    """Remove all [feeling] tags, e.g. before saving the reply or showing it to parents."""
    return re.sub(r"\s{2,}", " ", _FEELING_TAG.sub(" ", text)).strip()


_PHONE = re.compile(r"(?:\+?\d[\d\- ]{8,}\d)")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")


def redact_personal_info(text: str) -> str:
    """Remove phone numbers and e-mail addresses before anything leaves the robot."""
    text = _EMAIL.sub("[email]", text)
    return _PHONE.sub("[number]", text)


_SHOWING = re.compile(
    r"\bwhat(?:'s|s| is| are)\s+(?:this|that|these|those|it)\b|\blook\b|\blooking at\b"
    r"|\b(?:can|do) you see\b|\bguess what\b|\bthis is (?:my|a|an)\b|\bsee (?:this|that|my)\b"
    r"|\bi(?:'m| am) (?:holding|showing)\b|\bwhat colou?r is\b|\bhow many\b",
    re.IGNORECASE)


def is_showing(text: str) -> bool:
    """The child seems to be showing the robot something ("What's this?", "Look!")."""
    return bool(_SHOWING.search(text))


def is_echo(heard: str, said: str, share: float = 0.6) -> bool:
    """Did the mic just hear the robot itself? True if most of the heard words are words the
    robot was saying ("Ha ha!" while it said "Ha ha! No rush...")."""
    heard_words = re.findall(r"[a-z']+", heard.lower())
    said_words = set(re.findall(r"[a-z']+", strip_feelings(said).lower()))
    if not heard_words or not said_words:
        return False
    return sum(w in said_words for w in heard_words) / len(heard_words) >= share


# Little sounds people make while waiting ("あれ？" is often heard as "Are?" or "Huh?"), and calls
# to get the robot's attention. Hearing only these, the robot goes on with what it was saying.
# "wait" and "stop" are not here: they mean the child wants the robot to stop.
_FILLERS = {"huh", "hmm", "hm", "hmmm", "mm", "um", "umm", "uh", "uhh", "ah", "aah", "oh", "eh", "er",
            "are", "arere", "ara", "ano", "eto", "ehh", "what", "hello", "hey", "hi", "yeah", "you",
            "there", "anybody", "is", "can", "hear", "me", "okay", "ok"}


def is_filler(heard: str, before: str = "", names: tuple[str, ...] = ()) -> bool:
    """True if the words don't need a new answer: a little sound ("Huh?", "Are?"), a call
    ("Mochi?", "Hello?"), or the child saying again what the robot is already answering
    ("Mochi, I like red." after "I like red.")."""
    names_low = {n.lower() for n in names if n}
    words = [w for w in re.findall(r"[a-z']+", heard.lower()) if w not in names_low]
    if not words:
        return True  # nothing but the robot's name (or nothing at all)
    if len(words) <= 4 and all(w in _FILLERS for w in words):
        return True
    said_before = re.findall(r"[a-z']+", before.lower())
    if said_before and len(words) >= 2:
        same = sum(w in set(said_before) for w in words) / len(words)
        return same >= 0.8 and len(words) <= len(said_before) + 1
    return False
