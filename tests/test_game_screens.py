"""Original game pixels, confined to the ROIs listed in fixtures/screens/README.md."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from maa.controller import CustomController
from maa.custom_action import CustomAction
from maa.define import OCRResult
from maa.toolkit import Toolkit
from PIL import Image

SOURCE = Path(__file__).resolve().parents[1]
SCREENS = SOURCE / "tests/fixtures/screens"
ROOT = Path(os.environ.get("MAASVWB_TEST_BUNDLE", SOURCE))
sys.path.insert(0, str(SOURCE / "agent"))

from battle_engine.observer import recognition_results_to_hand_texts
from battle_engine.policy import BattlePolicy
from battle_engine.repository import BattleProfileRepository, CardCatalogRepository
from pipeline_nodes import (
    BATTLE_DEFEAT, BATTLE_OPPONENT_TURN, BATTLE_PLAYER_TURN, BATTLE_VICTORY, DUNGEON_REPLAY, DUNGEON_RETURN,
    HAND_SELECTION_ENABLED, PUZZLE_NAME, PUZZLE_OPERABLE, PUZZLE_REWARD, TUTORIAL_MULLIGAN_READY,
)
from runtime.backend import MaaBackend
from runtime.hand_observer import CostHandObserver, HandObserver, hand_is_expanded
from runtime.paths import find_resource_root, load_layout
from runtime.puzzle_identity import PuzzleIdentity
from runtime.session import bind_tasker
from runtime.windows_ready import words_on_screen
from runtime.tracker_runner import TrackerRunner
from solution_engine.models import SolutionError
from solution_engine.repository import SolutionRepository
from test_deck_tracker import _make_catalog


def screen(name: str) -> np.ndarray:
    with Image.open(SCREENS / f"{name}.png") as image:
        return np.asarray(image.convert("RGB"))[:, :, ::-1].copy()


class ReadOnlyController(CustomController):
    inputs = 0
    frame_name = "fight3"

    def connect(self):
        return True

    def request_uuid(self):
        return "offline"

    def screencap(self):
        return screen(self.frame_name)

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

    def run_probe(self, check):
        model = find_resource_root(ROOT) / "model/ocr"
        if not all((model / name).is_file() for name in ("det.onnx", "rec.onnx", "keys.txt")):
            if os.environ.get("MAASVWB_REQUIRE_OCR") == "1":
                self.fail("CI requires the pinned OCR model. Run tools/setup_ocr.py first.")
            self.skipTest("需本地 Maa OCR 模型")

        class Probe(CustomAction):
            completed = False
            failure: Exception | None = None

            def run(self, context, argv):
                # Propagate assertions across Maa's native callback boundary.
                try:
                    check(MaaBackend(context, load_layout(ROOT)), controller)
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
            bound = bind_tasker(ROOT, controller)
            # Exercise Windows' read-only startup -> action handoff on the same native session.
            self.assertTrue(words_on_screen(bound.tasker, screen("fight3")))
            tasker = bound.register({"ExecuteSolution": probe})
            self.assertIs(tasker, bound.tasker)
            job = tasker.post_task("执行解法").wait()
            self.assertEqual(controller.inputs, 0)
            if probe.failure:
                raise probe.failure
            self.assertTrue(probe.completed)
            self.assertTrue(job.succeeded)

    def test_turn_sequence_requires_consecutive_frames(self):
        # Non-adjacent original ROIs, synthetic order at the observer's 500 ms cadence.
        # None simulates a failed capture at the tick boundary, never a cached image.
        sequence = [
            ("fight3", "waiting", 1), ("fight3", "playing", 1),
            ("fight6", "playing", 1), (None, "playing", 1),
            ("fight6", "playing", 1), ("fight3", "playing", 1),
            ("fight6", "playing", 1), ("fight6", "opponent", 1),
            ("fight3", "opponent", 1), ("fight3", "playing", 2),
            ("fight3", "playing", 2),
        ]

        def replay(backend: MaaBackend, controller: ReadOnlyController):
            # A synthetic deck satisfies the parser. Only phase and turn are under test.
            runner = TrackerRunner(backend, _make_catalog(("alpha", "aaa")), "2.5." + ".".join(["aaa"] * 40))
            with patch("runtime.tracker_session.emit_deck_update"):
                for i, (name, phase, turn) in enumerate(sequence):
                    frame = None
                    if name is not None:
                        controller.frame_name = name
                        frame = backend.capture_frame()
                        self.assertIsNotNone(frame)
                    runner.tick(frame)
                    self.assertEqual((runner.phase, runner.session.turn), (phase, turn),
                                     f"frame {i + 1} at {i * 500}ms: {name}")

        self.run_probe(replay)

    def test_maa_recognition_on_original_regions(self):
        self.run_probe(lambda backend, _: self.check_regions(backend))

    def test_bright_leader_portrait_cannot_enable_material_confirmation(self):
        # The uncovered leader portrait can satisfy the entire blue color check.
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        frame[618:649, 546:730] = (220, 165, 50)
        self.run_probe(lambda backend, _: self.assertIs(backend.probe(HAND_SELECTION_ENABLED, frame), False))

    def test_end_turn_button_cannot_confirm_a_mulligan(self):
        # The end-turn button alone exceeds the mulligan color threshold.
        self.run_probe(lambda backend, _: self.assertIs(backend.probe(TUTORIAL_MULLIGAN_READY, screen("fight3")), False))

    def check_regions(self, backend: MaaBackend):
        mine, theirs = screen("fight3"), screen("fight6")
        for frame, own in ((mine, True), (theirs, False)):
            self.assertIs(backend.probe(BATTLE_PLAYER_TURN, frame), own)
            self.assertIs(backend.probe(BATTLE_OPPONENT_TURN, frame), not own)
            with patch.object(backend, "recognize", wraps=backend.recognize) as recognize:
                self.assertEqual(backend.read_turn(frame), BATTLE_PLAYER_TURN if own else BATTLE_OPPONENT_TURN)
                recognize.assert_called_once_with(BATTLE_PLAYER_TURN, frame=frame)
        self.assertEqual(backend.read_energy_points(frame=mine), (1, 1))
        self.assertEqual(backend.read_energy_points(frame=theirs), (2, 4))
        observer = HandObserver(backend, CardCatalogRepository.for_project(ROOT).load())
        cards = observer.battle_cards(mine, energy=1)
        self.assertEqual(backend.read_hand_count(frame=mine), 5)
        self.assertEqual([observer.card_cost(mine, c) for c in cards or ()], [4, 3, 2, 3, 4])
        profile = BattleProfileRepository.for_project(ROOT, observer.catalog).load("default_midrange")
        policy = BattlePolicy(profile, observer.catalog)
        by_cost = CostHandObserver(backend, policy.catalog)
        with patch.object(by_cost, "read_titles", return_value=None):
            slots = by_cost.battle_cards(mine, 3)
        self.assertEqual([c.card.observed_cost for c in slots or ()], [4, 3, 2, 3, 4])
        slots = by_cost.battle_cards(mine, 3)
        self.assertEqual([c.card.card_id for c in slots or ()],
                         ["10001130", "10002110", "10551310", "11152310", "10001130"])

        # The crops preserve these buttons, not the central error/result text.
        result = screen("settle")
        self.assertTrue(backend.probe(DUNGEON_RETURN, result))
        self.assertTrue(backend.probe(DUNGEON_REPLAY, result))

        # Original ROI samples only. Do not infer that the rest of a screen was clear.
        with np.load(SCREENS / "settlement.npz", allow_pickle=False) as samples:
            for name, x, y in (("victory", 360, 225), ("dialogue", 365, 372), ("zero", 997, 166)):
                roi = samples[name]
                frame = np.zeros((720, 1280, 3), dtype=np.uint8)
                frame[y:y+roi.shape[0], x:x+roi.shape[1]] = roi
                detail = backend.recognize(BATTLE_VICTORY, frame=frame)
                if detail is None:
                    self.fail(f"OCR did not run for {name}")
                self.assertIs(detail.hit, name == "victory", name)
                self.assertTrue(any(("银币" if name == "zero" else "胜利") in hit.text
                                    for hit in detail.all_results if isinstance(hit, OCRResult)), name)
                self.assertIs(backend.probe(BATTLE_DEFEAT, frame), False, name)
                self.assertIs(backend.probe("识别_记牌器通用结算", frame), name == "victory", name)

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
