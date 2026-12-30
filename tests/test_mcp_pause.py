"""Read-only pause checks, with synthetic frames and no controller connection."""
from __future__ import annotations

import sys
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.maasvwb_mcp import content, observation
from pipeline_nodes import BATTLE_MULLIGAN, BATTLE_OPPONENT_TURN, BATTLE_PLAYER_TURN, TUTORIAL_MULLIGAN_READY
from runtime.backend import MaaBackend
from runtime.paths import load_layout
from runtime.runner import run_solution


class PuzzlePauseTests(unittest.TestCase):
    def setUp(self):
        self.backend = Mock(spec=MaaBackend)
        self.backend.layout = load_layout(ROOT)
        self.backend.verify.return_value = True
        self.solution = content.validated("puzzle_001")
        self.backend.recognize.return_value = SimpleNamespace(
            hit=True, best_result=SimpleNamespace(text=self.solution.name), filtered_results=[])
        self.backend.read_hand_count.return_value = 2
        self.backend.read_turn.return_value = BATTLE_PLAYER_TURN
        self.backend.read_energy_points.return_value = (2, 2)
        self.backend.read_follower_count.side_effect = lambda side, frame: 2 if side == "ally" else 1
        self.paused = np.zeros((720, 1280, 3), dtype=np.uint8)
        self.current = self.paused.copy()
        self.baseline = observation.PauseBoard.read(self.backend, self.paused)

    def check(self, manual=None, index=3):
        observation.require_current(self.backend, self.solution, self.paused, self.current,
                                    baseline=self.baseline, next_step=index, manual=manual)

    def test_same_pixels_with_changed_or_lost_readings_block_input(self):
        for field, changed in (
            ("read_hand_count", 1), ("read_hand_count", None),
            ("read_energy_points", (1, 2)), ("read_energy_points", None),
            ("read_turn", BATTLE_OPPONENT_TURN),
            ("read_follower_count", 1), ("read_follower_count", 2), ("read_follower_count", None),
        ):
            with self.subTest(field=field, changed=changed), patch.object(self.backend, field, return_value=changed):
                with self.assertRaisesRegex(ValueError, "随从数量变化"):
                    self.check()
                with self.assertRaisesRegex(ValueError, "随从数量变化"):
                    self.check(self.solution.steps[2])

    def test_only_the_anchor_and_current_frames_are_read(self):
        self.current += 2  # Harmless small changes must not prevent a resume.
        self.check()
        for reader in (self.backend.read_hand_count, self.backend.read_energy_points):
            self.assertIs(reader.call_args_list[0].kwargs["frame"], self.paused)
            self.assertIs(reader.call_args_list[1].kwargs["frame"], self.current)
        self.backend.capture_frame.assert_not_called()

    def test_local_change_in_hand_is_not_diluted_by_the_rest_of_the_frame(self):
        self.current[560:688, 600:728] = 255
        self.assertEqual(observation.difference(self.paused, self.current), 4.533)
        with self.assertRaisesRegex(ValueError, "局部画面变化"):
            self.check(index=1)

    def test_stable_but_wrong_or_unknown_counts_cannot_authorize_a_step(self):
        with self.assertRaisesRegex(ValueError, "手牌数"):
            self.check(index=2)
        self.backend.read_hand_count.return_value = None
        self.backend.read_follower_count.side_effect = None
        self.backend.read_follower_count.return_value = None
        self.baseline = observation.PauseBoard.read(self.backend, self.paused)
        with self.assertRaisesRegex(ValueError, "手牌数"):
            self.check(self.solution.steps[0])
        with self.assertRaisesRegex(ValueError, "随从"):
            self.check()
        with self.assertRaisesRegex(ValueError, "随从"):
            self.check(dict(action="select_target", target={"type": "enemy_follower", "index": 1}))

    def test_mixed_amulet_slots_require_a_badge_at_the_attacker_position(self):
        reader = MaaBackend(Mock(), self.backend.layout)
        self.backend.read_follower_count.side_effect = reader.read_follower_count
        self.backend._follower_stat_peaks.side_effect = reader._follower_stat_peaks

        def place_badges(ally_x):
            # Use the real BGR stat detector for both the enemy and the single visible ally.
            self.paused.fill(0)
            self.paused[250:295, 586:602] = [200, 40, 30]
            self.paused[425:470, ally_x-54:ally_x-38] = [200, 40, 30]
            self.current = self.paused.copy()
            self.baseline = observation.PauseBoard.read(self.backend, self.paused)
            self.assertEqual((self.baseline.ally, self.baseline.enemy), (1, 1))

        place_badges(640)
        with self.assertRaisesRegex(ValueError, "随从位置"):
            self.check()
        place_badges(550)
        self.check()

    def test_even_a_stable_opponent_turn_blocks_an_attack(self):
        self.backend.read_turn.return_value = BATTLE_OPPONENT_TURN
        self.baseline = observation.PauseBoard.read(self.backend, self.paused)
        with self.assertRaisesRegex(ValueError, "对方回合"):
            self.check()


