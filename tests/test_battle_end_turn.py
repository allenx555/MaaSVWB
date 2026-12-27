from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "agent"))

from pipeline_nodes import BATTLE_END_CONFIRM, BATTLE_PLAYER_TURN, BATTLE_VICTORY  # noqa: E402
from runtime.battle_runner import BattleOutcome, BattleRunner, DUNGEON_SETTLEMENT  # noqa: E402
from solution_engine.layout import BoardLayout  # noqa: E402


class BattleEndTurnTests(unittest.TestCase):
    def setUp(self) -> None:
        self.backend = MagicMock()
        self.backend.is_stopping.return_value = False
        self.backend.verify.side_effect = lambda node, frame: (
            (node == BATTLE_END_CONFIRM and frame == "confirm")
            or (node == BATTLE_PLAYER_TURN and frame in {"player", "new"})
            or (node == BATTLE_VICTORY and frame == "victory")
        )
        self.backend.read_energy_points.side_effect = lambda *, frame: (3, 3) if frame == "new" else (1, 2)
        self.runner = object.__new__(BattleRunner)
        self.runner.backend = self.backend
        self.runner.settlement = DUNGEON_SETTLEMENT
        self.runner.layout = BoardLayout.load(PROJECT_ROOT / "assets/resource/layouts/default.json")
        sleep_patch = patch("runtime.battle_runner.time.sleep")
        sleep_patch.start()
        self.addCleanup(sleep_patch.stop)

    def test_swallowed_click_retries_until_turn_switches(self) -> None:
        self.backend.capture_frame.side_effect = ["player"] * 11 + ["opponent"] * 2
        self.assertIs(self.runner._end_turn(2), True)
        self.assertEqual(self.backend.tap.call_count, 2)
        self.backend.tap.assert_called_with(1170, 320)

    def test_late_confirmation_is_handled_before_accepting_switch(self) -> None:
        self.backend.capture_frame.side_effect = ["player", "miss", "confirm", "opponent", "opponent"]
        self.assertIs(self.runner._end_turn(2), True)
        self.backend.tap.assert_called_once()
        self.backend.tap_recognition.assert_called_once_with(BATTLE_END_CONFIRM, 3_000)

    def test_stuck_player_turn_is_bounded(self) -> None:
        self.backend.capture_frame.return_value = "player"
        self.assertIs(self.runner._end_turn(2), False)
        self.assertEqual(self.backend.tap.call_count, 3)

    def test_missing_frames_do_not_confirm_switch(self) -> None:
        self.backend.capture_frame.return_value = None
        self.assertIs(self.runner._end_turn(2), False)
        self.backend.tap.assert_not_called()

    def test_missing_after_dispatch_never_resends(self) -> None:
        self.backend.capture_frame.side_effect = ["player"] + [None] * 30
        self.assertIs(self.runner._end_turn(2), False)
        self.backend.tap.assert_called_once()

    def test_only_one_fresh_original_frame_after_capture_loss_is_not_enough_for_retry(self) -> None:
        self.backend.capture_frame.side_effect = ["player"] + [None] * 9 + ["player", "opponent", "opponent"]
        self.assertIs(self.runner._end_turn(2), True)
        self.backend.tap.assert_called_once()

    def test_different_maximum_blocks_even_initial_dispatch(self) -> None:
        self.backend.capture_frame.return_value = "new"
        self.assertIs(self.runner._end_turn(2), False)
        self.backend.tap.assert_not_called()

    def test_unreadable_energy_cannot_authorize_retry(self) -> None:
        self.backend.capture_frame.return_value = "player"
        self.backend.read_energy_points.side_effect = [(1, 2)] + [None] * 30
        self.assertIs(self.runner._end_turn(2), False)
        self.backend.tap.assert_called_once()

    def test_single_missed_turn_or_failed_frame_does_not_confirm_a_switch(self) -> None:
        self.backend.capture_frame.side_effect = ["player", "miss", None, "miss", "player", "miss", "miss"]
        self.assertIs(self.runner._end_turn(2), True)
        self.assertEqual(self.backend.capture_frame.call_count, 7)
        self.backend.tap.assert_called_once()

    def test_new_turn_or_ambiguous_ten_energy_never_gets_an_extra_click(self) -> None:
        self.backend.capture_frame.side_effect = ["player", None] + ["new"] * 30
        self.assertIs(self.runner._end_turn(2), True)
        self.backend.tap.assert_called_once()
        self.backend.reset_mock()
        self.backend.read_energy_points.side_effect = lambda *, frame: (10, 10)
        self.backend.capture_frame.side_effect = None
        self.backend.capture_frame.return_value = "player"
        self.assertIs(self.runner._end_turn(10), False)
        self.backend.tap.assert_called_once()

    def test_successful_switch_waits_for_the_next_turn_before_continuing(self) -> None:
        # The old 1/2 energy reading can briefly return before the new 3/3 turn.
        self.backend.capture_frame.side_effect = ["player", "player", "opponent", "opponent", "player", "new"]
        with patch.object(self.runner, "_execute_turn", side_effect=[None, BattleOutcome.VICTORY]) as play:
            self.assertIs(self.runner._play_until_settlement(), BattleOutcome.VICTORY)
        self.assertEqual(play.call_count, 2)
        self.backend.read_energy_points.assert_called_with(frame="new")
        self.backend.tap.assert_called_once_with(1170, 320)

    def test_settlement_is_preserved_and_no_more_clicks_follow(self) -> None:
        self.backend.capture_frame.side_effect = ["player", "victory"]
        self.assertIs(self.runner._end_turn(2), BattleOutcome.VICTORY)
        self.backend.tap.assert_called_once()

    def test_stop_after_observation_blocks_retry(self) -> None:
        self.backend.capture_frame.return_value = "player"
        self.backend.is_stopping.side_effect = lambda: self.backend.capture_frame.call_count >= 11
        self.assertIs(self.runner._end_turn(2), False)
        self.backend.tap.assert_called_once()

    def test_stop_does_not_click(self) -> None:
        self.backend.is_stopping.return_value = True
        self.assertIs(self.runner._end_turn(2), False)
        self.backend.tap.assert_not_called()

    def test_failed_confirmation_stops(self) -> None:
        self.backend.capture_frame.side_effect = ["player", "confirm"]
        self.backend.tap_recognition.return_value = False
        self.assertIs(self.runner._end_turn(2), False)
        self.backend.tap.assert_called_once()


if __name__ == "__main__":
    unittest.main()
