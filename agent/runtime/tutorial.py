"""Synchronize tutorial moves with the current dialogue, never a recording clock."""
from __future__ import annotations

import logging
import re
import time
from typing import TYPE_CHECKING, NamedTuple

import numpy as np

from pipeline_nodes import (
    BATTLE_DEFEAT,
    BATTLE_INTERRUPTION,
    BATTLE_PLAYER_TURN,
    PUZZLE_DIALOG_NEXT,
    PUZZLE_LIST,
    PUZZLE_OPENING,
    PUZZLE_TIPS,
    TUTORIAL_ADVANCE,
    TUTORIAL_INSTRUCTION,
    TUTORIAL_LATER,
    TUTORIAL_LIST,
    TUTORIAL_OK,
    TUTORIAL_REWARD,
    TUTORIAL_TIMEOUT_RETRY,
)
from runtime.game_text import game_pattern
from solution_engine.models import SolutionError
from .paths import find_resource_root
from .puzzle_identity import catalog_items

if TYPE_CHECKING:
    from maa.define import OCRResult

    from .backend import MaaBackend

LOG = logging.getLogger("maasvwb.solution")
_DIALOGUE_INTERVAL = .18
_MAX_TYPING_TAPS = 3


def tutorial_edition(solution_id: str) -> str | None:
    """Only require the small edition badge for repeated names in the same tab."""
    items = catalog_items(find_resource_root().parent / "catalog" / "tutorial_catalog.json")
    item = next((entry for entry in items if entry["id"] == solution_id), None)
    if not item:
        return None
    title = item["name"].split(" · ")[0]
    if not any(other["id"] != solution_id and other["series"] == item["series"]
               and other["name"].split(" · ")[0] == title for other in items):
        return None
    badge = game_pattern("tutorial.series").search(item["name"])
    if not badge:
        raise SolutionError(f"同名教程缺少卡包信息：{title}")
    return badge.group()

# Center, CenterBottom, RightTop and CenterTop positions in BattleTutorialCommand
# at 1280 x 720. Common anchors first. The portrait stays left of the text.
DIALOGUE_CENTERS = (
    (640, 227), (640, 633), (640, 397), (640, 360),
    (807, 227), (807, 360), (830, 107), (807, 397),
    (807, 633), (640, 120), (640, 587),
)


def panel(frame: np.ndarray, *, play_card: bool = False) -> tuple[int, int, bool] | None:
    """Look for the blue dialogue sheet and its white down arrow, in the same frame."""
    if frame.shape != (720, 1280, 3):
        return None
    for x, y in DIALOGUE_CENTERS:
        # The panel is translucent. Use the opaque portrait and both bright
        # horizontal edges; a blue background alone also matches the menu.
        portrait = frame[y-38:y+38, x-320:x-200]
        if np.max(np.abs(portrait[::3, ::3].mean(axis=(0, 1)) - [188, 165, 138])) > 22:
            # The PC evolve tooltip can cover the top half of this portrait.
            # The bottom strip, both borders and the instruction remain visible.
            if (x, y) != (640, 227):
                continue
            if np.max(np.abs(portrait[46::3, ::3].mean(axis=(0, 1)) - [203, 190, 142])) > 16:
                # A long PC hand tooltip can cover the whole portrait. Only
                # allow this for a requested play, never for dialogue taps.
                if not play_card:
                    continue
                top = frame[18:26, 60:400:4, 0].mean(axis=1)
                edge = frame[110:270:2, 429:437, 0].mean(axis=0)
                if np.ptp(top) < 70 or np.ptp(edge) < 70:
                    continue
        lines = frame[y-51:y+52, x-145:x+280:3, 0].mean(axis=1)
        if (lines[:10].max() - lines[11:16].mean() < 17
                or lines[-10:].max() - lines[-16:-11].mean() < 17):
            continue
        arrow = frame[y+21:y+47, x+305:x+327]
        return x, y, bool(np.count_nonzero(arrow.min(axis=2) > 201) >= 16)
    return None


