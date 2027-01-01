"""Battle gestures shared by scripted solutions and the battle runner."""
from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol


class CardInfo(StrEnum):
    HOVER = "鼠标悬停"
    LEFT = "单击左键"
    HOLD = "长按左键"
    RIGHT = "单击右键"
    MIDDLE = "单击滚轮"


class Selection(StrEnum):
    DRAG = "拖动"
    CLICK = "单击"
    BOTH = "拖动·单击"


@dataclass(frozen=True)
class BattleControls:
    info: CardInfo
    selection: Selection


# Scoped to a DeviceLease loan. A batch may create a new backend for each level.
controls: ContextVar[BattleControls | None] = ContextVar("battle_controls", default=None)

Point = tuple[int, int]


class SelectionBackend(Protocol):
    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int) -> bool: ...
    def click_selection(self, source: Point, target: Point, *, attack: bool) -> bool: ...


def uses_click_selection() -> bool:
    mode = controls.get()
    return mode is not None and mode.selection == Selection.CLICK


def select_battle(backend: SelectionBackend, source: Point, target: Point, duration_ms: int,
                  *, attack: bool = False) -> bool:
    """Only card plays and attacks follow this setting. Other swipes stay literal."""
    if uses_click_selection():
        return backend.click_selection(source, target, attack=attack)
    return backend.swipe(*source, *target, duration_ms)
