"""Synchronize tutorial moves with the current dialogue, never a recording clock."""
from __future__ import annotations

import logging
import re
import time
from typing import TYPE_CHECKING

import numpy as np

from pipeline_nodes import (
    BATTLE_DEFEAT,
    BATTLE_PLAYER_TURN,
    TUTORIAL_INSTRUCTION,
    TUTORIAL_LATER,
    TUTORIAL_LIST,
    TUTORIAL_OK,
    TUTORIAL_REWARD,
)
from solution_engine.models import SolutionError

if TYPE_CHECKING:
    from .backend import MaaBackend

LOG = logging.getLogger("maasvwb.solution")

# Center, CenterBottom, RightTop and CenterTop positions in BattleTutorialCommand
# at 1280 x 720. Common anchors first. The portrait stays left of the text.
DIALOGUE_CENTERS = (
    (640, 227), (640, 633), (640, 397), (640, 360),
    (807, 227), (807, 360), (830, 107), (807, 397),
    (807, 633), (640, 120), (640, 587),
)


def panel(frame: np.ndarray) -> tuple[int, int, bool] | None:
    """Look for the blue dialogue sheet and its white down arrow, in the same frame."""
    if frame.shape != (720, 1280, 3):
        return None
    for x, y in DIALOGUE_CENTERS:
        # The panel is translucent. Use the opaque portrait and both bright
        # horizontal edges; a blue background alone also matches the menu.
        portrait = frame[y-38:y+38, x-320:x-200]
        if np.max(np.abs(portrait[::3, ::3].mean(axis=(0, 1)) - [188, 165, 138])) > 22:
            continue
        lines = frame[y-51:y+52, x-145:x+280:3, 0].mean(axis=1)
        if (lines[:10].max() - lines[11:16].mean() < 17
                or lines[-10:].max() - lines[-16:-11].mean() < 17):
            continue
        arrow = frame[y+21:y+47, x+305:x+327]
        return x, y, bool(np.count_nonzero(arrow.min(axis=2) > 201) >= 16)
    return None


def _text(backend: MaaBackend, frame: np.ndarray, x: int, y: int) -> str:
    node = TUTORIAL_INSTRUCTION
    detail = backend.recognize(node, {node: {"roi": [x-193, y-48, 515, 96]}}, frame=frame)
    return "".join(re.sub(r"\W", "", r.text) for r in getattr(detail, "all_results", ()))


def wait_prompt(backend: MaaBackend, prompt: str, *, finish: bool = False,
                free_play: bool = False) -> bool:
    """Advance only confirmed dialogue/OK. Stop on the requested instruction or result."""
    deadline = time.monotonic() + (100 if finish else 65)
    last = ""
    previous = ""
    reward = False
    released = False
    stable = 0
    clicks = 0
    while time.monotonic() < deadline:
        if backend.is_stopping():
            return False
        frame = backend.capture_frame()
        if frame is None:
            stable = 0
            previous = ""
            time.sleep(.25)
            continue
        box = panel(frame)
        if not box or box[2]:
            previous = ""
        if box:
            x, y, advance = box
            stable = 0
            if free_play:
                if not released and prompt in _text(backend, frame, x, y):
                    LOG.info("[教程] 已确认自由操作提示")
                    released = True
            elif not advance and not finish:
                text = _text(backend, frame, x, y)
                if text and text == previous and re.search(prompt, text):
                    LOG.info("[教程] 命中操作指引：%s", text)
                    time.sleep(.65)
                    return True
                previous = text
                if text:
                    last = text
            if advance:
                clicks += 1
                if clicks > 32:
                    raise SolutionError("教学对话推进超限")
                if not backend.tap(*backend.layout.fixed_point("puzzle_prompt_blank")):
                    return False
                time.sleep(.48)
                continue
        elif free_play and released and backend.verify(BATTLE_PLAYER_TURN, frame):
            stable += 1
            if stable >= 5:
                return True
        elif finish and backend.verify(TUTORIAL_LIST, frame):
            return True
        else:
            stable = 0
            if finish:
                if backend.verify(BATTLE_DEFEAT, frame):
                    raise SolutionError("教程战斗失败")
                if not reward and backend.verify(TUTORIAL_REWARD, frame):
                    LOG.info("[教程] 领取结果：已领取对战教程奖励")
                    if not backend.tap(*backend.layout.fixed_point("puzzle_reward_continue")):
                        return False
                    reward = True
                    time.sleep(1)
                    continue
                later = backend.recognize(TUTORIAL_LATER, frame=frame)
                if later and later.hit and later.box:
                    b = later.box
                    if not backend.tap(b.x + b.w // 2, b.y + b.h // 2):
                        return False
                    time.sleep(1)
                    continue
            ok = backend.recognize(TUTORIAL_OK, frame=frame)
            if ok and ok.hit and ok.box:
                b = ok.box
                if not backend.tap(b.x + b.w // 2, b.y + b.h // 2):
                    return False
                time.sleep(.6)
                continue
        time.sleep(.22)
    raise SolutionError(f"未等到教程指引：{prompt or '完成并返回列表'}，最后识别：{last}")
