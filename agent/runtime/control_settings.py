"""Read the PC battle bindings without accepting or editing any game settings."""
from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING, Callable, Iterator, Literal, TypeVar

import numpy as np
from maa.define import OCRResult

from battle_controls import BattleControls, CardInfo, Point, Selection, controls
from daily.screen import Word
from pipeline_nodes import BATTLE_PLAYER_TURN, PUZZLE_MENU_BUTTON, PUZZLE_OPERABLE, TUTORIAL_LEADER_OPERABLE
from routine.device import Blocked, current_platform, uses_pc_mouse

from .events import emit_event
from .puzzle_attack import unobscured_frames
from .tutorial import panel

if TYPE_CHECKING:
    from .backend import MaaBackend


LOGGER = logging.getLogger("maasvwb.controls")
_OCR = "识别_日常页面"
_TITLE = (545, 52, 190, 40)
_CANCEL = (468, 618, 87, 37)
_OPERATION = (868, 123, 84, 32)
_OPERATION_INTERNATIONAL = (816, 123, 84, 32)
_KEYS = (959, 238, 163, 34)
_KEYBOARD = "键盘按键设置"
_T = TypeVar("_T")
Rect = tuple[int, int, int, int]


def _center(rect: Rect) -> Point:
    x, y, width, height = rect
    return x + width // 2, y + height // 2


class _Unrecognized(Blocked):
    """An observation timed out without an input failure or cancellation."""


