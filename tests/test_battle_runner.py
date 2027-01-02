from __future__ import annotations

import json
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import cast
from unittest.mock import MagicMock, patch


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "agent"))

from battle_engine.models import MulliganPolicy  # noqa: E402
from battle_engine.policy import BattlePolicy  # noqa: E402
from battle_engine.repository import (  # noqa: E402
    BattleProfileRepository,
    CardCatalogRepository,
)
from pipeline_nodes import (  # noqa: E402
    BATTLE_MULLIGAN, BATTLE_PLAYER_TURN, PUZZLE_MENU_BUTTON, TUTORIAL_EVOLVE,
    TUTORIAL_MULLIGAN_READY, TUTORIAL_SUPER_EVOLVE,
)
from routine import Platform  # noqa: E402
from routine.device import DeviceLease  # noqa: E402
from runtime.backend import MaaBackend, ObservedBoardState  # noqa: E402
from runtime.battle_runner import BattleOutcome, BattleRunner, Settlement, _TurnSession  # noqa: E402
from battle_engine.turn_board import Attack, Follower, TurnBoard  # noqa: E402
from runtime.hand_observer import HandObservation, hand_is_expanded  # noqa: E402
from battle_engine.observer import HandText, parse_hand_texts  # noqa: E402
from solution_engine.layout import BoardLayout  # noqa: E402
from solution_engine.models import SolutionError  # noqa: E402


class _MulliganBackend:
    def __init__(self) -> None:
        self.swipes: list[tuple[int, int, int, int, int]] = []

    def recognize(self, _node: str, *, frame=None):
        return SimpleNamespace(
            hit=True,
            all_results=(
                SimpleNamespace(text="蛇神之怒", box=[200, 400, 100, 30]),
                SimpleNamespace(text="浑浊之民", box=[400, 400, 100, 30]),
            ),
        )

    def capture_frame(self):
        return object()

    def swipe(
        self, x1: int, y1: int, x2: int, y2: int, duration_ms: int
    ) -> bool:
        self.swipes.append((x1, y1, x2, y2, duration_ms))
        return True

    def wait_changed(self, *_args) -> bool:
        return True


class _AttackBackend:
    def capture_frame(self):
        return object()

    def verify(self, _node, _frame) -> bool:
        return False

    probe = verify

    def __init__(self) -> None:
        self.swipes: list[tuple[int, int, int, int, int]] = []
        self._states = iter(
            (
                ObservedBoardState(3, 0, ()),
                ObservedBoardState(2, 0, ()),
                ObservedBoardState(2, 0, ()),
            )
        )
        self._last = ObservedBoardState(2, 0, ())

    def observe_board_state(self, **_kwargs) -> ObservedBoardState:
        self._last = next(self._states, self._last)
        return self._last

    def swipe(
        self, x1: int, y1: int, x2: int, y2: int, duration_ms: int
    ) -> bool:
        self.swipes.append((x1, y1, x2, y2, duration_ms))
        return True


class _HandObservationBackend:
    def __init__(
        self,
        hand_count: int | None,
        *,
        tap_succeeds: bool = True,
        recognition_results: tuple[object, ...] = (),
    ) -> None:
        self.hand_count = hand_count
        self.tap_succeeds = tap_succeeds
        self.taps: list[tuple[int, int]] = []
        self.recognize_calls = 0
        self.recognition = SimpleNamespace(
            hit=True,
            all_results=(
                SimpleNamespace(
                    text="怨恨的栽培者", box=[700, 580, 100, 20]
                ),
            ),
        )
        self.recognition_results = list(recognition_results)

    def capture_frame(self):
        return object()

    def recognize(self, _node: str, *, frame=None):
        self.recognize_calls += 1
        if self.recognition_results:
            return self.recognition_results.pop(0)
        return self.recognition

    def read_hand_count(self) -> int | None:
        return self.hand_count

    def tap(self, x: int, y: int) -> bool:
        self.taps.append((x, y))
        return self.tap_succeeds

class _EvolutionBackend:
    def is_stopping(self) -> bool:
        return False

    def capture_frame(self):
        return object()

    def verify(self, node, _frame) -> bool:
        return node == BATTLE_PLAYER_TURN

    probe = verify

    def __init__(
        self,
        ally_count: int,
        recognition_results: tuple[bool, ...],
    ) -> None:
        self.ally_count = ally_count
        self.recognition_results = list(recognition_results)
        self.taps: list[tuple[int, int]] = []
        self.recognitions: list[tuple[str, int, int]] = []

    maximum = 6

    def read_energy_points(self, *, frame):
        return 1, self.maximum

    def observe_board_state(self, *, frame=None) -> ObservedBoardState:
        return ObservedBoardState(self.ally_count, 0, ())

    def tap(self, x: int, y: int) -> bool:
        self.taps.append((x, y))
        return True

    open_card_details = tap

    def tap_recognition(
        self, pipeline_node: str, timeout_ms: int, interval_ms: int = 250
    ) -> bool:
        self.recognitions.append((pipeline_node, timeout_ms, interval_ms))
        return self.recognition_results.pop(0)


