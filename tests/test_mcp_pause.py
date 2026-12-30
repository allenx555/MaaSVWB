"""Read-only pause checks, with synthetic frames and no controller connection."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.maasvwb_mcp import content, observation
from pipeline_nodes import BATTLE_MULLIGAN, TUTORIAL_MULLIGAN_READY
from runtime.backend import MaaBackend
from runtime.paths import load_layout


class TutorialPauseTests(unittest.TestCase):
    def setUp(self):
        self.backend = Mock(spec=MaaBackend)
        self.backend.layout = load_layout(ROOT)
        self.backend.probe.return_value = False
        self.backend.verify.return_value = True
        self.solution = content.validated("tutorial_basic_battle_basics_play_card")
        self.paused = np.zeros((720, 1280, 3), dtype=np.uint8)
        self.current = self.paused.copy()

    def manual(self, index=1):
        observation.require_current(self.backend, self.solution, self.paused, self.current,
                                    next_step=index, manual=True)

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
        observation.require_current(self.backend, self.solution, self.paused, self.current, next_step=2)
        with self.assertRaises(ValueError):
            self.manual(2)
        self.backend.verify.side_effect = lambda node, frame: node == BATTLE_MULLIGAN
        with self.assertRaisesRegex(ValueError, "决定按钮"):
            observation.require_current(self.backend, self.solution, self.paused, self.current, next_step=2)
