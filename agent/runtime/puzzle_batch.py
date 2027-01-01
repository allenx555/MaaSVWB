"""Choose the next batch puzzle from the live list, including reordered groups."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
import time

from maa.define import OCRResult, Rect
import numpy as np

from pipeline_nodes import PUZZLE_CATEGORY, PUZZLE_LIST, PUZZLE_NAME
from solution_engine.models import SolutionError
from solution_engine.repository import SolutionRepository

from .backend import MaaBackend
from .i18n import tr
from .puzzle_identity import PuzzleIdentity, puzzle_catalog
from .puzzle_navigator import (
    LIST_BOTTOM, LIST_CLICK_SETTLE_MS, LIST_OCR_STABLE_MS, LIST_PAGE_SWIPE_PX, LIST_SWIPE_DURATION_MS,
    LIST_SWIPE_SETTLE_MS, PuzzleNavigator, _ListMatch, _category_pattern, _group_name, _header_scroll_distance,
)
from .solo_menu import open_solo_list


@dataclass(frozen=True)
class PuzzleListSelection:
    solution_id: str
    completed: bool


@dataclass(frozen=True)
class _Entry:
    identity: PuzzleIdentity
    tabs: list[dict]
    group: str
    category: dict | None


class PuzzleListScanner:
    """Always re-read the top after play. A verified skip leaves the viewport unchanged."""

    def __init__(self, backend: MaaBackend, root: Path, ids: tuple[str, ...]) -> None:
        self.backend = backend
        self.top = backend.layout.fixed_point("puzzle_list_top")
        self.bottom = backend.layout.fixed_point("puzzle_list_bottom")
        self.series = ""
        self.deferred: set[str] = set()
        self.reset_to_top = True
        self.expanded = ""
        self.entries: dict[str, _Entry] = {}
        self.catalog_groups: dict[str, set[str]] = {}
        repository = SolutionRepository.for_project(root)
        for item in puzzle_catalog():
            # Unrequested groups (even those without a solution) still bound the preceding rows.
            if item.get("group"):
                self.catalog_groups.setdefault(item["series"], set()).add(item["group"])
            name = item["id"]
            if name not in ids:
                continue
            solution = repository.load(name)
            if not solution.navigation:
                raise SolutionError(tr("puzzleBatch.missingNavigation", name))
            categories = solution.navigation["categories"]
            tabs = [c for c in categories if c["scope"] == "tab"]
            group = next((c for c in categories if c["scope"] == "list"), None)
            self.entries[name] = _Entry(PuzzleIdentity.for_solution(solution), tabs, item.get("group", ""), group)
        if set(self.entries) != set(ids):
            raise SolutionError(tr("puzzleBatch.catalogMismatch"))

    def select_first(self, pending: tuple[str, ...]) -> PuzzleListSelection:
        # Series follow the catalog. Within each tab, only screen positions determine order.
        by_series: dict[str, dict[str, _Entry]] = {}
        remaining = set(pending)
        for name, entry in self.entries.items():
            if name in remaining:
                by_series.setdefault(entry.identity.series, {})[name] = entry
        for series in sorted(by_series, key=lambda s: s in self.deferred):
            entries = by_series[series]
            first = next(iter(entries.values()))
            navigator = PuzzleNavigator(self.backend, identity=first.identity)
            frame = self._frame(allow_menu=not self.series)
            if self.series != series or self.reset_to_top:
                if not navigator.series_selected(frame):
                    if not navigator.confirm_categories(first.tabs, self.top, self.bottom, 0):
                        raise SolutionError(tr("puzzleBatch.seriesSwitch", series))
                self.series = series
                self.expanded = ""
                frame = self._to_top(navigator, self._settled(navigator))
            elif not navigator.series_selected(frame):
                raise SolutionError(tr("puzzleBatch.seriesSelection", series))
            # Completed groups move to the end. Check other tabs for playable
            # puzzles first, then return to verify each row and reward individually.
            can_defer = series not in self.deferred and len(by_series.keys() - self.deferred) > 1
            row = self._scan(navigator, entries, frame, can_defer)
            if row is not None:
                self.reset_to_top = not row.completed
                return row
            self.deferred.add(series)
        raise SolutionError(tr("puzzleBatch.noStages"))

    def _scan(self, navigator: PuzzleNavigator, entries: dict[str, _Entry],
              frame: np.ndarray, can_defer: bool) -> PuzzleListSelection | None:
        stationary = 0
        aligned: set[str] = set()
        for attempt in range(30):
            if self.series == "解谜":
                row = self._first_row(navigator, entries, frame, 145, LIST_BOTTOM)
            else:
                headers, all_done = self._headers(navigator, frame)
                if attempt == 0 and can_defer and all_done:
                    return None
                row, header = self._group_row(navigator, entries, frame, headers)
                if header is not None:
                    group, box, bottom = header
                    members = {name: e for name, e in entries.items() if e.group == group}
                    repeated = any(e.identity.repeated for e in members.values())
                    if repeated and sum(g == group for g, _ in headers) != 1:
                        raise SolutionError(f"同名关卡所在类别不唯一：{group}")
                    can_move = not stationary and group not in aligned
                    low_header = box.y > 350 and can_move
                    if not low_header:
                        expanded = self.backend.category_expanded(box, frame=frame)
                        if expanded is None:
                            raise SolutionError(f"无法确认类别展开状态：{group}")
                        if not expanded:
                            if self.expanded == group or not self.backend.tap(box.x + box.w // 2, box.y + box.h // 2):
                                raise SolutionError(f"未能展开盘面解密类别：{group}")
                            self.expanded = group
                            time.sleep(LIST_CLICK_SETTLE_MS / 1000)
                            frame = self._settled(navigator)
                            # Expansion adds scroll range if the collapsed list stopped short.
                            aligned.discard(group)
                            stationary = 0
                            continue
                        self.expanded = group
                        row = self._first_row(navigator, members, frame, box.y + box.h, bottom)
                        if row:
                            return row
                    # If a repeated title is clipped, keep its header on the same page.
                    if low_header or (repeated and can_move and bottom == LIST_BOTTOM and box.y >= 240):
                        distance = _header_scroll_distance(box.y, self.bottom[1] - self.top[1])
                        frame, moved = self._scroll(navigator, frame, distance)
                        if repeated and moved:
                            aligned.add(group)
                            frame = self._recover_header(navigator, frame, group, distance)
                        stationary = 0 if moved else stationary + 1
                        continue
            if row:
                return row
            if stationary >= 2:
                break
            # Overlap pages so clipped headings and completion badges can be read in full.
            frame, moved = self._scroll(navigator, frame, LIST_PAGE_SWIPE_PX)
            stationary = 0 if moved else stationary + 1
        raise SolutionError(tr("puzzleBatch.remaining", self.series, len(entries)))

    def _recover_header(self, navigator: PuzzleNavigator, frame: np.ndarray, group: str,
                        distance: int) -> np.ndarray:
        # Inertia can carry the header above the viewport. Correct at most once.
        if any(g == group for g, _ in self._headers(navigator, frame)[0]):
            return frame
        frame, _ = self._scroll(navigator, frame, -max(20, distance // 2))
        if not any(g == group for g, _ in self._headers(navigator, frame)[0]):
            raise SolutionError(f"滚动后未能确认同名关卡所在类别：{group}")
        return frame

    def _frame(self, *, allow_menu: bool = False) -> np.ndarray:
        if self.backend.is_stopping():
            raise SolutionError(tr("puzzleBatch.stopped"))
        frame = self.backend.capture_frame()
        if frame is not None and self.backend.verify(PUZZLE_LIST, frame):
            return frame
        if frame is not None and allow_menu and open_solo_list(self.backend, frame, PUZZLE_LIST):
            return self._frame()
        raise SolutionError(tr("puzzleBatch.missingList"))

    @staticmethod
    def _unchanged(before: np.ndarray, after: np.ndarray) -> bool:
        # Ignore the animated preview, which moves independently of the list.
        area = np.s_[210:585:6, 64:518:6]
        return bool(before.shape == after.shape and
                    np.mean(np.abs(before[area].astype(np.int16) - after[area])) < 3)

    def _settled(self, navigator: PuzzleNavigator) -> np.ndarray:
        previous = self._frame()
        for _ in range(4):
            time.sleep(LIST_OCR_STABLE_MS / 1000)
            frame = self._frame()
            if navigator.series_selected(frame) and self._unchanged(previous, frame):
                return frame
            previous = frame
        raise SolutionError(tr("puzzleBatch.unstable", self.series))

    def _scroll(self, navigator: PuzzleNavigator, frame: np.ndarray, distance: int) -> tuple[np.ndarray, bool]:
        start = self.bottom if distance > 0 else self.top
        if not self.backend.swipe(*start, start[0], start[1] - distance, LIST_SWIPE_DURATION_MS):
            raise SolutionError(tr("puzzleBatch.scrollFailed"))
        time.sleep(LIST_SWIPE_SETTLE_MS / 1000)
        after = self._settled(navigator)
        return after, not self._unchanged(frame, after)

    def _to_top(self, navigator: PuzzleNavigator, frame: np.ndarray) -> np.ndarray:
        key = "puzzle_standalone_scrollbar_top" if self.series == "解谜" else "puzzle_scrollbar_top"
        x, y, w, h = self.backend.layout.region(key)
        stationary = 0
        for _ in range(20):
            # The light thumb has dark borders. The standalone page can be inset by 3 px.
            bar = frame[y:y+h, x:x+w, :3].mean(axis=(0, 2))
            if any(bar[i] - max(bar[i-2], bar[i+2]) > 10 for i in (2, 5)):
                return frame
            frame, moved = self._scroll(navigator, frame, self.top[1] - self.bottom[1])
            stationary = 0 if moved else stationary + 1
            if stationary >= 2:
                return frame
        raise SolutionError(tr("puzzleBatch.top"))

    def _headers(self, navigator: PuzzleNavigator, frame: np.ndarray) -> tuple[list[tuple[str | None, Rect]], bool]:
        detail = self.backend.recognize(PUZZLE_CATEGORY, {PUZZLE_CATEGORY: {"expected": ".+"}}, frame=frame)
        if detail is None:
            raise SolutionError(tr("puzzleBatch.categories"))
        groups = {e.group: e.category for e in self.entries.values()
                  if e.identity.series == self.series and e.category}
        catalog = self.catalog_groups.get(self.series, set())
        boundaries = {_group_name(group) for group in catalog}
        headers: list[tuple[str | None, Rect]] = []
        badges = []
        for item in detail.filtered_results:
            if not isinstance(item, OCRResult):
                continue
            box = Rect(*item.box)
            if item.text == "全部完成" and box.x < 100:
                badges.append(box.y)
            if not (55 <= box.x <= 100 and box.x + box.w < 390 and 210 <= box.y < LIST_BOTTOM):
                continue
            text = item.text.strip()
            matches = [group for group, category in groups.items()
                       if re.fullmatch(_category_pattern(category), text)]
            # When OCR drops the circled digit, verify it in the same frame.
            numbered = [g for g in catalog if g.endswith(("①", "②")) and g[:-1] == text]
            if numbered and (len(numbered) > 1 or not matches or groups[matches[0]].get("suffix_pattern")):
                matches = [g for g in numbered if navigator._category_suffix_matches(
                    box, ".*[①1]$" if g.endswith("①") else ".*[②2]$", frame, text)]
            if len(matches) == 1:
                headers.append((matches[0], box))
            elif _group_name(text) in boundaries:
                # Even an unreadable suffix ends the previous group, but cannot select a new one.
                headers.append((None, box))
        headers.sort(key=lambda pair: pair[1].y)
        requested = [box for group, box in headers if group in groups]
        all_done = bool(requested) and all(any(15 <= box.y - y <= 50 for y in badges) for box in requested)
        return headers, all_done

    def _group_row(self, navigator: PuzzleNavigator, entries: dict[str, _Entry],
                   frame: np.ndarray, headers: list[tuple[str | None, Rect]]
                   ) -> tuple[PuzzleListSelection | None, tuple[str, Rect, int] | None]:
        pending_groups = {entry.group for entry in entries.values()}
        # Only unique titles can be verified once their group has scrolled off screen.
        if self.expanded in pending_groups and all(g != self.expanded for g, _ in headers):
            bottom = headers[0][1].y if headers else LIST_BOTTOM
            members = {name: e for name, e in entries.items()
                       if e.group == self.expanded and not e.identity.repeated}
            row = self._first_row(navigator, members, frame, 210, bottom) if members else None
            if row:
                return row, None
        for index, (group, box) in enumerate(headers):
            if group is None or group not in pending_groups:
                continue
            bottom = headers[index + 1][1].y if index + 1 < len(headers) else LIST_BOTTOM
            return None, (group, box, bottom)
        return None, None

    def _first_row(self, navigator: PuzzleNavigator, entries: dict[str, _Entry],
                   frame: np.ndarray, top: int, bottom: int) -> PuzzleListSelection | None:
        if bottom - top < 60:
            return None
        params = {"expected": ".+", "roi": [55, top, 490, bottom - top]}
        detail = self.backend.recognize(PUZZLE_NAME, {PUZZLE_NAME: params}, frame=frame)
        if detail is None:
            raise SolutionError(tr("puzzleBatch.titles"))
        matches = []
        for name, entry in entries.items():
            hits = [hit for hit in detail.filtered_results if isinstance(hit, OCRResult)
                    and re.search(entry.identity.title_pattern, hit.text)]
            box = PuzzleNavigator.puzzle_row_box(hits, detail.all_results)
            if box and top + 20 <= box.y and box.y + box.h <= bottom:
                matches.append((box.y, name, box))
        if not matches:
            return None
        matches.sort(key=lambda item: item[0])
        if len(matches) > 1 and matches[0][0] == matches[1][0]:
            raise SolutionError(tr("puzzleBatch.ambiguous"))
        _, name, box = matches[0]
        completed = navigator.is_puzzle_completed(_ListMatch(box, frame, top, bottom))
        return PuzzleListSelection(name, completed)
