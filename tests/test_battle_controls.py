from __future__ import annotations

import sys
import unittest
from itertools import product
from pathlib import Path
from types import SimpleNamespace
from typing import Literal
from unittest.mock import MagicMock, call, patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))

from battle_controls import BattleControls, CardInfo, Selection, controls, select_battle  # noqa: E402
from battle_engine.policy import BattlePolicy  # noqa: E402
from battle_engine.repository import BattleProfileRepository, CardCatalogRepository  # noqa: E402
from battle_engine.turn_board import Attack  # noqa: E402
from daily.screen import Word  # noqa: E402
from pipeline_nodes import (  # noqa: E402
    BATTLE_INTERRUPTION, BATTLE_PLAYER_TURN, LEFT_CARD_INFO, PUZZLE_MENU_BUTTON, RIGHT_CARD_INFO,
    TUTORIAL_LEADER_OPERABLE, TUTORIAL_MULLIGAN_READY,
)
from routine import Platform  # noqa: E402
from routine.device import Blocked, DeviceLease  # noqa: E402
from runtime.backend import MaaBackend  # noqa: E402
from runtime.battle_runner import BattleRunner, _TurnSession  # noqa: E402
from runtime.click_selection import selection_visible  # noqa: E402
from runtime.control_settings import _Settings, prepare_controls  # noqa: E402
from runtime.runner import _play_solution, run_solution  # noqa: E402
from solution_engine.layout import BoardLayout  # noqa: E402
from solution_engine.models import SolutionError  # noqa: E402
from solution_engine.repository import SolutionRepository  # noqa: E402


