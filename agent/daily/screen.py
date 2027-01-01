"""Immutable observations shared by daily page readers and navigation."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from math import dist
import re
from typing import TYPE_CHECKING

from solution_engine.layout import Rect

if TYPE_CHECKING:
    from daily.park_board import ParkBoard


Point = tuple[int, int]
DIALOG_DANGER = re.compile("购买|消费|支付|钥匙|卡包券|钻石|消耗|匹配|阶位|房间|未开放|已结束|付费|金币|水晶|变更券")


@dataclass(frozen=True)
class Word:
    text: str
    score: float
    center: Point
    # UI matching ignores whitespace, but spaces can distinguish user-defined deck names.
    raw_text: str = field(default="", compare=False, repr=False)

    @classmethod
    def from_ocr(cls, box, score, text) -> Word:
        x, y, w, h = box
        return cls(re.sub(r"\s+", "", text), float(score), (int(x + w // 2), int(y + h // 2)), text)


LineReader = Callable[[Rect], list[Word]]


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
    missions: tuple[Mission, ...] = ()
    status: str = ""
    button: Point | None = None
    options: tuple[tuple[str, Point], ...] = ()
    park: ParkBoard | None = None
    notice: str = ""
    deck_name: str = ""
    deck_tabs: tuple[tuple[str, Point], ...] = ()
    # Visible landmarks for scrolling. They are never tap targets.
    dungeon_row: tuple[tuple[str, Point], ...] = ()

    @property
    def is_reward_receipt(self) -> bool:
        return self.page in {"park_receipt", "reward_receipt", "login_pack_result", "pack_result"}

    def signature(self, *, leaving_missions: bool = False):
        # Scores and coordinates jitter. Compare intent, not exact OCR rectangles.
        return (self.page, self.status, self.button is not None, self.park, self.notice, self.deck_name,
                self.park.weekly_days_left if self.park else None,
                tuple(key for key, _ in self.options),
                tuple(key for key, _ in self.deck_tabs),
                tuple(key for key, _ in self.dungeon_row),
                tuple((m.label, m.state, m.current, m.total, m.coins, None if leaving_missions else m.confidence >= .95)
                      for m in self.missions))

    def agrees_with(self, other: Screen, *, leaving_missions: bool = False) -> bool:
        if self.signature(leaving_missions=leaving_missions) != other.signature(leaving_missions=leaving_missions):
            return False
        first = [self.button, *(m.button for m in self.missions), *(m.change for m in self.missions)]
        second = [other.button, *(m.button for m in other.missions), *(m.change for m in other.missions)]
        first.extend(point for _, point in self.options)
        second.extend(point for _, point in other.options)
        first.extend(point for _, point in self.deck_tabs)
        second.extend(point for _, point in other.deck_tabs)
        first.extend(point for _, point in self.dungeon_row)
        second.extend(point for _, point in other.dungeon_row)
        return all(a == b or (a is not None and b is not None and dist(a, b) <= 8)
                   for a, b in zip(first, second))


def unique_button(words: list[Word], labels: set[str]) -> Point | None:
    matches = [w.center for w in words if w.text in labels and w.score >= 0.95]
    return matches[0] if len(matches) == 1 else None