class _Settings:
    def __init__(self, backend: MaaBackend):
        self.backend = backend

    def _words(self, frame: np.ndarray, rect: Rect, *, line: bool = False) -> list[Word]:
        result = self.backend.recognize(_OCR, {_OCR: {"roi": list(rect), "only_rec": line}}, frame=frame)
        return [Word.from_ocr(item.box, item.score, item.text) for item in result.all_results
                if isinstance(item, OCRResult)] if result else []

    def _line(self, frame: np.ndarray, rect: Rect) -> str:
        words = self._words(frame, rect, line=True)
        return words[0].text if len(words) == 1 and words[0].score >= .85 else ""

    def _menu(self, frame: np.ndarray) -> tuple[Point, Point] | None:
        if self._line(frame, (570, 65, 140, 43)) != "对战菜单":
            return None
        buttons = {}
        for word in self._words(frame, (454, 104, 370, 370)):
            if word.text not in ("设置", "返回对战") or word.score < .85:
                continue
            if word.text in buttons or abs(word.center[0] - 640) > 20:
                return None
            buttons[word.text] = word.center
        if len(buttons) == 2 and buttons["设置"][1] + 40 < buttons["返回对战"][1]:
            return buttons["设置"], buttons["返回对战"]
        return None

    def _dialog(self, frame: np.ndarray, title: str) -> bool:
        return self._line(frame, _TITLE) == title and self._line(frame, _CANCEL) == "取消"

    def bindings(self, frame: np.ndarray) -> BattleControls | None:
        # At the initial scroll position these same two boxes contain the play
        # and evolution shortcuts. Always identify both rows in this frame.
        if (not self._dialog(frame, _KEYBOARD)
                or self._line(frame, (115, 383, 200, 34)) != "显示卡牌信息窗口"
                or self._line(frame, (115, 446, 60, 34)) != "选择"):
            return None
        try:
            info = CardInfo(self._line(frame, (719, 383, 242, 34)))
            selection = Selection(self._line(frame, (719, 446, 242, 34)).replace("・", "·"))
        except ValueError:
            return None
        if info in (CardInfo.RIGHT, CardInfo.MIDDLE):
            for y in (257, 319):
                shortcut = self._line(frame, (719, y, 242, 34))
                if not shortcut or shortcut == info:
                    return None
        return BattleControls(info, selection)

    def _read(self, observe: Callable[[np.ndarray], _T | None], label: str, *, timeout: float = 4,
              frames: Iterator[np.ndarray | None] | None = None) -> _T:
        # During a transition the next dialog can be legible before it accepts input.
        deadline = time.monotonic() + timeout
        previous = None
        while time.monotonic() < deadline:
            if self.backend.is_stopping():
                raise Blocked("已停止读取对战操作设置")
            frame = next(frames, None) if frames is not None else self.backend.capture_frame()
            value = observe(frame) if frame is not None else None
            if value and previous == value:
                return value
            previous = value
            time.sleep(.18)
        raise _Unrecognized(f"读取对战操作设置时未能确认{label}，已停止操作")

    def _tap(self, point: Point) -> None:
        if not self.backend.tap(*point):
            raise Blocked("读取对战操作设置时点击失败")

    def read(self, board: Callable[[np.ndarray], bool], *, tutorial: bool = False) -> BattleControls:
        # A direct tutorial start can land in another battle. The card panel
        # itself can match the leader border, so require a separate dialogue.
        frames = unobscured_frames(self.backend, dismiss=True,
                                   can_dismiss=(lambda f: panel(f) is not None) if tutorial else None)
        self._read(board, "对战菜单按钮", timeout=30, frames=frames)
        self._tap(self.backend.layout.fixed_point("puzzle_menu"))
        self._tap(self._read(self._menu, "对战菜单")[0])
        # The international settings page has five tabs instead of six.
        operation = _OPERATION_INTERNATIONAL if current_platform().international else _OPERATION
        self._read(lambda f: self._dialog(f, "设置") and self._line(f, operation) == "操作", "操作选项卡")
        self._tap(_center(operation))
        self._read(lambda f: self._dialog(f, "设置") and self._line(f, _KEYS) == _KEYBOARD, _KEYBOARD)
        self._tap(_center(_KEYS))
        self._read(lambda f: self._dialog(f, _KEYBOARD)
                   and self._line(f, (115, 206, 120, 35)) in ("结束回合", "对战记录"), "对战按键列表")
        # Scroll in the empty space between labels and shortcuts, away from 变更.
        if not self.backend.swipe(477, 517, 476, 249, 350):
            raise Blocked("未能滚动对战按键列表")
        try:
            value = self._read(self.bindings, "对战按键")
        except _Unrecognized:
            value = None

        # Unwind an unreadable value, never issue cleanup input on cancellation
        # or an input guard failure. Each cancel belongs to a different dialog.
        for title in (_KEYBOARD, "设置"):
            self._read(lambda f: self._dialog(f, title), f"「{title}」的取消按钮")
            self._tap(_center(_CANCEL))
        self._tap(self._read(self._menu, "返回对战")[1])
        # Returning leaves the cursor over an enemy follower. Wait for the
        # panel to clear before trusting either the menu or the board again.
        self._read(board, "返回后的对战画面", frames=unobscured_frames(self.backend, dismiss=True))
        if value is None:
            raise Blocked("未能读取「显示卡牌信息窗口」和「选择」，请检查设置和快捷键冲突")
        return value


def prepare_controls(backend: MaaBackend, mode: Literal["puzzle", "tutorial", "battle"], *,
                     check_identity: Callable[[np.ndarray], None] | None = None) -> None:
    if not uses_pc_mouse() or controls.get() is not None:
        return

    def board(frame: np.ndarray) -> bool:
        if not backend.verify(PUZZLE_MENU_BUTTON, frame):
            return False
        if mode == "puzzle":
            if not backend.verify(PUZZLE_OPERABLE, frame):
                return False
            if check_identity:
                check_identity(frame)
            return True
        if mode == "tutorial":
            return panel(frame) is not None or backend.verify(TUTORIAL_LEADER_OPERABLE, frame)
        return backend.verify(BATTLE_PLAYER_TURN, frame)

    value = _Settings(backend).read(board, tutorial=mode == "tutorial")
    controls.set(value)
    message = f"已读取对战操作设置，显示卡牌信息窗口「{value.info}」，选择「{value.selection}」"
    LOGGER.info(message)
    emit_event("controls", message, card_info=value.info, selection=value.selection)
