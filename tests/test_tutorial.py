from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "agent"), str(ROOT / "tools")]

from pipeline_nodes import BATTLE_DEFEAT, BATTLE_PLAYER_TURN, TUTORIAL_LIST
from runtime.backend import MaaBackend
from runtime.tutorial import panel, wait_prompt
from solution_engine.executor import SolutionExecutor
from solution_engine.layout import BoardLayout
from solution_engine.models import Solution, SolutionError
from solution_engine.repository import SolutionRepository
from tutorial_commands import outline


def dialogue(y: int, arrow: bool = False) -> np.ndarray:
    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    frame[y-37:y+37, 320:440] = (188, 165, 138)
    frame[[y-48, y+48], 450:960] = 180
    if arrow:
        frame[y+31:y+35, 952:960] = 255
    return frame


class TutorialCommandsTests(unittest.TestCase):
    def test_skip_setup_keep_platform_prompts_and_stop_at_free_play(self):
        rows = [[1, 7, 1, "3:11"], [2, 7, 71, "BTT_01"], [3, 7, 54, "ON", "0:1:BTT_02"],
                [4, 7, 31, "AllyHand", "99:0"], [5, 7, 8, "9:25", "Super"],
                [6, 7, 35, "1"], [7, 7, 54, "ON", "BTT_03"], [8, 7, 6, "9:25", "2:0"]]
        result = outline(rows[::-1], {"BTT_01": "开场", "BTT_02": "请<platform def=点击 pc=鼠标悬停>",
                                      "BTT_03": "自由操作"})
        self.assertEqual([s["candidate"] for s in result["steps"]],
                         ["inspect_card", "evolve", "select_choice", "wait_free_play"])
        instruction = result["steps"][0]["prompts"][-1]
        self.assertEqual((instruction["touch"], instruction["mouse"]), ("请点击", "请鼠标悬停"))
        self.assertEqual(result["steps"][1]["evolution_type"], "super")
        self.assertEqual(result["steps"][2]["choice_index"], 2)
        self.assertEqual(result["review"][-1]["command"], 8)

    def test_materials_are_not_board_targets(self):
        rows = [[1, 7, 71], [2, 7, 32, "88:17"], [3, 7, 28, "91:22"], [4, 7, 34],
                [5, 7, 28, "20:18"]]
        fusion, target = outline(rows, {})["steps"]
        self.assertEqual(fusion["materials"][0]["args"], ["91:22"])
        self.assertEqual(target["candidate"], "select_target")
        with self.assertRaises(ValueError):
            outline(rows[:3], {})
        with self.assertRaises(ValueError):
            outline(rows[1:], {})


@patch("runtime.tutorial.time.sleep")
class TutorialRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.backend = MagicMock()
        self.backend.is_stopping.return_value = False
        self.backend.layout = BoardLayout.load(ROOT / "assets/resource/layouts/default.json")
        self.backend.recognize.return_value = None
        self.backend.verify.return_value = False

    def test_only_advance_dialogue_then_wait_for_the_requested_instruction(self, _sleep):
        sheet = dialogue(633)
        self.assertIsNone(panel(np.full_like(sheet, [188, 165, 138])))
        self.backend.capture_frame.side_effect = [dialogue(360, True), sheet, sheet, sheet]
        self.backend.recognize.side_effect = [
            SimpleNamespace(all_results=[SimpleNamespace(text=t)])
            for t in ("结束回合", "请使用『随从』", "请使用『随从』")
        ]
        self.assertTrue(wait_prompt(self.backend, "使用随从"))
        self.backend.tap.assert_called_once_with(*self.backend.layout.fixed_point("puzzle_prompt_blank"))

    def test_free_play_needs_explicit_release_and_stable_player_turn(self, _sleep):
        board = np.zeros((720, 1280, 3), dtype=np.uint8)
        self.backend.capture_frame.side_effect = [board] * 6 + [dialogue(227, True)] + [board] * 5
        self.backend.verify.side_effect = lambda node, frame: node == BATTLE_PLAYER_TURN
        with patch("runtime.tutorial._text", return_value="从现在起可以自由操作"):
            self.assertTrue(wait_prompt(self.backend, "自由操作", free_play=True))
        self.backend.tap.assert_called_once()
        self.assertEqual(self.backend.capture_frame.call_count, 12)

    def test_failed_sync_blocks_the_card_drag(self, _sleep):
        solution = SolutionRepository.for_project(ROOT).load("tutorial_basic_battle_basics_play_card")
        self.backend.wait_tutorial_prompt.return_value = False
        with self.assertRaises(SolutionError):
            SolutionExecutor(self.backend, layout=self.backend.layout).execute(solution)
        self.backend.swipe.assert_not_called()
        self.backend.tap.assert_not_called()

    def test_finish_needs_list_and_rejects_loss(self, _sleep):
        board = np.zeros((720, 1280, 3), dtype=np.uint8)
        self.backend.capture_frame.return_value = board
        self.backend.verify.side_effect = lambda node, frame: node == BATTLE_DEFEAT
        with self.assertRaisesRegex(SolutionError, "战斗失败"):
            wait_prompt(self.backend, "", finish=True)
        self.backend.verify.side_effect = lambda node, frame: node == TUTORIAL_LIST
        self.assertTrue(wait_prompt(self.backend, "", finish=True))
        self.backend.tap.assert_not_called()

    def test_inspect_hand_preserves_y_and_only_clicks_on_touch(self, _sleep):
        with patch("runtime.backend.uses_pc_mouse", side_effect=[False, True]):
            MaaBackend.inspect_card(self.backend, 620, 665)
            MaaBackend.inspect_card(self.backend, 620, 665)
        self.backend.tap.assert_called_once_with(620, 665)
        self.backend._hover.assert_called_once_with((620, 665))

    def test_reject_ambiguous_tutorial_steps(self, _sleep):
        for step in (dict(action="mulligan", choice_indices=[2, 2]),
                     dict(action="inspect_card", hand_count=4, hand_index=5),
                     dict(action="play_card", tutorial_prompt=".*"),
                     dict(action="play_card", tutorial_prompt="[")):
            with self.subTest(step=step), self.assertRaises(SolutionError):
                Solution.from_dict(dict(id="bad", category="tutorial", name="错误",
                                        reference_resolution=[1280, 720], steps=[step]))
