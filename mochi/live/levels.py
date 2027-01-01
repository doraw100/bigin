"""Each person's way of being spoken to (vocabulary, speed, English vs Japanese), and how it
grows: a little at a time, only after several conversations point the same way.

Kept on this PC (table live_levels); parents can change it in the parent app, and can turn
the automatic changes off for a person.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

VOCAB = {
    1: "Use only the most common, simple words. One idea per sentence, about 3 to 6 words.",
    2: "Use easy everyday words. Short sentences of about 5 to 8 words.",
    3: "Use everyday vocabulary in short, natural sentences.",
    4: "Use natural everyday English, including common idioms.",
    5: "Use natural English with a wide vocabulary, as with a fluent adult.",
}
SPEED = {
    1: "Speak very slowly and clearly, with small pauses between phrases.",
    2: "Speak slowly and clearly.",
    3: "Speak at a relaxed, slightly slow pace.",
    4: "Speak at a natural pace.",
    5: "Speak at a natural native pace.",
}
VOCAB_NAMES = {1: "とてもやさしい", 2: "やさしい", 3: "ふつう", 4: "自然な英語", 5: "大人と同じ"}
SPEED_NAMES = {1: "とてもゆっくり", 2: "ゆっくり", 3: "少しゆっくり", 4: "ふつう", 5: "ネイティブの速さ"}

# How many recent conversations must agree before anything changes, and which ones count.
WINDOW = 3
MIN_SECONDS, MIN_TURNS = 120, 5
# Average English words per turn the person says: move up when above UP, down when below DOWN.
UP = {1: 4.0, 2: 6.0, 3: 9.0, 4: 12.0}
DOWN = {2: 1.5, 3: 3.0, 4: 5.0, 5: 7.0}
# "Say it again" / "I don't understand": the whole (short) English line, or these Japanese words.
ASK_AGAIN = re.compile(r"^\W*(what|pardon( me)?|sorry|huh|again|one more time|i don'?t understand)\W*$"
                       r"|もう一回|もういっかい|わからない|わかんない|なんて言った", re.I)


@dataclass
class Level:
    vocab: int = 2
    speed: int = 2
    english_pct: int = 70  # how much of what Mochi says is English (the rest simple Japanese)
    auto_adjust: bool = True
    updated_at: str = ""

    def describe(self) -> str:
        return f"語彙 {VOCAB_NAMES[self.vocab]}・速さ {SPEED_NAMES[self.speed]}・英語 {self.english_pct}%"


def default_level(person: dict) -> Level:
    """A starting point from what the parents entered."""
    if person.get("role") != "child" or (person.get("age") or 0) >= 18:
        return Level(vocab=4, speed=4, english_pct=95)
    return {"beginner": Level(1, 1, 50), "elementary": Level(2, 2, 70),
            "intermediate": Level(3, 3, 85)}.get(person.get("english_level") or "beginner", Level())


def instructions_for(level: Level) -> str:
    if level.english_pct >= 100:
        language = ("Speak only English. If they speak Japanese, understand it and answer in simple "
                    "English, sometimes giving the English words for what they said.")
    elif level.english_pct <= 0:
        language = "Speak mostly Japanese, adding a few easy English words and phrases to learn."
    else:
        language = (f"About {level.english_pct}% of what you say should be English; use simple Japanese "
                    "for the rest, mainly to explain a new word or when they seem lost. Then go back to English.")
    return f"{VOCAB[level.vocab]} {SPEED[level.speed]} {language}"


# -- what one conversation showed -----------------------------------------------
_EN = re.compile(r"[A-Za-z]+(?:'[A-Za-z]+)?")
_JA = re.compile(r"[぀-ヿ㐀-鿿]")


@dataclass
class TalkStats:
    seconds: float = 0.0
    turns: int = 0
    english_words: int = 0
    japanese_chars: int = 0
    asked_again: int = 0
    lines: list[str] = field(default_factory=list, repr=False)

    def add(self, text: str) -> None:
        self.turns += 1
        self.english_words += len(_EN.findall(text))
        self.japanese_chars += len(_JA.findall(text))
        if ASK_AGAIN.search(text.strip()):
            self.asked_again += 1

    @property
    def english_share(self) -> float:
        """Share of English in what the person said (2 Japanese characters ~ 1 word)."""
        total = self.english_words + self.japanese_chars / 2
        return self.english_words / total if total else 0.0

    @property
    def words_per_turn(self) -> float:
        return self.english_words / self.turns if self.turns else 0.0

    @property
    def counts(self) -> bool:
        return self.seconds >= MIN_SECONDS and self.turns >= MIN_TURNS


def adjust(level: Level, recent: list[dict]) -> tuple[Level, str]:
    """`recent`: the last talks since the level last changed (newest last), as stored rows
    (seconds, turns, english_words, japanese_chars, asked_again). Returns the new level and a
    short Japanese note of what changed ("" = nothing)."""
    if not level.auto_adjust:
        return level, ""
    talks = [t for t in recent if t["seconds"] >= MIN_SECONDS and t["turns"] >= MIN_TURNS][-WINDOW:]
    if len(talks) < WINDOW:
        return level, ""
    words = sum(t["english_words"] for t in talks) / sum(t["turns"] for t in talks)
    total = sum(t["english_words"] + t["japanese_chars"] / 2 for t in talks)
    share = sum(t["english_words"] for t in talks) / total if total else 0.0
    ask_rate = sum(t["asked_again"] for t in talks) / sum(t["turns"] for t in talks)
    new = Level(level.vocab, level.speed, level.english_pct, level.auto_adjust)
    notes: list[str] = []
    if ask_rate >= 0.25:  # often lost: slower and simpler first
        if new.speed > 1:
            new.speed -= 1
            notes.append("聞き返しが多いので速さを 1 段下げ")
    elif level.vocab in UP and words >= UP[level.vocab]:
        new.vocab += 1
        notes.append("英語の文が長くなったので語彙を 1 段上げ")
        if new.speed < new.vocab:
            new.speed += 1
    elif level.vocab in DOWN and words <= DOWN[level.vocab]:
        new.vocab -= 1
        notes.append("英語の文が短いので語彙を 1 段下げ")
        if new.speed > new.vocab:
            new.speed -= 1
    if share >= level.english_pct / 100 + 0.10 and new.english_pct < 100:
        new.english_pct = min(100, new.english_pct + 5)
        notes.append("英語で話すことが増えたので英語を 5% 増やし")
    elif share <= level.english_pct / 100 - 0.30 and new.english_pct > 0:
        new.english_pct = max(0, new.english_pct - 5)
        notes.append("日本語が多いので英語を 5% 減らし")
    if not notes:
        return level, ""
    return new, "、".join(notes) + "ました"