class BattleControlTests(unittest.TestCase):
    def setUp(self):
        self.layout = BoardLayout.load(ROOT / "assets/resource/layouts/default.json")
        self.lease = DeviceLease("offline")
        self.lease.platform = Platform.WINDOWS
        self.guard = MagicMock()
        self.lease.pointer_guard = self.guard
        job = SimpleNamespace(succeeded=True, wait=lambda: None)
        self.controller = MagicMock()
        for method in ("post_click", "post_touch_move", "post_swipe"):
            getattr(self.controller, method).return_value = job
        context = MagicMock()
        context.tasker.controller = self.controller
        context.tasker.stopping = False
        self.backend = MaaBackend(context, self.layout)

    def _runner(self, profile):
        catalog = CardCatalogRepository.for_project(ROOT).load()
        strategy = BattleProfileRepository.for_project(ROOT, catalog).load(profile)
        return BattleRunner(self.backend, self.layout, catalog, BattlePolicy(strategy, catalog))

    def test_mouse_buttons_and_gestures_are_guarded_and_scoped(self):
        expected = {
            CardInfo.HOVER: [call.post_touch_move(640, 405)],
            CardInfo.LEFT: [call.post_click(640, 405)],
            CardInfo.RIGHT: [call.post_click(640, 405, contact=1)],
            CardInfo.MIDDLE: [call.post_touch_move(640, 405), call.post_click(640, 405, contact=2)],
            CardInfo.HOLD: [call.post_swipe(640, 405, 640, 405, 350)],
        }
        for info, selection in product(CardInfo, Selection):
            with self.subTest(info=info, selection=selection), self.lease.borrow():
                self.assertIsNone(controls.get())
                controls.set(BattleControls(info, selection))
                self.controller.reset_mock()
                self.guard.reset_mock()
                self.assertTrue(self.backend.open_card_details(640, 465))
                self.assertEqual(self.controller.mock_calls, expected[info])
                self.assertEqual(self.guard.call_args.args[0], (640, 405))
                # Settings must not reinterpret a list scroll or redraw.
                self.assertTrue(self.backend.swipe(477, 517, 476, 249, 350))
                self.controller.post_swipe.assert_called_with(477, 517, 476, 249, 350)
        self.assertIsNone(controls.get())
        prepare_controls(self.backend, "puzzle")
        self.assertTrue(self.backend.open_card_details(640, 465))
        self.controller.post_click.assert_called_with(640, 465)
        self.controller.post_screencap.assert_not_called()

    def test_middle_click_does_not_press_after_failed_move_or_cancellation(self):
        with self.lease.borrow(), patch.object(self.backend, "_sleep_interruptible", return_value=False) as pause:
            controls.set(BattleControls(CardInfo.MIDDLE, Selection.BOTH))
            self.controller.post_touch_move.return_value.succeeded = False
            self.assertFalse(self.backend.open_card_details(640, 465))
            pause.assert_not_called()
            self.controller.post_touch_move.return_value.succeeded = True
            self.assertFalse(self.backend.open_card_details(640, 465))
            pause.assert_called_once()
            self.controller.post_click.assert_not_called()

    def test_bindings_require_both_rows_and_no_shortcut_conflict(self):
        reader = _Settings(self.backend)
        frame = np.zeros((1, 1, 3), dtype=np.uint8)
        rows = {(545, 52): "键盘按键设置", (468, 618): "取消", (115, 383): "显示卡牌信息窗口",
                (115, 446): "选择", (719, 257): "F", (719, 319): "E"}
        with patch.object(reader, "_line", side_effect=lambda f, r: rows[r[:2]]):
            for info, selection in product(CardInfo, Selection):
                rows[719, 383], rows[719, 446] = info.value, selection.value
                self.assertEqual(reader.bindings(frame), BattleControls(info, selection))
            rows[719, 383] = "单击右键"
            rows[719, 319] = "单击右键"
            self.assertIsNone(reader.bindings(frame))
            rows[719, 383] = "未知"
            self.assertIsNone(reader.bindings(frame))
            rows[719, 383] = "单击滚轮"
            rows[115, 446] = "进化/启动"
            self.assertIsNone(reader.bindings(frame))

    @patch("runtime.control_settings.emit_event")
    @patch("runtime.control_settings.time.sleep")
    def test_only_read_once_per_batch_and_cancel_before_reusing_board(self, _sleep, event):
        backend = MagicMock(spec=MaaBackend)
        backend.layout = self.layout
        backend.is_stopping.return_value = False
        backend.verify.return_value = True
        frames = [
            "board", "board", "menu", "menu", "options", "options", "operation", "operation",
            "keyboard", "keyboard", "moving", "bottom", "bottom", "keyboard", "keyboard",
            "options", "options", "menu", "menu", "board", "board",
        ]
        info = BattleControls(CardInfo.LEFT, Selection.CLICK)
        labels = {"options": "设置", "operation": "设置", "keyboard": "键盘按键设置", "menu": "对战菜单"}

        def words(frame, rect, *, line=False):
            if not line:
                self.assertEqual(frame, "menu")
                return [Word("设置", .98, (640, 219)), Word("返回对战", .99, (640, 275))]
            text = {52: labels[frame], 65: labels[frame], 123: "操作", 238: "键盘按键设置",
                    206: "结束回合", 618: "取消"}[rect[1]]
            return [Word(text, .99, (640, 73))]

        cases: list[tuple[Platform, int, Literal["puzzle", "battle", "tutorial"], bool]] = [
            (Platform.WINDOWS, 910, "puzzle", True),
            (Platform.STEAM, 858, "battle", True),
            (Platform.EPIC, 858, "tutorial", True),
            (Platform.WINDOWS, 910, "puzzle", False),
        ]
        for platform, operation_x, mode, covered in cases:
            self.lease.platform = platform
            backend.reset_mock()
            event.reset_mock()
            identity = MagicMock()
            backend.probe.side_effect = lambda node, frame: node == frame
            # A short panel can leave both menu and turn visible. The menu tap
            # must not be swallowed by it, or by a new panel on return.
            backend.capture_frame.side_effect = (
                [RIGHT_CARD_INFO] * 2 + frames[:-2] + [LEFT_CARD_INFO] * 3 + frames[-2:] if covered else frames
            )
            with (
                self.subTest(platform=platform, mode=mode, covered=covered),
                self.lease.borrow(),
                patch("runtime.control_settings.panel",
                      side_effect=lambda frame: (640, 227, False) if frame == RIGHT_CARD_INFO else None),
                patch.object(_Settings, "_words", side_effect=words) as read_words,
                patch.object(_Settings, "bindings", side_effect=[BattleControls(CardInfo.HOVER, Selection.DRAG), info, info]),
            ):
                prepare_controls(backend, mode, check_identity=identity)
                self.assertEqual(controls.get(), info)
                self.assertEqual(identity.call_args_list, [call("board")] * (4 if mode == "puzzle" else 0))
                prepare_controls(backend, "battle")
                read_words.assert_any_call("options", (operation_x - 42, 123, 84, 32), line=True)
                expected = [
                    call(60, 57), call(640, 219), call(operation_x, 139), call(1040, 255),
                    call(511, 636), call(511, 636), call(640, 275),
                ]
                if covered:
                    expected = [call(140, 420), *expected, call(1045, 150)]
                self.assertEqual(backend.tap.call_args_list, expected)
                backend.swipe.assert_called_once_with(477, 517, 476, 249, 350)
                event.assert_called_once()
            self.assertIsNone(controls.get())

    @patch("runtime.control_settings.time.sleep")
    def test_direct_tutorial_never_clears_card_details_on_an_unverified_battle(self, _sleep):
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        context = MagicMock()
        context.tasker.stopping = False
        context.tasker.controller = self.controller
        # The right panel includes a menu hit, the left one includes the leader
        # border. Both can be present in an unrelated player turn.
        for signals in ({RIGHT_CARD_INFO, PUZZLE_MENU_BUTTON}, {LEFT_CARD_INFO, TUTORIAL_LEADER_OPERABLE}):
            self.controller.reset_mock()
            context.run_recognition.side_effect = lambda node, *_: SimpleNamespace(
                hit=node in signals or node == BATTLE_PLAYER_TURN)
            before_input = MagicMock()
            with (self.subTest(signals=signals), self.lease.borrow(),
                  patch.object(MaaBackend, "capture_frame", return_value=frame),
                  patch("runtime.control_settings.time.monotonic", side_effect=[0, 1, 2, 31])):
                with self.assertRaises(Blocked):
                    run_solution(context, "tutorial_basic_battle_basics_play_card", before_first_input=before_input)
                self.controller.post_click.assert_not_called()
                self.controller.post_swipe.assert_not_called()
                before_input.assert_not_called()
                self.assertIsNone(controls.get())

    @patch("runtime.control_settings.time.sleep")
    def test_settings_never_dismiss_a_panel_over_a_possible_interruption(self, _sleep):
        for interrupted in (True, None):
            backend = MagicMock(spec=MaaBackend)
            backend.is_stopping.return_value = False
            backend.probe.side_effect = lambda node, frame: interrupted if node == BATTLE_INTERRUPTION else node == LEFT_CARD_INFO
            with self.lease.borrow(), self.assertRaisesRegex(SolutionError, "异常提示"):
                prepare_controls(backend, "battle")
            backend.tap.assert_not_called()

    @patch("runtime.runner.emit_event")
    @patch("runtime.runner.wait_prompt", return_value=True)
    @patch("solution_engine.executor.time.sleep")
    def test_mulligan_tutorial_defers_settings_until_the_next_lesson(self, _sleep, finish, _event):
        lessons = SolutionRepository.for_project(ROOT)
        redraw = lessons.load("tutorial_basic_battle_basics_mulligan")
        play = lessons.load("tutorial_basic_battle_basics_play_card")
        backend = MagicMock(spec=MaaBackend)
        mode = BattleControls(CardInfo.LEFT, Selection.CLICK)
        with self.lease.borrow(), patch.object(_Settings, "read", return_value=mode) as read:
            _play_solution(backend, self.layout, redraw, None, 1, None)
            read.assert_not_called()
            self.assertIsNone(controls.get())
            self.assertEqual(backend.swipe.call_args_list, [call(x, 520, x, 210, 450) for x in (273, 476, 884)])
            backend.tap_recognition.assert_called_once_with(TUTORIAL_MULLIGAN_READY, 3000, 200)
            finish.assert_called_once_with(backend, "", finish=True)

            with patch("runtime.runner.SolutionExecutor.execute"), patch("runtime.control_settings.emit_event"):
                _play_solution(backend, self.layout, play, None, 1, None)
            read.assert_called_once()
            self.assertEqual(controls.get(), mode)

    def test_unknown_board_or_stop_does_not_dispatch_any_settings_input(self):
        for stopped in (True, False):
            with (
                self.lease.borrow(),
                patch("runtime.control_settings.time.monotonic", side_effect=[0, 1, 31]),
                patch("runtime.control_settings.time.sleep"),
            ):
                backend = MagicMock(spec=MaaBackend)
                backend.is_stopping.return_value = stopped
                backend.verify.return_value = False
                with self.assertRaises(Blocked):
                    prepare_controls(backend, "battle")
                backend.tap.assert_not_called()
                backend.swipe.assert_not_called()
                self.assertIsNone(controls.get())

    def test_cancel_after_first_click_never_sends_the_destination(self):
        before = np.zeros((720, 1280, 3), dtype=np.uint8)
        with (
            self.lease.borrow(),
            patch.object(self.backend, "capture_frame", return_value=before),
            patch.object(self.backend, "_sleep_interruptible", return_value=False),
        ):
            controls.set(BattleControls(CardInfo.HOVER, Selection.CLICK))
            self.assertFalse(select_battle(self.backend, (600, 665), (640, 430), 350))
            self.controller.post_click.assert_called_once_with(600, 665)
            self.controller.post_swipe.assert_not_called()

    def test_persistent_panel_closes_once_only_with_a_known_clear_side(self):
        for side, point in ((LEFT_CARD_INFO, (1045, 150)), (RIGHT_CARD_INFO, (140, 420))):
            with (
                self.lease.borrow(),
                patch.object(self.backend, "capture_frame", side_effect=[
                    {side}, {LEFT_CARD_INFO, RIGHT_CARD_INFO}, {side}, {side}, {side}, {side}, set(),
                ]),
                patch.object(self.backend, "probe", side_effect=lambda node, frame: node in frame),
                patch.object(self.backend, "_sleep_interruptible", return_value=True),
            ):
                self.controller.reset_mock()
                controls.set(BattleControls(CardInfo.HOLD, Selection.BOTH))
                self.assertTrue(self.backend.dismiss_card_details())
                self.controller.post_click.assert_called_once_with(*point)

    @patch("runtime.battle_runner.time.sleep")
    def test_click_mode_restores_the_full_fan_before_reading_live_costs(self, _sleep):
        folded = np.zeros((720, 1280, 3), dtype=np.uint8)
        fan = folded.copy()
        for x in (337, 479, 620, 762, 905):
            fan[580:606, x-14:x+14] = [30, 215, 110]
        picked = fan.copy()
        picked[:, 730:] = 0
        picked[531:557, 930:960] = [30, 215, 110]
        self.assertEqual(len(self.backend.hand_cost_gems(picked)), 3)

        for name, opened, released, clicks in (
            ("normal", fan, None, 1),
            ("picked", picked, fan, 2),
            ("still held", picked, picked, 2),
            ("lost frame", picked, None, 2),
        ):
            def capture():
                return (folded, opened, released)[self.controller.post_click.call_count]

            runner = self._runner("default_midrange")
            self.controller.reset_mock()
            with (
                self.subTest(case=name),
                self.lease.borrow(),
                patch.object(self.backend, "capture_frame", side_effect=capture),
                patch.object(self.backend, "read_hand_count", return_value=5),
                patch.object(self.backend, "probe", side_effect=lambda node, frame: frame is not picked),
                patch.object(self.backend, "_sleep_interruptible", return_value=True),
                patch.object(runner._play_observer, "_cost_at", return_value=4) as cost,
            ):
                controls.set(BattleControls(CardInfo.MIDDLE, Selection.CLICK))
                if opened is fan or released is fan:
                    hand = runner._observe_hand(3)
                    self.assertEqual(len(hand or ()), 5)
                    self.assertIs(runner._last_hand_frame, fan)
                    self.assertEqual(cost.call_count, 5)
                else:
                    with self.assertRaises(SolutionError):
                        runner._observe_hand(3)
                    cost.assert_not_called()
                    self.assertFalse(runner._hand_expanded)
                self.assertEqual(self.controller.post_click.call_args_list, [call(1025, 665)] * clicks)
                self.controller.post_swipe.assert_not_called()

    def test_expansion_requires_stable_evidence_before_and_after_releasing_a_card(self):
        fan = np.zeros((720, 1280, 3), dtype=np.uint8)
        picked = fan.copy()
        picked[531:557, 930:960] = [30, 215, 110]
        for name, frames, success, clicks in (
            ("transient pickup", [fan, picked, fan, fan], True, 1),
            ("transient release", [fan, picked, picked, fan] + [picked] * 9, False, 2),
            ("missing baseline", [None], False, 0),
            ("cancel before release", [fan, picked], False, 1),
        ):
            with (
                self.subTest(case=name),
                self.lease.borrow(),
                patch.object(self.backend, "capture_frame", side_effect=frames),
                patch.object(self.backend, "probe", side_effect=lambda node, frame: frame is fan),
                patch.object(self.backend, "_sleep_interruptible", side_effect=[True] * (len(frames) - 1) + [False]),
            ):
                self.controller.reset_mock()
                self.assertIs(self.backend.expand_hand_by_click((1025, 665)), fan if success else None)
                self.assertEqual(self.controller.post_click.call_args_list, [call(1025, 665)] * clicks)

    def test_expanding_hand_picked_up_a_card_requires_stable_release_and_reselection(self):
        fan = np.zeros((720, 1280, 3), dtype=np.uint8)
        picked = fan.copy()
        picked[531:557, 930:960] = [30, 215, 110]
        selected = fan.copy()
        selected[531:557, 865:895] = [30, 215, 110]
        source = (960, 665)
        target = (640, 430)
        for name, frames, expected in (
            ("released", [picked, fan, fan, selected, selected], [source, source, target]),
            ("transient", [picked, fan] + [picked] * 11, [source]),
            ("not selected again", [picked] + [fan] * 12, [source, source]),
            ("other card stayed up", [picked] * 13, [source]),
            ("selected directly", [picked, selected, selected], [source, target]),
        ):
            with (
                self.subTest(case=name),
                self.lease.borrow(),
                patch.object(self.backend, "capture_frame", side_effect=frames),
                patch.object(self.backend, "_sleep_interruptible", return_value=True),
            ):
                controls.set(BattleControls(CardInfo.MIDDLE, Selection.CLICK))
                self.controller.reset_mock()
                self.assertEqual(select_battle(self.backend, source, target, 350), target in expected)
                self.assertEqual(self.controller.post_click.call_args_list, [call(*point) for point in expected])

    @staticmethod
    def _attack_frame(selected=None):
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        for x in (550, 730):
            frame[432:464, x-62:x-34] = [200, 40, 30]
            frame[432:464, x+34:x+62] = [30, 40, 200]
        if selected:
            for left in (selected - 69, selected + 54):
                frame[330:430, left:left+16] = [40, 175, 250]
        return frame

    def _conditional_attack(self):
        runner = self._runner("aggro_nightmare")
        session = _TurnSession(3)
        session.board.after_play(runner.catalog.cards["10051130"], 1, 2, runner.catalog, set())
        self.assertEqual(session.board.indexes(Attack.UNCERTAIN), (2,))
        return runner, session

    @patch("runtime.battle_runner.time.sleep")
    def test_unavailable_conditional_storm_does_not_block_the_next_attacker(self, _sleep):
        board, left = self._attack_frame(), self._attack_frame(550)
        runner, session = self._conditional_attack()

        def capture():
            return left if self.controller.post_click.call_count == 2 else board

        with (
            self.lease.borrow(),
            patch.object(self.backend, "capture_frame", side_effect=capture),
            patch.object(self.backend, "_sleep_interruptible", return_value=True),
            patch.object(self.backend, "probe",
                         side_effect=lambda node, frame: node in (PUZZLE_MENU_BUTTON, BATTLE_PLAYER_TURN)),
            patch.object(self.backend, "read_follower_attacks", return_value=(3, 1)),
        ):
            controls.set(BattleControls(CardInfo.MIDDLE, Selection.CLICK))
            self.assertTrue(runner._attack_once(session))
            self.assertEqual(session.board.indexes(Attack.SPENT), (2,))
            self.assertTrue(runner._attack_once(session))
            self.assertFalse(runner._attack_once(session))
            self.assertEqual(session.remaining_actions, 1)
            self.assertEqual(self.controller.post_click.call_args_list, [
                call(730, 405), call(550, 405), call(640, 70),
            ])

    @patch("runtime.battle_runner.time.sleep")
    def test_conditional_attack_still_requires_safe_selection_and_successful_input(self, _sleep):
        board, selected = self._attack_frame(), self._attack_frame(730)
        partial = selected.copy()
        partial[:, 730:] = board[:, 730:]
        for case in ("ready", "source failed", "target failed", "cancel", "lost frame",
                     "transient", "one edge", "menu disabled", "turn changed", "board changed", "overlay", "required"):
            runner, session = self._conditional_attack()
            if case == "required":
                session.board.observe(2)[1].attack = Attack.FACE
            samples = {"transient": selected, "one edge": partial, "lost frame": None}
            after = {"ready": selected, "target failed": selected, "board changed": np.zeros_like(board)}
            frames = [board, board, samples.get(case, after.get(case, board))] + [after.get(case, board)] * 11

            def probe(node, frame):
                return (node == PUZZLE_MENU_BUTTON and case != "menu disabled"
                        or node == BATTLE_PLAYER_TURN and case != "turn changed"
                        or node == LEFT_CARD_INFO and case == "overlay")

            self.controller.reset_mock()
            with (
                self.subTest(case=case),
                self.lease.borrow(),
                patch.object(self.backend, "capture_frame", side_effect=frames),
                patch.object(self.backend, "_sleep_interruptible", return_value=case != "cancel"),
                patch.object(self.backend, "probe", side_effect=probe),
                patch.object(self.backend, "read_follower_attacks", return_value=(3, 1)),
                patch.object(self.backend, "tap", side_effect=[case != "source failed", case != "target failed"]) as tap,
            ):
                controls.set(BattleControls(CardInfo.MIDDLE, Selection.CLICK))
                if case in {"ready", "required"}:
                    self.assertTrue(runner._attack_once(session))
                    self.assertEqual(session.board.indexes(Attack.SPENT), (2,))
                    self.assertEqual(session.remaining_actions, 2)
                else:
                    with self.assertRaises(SolutionError):
                        runner._attack_once(session)
                    self.assertFalse(session.board.indexes(Attack.SPENT))
                    self.assertEqual(session.remaining_actions, 3)
                expected = [call(730, 405)]
                if case in ("ready", "target failed"):
                    expected.append(call(640, 70))
                self.assertEqual(tap.call_args_list, expected)

    def test_super_evolved_attacker_needs_two_new_borders_of_the_same_width(self):
        before = np.zeros((720, 1280, 3), dtype=np.uint8)
        for borders, expected in (
            ((530, 734), True),
            ((530,), False),
            ((734,), False),
            ((530, 685), False),
            ((580, 734), False),
        ):
            frame = before.copy()
            for left in borders:
                frame[330:430, left:left+16] = [40, 175, 250]
            with self.subTest(borders=borders):
                self.assertEqual(selection_visible(before, frame, 640, attack=True), expected)
                self.assertFalse(selection_visible(frame, frame, 640, attack=True))

    def test_click_needs_stable_selection_on_correct_slot_before_second_input(self):
        before = np.zeros((720, 1280, 3), dtype=np.uint8)
        for attack in (False, True):
            selected = before.copy()
            if attack:
                for x in (571, 694):
                    selected[330:430, x:x+16] = [40, 175, 250]
            else:
                selected[531:557, 505:535] = [30, 215, 110]
            source = (640, 465) if attack else (600, 665)
            first = (640, 405) if attack else source
            target = (640, 70) if attack else (640, 430)
            other_slot = np.roll(selected, 170, axis=1)
            for name, frames, success in (
                ("ready", [before, before, selected, selected], True),
                ("already selected", [selected] * 13, False),
                ("other slot", [before] + [other_slot] * 12, False),
                ("transient", [before, selected] + [None] * 11, False),
            ):
                with (
                    self.subTest(attack=attack, case=name),
                    self.lease.borrow(),
                    patch.object(self.backend, "capture_frame", side_effect=frames),
                    patch.object(self.backend, "_sleep_interruptible", return_value=True),
                ):
                    controls.set(BattleControls(CardInfo.MIDDLE, Selection.CLICK))
                    self.controller.reset_mock()
                    self.assertEqual(select_battle(self.backend, source, target, 350, attack=attack), success)
                    expected = [call(*first)] + ([call(*target)] if success else [])
                    self.assertEqual(self.controller.post_click.call_args_list, expected)
                    self.controller.post_swipe.assert_not_called()
