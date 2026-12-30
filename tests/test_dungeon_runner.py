from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, call, patch


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "agent"))

from pipeline_nodes import (  # noqa: E402
    BATTLE_INTERRUPTION, DUNGEON_BLOCKED, DUNGEON_CHALLENGE, DUNGEON_DECK_CONFIRM, DUNGEON_FIRST,
    DUNGEON_LIST, DUNGEON_REPLAY, DUNGEON_RETURN, DUNGEON_SHIFTED,
)
from runtime.battle_runner import BattleOutcome  # noqa: E402
from runtime.dungeon_runner import DungeonRunner  # noqa: E402
from runtime.dungeon_session import DungeonSession  # noqa: E402
from solution_engine.layout import BoardLayout  # noqa: E402
from solution_engine.models import SolutionError  # noqa: E402


class DungeonRunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.backend = MagicMock()
        self.backend.is_stopping.return_value = False
        signals = {
            "home": {DUNGEON_BLOCKED},  # The ranked tile is visible on the home screen.
            "list": {DUNGEON_LIST, DUNGEON_FIRST},
            "shifted": {DUNGEON_LIST, DUNGEON_SHIFTED},
            "other": {DUNGEON_SHIFTED},
            "incomplete": {DUNGEON_LIST},
            "selected": {DUNGEON_LIST, DUNGEON_CHALLENGE},
            "paid": {DUNGEON_LIST, DUNGEON_CHALLENGE, DUNGEON_BLOCKED},
            "pvp": {DUNGEON_DECK_CONFIRM, DUNGEON_BLOCKED},
            "challenge": {DUNGEON_CHALLENGE},
            "deck": {DUNGEON_DECK_CONFIRM},
            "deck_over_list": {DUNGEON_LIST, DUNGEON_CHALLENGE, DUNGEON_DECK_CONFIRM},
            "settlement": {DUNGEON_REPLAY, DUNGEON_RETURN},
            "replay": {DUNGEON_REPLAY},
        }
        self.backend.verify.side_effect = lambda node, frame: node in signals.get(frame, set())
        self.backend.probe.side_effect = self.backend.verify.side_effect
        positions = {DUNGEON_CHALLENGE: (920, 520), DUNGEON_SHIFTED: (143, 424)}

        def recognize(node, *, frame):
            x, y = positions.get(node, (756, 619))
            return SimpleNamespace(hit=node in signals.get(frame, set()), box=SimpleNamespace(x=x, y=y, w=20, h=20))

        self.backend.recognize.side_effect = recognize
        self.backend.tap.return_value = True
        self.battle = MagicMock()
        self.battle.is_start_state.side_effect = lambda frame: frame in {"mulligan", "battle"}
        self.layout = BoardLayout.load(PROJECT_ROOT / "assets/resource/layouts/default.json")
        self.runner = DungeonRunner(self.backend, self.layout, self.battle, DungeonSession(2))
        sleep_patch = patch("runtime.dungeon_runner.time.sleep")
        sleep_patch.start()
        self.addCleanup(sleep_patch.stop)

    def test_generic_screens_never_authorize_a_new_or_interrupted_session(self) -> None:
        for frame in ("battle", "mulligan", "replay", "settlement", "challenge", "deck", "deck_over_list"):
            with self.subTest(frame=frame):
                self.backend.capture_frame.side_effect = [frame, "battle"]
                with self.assertRaises(SolutionError):
                    self.runner.play_one()
                self.backend.tap.assert_not_called()
                self.backend.tap_recognition.assert_not_called()
                self.battle.run.assert_not_called()

    def test_list_alone_does_not_authorize_battle_or_unrelated_challenge(self) -> None:
        self.backend.capture_frame.side_effect = ["list", "challenge", "mulligan"]
        with self.assertRaises(SolutionError):
            self.runner.play_one()
        self.backend.tap.assert_called_once_with(640, 400)
        self.backend.tap_recognition.assert_not_called()
        self.battle.run.assert_not_called()

    def test_incomplete_selection_and_conflicting_prompt_never_authorize_click(self) -> None:
        self.backend.capture_frame.side_effect = ["incomplete", "paid", "battle"]
        with self.assertRaises(SolutionError):
            self.runner.play_one()
        self.backend.tap.assert_not_called()
        self.battle.run.assert_not_called()

    def test_interrupted_challenge_does_not_authorize_resume_or_switch_to_pvp(self) -> None:
        self.backend.capture_frame.side_effect = ["selected", "pvp", "deck", "battle"]
        with self.assertRaises(SolutionError):
            self.runner.play_one()
        with self.assertRaises(SolutionError):
            self.runner.play_one()
        self.backend.tap.assert_called_once_with(930, 530)
        self.battle.run.assert_not_called()

    def test_shifted_list_uses_verified_first_label_once_and_cold_restart_rejects_deck(self):
        self.backend.capture_frame.side_effect = ["other", "shifted", "shifted", "selected", "pvp", "deck"]
        with self.assertRaises(SolutionError):
            self.runner.play_one()
        with self.assertRaisesRegex(SolutionError, "未确认地城模式"):
            self.runner.play_one()
        self.assertEqual(self.backend.tap.call_args_list, [call(153, 434), call(930, 530)])
        self.battle.run.assert_not_called()

    def test_list_proof_requires_dungeon_title_and_solo_evidence_in_same_frame(self) -> None:
        pipeline = json.loads((PROJECT_ROOT / "assets/resource/pipeline/dungeon.json").read_text(encoding="utf-8"))
        self.assertEqual(pipeline[DUNGEON_LIST]["recognition"], "And")
        parts = pipeline[DUNGEON_LIST]["all_of"]
        self.assertIn("识别_地城标题", parts)
        self.assertIn("识别_地城单人模式", parts)

    def test_dungeon_period_label_is_not_a_maintenance_warning(self) -> None:
        pipeline = json.loads((PROJECT_ROOT / "assets/resource/pipeline/battle.json").read_text(encoding="utf-8"))
        patterns = pipeline[BATTLE_INTERRUPTION]["expected"]
        for text, blocked in (
            ("开放期间 第12弹维护前", False),
            ("开放期间第12弹维护前", False),
            ("開放期間 第13彈維護前", False),
            ("维护", True),
            ("系統維護中", True),
            ("维护前请退出游戏", True),
            ("开放期间第12弹维护前 系统维护中", True),
            ("开放期间第12弹维护前\n网络连接失败", True),
        ):
            with self.subTest(text=text):
                self.assertEqual(any(re.search(pattern, text) for pattern in patterns), blocked)

    def test_failed_conflict_recognition_cannot_authorize_challenge(self):
        self.backend.capture_frame.side_effect = ["selected", "deck", "battle"]
        self.backend.probe.side_effect = lambda *_: None
        with self.assertRaisesRegex(SolutionError, "未能排除"):
            self.runner.play_one()
        self.backend.tap.assert_not_called()
        self.battle.run.assert_not_called()

    def test_first_entry_confirms_dungeon_stage_and_uses_observed_deck_button(self) -> None:
        self.backend.capture_frame.side_effect = ["list", "selected", "deck", "mulligan"]
        self.runner.play_one()
        self.assertEqual(self.backend.tap.call_args_list, [call(640, 400), call(930, 530), call(766, 629)])
        self.battle.run.assert_called_once()

    def test_home_navigation_is_only_for_cold_start_and_does_not_authorize_a_challenge(self):
        with patch("runtime.dungeon_runner.open_solo_list", return_value=True) as navigate:
            self.backend.capture_frame.side_effect = ["home", "paid"]
            with self.assertRaisesRegex(SolutionError, "消费"):
                self.runner.play_one()
            self.backend.capture_frame.side_effect = ["home"]
            with self.assertRaises(SolutionError):
                self.runner._enter_or_resume_battle(replay=True)
            navigate.assert_called_once_with(self.backend, "home", DUNGEON_LIST)
        self.backend.tap.assert_not_called()
        self.battle.run.assert_not_called()

    def test_home_navigation_hands_off_to_regular_stage_and_deck_checks(self):
        self.backend.capture_frame.side_effect = ["home", "list", "selected", "deck", "mulligan"]
        with patch("runtime.dungeon_runner.open_solo_list", return_value=True) as navigate:
            self.runner.play_one()
            navigate.assert_called_once_with(self.backend, "home", DUNGEON_LIST)
        self.assertEqual(self.backend.tap.call_args_list, [call(640, 400), call(930, 530), call(766, 629)])
        self.battle.run.assert_called_once()

    def test_replay_without_return_button_stops_even_after_a_win(self) -> None:
        self.backend.capture_frame.side_effect = ["list", "selected", "deck", "battle", "replay", "battle"]
        self.battle.run.return_value = BattleOutcome.VICTORY
        with patch("runtime.dungeon_runner.emit_event"), self.assertRaises(SolutionError):
            self.runner.run()
        self.assertNotIn(call(1110, 465), self.backend.tap.call_args_list)
        self.battle.run.assert_called_once()

    def test_retries_replay_until_battle_really_starts(self) -> None:
        self.backend.capture_frame.side_effect = ["settlement", "settlement", "battle"]

        self.runner._enter_or_resume_battle(replay=True)

        self.assertEqual(self.backend.tap.call_count, 2)
        self.backend.tap.assert_called_with(1110, 465)
        self.backend.tap_recognition.assert_not_called()

    def test_replay_is_bounded_when_settlement_never_leaves(self) -> None:
        self.backend.capture_frame.return_value = "settlement"

        with self.assertRaisesRegex(SolutionError, "点击再战 3 次后仍停留"):
            self.runner._enter_or_resume_battle(replay=True)

        self.assertEqual(self.backend.tap.call_count, 3)

    def test_failed_replay_click_stops(self) -> None:
        self.backend.capture_frame.return_value = "settlement"
        self.backend.tap.return_value = False

        with self.assertRaisesRegex(SolutionError, "点击再战失败"):
            self.runner._enter_or_resume_battle(replay=True)

        self.backend.tap.assert_called_once()

    def test_loading_frame_does_not_trigger_blind_replay_click(self) -> None:
        self.backend.capture_frame.side_effect = [None, "loading", "battle"]

        with self.assertRaises(SolutionError):
            self.runner._enter_or_resume_battle(replay=True)

        self.backend.tap.assert_not_called()

    def test_two_victories_count_once_each_despite_replay_retry(self) -> None:
        self.backend.capture_frame.side_effect = ["list", "selected", "deck", "battle",
                                                  "settlement", "settlement", "battle"]
        self.battle.run.return_value = BattleOutcome.VICTORY

        with patch("runtime.dungeon_runner.emit_event"):
            self.runner.run()

        self.assertEqual(self.runner.session.victories, 2)
        self.assertEqual(self.battle.run.call_count, 2)
        self.assertEqual(self.battle.reset_tracker.call_count, 2)
        self.assertEqual(self.backend.tap.call_args_list.count(call(1110, 465)), 2)
        self.backend.tap_recognition.assert_called_once_with(DUNGEON_RETURN, 15_000)


if __name__ == "__main__":
    unittest.main()
