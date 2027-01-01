from __future__ import annotations

import logging
import re
import time
from collections.abc import Iterable
from dataclasses import dataclass

from maa.define import OCRResult, RecognitionDetail, Rect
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
    TUTORIAL_LIST,
    TUTORIAL_NAME,
)
from runtime.game_text import game_pattern, tutorial_tabs
from runtime.languages import TUTORIAL_TAB_IDS
from solution_engine.models import SolutionError

from .backend import MaaBackend
from .puzzle_identity import PuzzleIdentity, puzzle_catalog


LOGGER = logging.getLogger("maasvwb.solution")
LIST_SWIPE_DURATION_MS = 900
LIST_SWIPE_SETTLE_MS = 1400
# Inertia can move a list about 1.5 times the drag distance. Overlap pages
# enough to read the entire row, including its badge or category number.
LIST_PAGE_SWIPE_PX = 220
LIST_OCR_STABLE_MS = 700
LIST_CLICK_SETTLE_MS = 1200
TITLE_PADDING_X = 16
TITLE_PADDING_Y = 12
CATEGORY_SUFFIX_LEFT_OVERLAP = 5
CATEGORY_SUFFIX_TOP_PADDING = 8
CATEGORY_SUFFIX_WIDTH = 35
CATEGORY_SUFFIX_VERTICAL_PADDING = 16
LIST_RIGHT = 545
LIST_BOTTOM = 600
_TUTORIAL_TABS = {tab_id: f"tutorial_{tab_id}_tab" for tab_id in TUTORIAL_TAB_IDS}


