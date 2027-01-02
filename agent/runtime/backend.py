from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, cast

import numpy as np
from maa.context import Context
from maa.define import OCRResult
from maa.pipeline import JWaitFreezes

from battle_controls import CardInfo, Point, controls
from runtime.game_text import game_pattern
from daily.observation import Reader
from daily.visual import page_ocr_image
from pipeline_nodes import (
    ACTIVATION_CONFIRM,
    ACTIVATION_DIALOG,
    BATTLE_FOLLOWER_ATTACK,
    BATTLE_HAND_COST,
    BATTLE_INTERRUPTION,
    BATTLE_LEADER_HEALTH,
    BATTLE_OPPONENT_TURN,
    BATTLE_PLAYER_TURN,
    CURRENT_ENERGY,
    CURRENT_HAND_COUNT,
    DUNGEON_FLOOR,
    DUNGEON_LIST,
    LEFT_CARD_INFO,
    PUZZLE_DIALOG_NEXT,
    PUZZLE_LIST,
    PUZZLE_MENU_BUTTON,
    PUZZLE_OPENING,
    PUZZLE_OPERABLE,
    RIGHT_CARD_INFO,
    TUTORIAL_ADVANCE,
    TUTORIAL_OK,
)
from routine.device import check_pointer, current_platform, uses_pc_mouse
from solution_engine.attack import AttackCheck, AttackState
from solution_engine.layout import BoardLayout
from solution_engine.models import SolutionError

from .click_selection import attack_border_unchanged, selection_visible
from .paths import find_resource_root
from .puzzle_attack import unobscured_frames, wait_attack_ready, wait_attack_result
from .tutorial import close_explanation


LOGGER = logging.getLogger("maasvwb.solution")
_FRAME_UNSET = object()


class AttackerNotSelected(SolutionError):
    """The source click succeeded but the board remained idle throughout."""


@dataclass(frozen=True)
class LeaderHealth:
    ally: int
    enemy: int


@dataclass(frozen=True)
class ObservedBoardState:
    """同一帧中观测到的场上随从状态。"""

    ally_count: int
    enemy_count: int
    enemy_ward_indexes: tuple[int, ...]
    ally_attacks: tuple[int | None, ...] = ()
    enemy_centers: tuple[int, ...] = ()


@dataclass(frozen=True)
class RecordedGesture:
    start_ms: int
    end_ms: int
    start: tuple[int, int]
    end: tuple[int, int]