def _row_text(backend: MaaBackend, frame: np.ndarray, row: list[OCRResult]) -> str:
    """Read an overlapping line once without letting the detector split it again."""
    row.sort(key=lambda part: part.box[0])
    left, top, width, height = row[0].box
    right, bottom = left + width, top + height
    overlap = False
    for part in row[1:]:
        x, y, w, h = part.box
        if x < right and y < bottom and y + h > top:
            overlap = True
        top = min(top, y)
        right = max(right, x + w)
        bottom = max(bottom, y + h)

    # A partial copy of 用 in the next box can read as 月, 目 or another 用.
    # Keep the original fragments if the single-line reading is inconclusive.
    if overlap:
        node = TUTORIAL_INSTRUCTION
        roi = [left, top, right - left, bottom - top]
        detail = backend.recognize(node, {node: {"roi": roi, "only_rec": True}}, frame=frame)
        hits = getattr(detail, "all_results", ())
        if len(hits) == 1 and hits[0].score >= .9 and re.search(r"\w", hits[0].text):
            return hits[0].text
    return "".join(part.text for part in row)


def _text(backend: MaaBackend, frame: np.ndarray, x: int, y: int) -> str:
    node = TUTORIAL_INSTRUCTION
    detail = backend.recognize(node, {node: {"roi": [x-193, y-48, 515, 96]}}, frame=frame)
    # The OCR engine sometimes returns the right half of a line first when
    # its box starts a pixel higher. Dialogue baselines are about 32 px apart.
    fragments = []
    for result in getattr(detail, "all_results", ()):
        _, top, _, height = result.box
        fragments.append((top + height // 2, result))
    rows: list[tuple[int, list[OCRResult]]] = []
    for center, result in sorted(fragments, key=lambda item: item[0]):
        if not rows or center - rows[-1][0] > 14:
            rows.append((center, []))
        rows[-1][1].append(result)
    dialogue = "".join(_row_text(backend, frame, row) for _, row in rows)
    # HD can also emit 月 before the quote without overlapping boxes.
    # Strip it before punctuation so names such as 『月影指环』 stay intact.
    return re.sub(r"\W", "", dialogue.replace("使用月『", "使用『"))


def _hand_highlight(frame: np.ndarray, source_x: int | None = None) -> bool:
    """Two tall cyan edges around the raised card, below the upper dialogue."""
    b, g, r = frame[336:708:2, 110:1170].astype(np.int16).transpose(2, 0, 1)
    cyan = (b > 205) & (g > 160) & (b - r > 35)
    edges = np.flatnonzero(cyan.sum(axis=0) >= 72)
    if not edges.size or not 180 <= edges[-1] - edges[0] <= 335:
        return False
    return source_x is None or bool(edges[0] + 110 < source_x < edges[-1] + 110)


def _compact_hand_highlight(frame: np.ndarray) -> bool:
    """A dim outline on a collapsed card blocks fast-forward, never authorizes a drag."""
    # The cyan outline pulses before the taller drag guide appears. Look for
    # both sides of a card, not just the glow around its cost in the corner.
    b, g, r = frame[548:708, 110:1170].astype(np.int16).transpose(2, 0, 1)
    cyan = (b > 100) & (g > 125) & (b - r > 25) & (g - r > 35)
    edges = np.flatnonzero(cyan.sum(axis=0) >= 80)
    return bool(edges.size and 140 <= edges[-1] - edges[0] <= 245)


def card_still_guided(backend: MaaBackend, prompt: str, source_x: int) -> bool:
    """Retry only while the same instruction still highlights the original card."""
    previous = None
    for delay in (.55, .4):
        time.sleep(delay)
        frame = backend.capture_frame()
        if frame is None or backend.is_stopping():
            return False
        box = panel(frame)
        if not box or box[2] or not _hand_highlight(frame, source_x):
            return False
        match = re.search(prompt, _text(backend, frame, *box[:2]))
        if not match or not match.group():
            return False
        current = (box, match.group())
        if previous and current != previous:
            return False
        previous = current
    return True


def close_explanation(backend: MaaBackend, *, puzzle: bool = False) -> bool | None:
    """Confirm once and observe dismissal. Return None if the button vanished before the click."""
    time.sleep(.3)
    if backend.is_stopping():
        return False
    frame = backend.capture_frame()
    ok = backend.recognize(TUTORIAL_OK, frame=frame)
    if not ok or not ok.hit or not ok.box:
        return None
    # Keep the opening checks on the actual click frame. A retry prompt or
    # the list behind a fading sheet must not authorize a confirmation.
    if puzzle and (backend.probe(PUZZLE_LIST, frame) is not False
                   or backend.probe(PUZZLE_OPENING, frame) is not False
                   or not backend.verify(TUTORIAL_ADVANCE, frame)
                   or backend.probe(BATTLE_INTERRUPTION, frame) is not False):
        return False
    b = ok.box
    if not backend.tap(b.x + b.w // 2, b.y + b.h // 2):
        return False
    # Give the PC client time to process the release before moving off the
    # button. It sits over the hand, where hovering can hide the next prompt.
    time.sleep(.35)
    if backend.is_stopping() or not backend.clear_card_hover():
        return False
    absent = 0
    for _ in range(12):
        if backend.is_stopping():
            return False
        frame = backend.capture_frame()
        gone = backend.probe(TUTORIAL_OK, frame) is False
        if puzzle and gone:
            # A weak OK can miss twice on the same sheet. Wait for the next
            # dialogue arrow or board, with the broader tips OCR also clear.
            gone = (backend.probe(PUZZLE_TIPS, frame) is False
                    and (backend.verify(PUZZLE_OPENING, frame) or backend.verify(PUZZLE_DIALOG_NEXT, frame)))
        absent = absent + 1 if gone else 0
        if absent >= 2:
            return True
        time.sleep(.25)
    raise SolutionError("教程说明页未关闭，已停止重复点击「好的」")


class _TypingSample(NamedTuple):
    center: tuple[int, int]
    text: str
    bright_pixels: int

    def extends(self, prior: _TypingSample | None) -> bool:
        # OCR can recover a missing suffix on a stationary instruction. Require
        # visible new strokes as well as the same prefix in the same panel.
        return (prior is not None and self.center == prior.center
                and self.text != prior.text and self.text.startswith(prior.text)
                and self.bright_pixels > prior.bright_pixels + 32)


def _dialogue_blank(backend: MaaBackend, x: int, y: int) -> tuple[int, int]:
    # Stay between the opening hand rows, or clear of a long card detail on the left.
    if (x, y) == (830, 107):
        return backend.layout.fixed_point("mulligan_prompt_blank")
    if x == 807:
        return backend.layout.fixed_point("battle_blank_right")
    return backend.layout.fixed_point("puzzle_prompt_blank")


def wait_prompt(backend: MaaBackend, prompt: str, *, finish: bool = False,
                free_play: bool = False, advance_prompt: bool = False,
                play_card: bool = False) -> bool:
    """Speed up typing, advance on arrows and stop on the requested instruction or result."""
    started = time.monotonic()
    deadline = started + (100 if finish else 65)
    last = ""
    previous: tuple[int, int, str] | None = None
    matched_at = 0.0
    reward_taps = 0
    retried_timeout = False
    released = False
    stable = 0
    clicks = 0
    typing_taps = 0
    partial: _TypingSample | None = None
    last_sheet: tuple[int, int, np.ndarray] | None = None
    retry_at = 0.0
    while (sampled_at := time.monotonic()) < deadline:
        if backend.is_stopping():
            return False
        prior, partial = partial, None
        frame = backend.capture_frame()
        if frame is None:
            stable = 0
            previous = None
            last_sheet = None
            time.sleep(.25)
            continue
        visible = panel(frame)
        box = visible
        if not box and play_card and not advance_prompt:
            covered = panel(frame, play_card=True)
            if covered and not covered[2]:
                box = covered
        if not box or box[2]:
            previous = None
        if not box or not box[2]:
            last_sheet = None
        if box:
            x, y, advance = box
            stable = 0
            if free_play or advance_prompt:
                # The dismissible sheet itself authorizes the move. Don't risk
                # skipping its required phrase with a tap just before the arrow.
                if not released and (free_play or advance) and re.search(prompt, _text(backend, frame, x, y)):
                    LOG.info("[教程] 已确认%s：%s", "自由操作提示" if free_play else "操作前对白", prompt)
                    released = True
            elif not advance:
                text = _text(backend, frame, x, y)
                match = None if finish else re.search(prompt, text)
                # Ignore card titles leaking in before the instruction, but wait
                # for its trailing text to finish typing before dragging.
                current = (x, y, text[match.start():]) if match and match.group() else None
                if current:
                    if current == previous:
                        # Text leads the draggable card. Its border pulses, so
                        # accept a persistent instruction even at low brightness.
                        if play_card and time.monotonic() - matched_at < 3 and not _hand_highlight(frame):
                            time.sleep(.18)
                            continue
                        LOG.info("[教程] 命中操作指引：%s", text)
                        return True
                    matched_at = time.monotonic()
                    # Text can lead both the continue arrow and the enabled
                    # drag/evolve target. Recheck after the highlight settles.
                    time.sleep(1.15)
                elif (visible and text and typing_taps < _MAX_TYPING_TAPS
                      and not _hand_highlight(frame) and not _compact_hand_highlight(frame)):
                    # Exclude the portrait, borders and continue arrow.
                    strokes = frame[y-39:y+39, x-190:x+300, 2] > 201
                    partial = _TypingSample((x, y), text, int(np.count_nonzero(strokes)))
                    if partial.extends(prior):
                        if backend.is_stopping() or not backend.tap(*_dialogue_blank(backend, x, y)):
                            return False
                        typing_taps += 1
                previous = current
                if text:
                    last = text
            if advance:
                # A card description can cover the blank spot even when the
                # game leaves the dialogue centered. Retry on the sheet itself
                # only if the same text and continue arrow are still visible.
                lines = frame[y-39:y+39:2, x-190:x+288:2, 2].astype(np.int16)
                unchanged = (last_sheet is not None and last_sheet[:2] == (x, y)
                             and np.mean(np.abs(last_sheet[2] - lines)) < 3)
                if unchanged and time.monotonic() < retry_at:
                    time.sleep(_DIALOGUE_INTERVAL)
                    continue
                clicks += 1
                if clicks > 32:
                    raise SolutionError("教学对话推进超限")
                last_sheet = (x, y, lines)
                if x == 807 or (unchanged and x == 640):
                    point = (x, y)
                else:
                    point = _dialogue_blank(backend, x, y)
                if not backend.tap(*point):
                    return False
                typing_taps = 0
                retry_at = time.monotonic() + .48
                # Long lessons can still be advancing after a minute. Give a
                # new sheet time to settle, never extend on a repeated click.
                if not finish and not unchanged:
                    deadline = min(started + 100, max(deadline, time.monotonic() + 15))
        elif released and (advance_prompt or backend.verify(BATTLE_PLAYER_TURN, frame)):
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
                if backend.verify(TUTORIAL_REWARD, frame):
                    if reward_taps >= 3:
                        raise SolutionError("教程奖励页未关闭")
                    reward_taps += 1
                    LOG.info("[教程] 确认奖励页，点击继续（第 %d 次）", reward_taps)
                    if not backend.tap(*backend.layout.fixed_point("puzzle_reward_continue")):
                        return False
                    time.sleep(2)
                    continue
                retry = backend.recognize(TUTORIAL_TIMEOUT_RETRY, frame=frame)
                if retry and retry.hit and retry.box:
                    if retried_timeout:
                        raise SolutionError("教程结算重试后仍然超时")
                    retried_timeout = True
                    LOG.info("[教程] 结算超时，重试一次")
                    b = retry.box
                    if not backend.tap(b.x + b.w // 2, b.y + b.h // 2):
                        return False
                    time.sleep(2)
                    continue
                later = backend.recognize(TUTORIAL_LATER, frame=frame)
                if later and later.hit and later.box:
                    b = later.box
                    if not backend.tap(b.x + b.w // 2, b.y + b.h // 2):
                        return False
                    time.sleep(1)
                    continue
            if backend.verify(TUTORIAL_OK, frame):
                if close_explanation(backend) is False:
                    return False
                continue
        if box and previous is None:
            # Include capture and OCR in the interval. Never queue a second tap.
            time.sleep(max(0., _DIALOGUE_INTERVAL - (time.monotonic() - sampled_at)))
        else:
            time.sleep(.22)
    raise SolutionError(f"未等到教程指引：{prompt or '完成并返回列表'}，最后识别：{last}")
