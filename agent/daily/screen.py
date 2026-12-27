"""Immutable observations shared by daily page readers and navigation."""
from __future__ import annotations

from dataclasses import dataclass
from math import dist
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from daily.park_board import ParkBoard


Point = tuple[int, int]


@dataclass(frozen=True)
class Word:
    text: str
    score: float
    center: Point

    @classmethod
    def from_ocr(cls, box, score, text) -> Word:
        x, y, w, h = box
        return cls(re.sub(r"\s+", "", text), float(score), (int(x + w // 2), int(y + h // 2)))


@dataclass(frozen=True)
class Mission:
    label: str
    state: str
    target_id: str = ""
    current: int | None = None
    total: int | None = None
    mode: str = "unknown"
    confidence: float = 0
    button: Point | None = None
    change: Point | None = None
    coins: int | None = None


@dataclass(frozen=True)
class Screen:
    page: str
    frame: int
    captured: float
    account: str = ""
    missions: tuple[Mission, ...] = ()
    status: str = ""
    button: Point | None = None
    options: tuple[tuple[str, Point], ...] = ()
    park: ParkBoard | None = None
    notice: str = ""

    def signature(self):
        # Scores and coordinates jitter. Compare intent, not exact OCR rectangles.
        return (self.page, self.account, self.status, self.button is not None, self.park, self.notice,
                self.park.weekly_days_left if self.park else None,
                tuple(key for key, _ in self.options),
                tuple((m.label, m.state, m.current, m.total, m.coins, m.confidence >= 0.95) for m in self.missions))

    def agrees_with(self, other: Screen) -> bool:
        if self.signature() != other.signature():
            return False
        first = [self.button, *(m.button for m in self.missions), *(m.change for m in self.missions)]
        second = [other.button, *(m.button for m in other.missions), *(m.change for m in other.missions)]
        first.extend(point for _, point in self.options)
        second.extend(point for _, point in other.options)
        return all(a == b or (a is not None and b is not None and dist(a, b) <= 8)
                   for a, b in zip(first, second))


def unique_button(words: list[Word], labels: set[str]) -> Point | None:
    matches = [w.center for w in words if w.text in labels and w.score >= 0.95]
    return matches[0] if len(matches) == 1 else None