def _header_scroll_distance(header_y: int, available: int) -> int:
    # Leave room for the same inertia when bringing a known header toward y=230.
    return min(available, LIST_PAGE_SWIPE_PX, max(20, (header_y - 230) * 2 // 3))


def _same_title_position(a: Rect, b: Rect) -> bool:
    return (abs((a.x + a.w // 2) - (b.x + b.w // 2)) <= 8
            and abs((a.y + a.h // 2) - (b.y + b.h // 2)) <= 8)


def _group_name(text: str) -> str:
    # Numbered groups may lose the trailing circle during OCR.
    return re.sub(r"[①②12]$", "", re.sub(r"\s+", "", text))


def _category_pattern(category: dict) -> str:
    """带独立编号校验的标题也可能被 OCR 识别成一整个词。"""
    pattern = category["pattern"]
    if not category.get("suffix_pattern"):
        return pattern
    name = category["display_name"]
    number = {"①": "1", "②": "2"}.get(name[-1], name[-1])
    if number not in ("1", "2"):
        return pattern
    circle = "①" if number == "1" else "②"
    return f"(?:{pattern})|^{re.escape(name[:-1])}[{number}{circle}]$"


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
        tutorial_edition: str | None = None,
    ) -> None:
        self.backend = backend
        self.nodes = nodes or ListNavigationNodes()
        self.identity = identity
        self.tutorial_edition = tutorial_edition
        self._tutorial_series = ""
        self._category: dict | None = None

    def _category_box(self, detail, category: dict, frame) -> Rect | None:
        """同名分类可能同时漏掉圈号，只选编号明确且唯一的候选框。"""
        suffix = category.get("suffix_pattern")
        if not suffix:
            return detail.box
        candidates = getattr(detail, "filtered_results", ())
        if not candidates:
            text = getattr(getattr(detail, "best_result", None), "text", "")
            return detail.box if self._category_suffix_matches(detail.box, suffix, frame, text) else None
        matches = []
        for candidate in candidates:
            box = Rect(*candidate.box)
            if self._category_suffix_matches(box, suffix, frame, candidate.text):
                matches.append(box)
        return matches[0] if len(matches) == 1 else None

    def _category_bounds(self, category: dict, frame) -> tuple[int, int] | None:
        node = self.nodes.category
        header = self.backend.recognize(node, {node: {"expected": _category_pattern(category)}}, frame=frame)
        if not header or not header.hit or not header.box:
            return None
        box = self._category_box(header, category, frame)
        if box is None:
            return None
        top = box.y + box.h
        groups = {_group_name(item["group"]) for item in puzzle_catalog() if item.get("group")}
        # Maa 的 OCR 候选框可能是 [x, y, w, h]，顶层命中框才一定是 Rect。
        bottom = min(
            (item.box[1] for item in getattr(header, "all_results", ())
             if item.box[1] >= top and _group_name(getattr(item, "text", "")) in groups),
            default=LIST_BOTTOM,
        )
        return (top, bottom) if top < bottom else None

    def series_selected(self, frame: np.ndarray) -> bool:
        if self.identity is None or frame.ndim != 3 or frame.shape[2] < 3:
            return False
        if self.identity.series == "解谜":
            # 独立解谜只有顶栏，选中的标签下缘会亮蓝。
            x, y, w, h = self.backend.layout.region("puzzle_standalone_tab")
            crop = frame[y:y+h, x:x+w, :3]
            return bool(np.count_nonzero((crop[:, :, 0] >= 215) & (crop[:, :, 1] >= 185)) >= w * h * 0.8)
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
        standalone = ((self.identity and self.identity.series == "解谜")
                      or (self.nodes.name == TUTORIAL_NAME and not self._category))
        regions = (("puzzle_standalone_row_left", "puzzle_standalone_row_right")
                   if standalone else ("puzzle_row_left", "puzzle_row_right"))
        for region in regions:
            x, _, w, h = self.backend.layout.region(region)
            y = center - h // 2
            crop = frame[y:y+h, x:x+w, :3].astype(np.int16)
            blue, green, red = (crop[:, :, i] for i in range(3))
            cyan = (blue >= 210) & (green >= 190) & (blue - red >= 45)
            if np.count_nonzero(cyan.any(axis=1)) < h * 0.65:
                return False
        return True

    def _reread_selected_title(
        self, expected: str, row: _ListMatch, results: Iterable[OCRResult],
    ) -> RecognitionDetail | None:
        # The previous box only locates the crop. Detect the text again on the
        # highlighted frame and require a single hit at the same position.
        box = row.box
        node = self.nodes.name
        left = 45 if node == TUTORIAL_NAME else 55
        if not (left <= box.x < box.x + box.w <= LIST_RIGHT and row.top <= box.y < box.y + box.h <= row.bottom):
            return None
        if not self._row_selected(row):
            return None
        x = max(left, box.x - TITLE_PADDING_X)
        y = max(row.top, box.y - TITLE_PADDING_Y)
        right = min(LIST_RIGHT, box.x + box.w + TITLE_PADDING_X)
        bottom = min(row.bottom, box.y + box.h + TITLE_PADDING_Y)
        # Never crop a longer name (e.g. 解放奥义) into a shorter one (奥义).
        cx, cy = box.x + box.w // 2, box.y + box.h // 2
        for item in results:
            bx, by, bw, bh = item.box
            if bx <= cx < bx + bw and by <= cy < by + bh and (bx < x or bx + bw > right):
                return None
        params = {"expected": expected, "roi": [x, y, right - x, bottom - y], "threshold": 0.9}
        detail = self.backend.recognize(node, {node: params}, frame=row.frame)
        if (not detail or not detail.hit or detail.box is None or len(detail.filtered_results) != 1
                or not _same_title_position(box, detail.box)):
            return None
        LOGGER.info("选关复核时局部识别到目标题名，row_y=%d", detail.box.y)
        return detail

    def _find_visible(self, pipeline_node: str, expected: str, category: dict | None,
                      *, clicked: Rect | None = None) -> _ListMatch | None:
        return self._find_in_frame(pipeline_node, expected, category, self.backend.capture_frame(), clicked=clicked)

    def _find_in_frame(self, pipeline_node: str, expected: str, category: dict | None,
                       frame: np.ndarray | None, *, clicked: Rect | None = None) -> _ListMatch | None:
        if self.identity and (frame is None or not self.backend.verify(PUZZLE_LIST, frame)
                              or not self.series_selected(frame)):
            raise SolutionError(f"未确认盘面解密列表当前选中系列 {self.identity.series}")
        if frame is None:
            return None
        if self.nodes.name == TUTORIAL_NAME and not self.backend.verify(TUTORIAL_LIST, frame):
            raise SolutionError("未确认对战教程列表，停止选关")
        if self._tutorial_series and self._active_tutorial_tab(frame) != self._tutorial_series:
            name = tutorial_tabs()[self._tutorial_series]["display_name"]
            raise SolutionError(f"未确认对战教程当前选中系列 {name}，停止选关")
        params: dict = {"expected": expected}
        top, bottom = (150 if pipeline_node == TUTORIAL_NAME else 190), LIST_BOTTOM
        if self.identity and self.identity.series == "解谜":
            top = 145
            params["roi"] = [55, top, 490, bottom - top]
        if category:
            bounds = self._category_bounds(category, frame)
            if not bounds:
                return None
            top, bottom = bounds
            params["roi"] = [55, top, 490, bottom - top]
        detail = self.backend.recognize(pipeline_node, {pipeline_node: params}, frame=frame)
        if detail is None:
            return None
        # Retain lock labels from the list even when they fall outside the crop.
        list_results = getattr(detail, "all_results", ())
        if not detail.hit:
            if clicked is None or getattr(detail, "filtered_results", ()):
                return None
            detail = self._reread_selected_title(expected, _ListMatch(clicked, frame, top, bottom), list_results)
        if detail is None or detail.box is None:
            return None
        box = detail.box
        if pipeline_node == TUTORIAL_NAME and self.tutorial_edition:
            rows = (Rect(*item.box) for item in detail.filtered_results if isinstance(item, OCRResult))
            matches = [row for row in rows if self._edition_matches(frame, row)]
            if len(matches) != 1:
                return None
            box = matches[0]
        elif pipeline_node == TUTORIAL_NAME and clicked is not None and len(getattr(detail, "filtered_results", ())) > 1:
            return None
        if pipeline_node == self.nodes.category and self.identity and self._category:
            box = self._category_box(detail, self._category, frame)
            if box is None:
                return None
        if pipeline_node == PUZZLE_NAME:
            box = self.puzzle_row_box(getattr(detail, "filtered_results", ()), list_results, box)
            if box is None:
                return None
        if category and (box.y < top or box.y + box.h > bottom):
            return None
        return _ListMatch(box, frame, top, bottom)

    @staticmethod
    def puzzle_row_box(matches, results, best: Rect | None = None) -> Rect | None:
        # 锁定行也会显示前置关的题名，下一行注明“完成后解锁”。
        locks = [item.box[1] for item in results
                 if game_pattern("puzzle_navigator.locked").search(getattr(item, "text", ""))]
        if not locks and best is not None and len(matches) <= 1:
            return best
        available = [item for item in matches if not any(0 < y - item.box[1] <= 40 for y in locks)]
        return Rect(*available[0].box) if len(available) == 1 else None

    def _edition_matches(self, frame, box: Rect) -> bool:
        # The banner is above the title on the right edge of its row. Never
        # borrow a badge from a neighbour or use a partially scrolled banner.
        top = box.y + box.h // 2 - 56
        if top < 144:
            return False
        params = {"roi": [208, top, 337, 40], "expected": self.tutorial_edition}
        result = self.backend.recognize(TUTORIAL_NAME, {TUTORIAL_NAME: params}, frame=frame)
        return bool(result and result.hit)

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
        sample = None

        def find_visible():
            nonlocal sample
            frame = self.backend.capture_frame()
            if frame is None and self.nodes.name == TUTORIAL_NAME:
                raise SolutionError("无法确认教程列表，停止滚动")
            if frame is not None and (self.identity or self.nodes.name == TUTORIAL_NAME):
                # Only compare the scrolling banners, not the animated preview.
                sample = frame[210:568:6, 66:507:6].astype(np.int16)
            return self._find_in_frame(pipeline_node, expected, category, frame)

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
                    if _same_title_position(old, new):
                        return current
                previous = current
            return None

        list_bottom = (list_bottom[0], min(list_bottom[1], list_top[1] + LIST_PAGE_SWIPE_PX))
        detail = find_visible()
        for start, end in ((list_bottom, list_top), (list_top, list_bottom)):
            if detail is not None:
                break
            stationary = 0
            for _ in range(max_swipes):
                before = sample
                if not self.backend.swipe(*start, *end, LIST_SWIPE_DURATION_MS):
                    return None
                time.sleep(LIST_SWIPE_SETTLE_MS / 1000)
                detail = find_visible()
                if detail is not None:
                    break
                if before is not None and sample is not None:
                    stationary = stationary + 1 if np.mean(np.abs(sample - before)) < 3 else 0
                    if stationary == 2:
                        LOGGER.info("关卡列表连续两次未滚动，结束当前方向的查找")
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
        *,
        visible_category: dict | None = None,
    ) -> str | None:
        bounds = (visible_category or self._category) if self.nodes.name == PUZZLE_NAME else None
        if self.identity and self.identity.repeated and not bounds:
            raise SolutionError("未确认同名关卡所在分类")
        detail = self.find_in_scroll_list(
            self.nodes.name, name_pattern, list_top, list_bottom,
            0 if bounds else max_swipes, category=bounds,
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
        if self.nodes.name in (PUZZLE_NAME, TUTORIAL_NAME):
            selected = self._find_visible(self.nodes.name, name_pattern, bounds, clicked=box)
            if not selected or not self._row_selected(selected):
                raise SolutionError("未确认目标关卡已选中，停止点击决定")
            enabled = self.backend.verify(self.nodes.confirm_enabled, selected.frame)
        else:
            enabled = self.backend.verify(self.nodes.confirm_enabled)
        if not enabled:
            raise SolutionError("点击题名后，决定按钮没有进入亮蓝可用状态")
        if not self.backend.tap(confirm_x, confirm_y):
            raise SolutionError("未确认决定按钮点击成功，停止重复导航")
        return "selected"

    def is_puzzle_completed(self, name_detail: _ListMatch) -> bool:
        """在题名同一帧检查完成标记，常规盘面还需确认已领取。"""
        if name_detail is None or name_detail.box is None:
            return False
        box = name_detail.box
        row_top = max(name_detail.top, box.y - 45)
        if self.identity and self.identity.series == "解谜":
            # 独立页没有奖励栏。只检查本行题名左上方的金色标记。
            node = self.nodes.completed
            height = box.y + box.h - row_top
            badge = self.backend.recognize(
                node, {node: {"roi": [45, row_top, 85, height], "expected": "^完成$"}},
                frame=name_detail.frame,
            )
            completed = bool(badge and badge.hit)
            LOGGER.info("检查独立解谜完成状态: 完成=%s, row_y=%d", completed, row_top)
            return completed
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
        # 金币背景下检测框可能裁掉“已”。单行标题旁再对准整段文字复核，不能只匹配“领取”。
        if self.identity and complete and complete.hit and claimed and not claimed.hit:
            x, _, w, h = self.backend.layout.region("puzzle_reward_badge")
            y = box.y + (box.h - h) // 2
            if row_top <= y and y + h <= row_top + row_height:
                node = self.nodes.reward_claimed
                claimed = self.backend.recognize(
                    node, {node: {"roi": [x, y, w, h], "only_rec": True, "expected": "^已[领領]取$"}},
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
        if self.nodes.name == TUTORIAL_NAME:
            # 已通关的基础教程移到组尾，滚动后标题行会离开屏幕。
            # 本组各子关的题名在同一页签内唯一。
            puzzle_pattern = None
        if puzzle_pattern:
            unique = sum(bool(re.search(puzzle_pattern, item["name"])) for item in puzzle_catalog()) == 1
        for attempt in range(1, max_clicks + 1):
            detail = self.find_in_scroll_list(
                self.nodes.category,
                _category_pattern(category),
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
                distance = _header_scroll_distance(box.y, list_bottom[1] - list_top[1])
                if not self.backend.swipe(
                    *list_bottom, list_top[0], list_bottom[1] - distance, LIST_SWIPE_DURATION_MS
                ):
                    return False
                time.sleep(LIST_SWIPE_SETTLE_MS / 1000)
                continue
            suffix_pattern = category.get("suffix_pattern")
            if suffix_pattern and not self.identity and not self._category_suffix_matches(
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

    def _category_suffix_matches(self, box, expected: str, frame, text: str = "") -> bool:
        """用精确小 ROI 绕过 OCR 检测模型对圈号漏框的问题。"""
        if isinstance(text, str) and re.search(r"[①②12]$", text):
            return bool(re.search(expected, text))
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

    def _active_tutorial_tab(self, frame: np.ndarray) -> str:
        # Each series has a different hue. Only the active tab has a bright
        # lower edge across its width, even though all three titles are legible.
        if frame.ndim != 3 or frame.shape[2] < 3:
            return ""
        active = []
        for name, region in _TUTORIAL_TABS.items():
            x, y, w, h = self.backend.layout.region(region)
            crop = frame[y:y+h, x:x+w, :3]
            if np.count_nonzero((crop.max(axis=2) >= 185) & (crop.min(axis=2) >= 100)) >= w * h * .75:
                active.append(name)
        return active[0] if len(active) == 1 else ""

    def _wait_for_tab(self, pattern: str, *, tutorial: str = "") -> _ListMatch | None:
        # The title can precede the tabs during the list entry animation.
        # Only use a tab observed on the same frame as the expected title.
        title = TUTORIAL_LIST if self.nodes.name == TUTORIAL_NAME else PUZZLE_LIST
        node = self.nodes.tab
        deadline = time.monotonic() + 5
        previous = ""
        while time.monotonic() < deadline and not self.backend.is_stopping():
            frame = self.backend.capture_frame()
            if frame is None or not self.backend.verify(title, frame):
                return None
            detail = self.backend.recognize(node, {node: {"expected": pattern}}, frame=frame)
            if not detail or not detail.hit or detail.box is None:
                previous = ""
            elif not tutorial:
                return _ListMatch(detail.box, frame) if time.monotonic() < deadline else None
            else:
                x, y, w, _ = self.backend.layout.region(_TUTORIAL_TABS[tutorial])
                box = detail.box
                active = self._active_tutorial_tab(frame)
                if (not x <= box.x + box.w // 2 < x + w or not y - 35 <= box.y + box.h // 2 < y
                        or len(detail.filtered_results) != 1):
                    active = ""
                if active and active == previous and time.monotonic() < deadline:
                    return _ListMatch(box, frame)
                previous = active
            time.sleep(0.25)
        return None

    def _select_tutorial_tab(self, category: dict) -> bool:
        target = category.get("tab_id")
        if "tab_id" not in category:
            # Older inline solutions carried only the localized display name.
            matches = [key for key, tab in tutorial_tabs().items() if tab["display_name"] == category["display_name"]]
            target = matches[0] if len(matches) == 1 else None
        if not isinstance(target, str) or target not in _TUTORIAL_TABS:
            return False
        original = ""
        for attempt in range(3):
            detail = self._wait_for_tab(category["pattern"], tutorial=target)
            if detail is None or self.backend.is_stopping():
                return False
            active = self._active_tutorial_tab(detail.frame)
            if active == target:
                self._tutorial_series = target
                return True
            # A click during entry can be swallowed. Retry once only if the
            # original series is still selected on two fresh frames.
            if attempt == 2 or (original and active != original):
                return False
            original = active
            box = detail.box
            if not self.backend.tap(box.x + box.w // 2, box.y + box.h // 2):
                return False
            time.sleep(0.9)
        return False

    def confirm_categories(
        self,
        categories: list[dict],
        list_top: tuple[int, int],
        list_bottom: tuple[int, int],
        max_swipes: int,
    ) -> bool:
        for category in categories:
            if category["scope"] == "list":
                detail = self.find_in_scroll_list(
                    self.nodes.category, category["pattern"], list_top, list_bottom, max_swipes
                )
            elif self.nodes.name == TUTORIAL_NAME:
                if not self._select_tutorial_tab(category):
                    LOGGER.error("未能确认对战教程系列: %s", category["display_name"])
                    return False
                continue
            else:
                detail = self._wait_for_tab(category["pattern"])
            if not detail or detail.box is None:
                LOGGER.error("未识别到关卡列表类别: %s", category["display_name"])
                return False
            box = detail.box
            if not self.backend.tap(box.x + box.w // 2, box.y + box.h // 2):
                return False
            time.sleep(900 / 1000)
        return True
