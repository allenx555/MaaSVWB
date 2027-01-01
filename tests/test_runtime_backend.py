from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np
from maa.define import OCRResult, Rect


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "agent"))

from runtime.backend import MaaBackend  # noqa: E402
from pipeline_nodes import BATTLE_INTERRUPTION, BATTLE_OPPONENT_TURN  # noqa: E402
from routine import Platform  # noqa: E402
from solution_engine.layout import BoardLayout  # noqa: E402


class RuntimeBackendTests(unittest.TestCase):
    def backend(self) -> MaaBackend:
        return MaaBackend(MagicMock(), BoardLayout.load(
            PROJECT_ROOT / "assets/resource/layouts/default.json",
        ))

    def test_cn_interruption_check_masks_only_the_ocr_corner(self):
        image = np.full((720, 1280, 3), 255, dtype=np.uint8)
        for platform in (Platform.ANDROID, Platform.WINDOWS):
            with self.subTest(platform=platform), patch("runtime.backend.current_platform", return_value=platform):
                backend = self.backend()
                with patch.object(backend.context, "run_recognition") as recognize:
                    backend.recognize(BATTLE_INTERRUPTION, frame=image)
                recognize.assert_called_once()
                frame = recognize.call_args.args[1]
                expected = image.copy()
                if platform == Platform.ANDROID:
                    expected[697:, :155] = 0
                else:
                    expected[:10, 1192:] = 0
                np.testing.assert_array_equal(frame, expected)
                self.assertTrue((image == 255).all())

    def test_turn_candidates_keep_opponent_threshold_and_fallback_on_roi_change(self):
        backend = self.backend()
        frame = object()
        player = {"expected": ["结束"], "index": 0, "threshold": .25, "roi": [1, 2, 3, 4]}
        opponent = {**player, "expected": ["^对手$"], "threshold": .8}
        candidate = OCRResult(Rect(), .79, "对手")
        detail = SimpleNamespace(hit=False, all_results=[candidate])
        with (patch.object(backend.context, "get_node_data", side_effect=lambda node: {
                "recognition": {"type": "OCR", "param": opponent if node == BATTLE_OPPONENT_TURN else player}}),
              patch.object(backend, "recognize", return_value=detail) as recognize):
            self.assertIsNone(backend.read_turn(frame))
            candidate.score = .95
            self.assertEqual(backend.read_turn(frame), BATTLE_OPPONENT_TURN)
            self.assertEqual(recognize.call_count, 2)
            opponent["roi"] = [5, 6, 7, 8]
            self.assertIsNone(backend.read_turn(frame))
            self.assertEqual(recognize.call_count, 4)
            self.assertEqual(recognize.call_args.args[0], BATTLE_OPPONENT_TURN)

    def test_wait_gone_requires_a_completed_miss_on_a_fresh_frame(self) -> None:
        backend = self.backend()
        frames = [None, object(), object(), object()]
        with (
            patch.object(backend, "is_stopping", return_value=False),
            patch.object(backend, "capture_frame", side_effect=frames),
            patch.object(backend.context, "run_recognition", side_effect=[
                None, SimpleNamespace(hit=True), SimpleNamespace(hit=False),
            ]) as recognition,
            patch("runtime.backend.time.sleep"),
        ):
            self.assertTrue(backend.wait_recognition_gone("overlay", 500, 0))
        self.assertEqual([item.args[1] for item in recognition.call_args_list], frames[1:])

    def test_wait_gone_cancels_during_recognition_or_retry_delay(self) -> None:
        backend = self.backend()
        for detail in (SimpleNamespace(hit=False), None):
            with (
                self.subTest(detail=detail),
                patch.object(backend, "capture_frame", return_value=object()),
                patch.object(backend.context, "run_recognition", return_value=detail) as recognize,
                patch("runtime.backend.time.sleep") as sleep,
                patch.object(backend, "is_stopping", side_effect=lambda: (
                    sleep.called if detail is None else recognize.called
                )),
            ):
                self.assertFalse(backend.wait_recognition_gone("overlay", 5_000, 3_000))
                recognize.assert_called_once()
                if detail is None:
                    sleep.assert_called_once()
                    self.assertLessEqual(sleep.call_args.args[0], 0.1)
                else:
                    sleep.assert_not_called()

    def test_attack_digits_use_same_frame_and_separate_blue_stat_rois(self) -> None:
        backend = self.backend()
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        for x in (440, 760):
            frame[425:470, x - 8:x + 8] = [200, 40, 30]
        recognition = MagicMock(side_effect=[
            SimpleNamespace(hit=True, all_results=[SimpleNamespace(text="5")]),
            SimpleNamespace(hit=True, all_results=[SimpleNamespace(text="0")]),
        ])
        with patch.object(backend.context, "run_recognition", recognition), patch.object(backend, "capture_frame") as capture:
            self.assertEqual(backend.read_follower_attacks(2, frame=frame), (5, 0))
        capture.assert_not_called()
        calls = recognition.call_args_list
        self.assertIs(calls[0].args[1], frame)
        for call, x in zip(calls, (440, 760)):
            roi = call.args[2]["识别_基础战斗随从攻击力"]["roi"]
            self.assertLessEqual(roi[0], x)
            self.assertGreater(roi[0] + roi[2], x)
            self.assertLess(roi[2], 60)

    def test_attack_ocr_missing_or_ambiguous_digits_remain_unknown(self) -> None:
        backend = self.backend()
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        results = (
            SimpleNamespace(hit=False, all_results=[]),
            SimpleNamespace(hit=True, all_results=[SimpleNamespace(text="3"), SimpleNamespace(text="4")]),
            SimpleNamespace(hit=True, all_results=[SimpleNamespace(text="-1")]),
        )
        for detail in results:
            with self.subTest(detail=detail), patch.object(backend, "_follower_stat_peaks", return_value=(440,)), patch.object(backend, "recognize", return_value=detail):
                self.assertEqual(backend.read_follower_attacks(1, frame=frame), (None,))

    def test_attack_ocr_reads_only_requested_indexes_and_preserves_positions(self) -> None:
        backend = self.backend()
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        with (
            patch.object(backend, "_follower_stat_peaks", return_value=(300, 500, 700)),
            patch.object(backend, "recognize", return_value=SimpleNamespace(
                hit=True, all_results=[SimpleNamespace(text="4")],
            )) as recognize,
        ):
            self.assertEqual(backend.read_follower_attacks(3, frame=frame, indexes=(2,)), (None, 4, None))
            recognize.assert_called_once()
            recognize.reset_mock()
            self.assertEqual(backend.read_follower_attacks(3, frame=frame, indexes=()), (None, None, None))
            recognize.assert_not_called()

    def test_board_attack_observation_is_opt_in_and_reuses_the_count_frame(self) -> None:
        backend = self.backend()
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        with (
            patch.object(backend, "capture_frame", return_value=frame) as capture,
            patch.object(backend, "_follower_stat_peaks", side_effect=[(300, 500), (500,)] * 2),
            patch.object(backend, "read_ward_indexes", return_value=()),
            patch.object(backend, "read_follower_attacks", return_value=(1, 4)) as attacks,
        ):
            board = backend.observe_board_state()
            assert board is not None
            self.assertEqual(board.ally_attacks, ())
            attacks.assert_not_called()
            board = backend.observe_board_state(include_attacks=True)
            assert board is not None
            self.assertEqual(board.ally_attacks, (1, 4))
            attacks.assert_called_once_with(2, frame=frame, indexes=None, peaks=(300, 500))
            self.assertEqual(capture.call_count, 2)

    def test_ward_skips_face_damage_ocr_but_allows_attack_sorting(self) -> None:
        backend = self.backend()
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        with (
            patch.object(backend, "_follower_stat_peaks", side_effect=[(300, 500), (500,)] * 2),
            patch.object(backend, "read_ward_indexes", return_value=(1,)),
            patch.object(backend, "read_follower_attacks", return_value=(1, 4)) as attacks,
        ):
            board = backend.observe_board_state(frame=frame, include_attacks=True, face_only=True)
            assert board is not None
            self.assertEqual(board.enemy_ward_indexes, (1,))
            attacks.assert_not_called()
            backend.observe_board_state(frame=frame, include_attacks=True)
            attacks.assert_called_once_with(2, frame=frame, indexes=None, peaks=(300, 500))

    def test_energy_text_with_visible_separator(self) -> None:
        self.assertEqual(MaaBackend._parse_energy_text("2/3"), (2, 3))
        self.assertEqual(MaaBackend._parse_energy_text("10|10"), (10, 10))
        self.assertEqual(MaaBackend._parse_energy_text("能量点6+1 /6"), (7, 6))
        self.assertEqual(MaaBackend._parse_energy_text("0+1 /2"), (1, 2))
        self.assertEqual(MaaBackend._parse_energy_text("2+1 /3"), (3, 3))
        self.assertIsNone(MaaBackend._parse_energy_text("+1 /6"))
        self.assertIsNone(MaaBackend._parse_energy_text("6+1/5"))

    def test_health_requires_two_complete_matching_samples_and_uses_hand_geometry(self) -> None:
        backend = self.backend()
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        for expanded, expected_y in ((False, 545), (True, 500)):
            recognition = MagicMock(side_effect=[
                SimpleNamespace(hit=True, all_results=[SimpleNamespace(text=value)])
                for value in ("20", "3", "20", "3")
            ])
            with (
                patch.object(backend, "capture_frame", return_value=frame),
                patch.object(backend.context, "run_recognition", recognition),
                patch("runtime.backend.time.sleep"),
            ):
                health = backend.read_leader_health(hand_expanded=expanded)
            assert health is not None
            self.assertEqual((health.ally, health.enemy), (20, 3))
            roi = recognition.call_args_list[0].args[2]["识别_基础战斗主战者生命值"]["roi"]
            self.assertEqual(roi[1], expected_y)
            self.assertTrue(all(call.args[1] is frame for call in recognition.call_args_list))

    def test_health_rejects_changed_missing_and_malformed_observations(self) -> None:
        backend = self.backend()
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        for samples in (("20", "3", "20", "4"), ("0",), ("3/3",), ("100",), ("-2",)):
            with (
                self.subTest(samples=samples),
                patch.object(backend, "capture_frame", return_value=frame),
                patch.object(backend, "recognize", side_effect=[
                    SimpleNamespace(hit=True, all_results=[SimpleNamespace(text=value)]) for value in samples
                ]),
                patch("runtime.backend.time.sleep"),
            ):
                self.assertIsNone(backend.read_leader_health())
        with patch.object(backend, "capture_frame", return_value=None):
            self.assertIsNone(backend.read_leader_health())

    def test_energy_text_with_slash_recognized_as_one(self) -> None:
        self.assertEqual(MaaBackend._parse_energy_text("313"), (3, 3))
        self.assertEqual(MaaBackend._parse_energy_text("213"), (2, 3))
        self.assertEqual(MaaBackend._parse_energy_text("10110"), (10, 10))

    def test_energy_text_without_separator(self) -> None:
        self.assertEqual(MaaBackend._parse_energy_text("33"), (3, 3))
        self.assertEqual(MaaBackend._parse_energy_text("1010"), (10, 10))
        self.assertEqual(MaaBackend._parse_energy_text("010"), (0, 10))
        self.assertIsNone(MaaBackend._parse_energy_text("0/0"))
        self.assertIsNone(MaaBackend._parse_energy_text("energy"))


if __name__ == "__main__":
    unittest.main()
