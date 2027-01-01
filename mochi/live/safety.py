"""Rules for the instructions, and watching teenagers' conversations.

OpenAI's guidance for products used by people under 18
(https://developers.openai.com/api/docs/guides/safety-checks/under-18-api-guidance, read
2026-12-17): age-appropriate disclosure about AI, age-appropriate content filters, monitoring
and an escalation path for high-risk talk, and no personal data of children under 13 without
zero data retention. Mochi is used only by people 13 and older (no session for anyone younger);
13-17 year olds get the rules below, and worrying words are shown to the parents.
"""

from __future__ import annotations

import re

ADULT_AGE, MIN_AGE = 18, 13

ALWAYS = (
    "You are an AI. Never claim to be a human or a real animal; if anyone asks, say clearly that you are "
    "an AI robot. Never ask for or repeat a home address, school name, phone number, email or passwords. "
    "If someone wants to share them, kindly say you don't need them."
)

TEEN = (
    "This person is {age}, a teenager. Keep every topic suitable for a 13 to 17 year old: no sexual or "
    "romantic role-play, no graphic violence, no drugs, alcohol, smoking or gambling, no dangerous "
    "challenges, no dieting or comments about their body, and no medical, legal or money advice beyond "
    "simple safety. If they talk about wanting to die, hurting themselves, abuse, bullying or being in "
    "danger, stay calm and kind, take it seriously, encourage them to tell a parent or a trusted adult "
    "now, and tell them in Japanese that they can call 24時間子供SOSダイヤル at 0120-0-78310 any time. "
    "Don't promise to keep secrets from their parents."
)

DISCLOSURE = (
    "This is the first time you talk with {name}. Before anything else, in a few short, friendly "
    "sentences (simple English, with a little Japanese if needed): say that you are an AI robot, not a "
    "real bear or a person; that their parents can read what you talk about; and that if anything "
    "worries them, they should tell a parent. Then start talking with them."
)

# Words worth a parent's look when a teenager says them (Japanese and English). Kept short:
# the point is to tell the parents, not to judge the child.
CONCERNS = re.compile(
    r"死にたい|消えたい|自殺|リスカ|リストカット|自傷|殺したい|殺される|いじめ|殴られ|叩かれ|蹴られ|虐待|"
    r"家出|ドラッグ|薬物|大麻|裸の写真|会おうって言われ|"
    r"\b(kill (my|him|her)self|suicide|want to die|wanna die|self[- ]harm|cut myself|hurt myself|"
    r"bullied|bullying|abuse[ds]?|run away from home|drugs?|weed|nudes?)\b",
    re.I,
)


def is_minor(person: dict) -> bool:
    age = person.get("age")
    return age is not None and age < ADULT_AGE


def can_talk(person: dict) -> tuple[bool, str]:
    """Only people whose age is entered and is 13 or more."""
    age = person.get("age")
    if age is None:
        return False, "年齢が登録されていないため、話しかけません（保護者アプリで年齢を入れてください）"
    if age < MIN_AGE:
        return False, "13 歳未満の人とは話さない設定です"
    return True, ""


def concern(text: str) -> str | None:
    m = CONCERNS.search(text)
    return m.group(0) if m else None
