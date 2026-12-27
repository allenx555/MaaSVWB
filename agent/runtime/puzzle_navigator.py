from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass

from maa.define import Rect
import numpy as np

from pipeline_nodes import (
    PUZZLE_CATEGORY,
    PUZZLE_COMPLETED,
    PUZZLE_CONFIRM,
    PUZZLE_CONFIRM_ENABLED,
    PUZZLE_LIST,
    PUZZLE_NAME,
    PUZZLE_REWARD_CLAIMED,
    PUZZLE_TAB,
)
from solution_engine.models import SolutionError

from .backend import MaaBackend
from .puzzle_identity import PuzzleIdentity, puzzle_catalog


LOGGER = logging.getLogger("maasvwb.solution")
LIST_SWIPE_DURATION_MS = 900
LIST_SWIPE_SETTLE_MS = 1400
LIST_OCR_STABLE_MS = 700
LIST_CLICK_SETTLE_MS = 1200
CATEGORY_SUFFIX_LEFT_OVERLAP = 5
CATEGORY_SUFFIX_TOP_PADDING = 8
CATEGORY_SUFFIX_WIDTH = 35
CATEGORY_SUFFIX_VERTICAL_PADDING = 16
LIST_BOTTOM = 600


def _group_name(text: str) -> str:
    # Numbered groups may lose the trailing circle during OCR.
    return re.sub(r"[①②12]$", "", re.sub(r"\s+", "", text))


@dataclass(frozen=True)
class _ListMatch:
    box: Rect
    frame: np.ndarray
    top: int = 190
    bottom: int = LIST_BOTTOM


@dataclass(frozen=True)
class ListNavigationNodes:
    name: str = PUZZLE_NAME
    tab: str = PUZZLE_TAB
    category: str = PUZZLE_CATEGORY
    confirm: str = PUZZLE_CONFIRM
    confirm_enabled: str = PUZZLE_CONFIRM_ENABLED
    completed: str = PUZZLE_COMPLETED
    reward_claimed: str = PUZZLE_REWARD_CLAIMED