class TutorialPauseTests(unittest.TestCase):
    def setUp(self):
        self.backend = Mock(spec=MaaBackend)
        self.backend.layout = load_layout(ROOT)
        self.backend.probe.return_value = False
        self.backend.verify.return_value = True
        self.solution = content.validated("tutorial_basic_battle_basics_play_card")
        self.paused = np.zeros((720, 1280, 3), dtype=np.uint8)
        self.current = self.paused.copy()
        self.baseline = observation.PauseBoard.read(self.backend, self.paused)

    def manual(self, index=1):
        observation.require_current(self.backend, self.solution, self.paused, self.current,
                                    baseline=self.baseline, next_step=index,
                                    manual=dict(action="select_target", target={"type": "enemy_leader"}))

    def test_debugger_preserves_prompt_flags_and_step_boundaries(self):
        first = self.solution.steps[0]
        second = dict(self.solution.steps[1], advance_prompt=True)
        lesson = replace(self.solution, navigation=None, steps=(first, second))
        self.backend.read_hand_count.return_value = 1
        self.backend.tutorial_card_pending.return_value = False
        self.backend.wait_recognition.return_value = False
        boundary = Mock()

        def ready(backend, solution, executor):
            executor.step_boundary = boundary

        with (patch("runtime.runner.validate_solution", return_value=lesson),
              patch("runtime.runner.MaaBackend", return_value=self.backend)):
            self.assertTrue(run_solution(Mock(), lesson.id, on_ready=ready))
        self.assertEqual(self.backend.wait_tutorial_prompt.call_args_list, [
            call(first["tutorial_prompt"], advance_prompt=False, play_card=True),
            call(second["tutorial_prompt"], advance_prompt=True, play_card=False),
        ])
        self.assertEqual(boundary.call_args_list, [
            call(1, False), call(1, True), call(2, False), call(2, True),
        ])

    def test_only_matching_stable_instruction_authorizes_manual_input(self):
        with (patch.object(observation.tutorial, "panel", return_value=(640, 227, False)),
              patch.object(observation.tutorial, "_text") as read):
            read.side_effect = ["尝试拖动卡牌", "尝试拖动卡牌"]
            self.manual()
            self.assertIs(read.call_args_list[0].args[1], self.paused)
            self.assertIs(read.call_args_list[1].args[1], self.current)
            for texts in ([""], ["结束回合"], ["尝试拖动卡牌", "结束回合"], ["尝试拖动卡牌", "请尝试拖动卡牌"]):
                read.side_effect = texts
                with self.subTest(texts=texts), self.assertRaisesRegex(ValueError, "教学指引"):
                    self.manual()
            read.side_effect = ["结束回合", "结束回合"]
            self.manual(2)
        self.backend.wait_tutorial_prompt.assert_not_called()
        self.backend.tap.assert_not_called()

    def test_generic_leader_dialogue_and_unknown_ocr_are_not_instructions(self):
        for panel in (None, (640, 227, True)):
            with patch.object(observation.tutorial, "panel", return_value=panel), self.assertRaises(ValueError):
                self.manual()
        self.backend.probe.return_value = None
        with self.assertRaisesRegex(ValueError, "拒绝手动输入"):
            self.manual()

    def test_mulligan_confirmation_is_only_for_the_scripted_transition(self):
        self.solution = content.validated("tutorial_basic_battle_basics_mulligan")
        self.backend.verify.side_effect = lambda node, frame: node in (BATTLE_MULLIGAN, TUTORIAL_MULLIGAN_READY)
        observation.require_current(self.backend, self.solution, self.paused, self.current,
                                    baseline=self.baseline, next_step=2)
        with self.assertRaises(ValueError):
            self.manual(2)
        self.backend.verify.side_effect = lambda node, frame: node == BATTLE_MULLIGAN
        with self.assertRaisesRegex(ValueError, "决定按钮"):
            observation.require_current(self.backend, self.solution, self.paused, self.current,
                                        baseline=self.baseline, next_step=2)
