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
from pipeline_nodes import (
    BATTLE_MULLIGAN, BATTLE_OPPONENT_TURN, BATTLE_PLAYER_TURN, BATTLE_VICTORY,
    PUZZLE_LIST, PUZZLE_OPERABLE, TUTORIAL_LEADER_OPERABLE,
)
from runtime.backend import MaaBackend, ObservedBoardState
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
    if "--serial=offline" not in sys.argv or {"windows", "steam", "epic"}.intersection(sys.argv):
        raise AssertionError("Offline test target required")
    controller = ReadOnlyController() if mode == "observe" else SyntheticController()

    def connected(device, stopped=None):
        assert device.address == "offline"
        # Tutorials must use the game display, never the emulator's default display.
        assert (stopped is not None) == (mode in ("tutorial", "mulligan", "battle", "battle_failure"))
        assert controller.post_connection().wait().succeeded
        return controller

    def probe(backend, node, frame=None):
        if mode == "list":
            return node == PUZZLE_LIST
        if mode == "mulligan":
            return node == BATTLE_MULLIGAN
        if mode == "tutorial":
            return node == TUTORIAL_LEADER_OPERABLE
        return node in (PUZZLE_OPERABLE, BATTLE_PLAYER_TURN) or (node == PUZZLE_LIST and progress() == 4)

    capture = session.frame_from
    captures = 0
    paused_after_two = False
    offset = int(sys.argv[sys.argv.index("--start-step") + 1]) - 1 if "--start-step" in sys.argv else 0

    def progress():
        return offset + getattr(controller, "drags", 0)

    def hand_count(**kwargs):
        if mode == "tutorial":
            return max(1 - progress(), 0)
        return max(2 - progress(), 0)

    def followers(side, **kwargs):
        counts = (0, 1, 2, 1, 0) if side == "ally" else (1, 1, 1, 0, 0)
        step = progress()
        return counts[2 if mode == "failure" and step == 3 else step]

    def badges(frame, region):
        # puzzle_001 removes the enemy on swipe 3, then hits the leader on swipe 4.
        side = "ally" if region[1] > frame.shape[0] // 2 else "enemy"
        return ((), (688,), (608, 788))[followers(side)]

    def debug_frame(backend):
        nonlocal captures, paused_after_two
        captures += 1
        frame = capture(backend)
        if mode == "local_change" and progress() == 2:
            if paused_after_two:
                x = backend.layout.indexed_point("ally_followers", 2, 1)[0]
                y = backend.layout.fixed_point("puzzle_attack_row")[1]
                frame[y-64:y+64, x-64:x+64] = 255
            paused_after_two = True
        return frame + 50 if mode == "changed" and captures > 1 else frame

    with (
        patch.object(worker.runner, "choose_device", return_value=SimpleNamespace(address="offline", name="offline")),
        patch.object(worker.runner, "connect_controller", connected),
        patch.object(worker.runner, "choose_window", side_effect=AssertionError("No desktop")),
        patch.object(worker.runner, "connect_daily_controller", connected),
    ):
        if mode == "observe":
            result = worker.main()
            assert controller.inputs == 0
            return result
        if mode in ("battle", "battle_failure"):
            assert sys.argv[sys.argv.index("--task") + 1] == "dungeon"
            assert isinstance(controller, SyntheticController)
            turns = iter([BATTLE_OPPONENT_TURN, BATTLE_OPPONENT_TURN])

            def read_turn(frame):
                return next(turns, BATTLE_PLAYER_TURN) if controller.inputs else BATTLE_PLAYER_TURN

            with (
                patch.object(MaaBackend, "probe", side_effect=lambda node, frame: (
                    node == BATTLE_VICTORY and controller.drags > 0)),
                patch.object(MaaBackend, "read_turn", side_effect=read_turn),
                patch.object(MaaBackend, "read_energy_points", return_value=(2, 2)),
                patch.object(MaaBackend, "read_hand_count", return_value=0),
                patch.object(MaaBackend, "read_leader_health", return_value=None),
                patch.object(MaaBackend, "observe_board_state", return_value=ObservedBoardState(1, 0, (), (3,))),
                patch.object(MaaBackend, "_follower_stat_peaks", return_value=(594,)),
                patch.object(worker, "interrupt_scheduled_retry") as interrupt,
            ):
                if mode == "battle_failure":
                    def uncertain(self, x, y):
                        controller.inputs += 1
                        return False
                    with patch.object(MaaBackend, "tap", uncertain):
                        code = worker.main()
                    assert controller.inputs == 1
                else:
                    code = worker.main()
                    assert (controller.inputs, controller.drags) == (2, 1)
                    interrupt.assert_called_once_with("offline")
                return code
        with (
            patch.object(session, "frame_from", debug_frame),
            patch.object(MaaBackend, "probe", probe),
            patch.object(MaaBackend, "skip_dialogue", return_value=True),
            patch.object(MaaBackend, "wait_tutorial_prompt", return_value=True),
            patch.object(MaaBackend, "wait_recognition", return_value=True),
            patch.object(MaaBackend, "read_hand_count", side_effect=hand_count),
            patch.object(MaaBackend, "read_follower_count", side_effect=followers),
            patch("runtime.puzzle_attack.defence_badges", side_effect=badges),
            patch.object(MaaBackend, "leader_health_digit", side_effect=lambda *_: 1 if progress() < 4 else 0),
            patch.object(MaaBackend, "read_energy_points", return_value=(2, 2)),
            patch.object(MaaBackend, "read_turn", return_value=BATTLE_PLAYER_TURN),
            patch.object(MaaBackend, "hand_is_expanded", return_value=None),
            patch.object(PuzzleIdentity, "require_title"),
            patch.object(MaaBackend, "wait_changed",
                         side_effect=[True, True, mode != "failure", True]),
        ):
            code = worker.main()
            if mode == "local_change":
                assert progress() == 2
            if mode in ("list", "changed", "mulligan"):
                assert controller.inputs == 0
            return code


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        worker.send("error", error=str(exc) or type(exc).__name__)
        raise SystemExit(1) from None