class PuzzleNavigator:
    """负责教程类列表的滚动、分类选择和条目确认。"""

    def __init__(
        self,
        backend: MaaBackend,
        nodes: ListNavigationNodes | None = None,
        *,
        identity: PuzzleIdentity | None = None,
    ) -> None:
        self.backend = backend
        self.nodes = nodes or ListNavigationNodes()
        self.identity = identity
        self._category: dict | None = None

    def _category_bounds(self, category: dict, frame) -> tuple[int, int] | None:
        node = self.nodes.category
        header = self.backend.recognize(node, {node: {"expected": category["pattern"]}}, frame=frame)
        if not header or not header.hit or not header.box:
            return None
        suffix = category.get("suffix_pattern")
        if suffix and not self._category_suffix_matches(header.box, suffix, frame):
            return None
        top = header.box.y + header.box.h
        groups = {_group_name(item["group"]) for item in puzzle_catalog() if item.get("group")}
        # Maa 的 OCR 候选框可能是 [x, y, w, h]，顶层命中框才一定是 Rect。
        bottom = min(
            (item.box[1] for item in getattr(header, "all_results", ())
             if item.box[1] >= top and _group_name(getattr(item, "text", "")) in groups),
            default=LIST_BOTTOM,
        )
        return (top, bottom) if top < bottom else None

    def _series_selected(self, frame: np.ndarray) -> bool:
        if self.identity is None or frame.ndim != 3 or frame.shape[2] < 3:
            return False
        # Both tab names are always visible. Only the active series has a gold underline.
        active = []
        for name, region in (("指定系列", "puzzle_rotation_underline"),
                             ("无限制", "puzzle_unlimited_underline")):
            x, y, w, h = self.backend.layout.region(region)
            crop = frame[y:y+h, x:x+w, :3]
            if np.count_nonzero(np.all(crop >= [155, 190, 195], axis=2)) >= w * h * 0.6:
                active.append(name)
        return active == [self.identity.series]

    def _row_selected(self, detail: _ListMatch) -> bool:
        frame = detail.frame
        if frame.ndim != 3 or frame.shape[2] < 3:
            return False
        # A collapsed group can also glow. Look for both cyan vertical edges at
        # the inset of a puzzle row, anchored to its freshly recognized title.
        center = detail.box.y + detail.box.h // 2
        for region in ("puzzle_row_left", "puzzle_row_right"):
            x, _, w, h = self.backend.layout.region(region)
            y = center - h // 2
            crop = frame[y:y+h, x:x+w, :3].astype(np.int16)
            blue, green, red = (crop[:, :, i] for i in range(3))
            cyan = (blue >= 210) & (green >= 190) & (blue - red >= 45)
            if np.count_nonzero(cyan.any(axis=1)) < h * 0.65:
                return False
        return True

    def _find_visible(self, pipeline_node: str, expected: str, category: dict | None) -> _ListMatch | None:
        frame = self.backend.capture_frame()
        if self.identity and (frame is None or not self.backend.verify(PUZZLE_LIST, frame)
                              or not self._series_selected(frame)):
            raise SolutionError(f"未确认盘面解密列表当前选中系列 {self.identity.series}")
        if frame is None:
            return None
        params: dict = {"expected": expected}
        top, bottom = 190, LIST_BOTTOM
        if category:
            bounds = self._category_bounds(category, frame)
            if not bounds:
                return None
            top, bottom = bounds
            params["roi"] = [55, top, 490, bottom - top]
        detail = self.backend.recognize(pipeline_node, {pipeline_node: params}, frame=frame)
        if not detail or not detail.hit or detail.box is None:
            return None
        if category and (detail.box.y < top or detail.box.y + detail.box.h > bottom):
            return None
        if pipeline_node == PUZZLE_NAME and len(getattr(detail, "filtered_results", ())) > 1:
            return None
        return _ListMatch(detail.box, frame, top, bottom)

    def find_in_scroll_list(
        self,
        pipeline_node: str,
        expected: str,
        list_top: tuple[int, int],
        list_bottom: tuple[int, int],
        max_swipes: int,
        *,
        category: dict | None = None,
    ) -> _ListMatch | None:
        """先让列表向下移动，再反向搜索，并等待 OCR 坐标稳定。"""
        def find_visible():
            return self._find_visible(pipeline_node, expected, category)

        def wait_until_stable(detail):
            previous = detail
            for _ in range(4):
                time.sleep(LIST_OCR_STABLE_MS / 1000)
                current = find_visible()
                if current is None:
                    previous = None
                    continue
                if previous is not None:
                    old = previous.box
                    new = current.box
                    if old is None or new is None:
                        previous = current
                        continue
                    old_center = (old.x + old.w // 2, old.y + old.h // 2)
                    new_center = (new.x + new.w // 2, new.y + new.h // 2)
                    if (
                        abs(old_center[0] - new_center[0]) <= 8
                        and abs(old_center[1] - new_center[1]) <= 8
                    ):
                        return current
                previous = current
            return None

        detail = find_visible()
        for start, end in ((list_bottom, list_top), (list_top, list_bottom)):
            if detail is not None:
                break
            for _ in range(max_swipes):
                if not self.backend.swipe(*start, *end, LIST_SWIPE_DURATION_MS):
                    return None
                time.sleep(LIST_SWIPE_SETTLE_MS / 1000)
                detail = find_visible()
                if detail is not None:
                    break
        return wait_until_stable(detail) if detail is not None else None

    def select_puzzle(
        self,
        name_pattern: str,
        confirm_x: int,
        confirm_y: int,
        list_top: tuple[int, int],
        list_bottom: tuple[int, int],
        max_swipes: int,
        skip_completed: bool = False,
    ) -> str | None:
        if self.identity and self.identity.repeated and not self._category:
            raise SolutionError("未确认同名关卡所在分类")
        detail = self.find_in_scroll_list(
            self.nodes.name, name_pattern, list_top, list_bottom,
            0 if self._category else max_swipes, category=self._category,
        )
        if detail is None:
            return None
        if skip_completed and self.is_puzzle_completed(detail):
            return "completed"

        box = detail.box
        if box is None:
            return None
        if not self.backend.tap(box.x + box.w // 2, box.y + box.h // 2):
            return None
        time.sleep(LIST_CLICK_SETTLE_MS / 1000)
        if self.nodes.name == PUZZLE_NAME:
            selected = self._find_visible(self.nodes.name, name_pattern, self._category)
            if not selected or not self._row_selected(selected):
                raise SolutionError("未确认目标解密题目已选中，停止点击决定")
            enabled = self.backend.verify(self.nodes.confirm_enabled, selected.frame)
        else:
            enabled = self.backend.verify(self.nodes.confirm_enabled)
        if not enabled:
            raise SolutionError("点击题名后，决定按钮没有进入亮蓝可用状态")
        if not self.backend.tap(confirm_x, confirm_y):
            raise SolutionError("未确认决定按钮点击成功，停止重复导航")
        return "selected"

    def is_puzzle_completed(self, name_detail: _ListMatch) -> bool:
        """确认题名同一行同时出现“完成”和“已领取”。"""
        if name_detail is None or name_detail.box is None:
            return False
        box = name_detail.box
        row_top = max(name_detail.top, box.y - 45)
        row_height = min(name_detail.bottom - row_top, max(75, min(100, box.h + 65)))
        complete = self.backend.recognize(
            self.nodes.completed,
            {self.nodes.completed: {"roi": [55, row_top, 105, row_height]}},
            frame=name_detail.frame,
        )
        claimed = self.backend.recognize(
            self.nodes.reward_claimed,
            {self.nodes.reward_claimed: {"roi": [390, row_top, 130, row_height]}},
            frame=name_detail.frame,
        )
        completed = bool(complete and complete.hit and claimed and claimed.hit)
        LOGGER.info(
            "检查解密完成状态: 完成=%s, 已领取=%s, row_y=%d",
            bool(complete and complete.hit),
            bool(claimed and claimed.hit),
            row_top,
        )
        return completed

    def activate_category(
        self,
        category: dict,
        list_top: tuple[int, int],
        list_bottom: tuple[int, int],
        max_swipes: int,
        puzzle_pattern: str | None = None,
        max_clicks: int = 4,
    ) -> bool:
        self._category = category
        unique = False
        if puzzle_pattern:
            unique = sum(bool(re.search(puzzle_pattern, item["name"])) for item in puzzle_catalog()) == 1
        for attempt in range(1, max_clicks + 1):
            detail = self.find_in_scroll_list(
                self.nodes.category,
                category["pattern"],
                list_top,
                list_bottom,
                max_swipes,
            )
            if detail is None or detail.box is None:
                LOGGER.error("未识别到盘面解密类别: %s", category["display_name"])
                return False
            box = detail.box
            # A title at the viewport's bottom can be visible while its arrow is
            # clipped. Bring the whole header into view before reading its state;
            # otherwise the fallback may find a same-named puzzle in another group.
            if box.y + box.h > list_bottom[1] or (
                puzzle_pattern and not unique and box.y > 350 and max_swipes and attempt == 1
            ):
                # Keep the header visible together with both rows of a repeated title.
                distance = min(list_bottom[1] - list_top[1], box.y - 230)
                if not self.backend.swipe(
                    *list_bottom, list_top[0], list_bottom[1] - distance, LIST_SWIPE_DURATION_MS
                ):
                    return False
                time.sleep(LIST_SWIPE_SETTLE_MS / 1000)
                continue
            suffix_pattern = category.get("suffix_pattern")
            if suffix_pattern and not self._category_suffix_matches(
                box, suffix_pattern, detail.frame
            ):
                LOGGER.warning(
                    "类别主体已识别，但右侧编号不匹配: %s（第 %d 次）",
                    category["display_name"],
                    attempt,
                )
                continue
            expanded = self.backend.category_expanded(box, frame=detail.frame)
            if expanded is True:
                # Only a unique title can be searched after a long group scrolls
                # its header off screen. Repeated titles always require the header.
                if unique:
                    self._category = None
                LOGGER.info("类别已经展开，无需点击: %s", category["display_name"])
                return True
            if expanded is None and puzzle_pattern:
                return self.find_in_scroll_list(
                    self.nodes.name, puzzle_pattern, list_top, list_bottom, 0, category=category
                ) is not None
            if not self.backend.tap(box.x + box.w // 2, box.y + box.h // 2):
                return False
            LOGGER.info("点击盘面解密类别: %s（第 %d 次）", category["display_name"], attempt)
            time.sleep(LIST_CLICK_SETTLE_MS / 1000)
            if puzzle_pattern:
                puzzle = self.find_in_scroll_list(
                    self.nodes.name, puzzle_pattern, list_top, list_bottom, 0, category=category
                )
                if puzzle is not None:
                    return True
            elif self.backend.wait_recognition(self.nodes.confirm, 1500, 250):
                return True
        LOGGER.error("点击后仍未找到目标题目: %s", category["display_name"])
        return False

    def _category_suffix_matches(self, box, expected: str, frame) -> bool:
        """用精确小 ROI 绕过 OCR 检测模型对圈号漏框的问题。"""
        roi = [
            box.x + box.w - CATEGORY_SUFFIX_LEFT_OVERLAP,
            box.y - CATEGORY_SUFFIX_TOP_PADDING,
            CATEGORY_SUFFIX_WIDTH,
            box.h + CATEGORY_SUFFIX_VERTICAL_PADDING,
        ]
        detail = self.backend.recognize(
            self.nodes.category,
            {
                self.nodes.category: {
                    "roi": roi,
                    "only_rec": True,
                    "expected": expected,
                    "threshold": 0.1,
                }
            },
            frame=frame,
        )
        return bool(detail and detail.hit)

    def confirm_categories(
        self,
        categories: list[dict],
        list_top: tuple[int, int],
        list_bottom: tuple[int, int],
        max_swipes: int,
    ) -> bool:
        for category in categories:
            node = self.nodes.tab if category["scope"] == "tab" else self.nodes.category
            if category["scope"] == "list":
                detail = self.find_in_scroll_list(
                    node, category["pattern"], list_top, list_bottom, max_swipes
                )
            else:
                detail = self.backend.recognize(
                    node, {node: {"expected": category["pattern"]}}
                )
                if detail and not detail.hit:
                    detail = None
            if not detail or detail.box is None:
                LOGGER.error("未识别到盘面解密类别: %s", category["display_name"])
                return False
            box = detail.box
            if not self.backend.tap(box.x + box.w // 2, box.y + box.h // 2):
                return False
            time.sleep(900 / 1000)
        return True