class BattleRunnerTests(unittest.TestCase):
    @patch("runtime.battle_runner.time.sleep")
    def test_settlement_waits_for_late_result_text_without_assuming_a_win(self, _sleep):
        for result in (BattleOutcome.VICTORY, BattleOutcome.DEFEAT, BattleOutcome.UNKNOWN, BattleOutcome.SETTLED):
            with self.subTest(result=result):
                backend = MagicMock(spec=MaaBackend)
                backend.is_stopping.return_value = False
                runner = self._runner_with_backend(backend)
                with (
                    patch.object(runner, "_prepare_initial_hand"),
                    patch.object(runner, "_play_until_settlement", return_value=BattleOutcome.SETTLED),
                    patch.object(runner, "_recognize_outcome", side_effect=[None, BattleOutcome.SETTLED] + [result] * 4),
                ):
                    self.assertIs(runner.run(), result)
                backend.tap.assert_not_called()
                backend.swipe.assert_not_called()

    def test_result_both_dungeon_buttons_without_positive_silver_is_not_a_win(self):
        backend = MagicMock(spec=MaaBackend)
        backend.verify.side_effect = lambda node, frame: node in {"识别_地城再战按钮", "识别_地城返回按钮"}
        backend.probe.side_effect = backend.verify.side_effect
        runner = self._runner_with_backend(backend)
        self.assertEqual(runner._recognize_outcome(object()), BattleOutcome.SETTLED)
        backend.probe.side_effect = lambda node, frame: None if node == "识别_基础战斗异常提示" else False
        self.assertEqual(runner._recognize_outcome(object()), BattleOutcome.UNKNOWN)
        runner.settlement = Settlement("practice", "practice_win", "practice_loss")
        backend.probe.side_effect = backend.verify.side_effect
        self.assertIsNone(runner._recognize_outcome(object()))

    def test_already_enabled_bonus_is_not_toggled_off(self):
        backend = MagicMock(spec=MaaBackend)
        backend.is_stopping.return_value = False
        backend.verify.return_value = True
        backend.read_energy_points.return_value = (7, 6)
        self.assertTrue(self._runner_with_backend(backend)._try_use_extra_energy())
        backend.tap.assert_not_called()

    def test_extra_energy_requires_exact_increase_without_changing_maximum(self):
        backend = MagicMock(spec=MaaBackend)
        backend.is_stopping.return_value = False
        backend.verify.return_value = True
        backend.tap.return_value = True
        backend.read_energy_points.side_effect = [(0, 1), None, (2, 2), (1, 1)]
        runner = self._runner_with_backend(backend)
        with patch("runtime.battle_runner.time.sleep"):
            self.assertTrue(runner._try_use_extra_energy((0, 1)))
        backend.tap.assert_called_once_with(*runner.layout.fixed_point("extra_energy"))
        self.assertEqual(backend.read_energy_points.call_count, 4)

    def test_extra_energy_unavailable_or_unreadable_does_not_click(self):
        for available, energy in ((False, (1, 1)), (True, None)):
            with self.subTest(available=available, energy=energy):
                backend = MagicMock(spec=MaaBackend)
                backend.is_stopping.return_value = False
                backend.verify.return_value = available
                backend.read_energy_points.return_value = energy
                runner = self._runner_with_backend(backend)
                self.assertFalse(runner._try_use_extra_energy())
                backend.tap.assert_not_called()

    def test_generic_strategy_does_not_check_or_use_extra_energy(self):
        backend = MagicMock(spec=MaaBackend)
        runner = self._runner_with_backend(backend)
        runner.policy = BattlePolicy(replace(runner.policy.profile, strategy="generic"), runner.catalog)
        self.assertFalse(runner._try_use_extra_energy())
        backend.capture_frame.assert_not_called()
        backend.tap.assert_not_called()

    def test_unconfirmed_extra_energy_stops_without_repeated_clicks_or_playing(self):
        backend = MagicMock(spec=MaaBackend)
        backend.is_stopping.return_value = False
        backend.verify.return_value = True
        backend.tap.return_value = True
        backend.read_energy_points.return_value = (1, 1)
        runner = self._runner_with_backend(backend)
        with patch("runtime.battle_runner.time.sleep"):
            with self.assertRaisesRegex(SolutionError, "未确认能量增加"):
                runner._try_use_extra_energy((1, 1))
        backend.tap.assert_called_once()
        backend.swipe.assert_not_called()

    def test_play_then_energy_failure_does_not_double_count_or_wait_for_turn_end(self):
        backend = MagicMock(spec=MaaBackend)
        backend.is_stopping.return_value = False
        backend.probe.return_value = backend.verify.return_value = False
        # Planning, pre-dispatch baseline, two matching observations, next plan.
        backend.read_energy_points.side_effect = [(1, 1), (1, 1), (0, 1), (0, 1), None]
        backend.read_hand_count.side_effect = [1, 0, 0]
        backend.read_deck_count.return_value = 39
        backend.recognize.side_effect = [
            SimpleNamespace(hit=True, all_results=(SimpleNamespace(text="怨恨的栽培者", box=[400, 580, 100, 20]),)),
            SimpleNamespace(hit=True, best_result=SimpleNamespace(text="1")),
        ]
        backend.observe_board_state.side_effect = [
            ObservedBoardState(n, 0, ()) for n in (0, 0, 1, 1)
        ]
        backend.wait_changed.return_value = True
        backend.swipe.return_value = True
        runner = self._runner_with_backend(backend, strategy="generic")
        hand = parse_hand_texts((HandText("怨恨的栽培者", 400, 580, 100, 20),),
                                runner.catalog, energy=1)
        with (
            patch.object(runner, "_observe_hand", return_value=hand),
            patch.object(runner._tracker_observer, "observe", return_value=HandObservation(hand, True)),
            patch("runtime.battle_runner.time.sleep"),
            patch("runtime.tracker_session.emit_deck_update") as events,
        ):
            runner._run_actions(_TurnSession(2))
        self.assertEqual(runner._deck_tracker.total_remaining, 39)
        self.assertEqual(runner._deck_tracker.hand_snapshot.get("10251120"), 0)
        self.assertEqual(runner._deck_tracker.played_total.get("10251120"), 1)
        backend.swipe.assert_called_once()
        self.assertTrue(any(call.kwargs["state"] == "tracking" for call in events.call_args_list))
        self.assertEqual(events.call_args.kwargs["state"], "uncertain")

    @staticmethod
    def _runner_with_backend(backend, *, strategy="aggro_nightmare") -> BattleRunner:
        catalog = CardCatalogRepository.for_project(PROJECT_ROOT).load()
        profile = BattleProfileRepository.for_project(PROJECT_ROOT, catalog).load(
            "aggro_nightmare"
        )
        # These unit tests exercise the legacy timing and individual helpers.
        # Interleaved complete turns are covered by test_battle_tactics.
        profile = replace(profile, strategy=strategy, attack=replace(profile.attack, resume_play=False))
        layout = BoardLayout.load(
            PROJECT_ROOT / "assets" / "resource" / "layouts" / "default.json"
        )
        return BattleRunner(
            cast(MaaBackend, backend),
            layout,
            catalog,
            BattlePolicy(profile, catalog),
        )

    def test_first_attached_turn_can_resume_after_partial_actions(self) -> None:
        self.assertTrue(BattleRunner._is_new_turn_energy(1, 1, None))
        self.assertTrue(BattleRunner._is_new_turn_energy(1, 3, None))

    def test_new_turn_requires_increased_and_refilled_energy(self) -> None:
        self.assertFalse(BattleRunner._is_new_turn_energy(0, 2, 1))
        self.assertFalse(BattleRunner._is_new_turn_energy(1, 1, 1))
        self.assertTrue(BattleRunner._is_new_turn_energy(2, 2, 1))

    def test_tenth_turn_uses_full_energy_as_boundary(self) -> None:
        self.assertFalse(BattleRunner._is_new_turn_energy(0, 10, 10))
        self.assertTrue(BattleRunner._is_new_turn_energy(10, 10, 10))

    def test_player_turn_recognition_excludes_generic_turn_label(self) -> None:
        pipeline = json.loads(
            (PROJECT_ROOT / "assets/i18n/game/zh-Hans/pipeline/battle.json")
            .read_text(encoding="utf-8")
        )

        expected = pipeline["识别_基础战斗玩家回合"]["expected"]
        self.assertEqual(expected, ["结束", "結束"])
        self.assertNotIn("回合", expected)

    def test_hand_observation_expands_from_calibrated_fan_point(self) -> None:
        for hand_count in (4, 5):
            with self.subTest(hand_count=hand_count):
                backend = _HandObservationBackend(hand_count=hand_count)
                runner = self._runner_with_backend(backend, strategy="generic")

                with patch("runtime.battle_runner.time.sleep"):
                    observed = runner._observe_hand(energy=1)

                self.assertEqual(backend.taps, [(1025, 665)])
                self.assertIsNotNone(observed)
                assert observed is not None
                self.assertEqual(
                    [item.name for item in observed], ["怨恨的栽培者"]
                )

    def test_hand_observation_falls_back_when_count_is_unavailable(self) -> None:
        backend = _HandObservationBackend(hand_count=None)
        runner = self._runner_with_backend(backend, strategy="generic")

        with patch("runtime.battle_runner.time.sleep"):
            runner._observe_hand(energy=1)

        self.assertEqual(backend.taps, [(1025, 665)])

    def test_hand_observation_keeps_expanded_state_across_repeated_reads(self) -> None:
        backend = _HandObservationBackend(hand_count=4)
        runner = self._runner_with_backend(backend, strategy="generic")

        with patch("runtime.battle_runner.time.sleep"):
            runner._observe_hand(energy=1)
            runner._observe_hand(energy=1)

        self.assertEqual(backend.taps, [(1025, 665)])
        self.assertEqual(backend.recognize_calls, 2)

    def test_hand_observation_rechecks_and_retries_failed_expansion(self) -> None:
        collapsed = SimpleNamespace(
            hit=True,
            all_results=(
                SimpleNamespace(
                    text="怨恨的栽培者", box=[803, 624, 45, 10]
                ),
                # A folded card border at the bottom of the title strip, from a 720p frame.
                SimpleNamespace(text="2E05", box=[999, 610, 58, 17], score=0.395),
            ),
        )
        expanded = SimpleNamespace(
            hit=True,
            all_results=(
                SimpleNamespace(
                    text="怨恨的栽培者", box=[700, 580, 100, 20]
                ),
            ),
        )
        backend = _HandObservationBackend(
            hand_count=5,
            recognition_results=(collapsed, expanded),
        )
        runner = self._runner_with_backend(backend, strategy="generic")

        with patch("runtime.battle_runner.time.sleep"):
            observed = runner._observe_hand(energy=1)

        self.assertEqual(backend.taps, [(1025, 665), (1025, 665)])
        self.assertIsNotNone(observed)
        self.assertEqual(backend.recognize_calls, 2)

    def test_hand_observation_does_not_treat_collapsed_hand_as_empty(self) -> None:
        collapsed = SimpleNamespace(
            hit=True,
            all_results=(
                SimpleNamespace(
                    text="怨恨的栽培者", box=[803, 624, 45, 10]
                ),
            ),
        )
        backend = _HandObservationBackend(
            hand_count=5,
            recognition_results=(collapsed, collapsed),
        )
        runner = self._runner_with_backend(backend, strategy="generic")

        with patch("runtime.battle_runner.time.sleep"):
            observed = runner._observe_hand(energy=1)

        self.assertIsNone(observed)
        self.assertEqual(backend.taps, [(1025, 665), (1025, 665)])
        self.assertEqual(backend.recognize_calls, 2)

    def test_expanded_hand_geometry_ignores_collapsed_titles_and_leader_hp(self) -> None:
        from battle_engine.observer import HandText

        self.assertFalse(
            hand_is_expanded(
                (
                    HandText("20", 751, 553, 44, 37),
                    HandText("蛇神之怒", 803, 624, 45, 10),
                )
            )
        )
        self.assertTrue(
            hand_is_expanded(
                (HandText("蛇神之怒", 433, 580, 53, 17),)
            )
        )

    def test_hand_observation_returns_empty_only_for_confirmed_empty_hand(self) -> None:
        backend = _HandObservationBackend(hand_count=0)
        runner = self._runner_with_backend(backend)

        observed = runner._observe_hand(energy=1)

        self.assertEqual(observed, ())
        self.assertEqual(backend.taps, [])

    def test_hand_observation_raises_when_expand_tap_fails(self) -> None:
        backend = _HandObservationBackend(hand_count=4, tap_succeeds=False)
        runner = self._runner_with_backend(backend)

        with self.assertRaisesRegex(SolutionError, "点击手牌展开失败"):
            runner._observe_hand(energy=1)

        self.assertEqual(backend.taps, [(1025, 665)])

    def test_mulligan_swipes_only_cards_outside_keep_list(self) -> None:
        catalog = CardCatalogRepository.for_project(PROJECT_ROOT).load()
        profile = BattleProfileRepository.for_project(PROJECT_ROOT, catalog).load(
            "aggro_nightmare"
        )
        profile = replace(
            profile,
            mulligan=MulliganPolicy(enabled=True, keep=("10153310",)),
        )
        layout = BoardLayout.load(
            PROJECT_ROOT / "assets" / "resource" / "layouts" / "default.json"
        )
        backend = _MulliganBackend()
        runner = BattleRunner(
            cast(MaaBackend, backend),
            layout,
            catalog,
            BattlePolicy(profile, catalog),
        )

        runner._apply_mulligan(object())

        self.assertEqual(backend.swipes, [(450, 520, 450, 210, 450)])

    def test_unconfirmed_optional_mulligan_is_not_repeated(self):
        for still_open in (True, False):
            with self.subTest(still_open=still_open):
                backend = MagicMock(spec=MaaBackend)
                backend.recognize.return_value = _MulliganBackend().recognize("")
                backend.wait_changed.return_value = False
                backend.verify.side_effect = lambda node, _: still_open and node == BATTLE_MULLIGAN
                backend.probe.return_value = False
                runner = self._runner_with_backend(backend)
                if still_open:
                    runner._apply_mulligan(object())
                else:
                    with self.assertRaisesRegex(SolutionError, "起手页面"):
                        runner._apply_mulligan(object())
                backend.swipe.assert_called_once()
                backend.tap.assert_not_called()

    def test_existing_follower_evolution_uses_default_board_order(self) -> None:
        backend = _EvolutionBackend(ally_count=2, recognition_results=(False, True))
        runner = self._runner_with_backend(backend)

        with patch("runtime.battle_runner.time.sleep"):
            evolved = runner._try_evolve(_TurnSession(1), opening=True)

        self.assertTrue(evolved)
        self.assertEqual(backend.taps, [(550, 465), (730, 465)])
        self.assertEqual(
            backend.recognitions,
            [
                ("识别_进化按钮", 900, 150),
                ("识别_进化按钮", 900, 150),
            ],
        )

    @patch("runtime.battle_runner.time.sleep")
    def test_evolution_waits_for_consecutive_playable_boards_without_repeating_input(self, _sleep):
        backend = MagicMock(spec=MaaBackend)
        backend.is_stopping.return_value = False
        backend.probe.return_value = False
        backend.verify.side_effect = lambda node, f: node == BATTLE_PLAYER_TURN and f != "animation"
        backend.capture_frame.side_effect = ["animation", "partial", "a", None, "b", "c", "d"]
        backend.read_energy_points.side_effect = lambda *, frame: (0 if frame in ("c", "d") else 1, 6)
        board = ObservedBoardState(2, 4, (3,))
        backend.observe_board_state.side_effect = [board, ObservedBoardState(2, 1, ()), board, board, board, board]
        runner = self._runner_with_backend(backend)
        session = _TurnSession(1, maximum_energy=6)
        self.assertTrue(runner._try_evolve(session))
        self.assertEqual(backend.capture_frame.call_count, 7)
        backend.observe_board_state.assert_called_with(frame="d")
        backend.tap_recognition.assert_called_once()
        backend.tap.assert_not_called()

    @patch("runtime.battle_runner.time.sleep")
    def test_evolution_observes_settlement_or_stops_before_further_actions(self, _sleep):
        backend = MagicMock(spec=MaaBackend)
        backend.is_stopping.return_value = False
        backend.verify.return_value = backend.probe.return_value = False
        backend.observe_board_state.return_value = ObservedBoardState(1, 1, ())
        runner = self._runner_with_backend(backend)
        session = _TurnSession(3)
        with patch.object(runner, "_recognize_outcome", side_effect=[None, BattleOutcome.SETTLED]):
            self.assertTrue(runner._try_evolve(session))
            self.assertIs(runner._run_actions(session), BattleOutcome.SETTLED)
        with self.assertRaisesRegex(SolutionError, "进化后未能连续确认"):
            runner._try_evolve(_TurnSession(3))
        backend.verify.side_effect = lambda node, frame: node == BATTLE_PLAYER_TURN
        backend.read_energy_points.return_value = (5, 5)
        with self.assertRaisesRegex(SolutionError, "能量上限"):
            runner._wait_after_evolution(_TurnSession(3, maximum_energy=6))
        backend.is_stopping.return_value = True
        with self.assertRaisesRegex(SolutionError, "战斗已停止"):
            runner._wait_after_evolution(_TurnSession(3))
        self.assertEqual(backend.tap_recognition.call_count, 2)
        backend.tap.assert_not_called()
        backend.swipe.assert_not_called()

    @patch("runtime.battle_runner.time.sleep")
    def test_late_evolution_board_can_recover_without_repeating_the_evolution(self, _sleep):
        backend = MagicMock(spec=MaaBackend)
        backend.is_stopping.return_value = False
        backend.verify.side_effect = lambda node, _: node in (BATTLE_PLAYER_TURN, PUZZLE_MENU_BUTTON)
        backend.probe.return_value = False
        backend.read_energy_points.return_value = (2, 6)
        backend.read_hand_count.return_value = 0
        backend.read_deck_count.return_value = 30
        board = ObservedBoardState(1, 0, ())
        backend.observe_board_state.side_effect = [board] + [None] * 38 + [board, board]
        runner = self._runner_with_backend(backend)
        session = _TurnSession(3, maximum_energy=6)
        self.assertTrue(runner._try_evolve(session))
        self.assertIsNone(session.outcome)
        self.assertEqual(len(session.board.followers or ()), 1)
        backend.tap_recognition.assert_called_once()

    @patch("runtime.battle_runner.time.sleep")
    def test_turn_changes_during_evolution_skip_the_old_end_button(self, _sleep):
        backend = MagicMock(spec=MaaBackend)
        backend.is_stopping.return_value = False
        backend.probe.return_value = False
        backend.verify.side_effect = lambda node, frame: node == BATTLE_PLAYER_TURN
        backend.read_energy_points.side_effect = [(6, 6), (7, 7), (7, 7)]
        backend.observe_board_state.return_value = ObservedBoardState(1, 0, ())
        runner = self._runner_with_backend(backend)

        def evolve(maximum):
            if maximum == 7:
                return BattleOutcome.VICTORY
            runner._wait_after_evolution(_TurnSession(1, maximum_energy=maximum))
            self.fail("continued the old turn")

        with patch.object(runner, "_execute_turn", side_effect=evolve), patch("runtime.tracker_session.emit_deck_update"):
            self.assertIs(runner._play_until_settlement(), BattleOutcome.VICTORY)
        backend.tap.assert_not_called()
        backend.swipe.assert_not_called()

    @patch("runtime.battle_runner.time.sleep")
    def test_pc_evolution_checks_both_sides_for_each_button(self, _sleep):
        lease = DeviceLease("win32:123:456")
        lease.platform = Platform.STEAM
        lease.pointer_guard = MagicMock()
        backend = _EvolutionBackend(1, (False, True))
        runner = self._runner_with_backend(backend)
        session = _TurnSession(1, evolution_types=("super", "normal"))
        with lease.borrow():
            self.assertTrue(runner._try_evolve_candidates(1, ((1, None),), session=session))
        self.assertEqual(backend.recognitions,
                         [(TUTORIAL_SUPER_EVOLVE, 900, 150), (TUTORIAL_EVOLVE, 900, 150)])

    @patch("runtime.battle_runner.time.sleep")
    def test_exhausted_evolution_candidates_dismiss_details_using_active_input(self, _sleep):
        backend = MagicMock(spec=MaaBackend)
        backend.tap_recognition.return_value = False
        runner = self._runner_with_backend(backend)
        self.assertFalse(runner._try_evolve_candidates(1, ()))
        backend.dismiss_card_details.assert_not_called()
        self.assertFalse(runner._try_evolve_candidates(1, ((1, None),)))
        backend.dismiss_card_details.assert_called_once_with()
        backend.tap.assert_not_called()
        backend.dismiss_card_details.return_value = False
        with self.assertRaisesRegex(SolutionError, "关闭随从详情失败"):
            runner._try_evolve_candidates(1, ((1, None),))

    def test_post_play_evolution_prioritizes_storm_follower(self) -> None:
        backend = _EvolutionBackend(ally_count=2, recognition_results=(True,))
        runner = self._runner_with_backend(backend)

        with patch("runtime.battle_runner.time.sleep"):
            evolved = runner._try_evolve(_TurnSession(1, board=TurnBoard([
                Follower("10251120", False, Attack.BLOCKED), Follower("10253120", False),
            ])))

        self.assertTrue(evolved)
        self.assertEqual(backend.taps, [(730, 465)])
        self.assertEqual(
            backend.recognitions,
            [("识别_进化按钮", 900, 150)],
        )

    def test_opening_evolution_only_retries_on_new_candidates(self) -> None:
        for succeeds in (True, False):
            with self.subTest(succeeds=succeeds):
                backend = _EvolutionBackend(1, (succeeds, True))
                runner = self._runner_with_backend(backend)
                runner.policy = BattlePolicy(replace(runner.policy.profile, evolution=replace(
                    runner.policy.profile.evolution, after_play=False,
                )), runner.catalog)

                def add_body(session):
                    if backend.ally_count == 2:
                        return False
                    backend.ally_count = 2
                    session.board.after_play(runner.catalog.cards["10251120"], 1, 2, runner.catalog, set())
                    session.evolution_due = True
                    session.remaining_actions -= 1
                    return True

                with (
                    patch.object(backend, "dismiss_card_details", create=True, return_value=True),
                    patch.object(runner, "_play_one", side_effect=add_body),
                    patch.object(runner, "_attack_once", return_value=False),
                    patch("runtime.battle_runner.time.sleep"),
                ):
                    runner._execute_turn()
                self.assertEqual(backend.taps, [(640, 465)] if succeeds else [(640, 465), (730, 465)])

    def test_spent_storm_is_not_preferred_over_an_unused_attacker(self):
        backend = _EvolutionBackend(2, (True,))
        runner = self._runner_with_backend(backend)
        board = TurnBoard([Follower("10253120", False, Attack.SPENT), Follower()])
        with patch("runtime.battle_runner.time.sleep"):
            runner._try_evolve(_TurnSession(1, board=board))
        self.assertEqual(backend.taps, [(730, 465)])

    def test_attack_recalculates_source_layout_after_follower_dies(self) -> None:
        catalog = CardCatalogRepository.for_project(PROJECT_ROOT).load()
        profile = BattleProfileRepository.for_project(PROJECT_ROOT, catalog).load(
            "aggro_nightmare"
        )
        layout = BoardLayout.load(
            PROJECT_ROOT / "assets" / "resource" / "layouts" / "default.json"
        )
        backend = _AttackBackend()
        runner = BattleRunner(
            cast(MaaBackend, backend),
            layout,
            catalog,
            BattlePolicy(profile, catalog),
        )

        with patch("runtime.battle_runner.time.sleep"):
            session = _TurnSession(3)
            while runner._attack_once(session):
                pass

        enemy_leader = layout.fixed_point("enemy_leader")
        self.assertEqual(
            backend.swipes,
            [
                (820, 465, *enemy_leader, 350),
                (730, 465, *enemy_leader, 350),
                (550, 465, *enemy_leader, 350),
            ],
        )

    def test_after_play_evolution_waits_for_play_and_precedes_attacks(self) -> None:
        runner = self._runner_with_backend(_EvolutionBackend(0, ()))
        calls: list[str] = []
        with (
            patch.object(runner, "_play_one", side_effect=lambda session: calls.append("play")),
            patch.object(runner, "_try_evolve", side_effect=lambda session: calls.append("evolve")),
            patch.object(runner, "_attack_once", side_effect=lambda session: calls.append("attack")),
        ):
            runner._execute_turn()
        self.assertEqual(calls, ["play", "evolve", "attack"])

    def test_mulligan_order_ignores_ocr_heading_and_conflicting_labels(self):
        for labels, expected in ((("先手",), False), (("后手",), True), (("先手", "后手"), None), ((), None)):
            with self.subTest(labels=labels):
                backend = MagicMock(spec=MaaBackend)
                backend.is_stopping.return_value = False
                backend.verify.side_effect = [False, True, True]
                hits = tuple(SimpleNamespace(text=text) for text in labels)
                backend.recognize.return_value = SimpleNamespace(
                    hit=bool(hits), all_results=(SimpleNamespace(text="您的行动顺序"), *hits), filtered_results=hits,
                )
                runner = self._runner_with_backend(backend)
                with patch.object(runner, "_apply_mulligan"), patch("runtime.battle_runner.time.sleep"):
                    runner._prepare_initial_hand()
                self.assertIs(runner._going_second, expected)
                backend.tap_recognition.assert_called_once_with(TUTORIAL_MULLIGAN_READY, 3_000, 200)

    def test_mulligan_does_not_tap_a_fixed_point_when_the_button_disappears(self):
        backend = MagicMock(spec=MaaBackend)
        backend.is_stopping.return_value = False
        backend.verify.side_effect = [False, True]
        backend.tap_recognition.return_value = False
        runner = self._runner_with_backend(backend)
        with patch.object(runner, "_apply_mulligan"), self.assertRaisesRegex(SolutionError, "换牌确认失败"):
            runner._prepare_initial_hand()
        backend.tap_recognition.assert_called_once_with(TUTORIAL_MULLIGAN_READY, 3_000, 200)
        backend.tap.assert_not_called()

    def test_turn_order_skips_locked_buttons_even_with_extra_pp(self):
        for second, maximum, expected in (
            (None, 3, []), (False, 4, []), (True, 4, ["识别_进化按钮"]),
            (False, 6, ["识别_进化按钮"]), (True, 6, ["识别_超进化按钮"]),
            (False, 7, ["识别_超进化按钮"]), (None, 4, ["识别_进化按钮"]),
        ):
            with self.subTest(second=second, maximum=maximum):
                backend = _EvolutionBackend(1, (True,))
                backend.maximum = maximum
                runner = self._runner_with_backend(backend)
                runner._going_second = second
                runner.policy = BattlePolicy(replace(runner.policy.profile, evolution=replace(
                    runner.policy.profile.evolution, type_order=("super", "normal"),
                )), runner.catalog)
                with (patch.object(runner, "_play_one", return_value=False),
                      patch.object(runner, "_attack_once", return_value=False), patch("runtime.battle_runner.time.sleep")):
                    runner._execute_turn(maximum)
                self.assertEqual([node for node, *_ in backend.recognitions], expected)
                self.assertEqual(len(backend.taps), len(expected))

    def test_summons_do_not_shift_the_known_storm_identity_to_a_token(self) -> None:
        backend = _EvolutionBackend(ally_count=4, recognition_results=(True,))
        runner = self._runner_with_backend(backend)
        session = _TurnSession(1, board=TurnBoard([Follower("10253120", False)]))
        session.board.after_play(runner.catalog.cards["10851130"], 1, 4, runner.catalog, set())
        self.assertEqual([body.card_id for body in session.board.followers or ()], [
            "10253120", "10851130", "90051120", "90051120",
        ])
        with patch("runtime.battle_runner.time.sleep"):
            self.assertTrue(runner._try_evolve(session))
        self.assertEqual(backend.taps, [(400, 465)])

    def test_new_bats_only_attack_with_storm_grant(self):
        for card_id, bodies, expected_indexes in (("10851130", 3, []), ("10151110", 2, [2])):
            with self.subTest(card_id=card_id):
                backend = MagicMock(spec=MaaBackend)
                backend.probe.return_value = backend.verify.return_value = False
                backend.observe_board_state.return_value = ObservedBoardState(bodies, 0, (), (1,) * bodies)
                runner = self._runner_with_backend(backend)
                session = _TurnSession(3)
                session.board.after_play(runner.catalog.cards[card_id], 0, bodies, runner.catalog, set())
                with patch("runtime.battle_runner.time.sleep"):
                    runner._attack_once(session)
                self.assertEqual([call.args[:2] for call in backend.swipe.call_args_list], [
                    runner.layout.indexed_point("ally_followers", bodies, i) for i in expected_indexes
                ])

    def test_existing_body_is_preferred_over_new_conditional_storm(self) -> None:
        backend = _EvolutionBackend(ally_count=2, recognition_results=(True,))
        runner = self._runner_with_backend(backend)
        session = _TurnSession(1, board=TurnBoard([Follower(), Follower("10051130", False, Attack.UNCERTAIN)]))
        with patch("runtime.battle_runner.time.sleep"):
            runner._try_evolve(session)
        self.assertEqual(backend.taps, [(550, 465)])

    def test_known_storm_can_receive_evolution_before_existing_body(self) -> None:
        backend = _EvolutionBackend(ally_count=2, recognition_results=(True,))
        runner = self._runner_with_backend(backend)
        session = _TurnSession(1, board=TurnBoard([Follower(), Follower("10253120", False)]))
        with patch("runtime.battle_runner.time.sleep"):
            runner._try_evolve(session)
        self.assertEqual(backend.taps, [(730, 465)])

    def test_uncertain_body_changes_invalidate_evolution_identity(self) -> None:
        backend = _EvolutionBackend(ally_count=2, recognition_results=(True,))
        runner = self._runner_with_backend(backend)
        session = _TurnSession(1, board=TurnBoard([Follower("10253120", False), Follower()]))
        session.board.after_play(runner.catalog.cards["10253120"], 2, 2, runner.catalog, set())
        self.assertEqual(session.board.followers, [Follower(None, False, Attack.SPENT)] * 2)

    def test_attack_order_uses_stats_and_reindexes_after_middle_attacker_dies(self) -> None:
        backend = MagicMock(spec=MaaBackend)
        backend.probe.return_value = backend.verify.return_value = False
        backend.swipe.return_value = True
        backend.observe_board_state.side_effect = [
            ObservedBoardState(3, 1, (1,), (5, 1, 3)),
        ] + [ObservedBoardState(2, 0, (), (5, 3))] * 5
        runner = self._runner_with_backend(backend)
        with patch("runtime.battle_runner.time.sleep"):
            session = _TurnSession(3)
            while runner._attack_once(session):
                pass
        self.assertEqual([call.args[:2] for call in backend.swipe.call_args_list], [
            (640, 465), (730, 465), (550, 465),
        ])
        self.assertEqual(backend.swipe.call_args_list[0].args[2:4], (640, 265))
        self.assertEqual(backend.swipe.call_args_list[1].args[2:4], (640, 70))

    def test_attack_configuration_selects_highest_or_leftmost_and_otherwise_target(self) -> None:
        for order, first_x in (("highest_attack_first", 820), ("left_to_right", 460)):
            with self.subTest(order=order):
                backend = MagicMock(spec=MaaBackend)
                backend.probe.return_value = backend.verify.return_value = False
                backend.swipe.return_value = True
                backend.observe_board_state.return_value = ObservedBoardState(3, 1, (), (1, 2, 5))
                runner = self._runner_with_backend(backend)
                runner.policy = BattlePolicy(replace(runner.policy.profile, attack=replace(
                    runner.policy.profile.attack, attacker_order=order, otherwise="enemy_follower",
                )), runner.catalog)
                with patch("runtime.battle_runner.time.sleep"):
                    runner._attack_once(_TurnSession(1))
                backend.swipe.assert_called_once()
                self.assertEqual(backend.swipe.call_args_list[0].args, (first_x, 465, 640, 265, 350))

    def test_declining_ward_clear_does_not_waste_attacks_on_blocked_leader(self) -> None:
        backend = MagicMock(spec=MaaBackend)
        backend.probe.return_value = backend.verify.return_value = False
        backend.observe_board_state.return_value = ObservedBoardState(2, 1, (1,))
        runner = self._runner_with_backend(backend)
        runner.policy = BattlePolicy(replace(runner.policy.profile, attack=replace(
            runner.policy.profile.attack, clear_ward=False,
        )), runner.catalog)
        runner._attack_once(_TurnSession(3))
        backend.swipe.assert_not_called()


if __name__ == "__main__":
    unittest.main()
