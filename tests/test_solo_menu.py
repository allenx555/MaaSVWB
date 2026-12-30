"""Replay standalone menu routes through the same OCR reader and input guards as a real run."""
from __future__ import annotations

from pathlib import Path
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import numpy as np
from maa.define import OCRResult, Rect

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))

from pipeline_nodes import DUNGEON_LIST, PUZZLE_LIST, TUTORIAL_LIST
from runtime.backend import MaaBackend
from runtime.paths import load_layout
from runtime.runner import run_solution
from runtime.solo_menu import open_solo_list
from solution_engine.models import SolutionError


def label(x: int, y: int, text: str, score: float = 1.0) -> OCRResult:
    return OCRResult(Rect(x - 10, y - 10, 20, 20), score, text)


class SoloMenuTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("runtime.solo_menu.time.sleep"))
        self.events = self.enterContext(patch("runtime.solo_menu.emit_event"))
        self.context = Mock()
        self.context.tasker.stopping = False
        self.controller = self.context.tasker.controller
        self.controller.post_click.return_value.succeeded = True
        self.before_input = Mock()
        self.backend = MaaBackend(self.context, load_layout(ROOT), before_first_input=self.before_input)
        self.labels = {
            "home": [label(144, 74, "收藏等级"), label(179, 215, "对战通行证 第19赛季"),
                     label(999, 533, "阶位对战")],
            "solo": [label(95, 52, "单人模式"), label(251, 489, "电脑对战"),
                     label(638, 489, "剧情"), label(1028, 488, "对战指南")],
            "guide": [label(147, 50, "对战指南"), label(681, 426, "对战教程"), label(959, 428, "盘面解谜")],
            "computer": [label(147, 50, "电脑對战"), label(691, 468, "练习"), label(968, 469, "地城试炼")],
        }
        self.frames = {}
        for name in [*self.labels, PUZZLE_LIST, TUTORIAL_LIST, DUNGEON_LIST, "loading"]:
            frame = np.zeros((720, 1280, 3), dtype=np.uint8)
            x = 640 if name == "home" else 270
            frame[664:690, x-22:x+22] = 255
            self.frames[name] = frame

        def recognize(node, frame, override):
            page = next(name for name, image in self.frames.items() if image is frame)
            if node == "识别_日常页面":
                words = [label(270, 681, "单人模式"), label(640, 681, "主界面"), label(886, 681, "商店")]
                return SimpleNamespace(hit=True, all_results=words + self.labels.get(page, []))
            return SimpleNamespace(hit=node == page)

        self.context.run_recognition.side_effect = recognize

    def replay(self, *pages):
        return self.enterContext(patch.object(self.backend, "capture_frame",
                                              side_effect=[self.frames[p] for p in pages]))

    def test_single_and_batch_reach_the_requested_list_before_selecting(self):
        for target, solution, button in (
            (PUZZLE_LIST, "puzzle_001", (959, 428)),
            (TUTORIAL_LIST, "tutorial_basic_battle_basics_play_card", (681, 426)),
        ):
            for batch in (False, True):
                self.controller.post_click.reset_mock()
                self.before_input.reset_mock()
                with (self.subTest(target=target, batch=batch),
                      patch.object(MaaBackend, "capture_frame", side_effect=[
                          self.frames[p] for p in ("home", "home", "home", "loading", "solo", "solo",
                                                   "guide", "guide", target)]),
                      patch("runtime.runner.PuzzleNavigator") as navigator):
                    navigator.return_value.confirm_categories.return_value = False
                    with self.assertRaisesRegex(SolutionError, "固定类别"):
                        run_solution(self.context, solution, require_list=batch, before_first_input=self.before_input)
                    navigator.return_value.confirm_categories.assert_called_once()
                    self.before_input.assert_called_once()
                    self.assertEqual(self.controller.post_click.call_args_list,
                                     [call(270, 681), call(1028, 488), call(*button)])

    def test_dungeon_uses_computer_not_guide_or_practice(self):
        self.replay("home", "solo", "solo", "computer", "computer", DUNGEON_LIST)
        self.assertTrue(open_solo_list(self.backend, self.frames["home"], DUNGEON_LIST))
        self.assertEqual(self.controller.post_click.call_args_list,
                         [call(270, 681), call(251, 489), call(968, 469)])
        self.assertEqual(self.events.call_count, 3)

    def test_ambiguous_dimmed_or_unsafe_pages_never_authorize_a_click(self):
        self.labels["home"].append(label(645, 309, "确认购买"))
        self.labels["guide"].append(label(940, 428, "盘面解密"))
        self.labels["computer"].append(label(638, 310, "消耗钥匙"))
        self.frames["solo"].fill(85)
        for page, target in (("home", PUZZLE_LIST), ("guide", PUZZLE_LIST), ("guide", DUNGEON_LIST),
                             ("computer", DUNGEON_LIST), ("solo", TUTORIAL_LIST)):
            self.assertFalse(open_solo_list(self.backend, self.frames[page], target))
        self.controller.post_click.assert_not_called()
        self.before_input.assert_not_called()

    def test_never_repeat_menu_tap_or_fall_back_to_board_if_list_is_missing(self):
        self.replay("guide", "guide")
        with (patch("runtime.runner.MaaBackend", return_value=self.backend),
              patch.object(self.backend, "wait_recognition", return_value=False) as wait,
              patch("runtime.runner.SolutionExecutor") as executor,
              self.assertRaisesRegex(SolutionError, "未确认目标列表")):
            run_solution(self.context, "tutorial_basic_battle_basics_play_card")
        wait.assert_called_once_with(TUTORIAL_LIST, 15_000, 300)
        executor.assert_not_called()
        self.controller.post_click.assert_called_once_with(681, 426)

    def test_stop_between_observations_prevents_input(self):
        def stop():
            self.context.tasker.stopping = True
            return self.frames["home"]

        self.enterContext(patch.object(self.backend, "capture_frame", side_effect=stop))
        with self.assertRaisesRegex(SolutionError, "停止"):
            open_solo_list(self.backend, self.frames["home"], DUNGEON_LIST)
        self.controller.post_click.assert_not_called()

    def test_stalled_or_wrong_menu_cannot_repeat_or_redirect_a_click(self):
        clock = [0.0]

        def tick(_):
            clock[0] += 2

        self.replay("home", "home", "computer", "computer", "home", "home", "home")
        with (patch("runtime.solo_menu.time.sleep", side_effect=tick),
              patch("runtime.solo_menu.time.monotonic", side_effect=lambda: clock[0]),
              self.assertRaisesRegex(SolutionError, "对战指南")):
            open_solo_list(self.backend, self.frames["home"], PUZZLE_LIST)
        self.controller.post_click.assert_called_once_with(270, 681)

    def test_reset_resume_and_later_batch_items_never_navigate_from_home(self):
        self.replay("home", "home", "home")
        with patch("runtime.runner.MaaBackend", return_value=self.backend):
            with self.assertRaises(SolutionError):
                run_solution(self.context, "puzzle_001", reset_before_execute=True)
            with self.assertRaises(SolutionError):
                run_solution(self.context, "puzzle_001", start_step=2)
            with self.assertRaises(SolutionError):
                run_solution(self.context, "puzzle_001", require_list=True, allow_menu=False)
        self.controller.post_click.assert_not_called()
