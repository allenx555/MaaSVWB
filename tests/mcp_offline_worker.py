"""Runner test double. Real Maa task and callback, synthetic input sink, no device discovery."""
from __future__ import annotations

import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.maasvwb_mcp import session, worker
from test_game_screens import ReadOnlyController
from pipeline_nodes import BATTLE_MULLIGAN, PUZZLE_LIST, PUZZLE_OPERABLE, TUTORIAL_LEADER_OPERABLE
from runtime.backend import MaaBackend
from runtime.puzzle_identity import PuzzleIdentity


class SyntheticController(ReadOnlyController):
    drags = 0

    def get_features(self):
        return 0  # Use click/swipe, just like DisplayController.

    def screencap(self):
        return np.full((720, 1280, 3), 60 + self.drags, dtype=np.uint8)

    def click(self, x, y):
        self.inputs += 1
        return True

    def swipe(self, x1, y1, x2, y2, duration):
        self.inputs += 1
        self.drags += 1
        return True


def main() -> int:
    mode = os.environ["MCP_TEST_MODE"]
    worker.RUNS = Path(os.environ["APPDATA"])
    if "--serial=offline" not in sys.argv or "windows" in sys.argv or "steam" in sys.argv:
        raise AssertionError("Offline test target required")
    controller = ReadOnlyController() if mode == "observe" else SyntheticController()

    def connected(device):
        assert controller.post_connection().wait().succeeded
        return controller

    def probe(backend, node, frame=None):
        if mode == "list":
            return node == PUZZLE_LIST
        if mode == "mulligan":
            return node == BATTLE_MULLIGAN
        if mode == "tutorial":
            return node == TUTORIAL_LEADER_OPERABLE
        return node == PUZZLE_OPERABLE or (node == PUZZLE_LIST and getattr(controller, "drags", 0) == 4)

    capture = session.frame_from
    captures = 0

    def debug_frame(backend):
        nonlocal captures
        captures += 1
        frame = capture(backend)
        return frame + 50 if mode == "changed" and captures > 1 else frame

    with (
        patch.object(worker.runner, "choose_device", return_value=SimpleNamespace(address="offline", name="offline")),
        patch.object(worker.runner, "connect_controller", connected),
        patch.object(worker.runner, "choose_window", side_effect=AssertionError("No desktop")),
        patch.object(worker.runner, "connect_daily_controller", side_effect=AssertionError("No ADB")),
    ):
        if mode == "observe":
            result = worker.main()
            assert controller.inputs == 0
            return result
        with (
            patch.object(session, "frame_from", debug_frame),
            patch.object(MaaBackend, "probe", probe),
            patch.object(MaaBackend, "skip_dialogue", return_value=True),
            patch.object(MaaBackend, "wait_tutorial_prompt", return_value=True),
            patch.object(MaaBackend, "wait_recognition", return_value=True),
            patch.object(MaaBackend, "read_hand_count", return_value=None),
            patch.object(MaaBackend, "hand_is_expanded", return_value=None),
            patch.object(PuzzleIdentity, "require_title"),
            patch.object(MaaBackend, "wait_changed",
                         side_effect=[True, True, mode != "failure", True]),
        ):
            code = worker.main()
            if mode in ("list", "changed", "mulligan"):
                assert controller.inputs == 0
            return code


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        worker.send("error", error=str(exc) or type(exc).__name__)
        raise SystemExit(1) from None
