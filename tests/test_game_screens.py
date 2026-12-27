"""Original game pixels, confined to the ROIs listed in fixtures/screens/README.md."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from maa.controller import CustomController
from maa.custom_action import CustomAction
from maa.toolkit import Toolkit
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
SCREENS = ROOT / "tests/fixtures/screens"
sys.path.insert(0, str(ROOT / "agent"))

from battle_engine.observer import recognition_results_to_hand_texts
from battle_engine.repository import CardCatalogRepository
from pipeline_nodes import (
    BATTLE_OPPONENT_TURN, BATTLE_PLAYER_TURN, DUNGEON_REPLAY, DUNGEON_RETURN,
    PUZZLE_NAME, PUZZLE_OPERABLE, PUZZLE_REWARD,
)
from runtime.backend import MaaBackend
from runtime.hand_observer import HandObserver, hand_is_expanded
from runtime.paths import load_layout
from runtime.puzzle_identity import PuzzleIdentity
from runtime.session import create_tasker
from solution_engine.models import SolutionError
from solution_engine.repository import SolutionRepository


def screen(name: str) -> np.ndarray:
    with Image.open(SCREENS / f"{name}.png") as image:
        return np.asarray(image.convert("RGB"))[:, :, ::-1].copy()


class ReadOnlyController(CustomController):
    inputs = 0

    def connect(self):
        return True

    def request_uuid(self):
        return "offline"

    def screencap(self):
        return screen("fight3")

    def reject(self, *args, **kwargs):
        self.inputs += 1
        return False

    start_app = stop_app = click = swipe = touch_down = touch_move = touch_up = reject
    click_key = input_text = key_down = key_up = scroll = relative_move = reject


class GameScreenTests(unittest.TestCase):
    def test_health_in_the_folded_hand_region_is_not_a_card_name(self):
        for name, expected in (("fight3", True), ("bishop", False)):
            with self.subTest(name=name):
                results = json.loads((SCREENS / f"{name}.json").read_text(encoding="utf-8"))
                texts = recognition_results_to_hand_texts(SimpleNamespace(**item) for item in results)
                self.assertIs(hand_is_expanded(texts), expected)

    @unittest.skipUnless((ROOT / "assets/resource/model/ocr/det.onnx").is_file(), "需本地 Maa OCR 模型")
    def test_maa_recognition_on_original_regions(self):
        check = self.check_regions

        class Probe(CustomAction):
            completed = False
            failure: Exception | None = None

            def run(self, context, argv):
                # Propagate assertions across Maa's native callback boundary.
                try:
                    check(MaaBackend(context, load_layout(ROOT)))
                except Exception as error:
                    self.failure = error
                    return False
                self.completed = True
                return True

        with tempfile.TemporaryDirectory() as work:
            self.assertTrue(Toolkit.init_option(work, {"logging": False}))
            controller = ReadOnlyController()
            self.assertTrue(controller.post_connection().wait().succeeded)
            probe = Probe()
            tasker = create_tasker(ROOT, controller, probe)
            job = tasker.post_task("执行解法").wait()
            self.assertEqual(controller.inputs, 0)
            if probe.failure:
                raise probe.failure
            self.assertTrue(probe.completed)
            self.assertTrue(job.succeeded)

    def check_regions(self, backend: MaaBackend):
        mine, theirs = screen("fight3"), screen("fight6")
        for frame, own in ((mine, True), (theirs, False)):
            self.assertIs(backend.probe(BATTLE_PLAYER_TURN, frame), own)
            self.assertIs(backend.probe(BATTLE_OPPONENT_TURN, frame), not own)
        self.assertEqual(backend.read_energy_points(frame=mine), (1, 1))
        self.assertEqual(backend.read_energy_points(frame=theirs), (2, 4))
        observer = HandObserver(backend, CardCatalogRepository.for_project(ROOT).load())
        cards = observer.battle_cards(mine, energy=1)
        self.assertEqual(backend.read_hand_count(frame=mine), 5)
        self.assertEqual([observer.card_cost(mine, c) for c in cards or ()], [4, 3, 2, 3, 4])

        # The crops preserve these buttons, not the central error/result text.
        result = screen("settle")
        self.assertTrue(backend.probe(DUNGEON_RETURN, result))
        self.assertTrue(backend.probe(DUNGEON_REPLAY, result))

        board, overlay = screen("bishop"), screen("dialog")
        self.assertEqual(observer.battle_cards(board, energy=1), ())
        for frame, dialog in ((board, False), (overlay, True)):
            self.assertTrue(backend.probe(PUZZLE_OPERABLE, frame))
            # The title and reset button remain readable behind the tutorial.
            dialog_text = {PUZZLE_NAME: {"roi": [500, 232, 430, 78], "expected": "使用方法"}}
            detail = backend.recognize(PUZZLE_NAME, dialog_text, frame=frame)
            self.assertIs(None if detail is None else detail.hit, dialog)
        self.assertIs(backend.probe(PUZZLE_REWARD, overlay), False)
        self.assertTrue(backend.probe(PUZZLE_REWARD, screen("reward")))

        repository = SolutionRepository.for_project(ROOT)
        target = PuzzleIdentity.for_solution(repository.load("spec_amulet_bishop_2_01"))
        other = PuzzleIdentity.for_solution(repository.load("spec_amulet_bishop_1_01"))
        target.require_title(backend, board)
        other.require_title(backend, board)
        target.require_opening(backend, board)
        with self.assertRaisesRegex(SolutionError, "开场手牌数"):
            other.require_opening(backend, board)