class MaaBackend:
    """把通用解法动作适配到 MaaFramework Controller。"""

    def __init__(self, context: Context, layout: BoardLayout, *,
                 checkpoint: Callable[[], None] | None = None,
                 before_first_input: Callable[[], None] | None = None) -> None:
        self.context = context
        self.controller = context.tasker.controller
        self.layout = layout
        self.checkpoint = checkpoint
        self._before_first_input = before_first_input
        self._menu_reader: Reader | None = None

    @property
    def menu_reader(self) -> Reader:
        """Standalone navigation and dungeon OCR use the same client layout."""
        platform = current_platform()
        if self._menu_reader is None or self._menu_reader.platform != platform:
            self._menu_reader = Reader(find_resource_root() / "layouts" / "daily.json", platform=platform)
        return self._menu_reader

    @staticmethod
    def _wait_success(job) -> bool:
        job.wait()
        return bool(job.succeeded)

    def _ready_for_input(self) -> bool:
        if self.is_stopping():
            return False
        if self._before_first_input is not None:
            self._before_first_input()
            self._before_first_input = None
            return not self.is_stopping()
        return True

    def tap(self, x: int, y: int, *, on_stopped: Callable[[], None] | None = None, contact: int = 0) -> bool:
        if not self._ready_for_input():
            if on_stopped:
                on_stopped()
            return False
        check_pointer((x, y))
        if contact:
            return self._wait_success(self.controller.post_click(x, y, contact=contact))
        return self._wait_success(self.controller.post_click(x, y))

    def _hover(self, point: tuple[int, int]) -> bool:
        if not self._ready_for_input():
            return False
        check_pointer(point)
        return self._wait_success(self.controller.post_touch_move(*point))

    def open_card_details(self, x: int, y: int) -> bool:
        if uses_pc_mouse():
            y = self.layout.fixed_point("puzzle_attack_row")[1]
        return self.inspect_card(x, y)

    def inspect_card(self, x: int, y: int) -> bool:
        if not uses_pc_mouse():
            return self.tap(x, y)
        mode = controls.get()
        if not mode or mode.info == CardInfo.HOVER:
            return self._hover((x, y))
        if mode.info == CardInfo.HOLD:
            return self.swipe(x, y, x, y, 350)
        if mode.info == CardInfo.MIDDLE:
            # Steam can ignore a middle click delivered with the pointer move.
            # Let the card receive the move first, then press the button once.
            if not self._hover((x, y)) or not self._sleep_interruptible(150):
                return False
        contact = {CardInfo.LEFT: 0, CardInfo.RIGHT: 1, CardInfo.MIDDLE: 2}[mode.info]
        return self.tap(x, y, contact=contact)

    def expand_hand_by_click(self, point: Point) -> np.ndarray | None:
        """Return the confirmed frame so a raised card cannot hide the other cost gems."""
        if self.is_stopping():
            return None
        before = self.capture_frame()
        if (before is None or before.shape != (720, 1280, 3)
                or not self.verify(PUZZLE_MENU_BUTTON, before) or not self.tap(*point)):
            return None
        picked = None
        raised = clear = 0
        for sample in range(12):
            if not self._sleep_interruptible(400 if sample == 0 else 120):
                return None
            frame = self.capture_frame()
            if frame is None or frame.shape != before.shape:
                return None
            # The menu dims during selection. Require both the local gem and
            # the menu state to agree before tapping the same hand slot once.
            menu = self.probe(PUZZLE_MENU_BUTTON, frame)
            held = selection_visible(before, frame, point[0], attack=False)
            raised = raised + 1 if held and menu is False else 0
            if picked is None and raised == 2:
                if not self.tap(*point):
                    return None
                picked = frame
                continue
            released = picked is None or selection_visible(frame, picked, point[0], attack=False)
            clear = clear + 1 if menu and not held and released else 0
            if clear == 2:
                return None if self.is_stopping() else frame
        return None

    def click_selection(self, source: Point, target: Point, *, attack: bool) -> bool:
        if self.is_stopping():
            return False
        if attack:
            source = source[0], self.layout.fixed_point("puzzle_attack_row")[1]
        before = self.capture_frame()
        if before is None or before.shape != (720, 1280, 3) or not self.tap(*source):
            return False
        seen = False
        expand_x = self.layout.fixed_point("hand_expand")[0] if not attack else None
        returned = False
        idle = attack and self.verify(PUZZLE_MENU_BUTTON, before)
        frame = None
        for _ in range(12):
            if not self._sleep_interruptible(120):
                return False
            frame = self.capture_frame()
            if frame is None or frame.shape != before.shape:
                seen = returned = idle = False
                continue
            marked = selection_visible(before, frame, source[0], attack=attack)
            if seen and marked:
                return self.tap(*target)
            seen = marked
            if idle:
                idle = (not marked and self.verify(PUZZLE_MENU_BUTTON, frame)
                        and attack_border_unchanged(before, frame, source[0]))
            # In single-click mode opening the fan can pick up a card at the
            # expand button. The source click then puts it back. Require two
            # frames showing that gem gone before selecting the source once.
            if expand_x is not None:
                dropped = not marked and selection_visible(frame, before, expand_x, attack=False)
                if returned and dropped:
                    if not self.tap(*source):
                        return False
                    before = frame
                    expand_x = None
                returned = dropped
        if (idle and frame is not None and self._same_attack_board(before, frame, source[0])
                and not self.is_stopping()):
            raise AttackerNotSelected("点击后随从未进入攻击选择状态")
        LOGGER.warning("未确认%s已选中，取消第二次点击", "攻击随从" if attack else "手牌")
        return False

    def _same_attack_board(self, before: np.ndarray, frame: np.ndarray, x: int) -> bool:
        if (not self.verify(BATTLE_PLAYER_TURN, frame)
                or any(self.probe(node, frame) is not False
                       for node in (BATTLE_INTERRUPTION, LEFT_CARD_INFO, RIGHT_CARD_INFO))):
            return False
        allies = self._follower_stat_peaks("ally", frame=before)
        current = self._follower_stat_peaks("ally", frame=frame)
        if (not allies or not current or len(allies) != len(current)
                or not any(abs(peak + 46 - x) <= 40 for peak in allies)
                or any(abs(a - b) > 10 for a, b in zip(allies, current))):
            return False
        old = self.observe_board_state(frame=before)
        new = self.observe_board_state(frame=frame)
        return (old is not None and new is not None and old.enemy_count == new.enemy_count
                and old.enemy_ward_indexes == new.enemy_ward_indexes
                and all(abs(a - b) <= 10 for a, b in zip(old.enemy_centers, new.enemy_centers)))

    def clear_card_hover(self) -> bool:
        """A newly played follower under the pointer can cover the next instruction."""
        return not uses_pc_mouse() or self._hover(self.layout.fixed_point("puzzle_prompt_blank"))

    def tutorial_card_pending(self, prompt: str, source_x: int) -> bool:
        from .tutorial import card_still_guided
        return card_still_guided(self, prompt, source_x)

    def wait_tutorial_prompt(self, prompt: str, *, free_play: bool = False,
                             advance_prompt: bool = False, play_card: bool = False) -> bool:
        from .tutorial import wait_prompt
        return wait_prompt(self, prompt, free_play=free_play,
                           advance_prompt=advance_prompt, play_card=play_card)

    def dismiss_card_details(self) -> bool:
        if not uses_pc_mouse():
            return self.tap(*self.layout.fixed_point("play_area"))
        if not self.clear_card_hover():
            return False
        if controls.get() is None:
            return True
        # An actionable panel can persist even after the pointer moves away.
        # Reuse the attack guard to dismiss at most one verified side panel.
        deadline = time.monotonic() + 5
        for frame in unobscured_frames(self, dismiss=True):
            if frame is not None:
                return True
            if time.monotonic() >= deadline or not self._sleep_interruptible(150):
                break
        return False

    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int) -> bool:
        if not self._ready_for_input():
            return False
        check_pointer((x1, y1), (x2, y2))
        return self._wait_success(
            self.controller.post_swipe(x1, y1, x2, y2, duration_ms)
        )

    def key(self, keycode: int) -> bool:
        if not self._ready_for_input():
            return False
        check_pointer()
        return self._wait_success(self.controller.post_click_key(keycode))

    def probe(self, pipeline_node: str, frame=_FRAME_UNSET) -> bool | None:
        """截图失败或识别未启动时返回 None，只有正常未命中才返回 False。"""
        detail = self.recognize(pipeline_node, frame=frame)
        return None if detail is None else detail.hit

    def verify(self, pipeline_node: str, frame=_FRAME_UNSET) -> bool:
        return self.probe(pipeline_node, frame) is True

    def confirm_activation_if_shown(self) -> bool:
        """Called only after tapping the amulet's own activation button."""
        observed = submitted = False
        complete = clear = 0
        for sample in range(16):
            if self.is_stopping():
                return False
            frame = self.capture_frame()
            visible = self.probe(ACTIVATION_CONFIRM, frame)
            clear = clear + 1 if visible is False else 0
            # Allow for a late dialog. Once any part appears, only a confirmed
            # submission followed by two unobstructed frames permits targeting.
            if clear >= 2 and (submitted or (not observed and sample >= 5)):
                return not self.is_stopping()
            observed |= visible is True
            dialog = self.recognize(ACTIVATION_DIALOG, frame=frame) if visible and not submitted else None
            if dialog and dialog.hit and dialog.box is not None:
                complete += 1
                if complete == 2:
                    box = dialog.box
                    if not self.tap(box.x + box.w // 2, box.y + box.h // 2):
                        return False
                    submitted = True
                    LOGGER.info("已确认护符「是否启动？」，等待弹窗关闭")
            else:
                complete = 0
            time.sleep(.2)
        return False

    def read_turn(self, frame) -> str | None:
        """Reuse this frame's unfiltered OCR candidates when the two turn nodes share a detector."""
        detail = self.recognize(BATTLE_PLAYER_TURN, frame=frame)
        if detail is not None and detail.hit:
            return BATTLE_PLAYER_TURN
        if detail is not None:
            mine = (self.context.get_node_data(BATTLE_PLAYER_TURN) or {}).get("recognition", {})
            other = (self.context.get_node_data(BATTLE_OPPONENT_TURN) or {}).get("recognition", {})
            if mine.get("type") == other.get("type") == "OCR":
                left, right = dict(mine.get("param", {})), dict(other.get("param", {}))
                expected = right.pop("expected", None)
                threshold = right.pop("threshold", None)
                left.pop("expected", None)
                left.pop("threshold", None)
                if (left == right and not left.get("replace") and left.get("index") == 0
                        and isinstance(expected, list) and expected and isinstance(threshold, (float, int))):
                    if any(isinstance(hit, OCRResult) and hit.score >= threshold
                           and any(re.search(pattern, hit.text) for pattern in expected)
                           for hit in detail.all_results):
                        return BATTLE_OPPONENT_TURN
                    return None
        # A platform override may move one of the ROIs or use a different model.
        return BATTLE_OPPONENT_TURN if self.verify(BATTLE_OPPONENT_TURN, frame) else None

    def capture_frame(self):
        # Restore an input-enabled HD window before FramePool sees a minimized client.
        check_pointer()
        capture = self.controller.post_screencap()
        capture.wait()
        if not capture.succeeded:
            return None
        return np.array(self.controller.cached_image, copy=True)

    def read_hand_count(self, *, frame=_FRAME_UNSET) -> int | None:
        """从盘面左下角牌堆状态栏读取当前手牌数。"""
        detail = self.recognize(CURRENT_HAND_COUNT, frame=frame)
        result = detail.best_result if detail and detail.hit else None
        text = getattr(result, "text", "")
        match = re.search(r"\d+", text)
        if match is None:
            LOGGER.warning("未能读取当前手牌数量: %r", text)
            return None
        count = int(match.group())
        if not 0 <= count <= 9:
            LOGGER.warning("当前手牌数量超出支持范围: %d", count)
            return None
        LOGGER.info("实时手牌数量: %d", count)
        return count

    def read_deck_count(self, *, frame=_FRAME_UNSET) -> int | None:
        """Read only the own-deck numeric region, from the hand observation frame."""
        detail = self.recognize("识别_当前牌库数量", frame=frame)
        result = detail.best_result if detail and detail.hit else None
        text = getattr(result, "text", "").strip()
        if re.fullmatch(r"[0-9]{1,3}", text) is None:
            return None
        return int(text)

    def read_energy_points(self, *, frame=_FRAME_UNSET) -> tuple[int, int] | None:
        """读取玩家侧能量点，返回（当前值，上限）。"""
        detail = self.recognize(CURRENT_ENERGY, frame=frame)
        result = detail.best_result if detail and detail.hit else None
        if result is None and detail:
            results = getattr(detail, "all_results", ())
            result = results[0] if results else None
        text = getattr(result, "text", "")
        if "+" in text or "＋" in text:
            # The compact crop drops the first digit of e.g. 6+1 /6.
            wide = self.recognize(CURRENT_ENERGY, {
                CURRENT_ENERGY: {"roi": [1070, 408, 194, 45], "only_rec": False,
                                 "expected": [r"\d+\s*[+＋]\s*1\s*/\s*\d+"]}
            }, frame=frame)
            if not wide or not wide.hit:
                return None
            text = getattr(wide.best_result, "text", "")
        parsed = self._parse_energy_text(text)
        if parsed is None:
            LOGGER.warning("未能读取当前能量点: %r", text)
            return None
        current, maximum = parsed
        LOGGER.info("实时能量点: %d/%d（OCR=%r）", current, maximum, text)
        return current, maximum

    def leader_health_digit(self, region: str, frame) -> int | None:
        detail = self.recognize(BATTLE_LEADER_HEALTH, {
            BATTLE_LEADER_HEALTH: {"roi": list(self.layout.region(region))},
        }, frame=frame)
        results = detail.all_results if detail and detail.hit else ()
        if len(results) != 1:
            return None
        text = str(getattr(results[0], "text", "")).strip()
        return int(text) if re.fullmatch(r"[1-9][0-9]?", text) else None

    def read_leader_health(self, *, hand_expanded: bool = False) -> LeaderHealth | None:
        """Require two complete, identical observations; never reuse old HP after actions."""
        samples: list[LeaderHealth] = []
        regions = (
            "ally_leader_health_expanded" if hand_expanded else "ally_leader_health",
            "enemy_leader_health",
        )
        for sample in range(2):
            if sample:
                time.sleep(0.15)
            frame = self.capture_frame()
            if frame is None:
                return None
            values: list[int] = []
            for region in regions:
                value = self.leader_health_digit(region, frame)
                if value is None:
                    return None
                values.append(value)
            samples.append(LeaderHealth(*values))
        return samples[0] if samples[0] == samples[1] else None

    @staticmethod
    def _parse_energy_text(text: str) -> tuple[int, int] | None:
        normalized = text.translate(str.maketrans({"I": "1", "l": "1", "|": "/"}))
        if "+" in normalized or "＋" in normalized:
            bonus = game_pattern("backend.energy").fullmatch(normalized.strip())
            if bonus and 0 <= int(bonus[1]) <= int(bonus[2]) <= 10 and int(bonus[2]) >= 1:
                # Effective spendable energy for this turn only.
                return int(bonus[1]) + 1, int(bonus[2])
            return None
        match = re.search(r"(\d+)\s*/\s*(\d+)", normalized)
        candidates: list[tuple[int, int]] = []
        if match is not None:
            current_text, maximum_text = match.groups()
            candidates.append((int(current_text), int(maximum_text)))
        digits = re.sub(r"\D", "", normalized)

        # 没有可见分隔符时，先尝试不丢字符的紧凑写法。尤其是 010，
        # 它应解释为 0/10，而不是把中间的 1 当作斜杠得到 0/0。
        if len(digits) in {2, 4}:
            middle = len(digits) // 2
            candidates.append((int(digits[:middle]), int(digits[middle:])))
        elif len(digits) == 3 and digits.endswith("10"):
            candidates.append((int(digits[0]), 10))

        # OCR 也可能把斜杠识别为数字 1，例如 3/3 -> 313。
        for separator in (index for index, value in enumerate(digits) if value == "1"):
            if separator == 0 or separator == len(digits) - 1:
                continue
            candidates.append((int(digits[:separator]), int(digits[separator + 1 :])))
        valid = [pair for pair in candidates if 0 <= pair[0] <= pair[1] and 1 <= pair[1] <= 10]
        return valid[0] if valid else None

    def read_follower_count(self, side: str, *, frame=None) -> int | None:
        """根据随从左下角蓝色攻击力数字，读取当前一侧的随从数量。"""
        peaks = self._follower_stat_peaks(side, frame=frame)
        return len(peaks) if peaks is not None else None

    def _follower_stat_peaks(self, side: str, *, frame=None) -> tuple[int, ...] | None:
        regions = {
            "enemy": "enemy_follower_stats",
            "ally": "ally_follower_stats",
        }
        if side not in regions:
            raise ValueError(f"未知场上阵营: {side}")
        frame = self.capture_frame() if frame is None else frame
        if frame is None or frame.ndim != 3 or frame.shape[2] < 3:
            return None

        region_x, y, width, height = self.layout.region(regions[side])
        if region_x + width > frame.shape[1] or y + height > frame.shape[0]:
            LOGGER.error("随从计数区域越界: %s", (region_x, y, width, height))
            return None
        crop = frame[y : y + height, region_x : region_x + width].astype(np.float32)
        blue = crop[:, :, 0]
        green = crop[:, :, 1]
        red = crop[:, :, 2]
        stat_pixels = (
            (blue > 90)
            & (blue > red * 1.15)
            & (blue > green * 1.05)
        )
        # On the blue dungeon board the background alone can saturate the
        # attack colour mask. Use the paired red defence badge in that case.
        blue_board = stat_pixels.mean() > 0.12
        if blue_board:
            # Saturated red badges, excluding the gold countdown on amulets,
            # skill banners and the reddish edge of a card being drawn.
            stat_pixels = ((red > 100) & (red > green * 1.7) & (red > blue * 1.5)
                           & (green < 83) & (blue < 98))
        histogram = np.count_nonzero(stat_pixels, axis=0).astype(np.float32)
        score = np.convolve(histogram, np.ones(17, dtype=np.float32), mode="same")

        peaks: list[int] = []
        while len(peaks) < 5:
            x = int(np.argmax(score))
            if score[x] < (320 if blue_board else 420):
                if blue_board and 280 <= score[x] < 320:
                    # A partly obscured badge during an animation could hide a
                    # ward or change follower indices. Ask for a fresh frame.
                    return None
                break
            # The two badges straddle the follower centre by about 46 px.
            peaks.append(x + region_x - (92 if blue_board else 0))
            score[max(0, x - 75) : min(len(score), x + 76)] = 0
        peaks.sort()
        if not peaks:
            LOGGER.info(
                "未识别到%s场上随从攻击力数字",
                "敌方" if side == "enemy" else "我方",
            )
            return ()
        LOGGER.info(
            "实时%s随从数量: %d（攻击力数字 x=%s）",
            "敌方" if side == "enemy" else "我方",
            len(peaks),
            peaks,
        )
        return tuple(peaks)

    def read_follower_attacks(self, ally_count: int, *, frame=None, indexes: tuple[int, ...] | None = None,
                              peaks: tuple[int, ...] | None = None) -> tuple[int | None, ...]:
        """Read attack digits at the detected blue stat anchors, never defense digits."""
        if ally_count == 0:
            return ()
        frame = self.capture_frame() if frame is None else frame
        if frame is None:
            return ()
        if peaks is None:
            peaks = self._follower_stat_peaks("ally", frame=frame)
        if peaks is None or len(peaks) != ally_count:
            return ()
        _, y, _, height = self.layout.region("ally_follower_stats")
        attacks: list[int | None] = []
        for index, x in enumerate(peaks, 1):
            if indexes is not None and index not in indexes:
                attacks.append(None)
                continue
            left, right = max(0, x - 25), min(frame.shape[1], x + 26)
            detail = self.recognize(BATTLE_FOLLOWER_ATTACK, {
                BATTLE_FOLLOWER_ATTACK: {"roi": [left, y, right - left, height]},
            }, frame=frame)
            values = [
                str(getattr(result, "text", "")).strip()
                for result in (detail.all_results if detail and detail.hit else ())
            ]
            value = int(values[0]) if len(values) == 1 and re.fullmatch(r"[0-9]{1,2}", values[0]) else None
            attacks.append(value)
        return tuple(attacks)

    def read_ward_indexes(
        self,
        enemy_count: int,
        *,
        frame=None,
        centers: tuple[int, ...] = (),
    ) -> tuple[int, ...]:
        """按敌方随从序号检测明亮的黄绿色守护盾牌。"""
        if enemy_count <= 0:
            return ()
        frame = self.capture_frame() if frame is None else frame
        if frame is None or frame.ndim != 3 or frame.shape[2] < 3:
            return ()

        wards: list[int] = []
        for index in range(1, enemy_count + 1):
            center_x, center_y = self.layout.indexed_point(
                "enemy_followers", enemy_count, index
            )
            if len(centers) == enemy_count:
                center_x = centers[index - 1]
            left = max(0, center_x - 66)
            right = min(frame.shape[1], center_x + 67)
            top = max(0, center_y - 105)
            bottom = min(frame.shape[0], center_y + 45)
            crop = frame[top:bottom, left:right].astype(np.float32)
            blue = crop[:, :, 0]
            green = crop[:, :, 1]
            red = crop[:, :, 2]
            shield_pixels = (
                (green > 145)
                & (red > 95)
                & (green > blue * 1.25)
                & (green > red * 1.03)
            )
            count = int(np.count_nonzero(shield_pixels))
            LOGGER.debug("敌方随从 %d 守护特征像素=%d", index, count)
            # A shield has two flanks. A single green status icon or spell
            # animation leaking from the next slot is insufficient.
            if (count >= 900 and np.count_nonzero(shield_pixels[:110, :47]) >= 150
                    and np.count_nonzero(shield_pixels[:110, -47:]) >= 150):
                wards.append(index)
        if wards:
            LOGGER.info("检测到敌方守护随从序号: %s", wards)
        return tuple(wards)

    def observe_board_state(self, *, include_attacks: bool = False,
                            attack_indexes: tuple[int, ...] | None = None,
                            face_only: bool = False,
                            frame=_FRAME_UNSET) -> ObservedBoardState | None:
        """用一张截图同步读取双方随从数量和敌方守护状态。"""
        if frame is _FRAME_UNSET:
            frame = self.capture_frame()
        if not isinstance(frame, np.ndarray) or frame.ndim < 3:
            return None
        ally_peaks = self._follower_stat_peaks("ally", frame=frame)
        enemy_peaks = self._follower_stat_peaks("enemy", frame=frame)
        if ally_peaks is None or enemy_peaks is None:
            return None
        ally_count = len(ally_peaks)
        # An amulet between followers occupies a slot but has no attack stat.
        # Use the same observed centres for both shield detection and targeting.
        centers = tuple(x + 46 for x in enemy_peaks)
        enemy_count = len(centers)
        if any(right - left < 115 for left, right in zip(centers, centers[1:])):
            return None
        wards = self.read_ward_indexes(enemy_count, frame=frame, centers=centers)
        attacks: tuple[int | None, ...] = ()
        if include_attacks and not (face_only and wards):
            attacks = self.read_follower_attacks(ally_count, frame=frame, indexes=attack_indexes, peaks=ally_peaks)
        return ObservedBoardState(
            ally_count=ally_count,
            enemy_count=enemy_count,
            enemy_ward_indexes=wards,
            ally_attacks=attacks,
            enemy_centers=centers,
        )

    def hand_cost_gems(self, frame) -> tuple[tuple[int, int, bool], ...]:
        """Locate the green gems of the expanded fan, independently of title OCR."""
        if not isinstance(frame, np.ndarray) or frame.ndim != 3 or frame.shape[2] < 3:
            return ()
        left, top, width, height = self.layout.region("hand_cost_gems")
        if frame.shape[0] < top + height + 86 or frame.shape[1] < left + width + 16:
            return ()
        b, g, r = frame[top:top+height, left:left+width, :3].astype(np.int16).transpose(2, 0, 1)
        mask = (g > 125) & (g > r + 25) & (g > b + 50) & (r > b + 5)
        columns = np.flatnonzero(mask.sum(axis=0) >= 9)
        if not columns.size:
            return ()
        gems: list[tuple[int, int, bool]] = []
        for group in np.split(columns, np.flatnonzero(np.diff(columns) > 6) + 1):
            start, end = int(group[0]), int(group[-1])
            if not 16 < end - start < 42:
                continue
            rows = np.flatnonzero(mask[:, start:end+1].sum(axis=1) >= 8)
            if len(rows) < 15:
                continue
            x, y = left + (start + end) // 2, top + int(rows[0] + rows[-1]) // 2
            if y > top + height - 12:
                continue  # The smaller, folded fan sits below the cost strip.
            # A follower has both blue attack and red defence below the gem.
            b, g, r = frame[y+30:y+98, x-16:x+16, :3].astype(np.int16).transpose(2, 0, 1)
            attack = ((b > 100) & (b > g * 1.15) & (b > r * 1.6))[:34]
            defence = ((r > 100) & (r > b * 1.6) & (r > g * 1.6))[34:]
            # Spell artwork can supply enough blue and red at the edges
            # (混沌诅咒). Both stat badges must also line up under the gem.
            follower = all(mask.sum() >= 200 and mask[:, 11:23].sum() >= 90
                           for mask in (attack, defence))
            gems.append((x, y, follower))
        if len(gems) > 9 or any(right[0] - left[0] < 65 for left, right in zip(gems, gems[1:])):
            return ()
        return tuple(gems)

    def wait_hand_card_cost(self, count: int, index: int, cost: int) -> bool:
        """The hand counter can update before a generated card reaches its slot."""
        deadline = time.monotonic() + 3.0
        hits = 0
        while time.monotonic() < deadline and not self.is_stopping():
            frame = self.capture_frame()
            gems = self.hand_cost_gems(frame)
            matched = False
            if len(gems) == count:
                x, y, _ = gems[index - 1]
                detail = self.recognize(BATTLE_HAND_COST, {
                    BATTLE_HAND_COST: {"roi": [x - 12, y - 12, 24, 24]},
                }, frame=frame)
                matched = bool(detail and detail.hit and getattr(detail.best_result, "text", "") == str(cost))
            hits = hits + 1 if matched else 0
            if hits >= 2:
                return time.monotonic() <= deadline and not self.is_stopping()
            if not self._sleep_interruptible(150):
                break
        return False

    def wait_attack_ready(self, check: AttackCheck, retry_of: AttackState | None = None) -> AttackState:
        return wait_attack_ready(self, check, retry_of)

    def wait_attack_result(self, check: AttackCheck, before: AttackState, timeout_ms: int) -> bool:
        return wait_attack_result(self, check, before, timeout_ms)

    def puzzle_play_unchanged(self, before, hand_count: int) -> bool:
        """Only diagnose a missed final play on a repeatedly confirmed playable board."""
        if self.is_stopping() or self.read_hand_count(frame=before) != hand_count:
            return False
        energy = self.read_energy_points(frame=before)
        if energy is None:
            return False
        for sample in range(3):
            if self.is_stopping() or (sample and not self._sleep_interruptible(500)):
                return False
            frame = self.capture_frame()
            if (frame is None or self.read_hand_count(frame=frame) != hand_count
                    or self.read_energy_points(frame=frame) != energy
                    or not self.verify(PUZZLE_OPERABLE, frame) or not self.verify(BATTLE_PLAYER_TURN, frame)):
                return False
        LOGGER.warning("末步出牌后手牌仍为 %d 张，能量点仍为 %d/%d", hand_count, *energy)
        return not self.is_stopping()

    def hand_is_expanded(
        self, point: tuple[int, int]
    ) -> bool | None:
        """展开时己方生命徽章上移。动画遮挡徽章时，再用第一张卡的边框判断。"""
        frame = self.capture_frame()
        if frame is None or frame.ndim < 3 or frame.shape[2] < 3:
            return None
        # 卡牌在无法使用或满足特殊条件时没有青绿色边框，主战者立绘也可能同色。
        # 只取生命徽章上缘的红底，避开会随当前生命值变化的数字。
        for name, expanded in (("hand_expanded_health_top", True), ("hand_collapsed_health_top", False)):
            if name not in self.layout.regions:
                continue
            x, y, w, h = self.layout.region(name)
            patch = frame[y:y+h, x:x+w, :3]
            red_bg = np.all((patch >= [30, 26, 125]) & (patch <= [98, 92, 198]), axis=2)
            if np.count_nonzero(red_bg) >= w * h * 0.72:
                LOGGER.info("实时手牌展开状态: %s（生命徽章）", "已展开" if expanded else "已收拢")
                return expanded
        center_x, center_y = point
        x = center_x - 55
        y = center_y - 105
        width = 110
        height = 125
        if x < 0 or y < 0 or x + width > frame.shape[1] or y + height > frame.shape[0]:
            return None
        crop = frame[y : y + height, x : x + width]
        blue = crop[:, :, 0].astype(np.float32)
        green = crop[:, :, 1].astype(np.float32)
        red = crop[:, :, 2].astype(np.float32)
        highlighted = (
            (green > 140)
            & (blue > 100)
            & (green > red * 1.15)
            & (blue > red * 0.9)
        )
        pixels = int(np.count_nonzero(highlighted))
        expanded = pixels >= 100
        LOGGER.info(
            "实时手牌展开状态: %s（高亮像素=%d）",
            "已展开" if expanded else "已收拢",
            pixels,
        )
        return expanded

    @classmethod
    def load_mumu_recording(
        cls, script_name: str, project_root: Path | None = None
    ) -> tuple[list[RecordedGesture], int]:
        """与发布自检共用同一套路径和手势解析，无需连接设备。"""
        if not isinstance(script_name, str) or not re.fullmatch(r"[^/\\:]+\.mmor", script_name):
            raise ValueError(f"MuMu 录制文件名不合法: {script_name!r}")
        path = find_resource_root(project_root) / "recordings" / script_name
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError(f"MuMu 录制格式无效: {path}")
        info, actions = payload.get("info"), payload.get("actions")
        if not isinstance(info, dict) or not isinstance(actions, list):
            raise ValueError(f"MuMu 录制缺少 info/actions: {path}")
        width = info.get("resolution_x")
        height = info.get("resolution_y")
        if (
            not isinstance(width, int)
            or not isinstance(height, int)
            or width <= 0
            or height <= 0
        ):
            raise ValueError(f"MuMu 录制分辨率无效: {path}")

        gestures = cls._parse_mumu_gestures(actions, width, height)
        if not gestures:
            raise ValueError(f"MuMu 录制没有可回放的手势: {path}")
        total_ms = info.get("total_running_time", 0)
        return gestures, total_ms if isinstance(total_ms, int) else 0

    def replay_mumu_script(self, script_name: str) -> bool:
        """把 MuMu 录制聚合成 Maa 点击/直线拖拽后按时间轴回放。"""
        try:
            gestures, total_ms = self.load_mumu_recording(script_name)
        except (OSError, ValueError, RuntimeError) as exc:
            LOGGER.error("读取 MuMu 录制失败 %s: %s", script_name, exc)
            return False
        LOGGER.info(
            "开始回放 MuMu 录制: %s（Maa 手势=%d，录制时长=%dms）",
            script_name, len(gestures), total_ms,
        )
        timeline_ms = 0
        for gesture in gestures:
            if self.is_stopping():
                return False
            delay = max(0, gesture.start_ms - timeline_ms)
            if delay and not self._sleep_interruptible(delay):
                return False
            dx = gesture.end[0] - gesture.start[0]
            dy = gesture.end[1] - gesture.start[1]
            if dx * dx + dy * dy <= 15 * 15:
                ok = self.tap(*gesture.end)
                timeline_ms = gesture.start_ms
            else:
                duration_ms = max(100, gesture.end_ms - gesture.start_ms)
                ok = self.swipe(*gesture.start, *gesture.end, duration_ms)
                timeline_ms = gesture.end_ms
            if not ok:
                return False

        if total_ms > timeline_ms:
            if not self._sleep_interruptible(total_ms - timeline_ms):
                return False
        LOGGER.info("MuMu 录制回放完成: %s", script_name)
        return True

    @staticmethod
    def _parse_mumu_gestures(
        actions: list[object], width: int, height: int
    ) -> list[RecordedGesture] | None:
        elapsed_ms = 0
        active: dict[int, tuple[int, tuple[int, int], tuple[int, int]]] = {}
        gestures: list[RecordedGesture] = []
        for action in actions:
            if not isinstance(action, dict):
                continue
            delay = action.get("timing", 0)
            if not isinstance(delay, int) or delay < 0:
                LOGGER.error("MuMu 录制包含无效 timing: %r", delay)
                return None
            elapsed_ms += delay
            if action.get("type") != "touch":
                continue
            data = action.get("data")
            if data == "reset":
                active.clear()
                continue
            try:
                contact = int(action.get("extra1", 0))
            except (TypeError, ValueError):
                LOGGER.error("MuMu 录制包含无效触点编号: %r", action.get("extra1"))
                return None
            if data == "release":
                current = active.pop(contact, None)
                if current is not None:
                    start_ms, start, end = current
                    gestures.append(
                        RecordedGesture(start_ms, elapsed_ms, start, end)
                    )
                continue
            match = re.fullmatch(
                r"press_rel:\(([-+0-9.eE]+),([-+0-9.eE]+)\)", str(data)
            )
            if match is None:
                LOGGER.error("MuMu 录制包含未知触控数据: %r", data)
                return None
            relative_x, relative_y = map(float, match.groups())
            # MuMu 横屏录制仍使用旋转 90° 的设备坐标系，需交换轴并翻转纵轴。
            point = (
                min(width - 1, max(0, round(relative_y * height))),
                min(height - 1, max(0, round(height - relative_x * width))),
            )
            if contact in active:
                start_ms, start, _end = active[contact]
                active[contact] = (start_ms, start, point)
            else:
                active[contact] = (elapsed_ms, point, point)
        gestures.sort(key=lambda item: item.start_ms)
        return gestures

    def _sleep_interruptible(self, duration_ms: int) -> bool:
        deadline = time.monotonic() + duration_ms / 1000
        while True:
            if self.is_stopping():
                return False
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return True
            time.sleep(min(remaining, 0.1))

    def tap_recognition(
        self,
        pipeline_node: str,
        timeout_ms: int,
        interval_ms: int = 250,
        *,
        expected_text: str | None = None,
        text_node: str | None = None,
        on_timeout: Callable[[], None] | None = None,
    ) -> bool:
        """等待识别框并点击中心。只有正常识别过但未命中才通知超时。

        组合识别可用 text_node 指定要匹配文字的子节点，点击位置仍由组合节点决定。
        """
        override = {text_node or pipeline_node: {"expected": re.escape(expected_text)}} if expected_text else None
        deadline = time.monotonic() + timeout_ms / 1000
        saw_miss = False
        while time.monotonic() < deadline:
            if self.is_stopping():
                return False
            frame = self.capture_frame()
            detail = self.recognize(pipeline_node, override, frame=frame)
            if detail and detail.hit and detail.box is not None:
                box = detail.box
                return self.tap(box.x + box.w // 2, box.y + box.h // 2)
            if detail is not None and not detail.hit:
                saw_miss = True
            time.sleep(interval_ms / 1000)
        if on_timeout and saw_miss and not self.is_stopping():
            on_timeout()
        return False

    def category_expanded(self, category_box, *, frame=_FRAME_UNSET) -> bool | None:
        """根据类别行右侧的上/下箭头判断手风琴是否展开。"""
        if frame is _FRAME_UNSET:
            frame = self.capture_frame()
        if not isinstance(frame, np.ndarray) or frame.ndim < 3:
            return None

        arrow_center_x, arrow_y_offset = self.layout.fixed_point(
            "puzzle_category_arrow_probe"
        )
        arrow_center_y = category_box.y + category_box.h // 2 + arrow_y_offset
        left = arrow_center_x - 20
        top = arrow_center_y - 21
        right = arrow_center_x + 20
        bottom = arrow_center_y + 21
        if left < 0 or top < 0 or right > frame.shape[1] or bottom > frame.shape[0]:
            return None

        crop = frame[top:bottom, left:right].astype(np.float32)
        bright = np.mean(crop, axis=2) > 170
        ys, xs = np.nonzero(bright)
        if len(xs) < 20:
            LOGGER.warning("类别箭头亮色像素不足: %d", len(xs))
            return None

        horizontal_spread = np.abs(xs - (bright.shape[1] - 1) / 2)
        direction_score = float(
            np.mean((ys - np.mean(ys)) * (horizontal_spread - np.mean(horizontal_spread)))
        )
        expanded = direction_score > 0
        LOGGER.info(
            "类别箭头方向: %s，score=%.3f，box=(%d,%d,%d,%d)",
            "展开" if expanded else "折叠",
            direction_score,
            category_box.x,
            category_box.y,
            category_box.w,
            category_box.h,
        )
        return expanded

    def recognize(
        self,
        pipeline_node: str,
        override: dict | None = None,
        *,
        frame=_FRAME_UNSET,
    ):
        # 显式传入 None 表示本次截图失败，不再偷偷截第二次；省略 frame
        # 才由 recognize 自己获取截图。
        image = self.capture_frame() if frame is _FRAME_UNSET else cast(np.ndarray | None, frame)
        if image is None:
            LOGGER.debug("截图失败，跳过识别 %s", pipeline_node)
            return None
        if pipeline_node == BATTLE_INTERRUPTION and not current_platform().international:
            # This guard also scans the entire frame while choosing a deck.
            image = page_ocr_image(image, self.menu_reader)
        if pipeline_node == DUNGEON_LIST and current_platform().pc:
            # Apply to the floor subnode on every list probe, including wait_recognition.
            override = {DUNGEON_FLOOR: {"roi": list(self.menu_reader.regions["floor"])}, **(override or {})}
        detail = self.context.run_recognition(
            pipeline_node,
            image,
            override or {},
        )
        if detail is None:
            LOGGER.debug("未能启动识别 %s", pipeline_node)
        return detail

    def wait_recognition(
        self,
        pipeline_node: str,
        timeout_ms: int,
        interval_ms: int = 500,
    ) -> bool:
        return self.wait_recognition_frame(pipeline_node, timeout_ms, interval_ms) is not None

    def wait_recognition_gone(
        self,
        pipeline_node: str,
        timeout_ms: int,
        interval_ms: int = 500,
    ) -> bool:
        return self.wait_recognition_frame(pipeline_node, timeout_ms, interval_ms, expected=False) is not None

    def wait_recognition_frame(
        self, pipeline_node: str, timeout_ms: int, interval_ms: int = 500, *, expected: bool = True
    ) -> np.ndarray | None:
        """Retain the matching frame for any further checks before input."""
        deadline = time.monotonic() + timeout_ms / 1000
        while time.monotonic() < deadline:
            if self.is_stopping():
                return None
            frame = self.capture_frame()
            hit = self.probe(pipeline_node, frame)
            remaining = deadline - time.monotonic()
            if hit is expected:
                return frame if remaining >= 0 and not self.is_stopping() else None
            if remaining <= 0 or not self._sleep_interruptible(min(interval_ms, int(remaining * 1000))):
                return None
        return None

    def wait_changed(
        self,
        reference,
        roi: tuple[int, int, int, int],
        timeout_ms: int,
        threshold: float,
        settle_ms: int,
    ) -> bool:
        x, y, width, height = roi
        if reference is None or reference.ndim < 2:
            return False
        if x < 0 or y < 0 or x + width > reference.shape[1] or y + height > reference.shape[0]:
            LOGGER.error("状态校验区域越界: %s, image=%sx%s", roi, reference.shape[1], reference.shape[0])
            return False

        freeze_timeout = max(settle_ms + 500, min(timeout_ms, 3_000))
        self.context.wait_freezes(
            wait_freezes_param=JWaitFreezes(
                time=max(settle_ms, 1),
                target=roi,
                rate_limit=100,
                timeout=freeze_timeout,
            )
        )

        deadline = time.monotonic() + timeout_ms / 1000
        reference_crop = reference[y : y + height, x : x + width].astype(np.float32)
        while time.monotonic() < deadline:
            if self.is_stopping():
                return False
            current = self.capture_frame()
            if current is None:
                time.sleep(0.1)
                continue
            if current.shape[:2] != reference.shape[:2]:
                LOGGER.error("动作前后截图尺寸不一致: %s -> %s", reference.shape, current.shape)
                return False
            current_crop = current[y : y + height, x : x + width].astype(np.float32)
            score = float(np.mean(np.abs(current_crop - reference_crop)))
            LOGGER.debug("盘面变化分数 %.3f，阈值 %.3f，区域 %s", score, threshold, roi)
            if score >= threshold:
                return True
            time.sleep(0.15)
        return False

    def is_stopping(self) -> bool:
        if self.checkpoint:
            self.checkpoint()
        try:
            return bool(self.context.tasker.stopping)
        except (AttributeError, RuntimeError):
            return False

    def skip_dialogue(
        self,
        pipeline_node: str,
        click_x: int,
        click_y: int,
        max_clicks: int,
        interval_ms: int,
        stable_hits: int,
        ready_grace_ms: int = 0,
    ) -> bool:
        """在安全点推进遮罩，直到连续识别到可操作状态。"""
        pc = uses_pc_mouse()
        if pc:
            click_x, click_y = self.layout.fixed_point("puzzle_prompt_blank")
        hits = 0
        clicks = 0
        misses = 0
        deadline = time.monotonic() + 60
        ready_since: float | None = None
        while True:
            if self.is_stopping():
                return False
            frame = self.capture_frame()
            now = time.monotonic()
            if now >= deadline:
                LOGGER.error("等待可操作盘面超时")
                return False
            ready = self.probe(pipeline_node, frame)
            if ready:
                misses = 0
                if ready_since is None:
                    ready_since = now
                ready_elapsed_ms = (now - ready_since) * 1000
                if ready_elapsed_ms < ready_grace_ms:
                    hits = 0
                    time.sleep(min(interval_ms, 200) / 1000)
                    continue
                hits += 1
                LOGGER.info("检测到可操作状态：%d/%d", hits, stable_hits)
                if hits >= stable_hits:
                    LOGGER.info("教程提示已结束，共点击 %d 次", clicks)
                    return True
                time.sleep(min(interval_ms, 200) / 1000)
                continue

            hits = 0
            ready_since = None
            # A list marker can look like the white dialogue arrow during a slow entry.
            advance = (ready is False and self.verify(TUTORIAL_ADVANCE, frame)
                       and (pipeline_node != PUZZLE_OPENING or self.probe(PUZZLE_LIST, frame) is False))
            explanation = False
            if advance and pc and pipeline_node == PUZZLE_OPENING:
                # The blue button and the dialogue arrow share TUTORIAL_ADVANCE.
                # Only the arrow accepts a click on the empty part of the board.
                explanation = self.probe(TUTORIAL_OK, frame)
                advance = explanation is True or (explanation is False and self.verify(PUZZLE_DIALOG_NEXT, frame))
            if not advance:
                misses += 1
                if misses >= 15:
                    LOGGER.error("连续未识别到盘面或可推进的教程提示")
                    return False
                time.sleep(interval_ms / 1000)
                continue
            misses = 0
            if clicks >= max_clicks:
                LOGGER.error("达到最大点击次数仍未检测到主战者框: %d", max_clicks)
                return False
            if explanation:
                closed = close_explanation(self, puzzle=True)
                if closed is None:
                    continue
                if not closed:
                    return False
            elif not self.tap(click_x, click_y):
                return False
            clicks += 1
            LOGGER.info("推进教程提示：第 %d 次点击", clicks)
            time.sleep(interval_ms / 1000)
