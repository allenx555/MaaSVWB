"""Forward-only navigation to a standalone task's list, before selecting any stage."""
from __future__ import annotations

import time

import numpy as np

from daily.observation import Reader
from pipeline_nodes import DUNGEON_LIST, PUZZLE_LIST, TUTORIAL_LIST
from runtime.backend import MaaBackend
from runtime.events import emit_event
from runtime.navigation import LiveScreen
from runtime.paths import find_resource_root
from solution_engine.models import SolutionError


_TARGETS = {PUZZLE_LIST: "puzzle", TUTORIAL_LIST: "tutorial", DUNGEON_LIST: "dungeon"}
_LABELS = {"home": "游戏主页", "solo": "单人模式", "guide": "对战指南", "computer": "电脑对战",
           "puzzle": "盘面解密", "tutorial": "对战教程", "dungeon": "地城试炼"}


def open_solo_list(backend: MaaBackend, frame: np.ndarray | None, list_node: str) -> bool:
    """Return False only before any menu input, so an in-level start is still possible."""
    target = _TARGETS[list_node]
    route = ("home", "solo", "computer" if target == "dungeon" else "guide", target)
    menus = LiveScreen(backend, Reader(find_resource_root() / "layouts" / "daily.json"))
    current = menus.read_solo_menu(frame, target)
    if not current or current.page not in route[:-1]:
        return False

    # Start at the first recognised menu. Never repeat a click while the old
    # page is fading out, or let a different menu redirect the requested task.
    for index in range(route.index(current.page), len(route) - 1):
        source, destination = route[index:index + 2]
        deadline = time.monotonic() + 12
        previous = None
        while True:
            if backend.is_stopping():
                raise SolutionError("已停止单人模式导航")
            now = time.monotonic()
            if now >= deadline:
                raise SolutionError(f"未能在{_LABELS[source]}确认{_LABELS[destination]}入口，请检查遮挡或弹窗")
            if (current and current.page == source and current.status == destination
                    and current.button and now - current.captured <= 4):
                if previous and previous.agrees_with(current):
                    emit_event("navigation", f"{_LABELS[source]} → {_LABELS[destination]}")
                    if not backend.tap(*current.button):
                        raise SolutionError(f"点击{_LABELS[destination]}入口失败")
                    current = None
                    break
                previous = current
            else:
                previous = None
            time.sleep(0.3)
            if backend.is_stopping():
                raise SolutionError("已停止单人模式导航")
            current = menus.read_solo_menu(backend.capture_frame(), target)

    if not backend.wait_recognition(list_node, 15_000, 300):
        raise SolutionError(f"已点击{_LABELS[target]}，未确认目标列表，请检查游戏画面")
    return True
