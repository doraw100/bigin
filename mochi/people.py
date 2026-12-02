"""Who is who: matching face / voice features to registered family members."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .db import Database


@dataclass
class Match:
    person_id: int
    score: float


def cosine(a: np.ndarray, b: np.ndarray) -> float:
    na, nb = np.linalg.norm(a), np.linalg.norm(b)
    if na == 0 or nb == 0:
        return 0.0
    return float(np.dot(a, b) / (na * nb))


class PeopleRegistry:
    def __init__(self, db: Database) -> None:
        self.db = db

    def match(self, kind: str, vec: np.ndarray, threshold: float) -> Match | None:
        """Best registered person for this face/voice feature, or None if nobody is close enough."""
        best: Match | None = None
        for person_id, ref in self.db.embeddings(kind):
            if ref.shape != np.shape(vec):
                continue
            score = cosine(vec, ref)
            if best is None or score > best.score:
                best = Match(person_id, score)
        if best is None or best.score < threshold:
            return None
        return best


def resolve_speaker(voice: Match | None, visible: list[Match]) -> int | None:
    """Combine clues to decide who just spoke.

    1. A confident voice match wins (works while the robot is being hugged and sees nothing).
    2. Otherwise, if exactly one known person is in view, it was probably them.
    3. Otherwise we don't know; the robot will treat the speaker as unknown and may ask.
    """
    if voice is not None:
        return voice.person_id
    known = {m.person_id for m in visible}
    if len(known) == 1:
        return next(iter(known))
    return None
