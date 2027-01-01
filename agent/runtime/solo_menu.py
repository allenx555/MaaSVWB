"""Navigate to a standalone task's list, optionally returning home once at startup."""
from __future__ import annotations

import time

import numpy as np

from pipeline_nodes import DUNGEON_LIST, PUZZLE_LIST, TUTORIAL_LIST
from runtime.backend import MaaBackend
from runtime.events import emit_event
from runtime.navigation import LiveScreen
from solution_engine.models import SolutionError


_TARGETS = {PUZZLE_LIST: "puzzle", TUTORIAL_LIST: "tutorial", DUNGEON_LIST: "dungeon"}
_LABELS = {"home": "游戏主页", "solo": "单人模式", "guide": "对战指南", "computer": "电脑对战",
           "puzzle": "盘面解密", "tutorial": "对战教程", "dungeon": "地城试炼"}


def open_solo_list(backend: MaaBackend, frame: np.ndarray | None, list_node: str) -> bool:
    """Return False only before any menu input, so an in-level start is still possible."""
    target = _TARGETS[list_node]
    route = ("home", "solo", "computer" if target == "dungeon" else "guide", target)
    menus = LiveScreen(backend, backend.menu_reader)
    current = menus.read_solo_menu(frame, target, allow_home=True)
    labels = _LABELS
    if current and current.page == "menu":
        route = ("menu", *route)
        labels = {**_LABELS, "menu": current.status}
    if not current or current.page not in route[:-1]:
        return False
    account = ""

    # Start at the first recognised menu. Never repeat a click while the old
    # page is fading out, or let a different menu redirect the requested task.
    for index in range(route.index(current.page), len(route) - 1):
        source, destination = route[index:index + 2]
        expected = labels[source] if source == "menu" else destination
        deadline = time.monotonic() + 12
        previous = None
        while True:
            if backend.is_stopping():
                raise SolutionError("已停止单人模式导航")
            now = time.monotonic()
            if now >= deadline:
                if account and current and current.page == source and not current.account:
                    raise SolutionError(f"在{labels[source]}未能确认游戏账号，请检查账号 ID 是否清晰可见")
                if source == "home" and "menu" in labels:
                    raise SolutionError("点击主界面后未确认游戏主页和单人模式入口，已停止")
                raise SolutionError(f"未能在{labels[source]}确认{labels[destination]}入口，请检查遮挡或弹窗")
            # agrees_with includes the account. Bind or reject it only on the
            # same two fresh frames that authorize a tap, never during a fade.
            if (current and current.page == source and current.status == expected
                    and current.button and now - current.captured <= 4 and (not account or current.account)):
                if previous and previous.agrees_with(current):
                    if account and current.account != account:
                        raise SolutionError("导航时游戏账号已变化，停止操作")
                    account = current.account
                    emit_event("navigation", f"{labels[source]} → {labels[destination]}")
                    if not backend.tap(*current.button):
                        raise SolutionError(f"点击{labels[destination]}入口失败")
                    current = None
                    break
                previous = current
            else:
                previous = None
            time.sleep(0.3)
            if backend.is_stopping():
                raise SolutionError("已停止单人模式导航")
            current = menus.read_solo_menu(backend.capture_frame(), target, allow_home=source == "menu")

    if not backend.wait_recognition(list_node, 15_000, 300):
        raise SolutionError(f"已点击{labels[target]}，未确认目标列表，请检查游戏画面")
    return True
