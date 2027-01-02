"""Navigate to a standalone task's list, optionally returning home once at startup."""
from __future__ import annotations

import time

import numpy as np

from pipeline_nodes import DUNGEON_LIST, PUZZLE_LIST, TUTORIAL_LIST
from runtime.backend import MaaBackend
from runtime.events import emit_event
from runtime.i18n import tr
from runtime.navigation import LiveScreen
from solution_engine.models import SolutionError


_TARGETS = {PUZZLE_LIST: "puzzle", TUTORIAL_LIST: "tutorial", DUNGEON_LIST: "dungeon"}


def _wait_for_list(backend: MaaBackend, menus: LiveScreen, list_node: str) -> bool:
    if list_node != DUNGEON_LIST or not menus.reader.platform.pc:
        return backend.wait_recognition(list_node, 15_000, 300)
    # On the last cleared floor the title can be outside the normal crop.
    # This only hands off to the runner. It checks fresh frames before any input.
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline and not backend.is_stopping():
        frame = backend.capture_frame()
        if frame is not None:
            if backend.verify(list_node, frame):
                return True
            page = menus.read_solo_menu(frame, "dungeon")
            if page and page.page == "dungeon" and page.status == "scrolled":
                return True
        time.sleep(0.3)
    return False


def open_solo_list(backend: MaaBackend, frame: np.ndarray | None, list_node: str) -> bool:
    """Return False only before any menu input, so an in-level start is still possible."""
    target = _TARGETS[list_node]
    route = ("home", "solo", "computer" if target == "dungeon" else "guide", target)
    menus = LiveScreen(backend, backend.menu_reader)
    current = menus.read_solo_menu(frame, target, allow_home=True)
    labels = {
        "home": tr("navigation.home"), "solo": tr("navigation.solo"),
        "guide": tr("navigation.guide"), "computer": tr("navigation.computer"),
        "puzzle": tr("desktopOptions.puzzles"), "tutorial": tr("desktopOptions.battleTutorials"),
        "dungeon": tr("catalog.dungeon_once.label"),
    }
    if current and current.page == "menu":
        route = ("menu", *route)
        labels["menu"] = current.status  # Keep the original OCR title for the next frame check.
    if not current or current.page not in route[:-1]:
        return False

    # Start at the first recognised menu. Never repeat a click while the old
    # page is fading out, or let a different menu redirect the requested task.
    for index in range(route.index(current.page), len(route) - 1):
        source, destination = route[index:index + 2]
        expected = labels[source] if source == "menu" else destination
        deadline = time.monotonic() + 12
        previous = None
        while True:
            if backend.is_stopping():
                raise SolutionError(tr("navigation.stopped"))
            now = time.monotonic()
            if now >= deadline:
                if source == "home" and "menu" in labels:
                    raise SolutionError(tr("navigation.soloNotFound"))
                raise SolutionError(tr("navigation.entryNotFound", labels[source], labels[destination]))
            if (current and current.page == source and current.status == expected
                    and current.button and now - current.captured <= 4):
                if previous and previous.agrees_with(current):
                    emit_event("navigation", f"{labels[source]} → {labels[destination]}")
                    if not backend.tap(*current.button):
                        raise SolutionError(tr("navigation.tapFailed", labels[destination]))
                    current = None
                    break
                previous = current
            else:
                previous = None
            time.sleep(0.3)
            if backend.is_stopping():
                raise SolutionError(tr("navigation.stopped"))
            current = menus.read_solo_menu(backend.capture_frame(), target, allow_home=source == "menu")

    if not _wait_for_list(backend, menus, list_node):
        raise SolutionError(tr("navigation.listNotFound", labels[target]))
    return True
