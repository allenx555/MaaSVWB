from __future__ import annotations

from contextlib import contextmanager
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
from typing import cast
import unittest
from unittest.mock import MagicMock, patch

import numpy as np


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "agent"))

from battle_controls import BattleControls, CardInfo, Selection, controls  # noqa: E402
from battle_engine.models import CardCatalog  # noqa: E402
from battle_engine.objectives import BattleGoals  # noqa: E402
from battle_engine.policy import BattlePolicy  # noqa: E402
from battle_engine.repository import BattleProfileRepository, CardCatalogRepository  # noqa: E402
from battle_engine.turn_board import Attack  # noqa: E402
from pipeline_nodes import (  # noqa: E402
    BATTLE_DEFEAT, BATTLE_EXTRA_ENERGY, BATTLE_INTERRUPTION, BATTLE_PLAYER_TURN,
    BATTLE_VICTORY, DUNGEON_REPLAY, DUNGEON_RETURN, PUZZLE_MENU_BUTTON,
)
from routine import Platform  # noqa: E402
from routine.device import DeviceLease  # noqa: E402
from runtime.backend import LeaderHealth, MaaBackend, ObservedBoardState  # noqa: E402
from runtime.battle_runner import BattleOutcome, BattleRunner, _TurnSession  # noqa: E402
from runtime.dungeon_selection import NIGHTMARE_OPTIONS  # noqa: E402
from solution_engine.layout import BoardLayout  # noqa: E402
from solution_engine.models import SolutionError  # noqa: E402
from test_battle_engine import catalog_data, profile_data  # noqa: E402


class _BattleDevice:
    """Stateful device boundary; use the real OCR parser, policy and runner."""

    def __init__(self, catalog: CardCatalog, hand: list[str], energy: int = 3) -> None:
        self.catalog = catalog
        self.hand = list(hand)
        self.energy = energy
        self.played: list[str] = []
        self.sources: list[int] = []
        self.taps: list[tuple[int, int]] = []
        self.pending: str | None = None
        self.targeted: dict[str, str] = {}
        self.energy_after_first: int | None = None
        self.fail_changes = False
        self.fail_observations_after_first = False
        self.draw: list[str] = []
        self.deck_count: int | None = None

    def is_stopping(self):
        return False

    def verify(self, node, _frame):
        return node in {BATTLE_PLAYER_TURN, PUZZLE_MENU_BUTTON}

    def probe(self, node, frame):
        return self.verify(node, frame)

    def capture_frame(self):
        return None if self.fail_observations_after_first and self.played else object()

    def read_energy_points(self, **_kwargs):
        return self.energy, 3

    def read_hand_count(self, **_kwargs):
        return len(self.hand)

    def read_deck_count(self, **_kwargs):
        return self.deck_count

    def read_leader_health(self, **_kwargs):
        return LeaderHealth(20, 20)

    def hand_cost_gems(self, frame):
        return tuple((120 + i * 200, 590, self.catalog.cards[cid].type == "follower")
                     for i, cid in enumerate(self.hand))

    def recognize(self, node, **kwargs):
        if node == "识别_基础战斗手牌费用":
            roi = kwargs["override"][node]["roi"]
            index = round((roi[0] + roi[2] // 2 - 120) / 200)
            cost = self.catalog.cards[self.hand[index]].base_cost
            return SimpleNamespace(hit=True, best_result=SimpleNamespace(text=str(cost)))
        return SimpleNamespace(hit=bool(self.hand), all_results=tuple(
            SimpleNamespace(text=self.catalog.cards[cid].name,
                            box=[150 + i * 200, 580, 100, 20])
            for i, cid in enumerate(self.hand)
        ))

    def observe_board_state(self, **_kwargs):
        return ObservedBoardState(sum(self.catalog.cards[cid].type == "follower" for cid in self.played), 0, ())

    def swipe(self, x1, _y1, _x2, _y2, _duration):
        if _y1 == 465:
            return True  # Board attack, not another play from hand.
        index = round((x1 - 200) / 200)
        self.sources.append(x1)
        self.pending = self.hand[index]
        if self.pending not in self.targeted:
            self._commit()
        return True

    def tap(self, x, y):
        self.taps.append((x, y))
        if self.pending:
            self._commit()
        return True

    def _commit(self):
        assert self.pending is not None
        card_id = self.pending
        self.pending = None
        self.hand.remove(card_id)
        self.energy -= self.catalog.cards[card_id].base_cost
        self.played.append(card_id)
        if self.draw:
            self.hand.append(self.draw.pop(0))
            if self.deck_count is not None:
                self.deck_count -= 1
        if len(self.played) == 1 and self.energy_after_first is not None:
            self.energy = self.energy_after_first

    def wait_changed(self, *_args):
        return not self.fail_changes


class BattleIntegrationTests(unittest.TestCase):
    @contextmanager
    def nightmare(self, *, daily=False, with_code=False):
        catalog = CardCatalogRepository.for_project(PROJECT_ROOT).load()
        profile = BattleProfileRepository.for_project(PROJECT_ROOT, catalog).load("aggro_nightmare")
        policy = BattlePolicy(profile, catalog, options=NIGHTMARE_OPTIONS) if daily else BattlePolicy(profile, catalog)
        code = "2.5." + ".".join(
            catalog.cards[item.card_id].deck_code_id or "" for item in profile.deck for _ in range(item.copies)
        ) if with_code else None
        device = _BattleDevice(catalog, ["10251120", "10851120"], energy=2)
        layout = BoardLayout.load(PROJECT_ROOT / "assets/resource/layouts/default.json")
        runner = BattleRunner(cast(MaaBackend, device), layout, catalog, policy, deck_code=code)
        with patch("runtime.battle_runner.time.sleep"), patch("runtime.tracker_session.emit_deck_update"):
            yield runner, device, _TurnSession(profile.safety.max_actions_per_turn)

    def test_equal_cost_swap_before_dispatch_replans_in_manual_and_daily_dungeons(self):
        for mode in ("manual", "daily", "explicit"):
            with self.subTest(mode=mode), self.nightmare(
                daily=mode == "daily", with_code=mode == "explicit"
            ) as (runner, device, session):
                board = device.observe_board_state
                moved = False

                def swap(**kwargs):
                    nonlocal moved
                    if not moved and "frame" in kwargs:
                        device.hand.reverse()
                        moved = True
                    return board(**kwargs)

                with patch.object(device, "observe_board_state", side_effect=swap):
                    runner._run_actions(session)
                # Both have priority 610. Replanning picks the new leftmost card.
                self.assertEqual(device.played, ["10851120", "10251120"])
                self.assertEqual(session.played_counts, {"10251120": 1, "10851120": 1})
                if mode == "daily":
                    self.assertEqual(runner._deck_tracker.initial_counts, {})
                    self.assertEqual(runner._deck_tracker.unknown_count, 40)
                else:
                    self.assertEqual(runner._deck_tracker.played_total, session.played_counts)

    def test_same_cost_swipe_race_never_commits_an_ambiguous_or_contradictory_identity(self):
        for daily, folded in ((False, True), (True, True), (True, False)):
            with self.subTest(daily=daily, folded=folded), self.nightmare(daily=daily) as (runner, device, session):
                swipe, gems = device.swipe, device.hand_cost_gems
                runner._goals = BattleGoals(plays=2, followers=2)

                def shifted(*args):
                    if not device.played:
                        device.hand.reverse()
                    return swipe(*args)

                def visible(frame):
                    if folded and device.played and not runner._hand_expanded:
                        return ()
                    return gems(frame)

                with (
                    patch.object(device, "swipe", side_effect=shifted),
                    patch.object(device, "hand_cost_gems", side_effect=visible),
                ):
                    self.assertTrue(runner._play_one(session))
                    self.assertEqual(device.played, ["10851120"])
                    self.assertEqual(session.played_counts, {})
                    self.assertEqual(runner._deck_tracker.played_total, {})
                    self.assertEqual(runner._goals, BattleGoals(plays=2, followers=2))
                    self.assertEqual(session.board.indexes(Attack.UNCERTAIN), (1,))
                    runner._run_actions(session)
                self.assertEqual(device.played, ["10851120", "10251120"])
                self.assertEqual(session.played_counts, {"10251120": 1})
                self.assertEqual(runner._goals, BattleGoals(plays=1, followers=1))

    def test_nightmare_plays_known_card_first_then_uses_live_follower_slots(self):
        for daily in (False, True):
            with self.subTest(daily=daily), self.nightmare(daily=daily) as (runner, device, session):
                device.hand = ["10001110", "10501110", "10552310"]
                device.energy = 3
                titles = runner._play_observer.read_titles

                def partial(frame):
                    return tuple(t for t in titles(frame) or () if t.text == "挥毫的怪物")

                with patch.object(runner._play_observer, "read_titles", side_effect=partial):
                    runner._run_actions(session)
                self.assertEqual(device.played, ["10501110", "10001110"])
                self.assertEqual(session.played_counts, {"10501110": 1})
                self.assertEqual(device.hand, ["10552310"])
                self.assertEqual(device.energy, 0)

    def test_nightmare_without_any_title_uses_midrange_cost_order_and_skips_spells(self):
        with self.nightmare(daily=True) as (runner, device, session):
            device.hand = ["10251120", "10552310", "10001110"]
            device.energy = 3
            with patch.object(runner._play_observer, "read_titles", return_value=None):
                runner._run_actions(session)
            self.assertEqual(device.played, ["10001110", "10251120"])
            self.assertEqual(session.played_counts, {})
            self.assertEqual(runner._deck_tracker.played_total, {})
            self.assertEqual(device.hand, ["10552310"])

    def test_nightmare_fallback_respects_cost_type_space_and_targets(self):
        with self.nightmare() as (runner, device, session):
            device.hand = ["10001110", "10551310"]
            self.assertNotIn("10001110", runner.policy.playable_ids)
            runner._run_actions(session)
            self.assertEqual(device.played, ["10001110"])
            self.assertEqual(session.played_counts, {"10001110": 1})

        with self.nightmare(daily=True) as (runner, device, session):
            device.hand = ["10001120", "10551310"]
            for cost, follower, allies in ((None, True, 0), (2, False, 0), (2, True, 5)):
                with (
                    self.subTest(cost=cost, follower=follower, allies=allies),
                    patch.object(device, "hand_cost_gems", return_value=((120, 590, follower), (320, 590, False))),
                    patch.object(runner._play_observer, "_cost_at", return_value=cost),
                    patch.object(device, "observe_board_state", return_value=ObservedBoardState(allies, 0, ())),
                ):
                    self.assertFalse(runner._play_one(session))
            self.assertEqual(device.sources, [])

    def test_transient_energy_miss_after_play_never_replays_or_double_counts_it(self):
        with self.nightmare(with_code=True) as (runner, device, session):
            missed = False
            read = device.read_energy_points

            def energy(**kwargs):
                nonlocal missed
                if device.played and not missed and "frame" not in kwargs:
                    missed = True
                    return None
                return read(**kwargs)

            with patch.object(device, "read_energy_points", side_effect=energy):
                runner._run_actions(session)
            self.assertTrue(missed)
            self.assertEqual(device.played, ["10251120", "10851120"])
            self.assertEqual(runner._deck_tracker.played_total, {"10251120": 1, "10851120": 1})

    def test_unknown_same_cost_follower_cannot_explain_a_surviving_known_title(self):
        with self.nightmare() as (runner, device, session):
            swipe, titles = device.swipe, runner._play_observer.read_titles

            def shifted(*args):
                device.hand.reverse()
                return swipe(*args)

            with (
                patch.object(runner._play_observer, "read_titles", side_effect=lambda f: (titles(f) or ())[:1]),
                patch.object(device, "swipe", side_effect=shifted),
            ):
                self.assertTrue(runner._play_one(session))
            self.assertEqual(device.played, ["10851120"])
            self.assertEqual(session.played_counts, {})
            self.assertEqual(runner._deck_tracker.played_total, {})
            self.assertTrue(runner._play_one(session))
            self.assertEqual(device.played, ["10851120", "10251120"])
            self.assertEqual(session.played_counts, {"10251120": 1})

    def test_unconfirmed_consumption_finishes_only_this_turn_without_a_second_swipe(self):
        with self.nightmare(daily=True) as (runner, device, session):
            with patch.object(device, "swipe", return_value=True) as swipe:
                self.assertIsNone(runner._run_actions(session))
            swipe.assert_called_once()
            self.assertEqual(session.remaining_actions, 0)
            self.assertEqual(session.played_counts, {})
            runner._run_actions(_TurnSession(3))
            self.assertEqual(device.played, ["10251120", "10851120"])

    def test_generated_card_without_a_deck_change_allows_replanning_but_no_named_credit(self):
        with self.nightmare() as (runner, device, session):
            device.hand = ["10251120"]
            device.deck_count = 22
            commit = device._commit

            def generate():
                commit()
                if len(device.played) == 1:
                    device.hand.append("10851120")

            with patch.object(device, "_commit", side_effect=generate):
                runner._run_actions(session)
            self.assertEqual(device.played, ["10251120", "10851120"])
            self.assertEqual(session.played_counts, {"10851120": 1})
            self.assertEqual(runner._deck_tracker.played_total, session.played_counts)

    def test_incomplete_hand_count_allows_ending_only_a_confirmed_turn(self):
        for active in (False, True):
            with self.subTest(active=active), self.nightmare(daily=True) as (runner, device, session):
                with (
                    patch.object(device, "read_hand_count", return_value=None),
                    patch.object(device, "verify", side_effect=lambda node, _: node == BATTLE_PLAYER_TURN or
                                 active and node == PUZZLE_MENU_BUTTON),
                ):
                    if active:
                        self.assertIsNone(runner._run_actions(session))
                        self.assertEqual(session.remaining_actions, 0)
                    else:
                        with self.assertRaisesRegex(SolutionError, "未能重新确认己方回合"):
                            runner._run_actions(session)
                self.assertEqual(device.sources, [])

    def test_missing_bonus_replans_at_actual_energy_and_does_not_toggle_twice(self):
        with self.nightmare(daily=True) as (runner, device, session):
            device.hand = ["10001110"]
            device.energy = 1
            session.extra_available = True
            verify = device.verify
            with patch.object(device, "verify", side_effect=lambda n, f: n == BATTLE_EXTRA_ENERGY or verify(n, f)):
                self.assertIsNone(runner._run_actions(session))
            self.assertFalse(session.extra_available)
            self.assertEqual(device.taps.count(runner.layout.fixed_point("extra_energy")), 1)
            self.assertEqual(device.sources, [])

    def test_lethal_burn_waits_past_missing_hud_and_uses_only_observed_result(self):
        for node, outcome in ((BATTLE_VICTORY, BattleOutcome.VICTORY), (BATTLE_DEFEAT, BattleOutcome.DEFEAT),
                              (DUNGEON_REPLAY, BattleOutcome.SETTLED), (BATTLE_INTERRUPTION, BattleOutcome.UNKNOWN)):
            with self.subTest(node=node), self.nightmare(daily=True) as (runner, device, session):
                device.hand = ["10552310", "10251120"]
                frames = 0
                energy = device.read_energy_points

                def capture():
                    nonlocal frames
                    if device.played:
                        frames += 1
                    return object()

                def verify(key, frame):
                    return frames >= 9 and key in {DUNGEON_RETURN, node}

                with (
                    patch.object(device, "read_leader_health", return_value=LeaderHealth(16, 3)),
                    patch.object(device, "read_energy_points", side_effect=lambda **kw: None if frames else energy(**kw)),
                    patch.object(device, "capture_frame", side_effect=capture),
                    patch.object(device, "verify", side_effect=verify),
                ):
                    self.assertIs(runner._run_actions(session), outcome)
                self.assertEqual(frames, 9)
                self.assertEqual(device.played, ["10552310"])
                self.assertEqual(len(device.sources), 1)
                self.assertEqual(device.taps, [runner.layout.fixed_point("hand_expand")])
                self.assertEqual(session.played_counts, {})

    def test_prevented_lethal_can_resume_and_cancellation_interrupts_the_wait(self):
        for cancel in (False, True):
            with self.subTest(cancel=cancel), self.nightmare(daily=True) as (runner, device, session):
                device.hand = ["10552310", "10251120"]
                device.energy = 3
                with (
                    patch.object(device, "read_leader_health", return_value=LeaderHealth(16, 3)),
                    patch.object(device, "is_stopping", side_effect=lambda: cancel and bool(device.played)),
                ):
                    if cancel:
                        with self.assertRaisesRegex(SolutionError, "战斗已停止"):
                            runner._run_actions(session)
                        self.assertEqual(device.played, ["10552310"])
                    else:
                        self.assertIsNone(runner._run_actions(session))
                        self.assertEqual(device.played, ["10552310", "10251120"])
                        self.assertEqual(session.played_counts, {"10251120": 1})

    def test_stale_unstarted_combo_does_not_bind_the_replacement_hand(self):
        with self.runner(["setup_spell", "leader_burn"]) as (runner, device, session):
            board = device.observe_board_state

            def replace_setup(**kwargs):
                if "frame" in kwargs and not device.sources:
                    device.hand[0] = "basic_follower"
                return board(**kwargs)

            with patch.object(device, "observe_board_state", side_effect=replace_setup):
                runner._run_actions(session)
            self.assertEqual(device.played, ["basic_follower", "leader_burn"])
            self.assertEqual(session.played_counts, {"basic_follower": 1, "leader_burn": 1})
            self.assertEqual(runner._deck_tracker.played_total, session.played_counts)

    def test_combo_rebinds_the_first_swipe_after_cards_trade_positions(self):
        with self.runner(["setup_spell", "leader_burn"]) as (runner, device, session):
            board = device.observe_board_state

            def shift(**kwargs):
                if "frame" in kwargs and not device.sources:
                    device.hand[:] = ["leader_burn", "setup_spell"]
                return board(**kwargs)

            with patch.object(device, "observe_board_state", side_effect=shift):
                runner._run_actions(session)
            self.assertEqual(device.sources, [400, 200])
            self.assertEqual(device.played, ["setup_spell", "leader_burn"])

    def test_controller_failure_after_submission_never_replays_the_swipe(self):
        with self.runner(["setup_spell", "leader_burn"]) as (runner, device, session):
            swipe = device.swipe

            def uncertain(*args):
                swipe(*args)
                return False

            with (
                patch.object(device, "swipe", side_effect=uncertain),
                self.assertRaisesRegex(SolutionError, "使用卡牌失败"),
            ):
                runner._run_actions(session)
            self.assertEqual(device.played, ["setup_spell"])
            self.assertEqual(session.played_counts, {})
            self.assertEqual(runner._deck_tracker.played_total, {})

    def test_failed_title_probe_or_cancel_while_rechecking_never_swipes(self):
        for failure in ("titles", "conflicting_titles", "cost", "cost_missing", "cancel"):
            with self.subTest(failure=failure), self.nightmare(daily=True) as (runner, device, session):
                board, recognize = device.observe_board_state, device.recognize
                checked = None

                def preflight(**kwargs):
                    nonlocal checked
                    checked = kwargs.get("frame")
                    return board(**kwargs)

                def titles(*args, **kwargs):
                    if failure == "titles" and checked is not None and checked is kwargs.get("frame"):
                        return None
                    if (failure == "conflicting_titles" and args[0] == "识别_基础战斗手牌名称"
                            and not device.sources and checked is kwargs.get("frame")):
                        result = recognize(*args, **kwargs)
                        first, second = result.all_results
                        result.all_results += (SimpleNamespace(text=second.text, box=first.box),)
                        return result
                    if args[0] == "识别_基础战斗手牌费用" and checked is kwargs["frame"]:
                        if failure == "cost_missing":
                            return None
                        if failure == "cost":
                            return SimpleNamespace(hit=True, best_result=SimpleNamespace(text="2"))
                    return recognize(*args, **kwargs)

                with (
                    patch.object(device, "observe_board_state", side_effect=preflight),
                    patch.object(device, "recognize", side_effect=titles),
                    patch.object(device, "is_stopping", side_effect=lambda: failure == "cancel" and checked is not None),
                ):
                    if failure == "cancel":
                        with self.assertRaisesRegex(SolutionError, "停止"):
                            runner._run_actions(session)
                    else:
                        runner._run_actions(session)
                self.assertEqual(device.sources, [])
                self.assertEqual(session.played_counts, {})

    def test_pc_click_selection_preserves_play_confirmation_and_attack_dispatch(self):
        lease = DeviceLease("win32:123:456")
        lease.platform = Platform.WINDOWS
        lease.pointer_guard = MagicMock()
        with lease.borrow(), self.runner(["basic_follower"]) as (runner, device, session):
            controls.set(BattleControls(CardInfo.MIDDLE, Selection.CLICK))

            def select(source, target, *, attack):
                if not attack:
                    device.pending = device.hand[0]
                    device._commit()
                return True

            with (
                patch.object(device, "expand_hand_by_click", create=True, side_effect=lambda point: device.capture_frame()),
                patch.object(device, "click_selection", create=True, side_effect=select) as click,
                patch.object(device, "clear_card_hover", create=True, return_value=True),
                patch.object(device, "swipe") as swipe,
            ):
                runner._run_actions(session)
                self.assertEqual(device.played, ["basic_follower"])
                self.assertEqual(session.played_counts, {"basic_follower": 1})
                self.assertEqual(click.call_args_list[0].args[1], (640, 430))
                self.assertFalse(click.call_args_list[0].kwargs["attack"])
                self.assertTrue(runner._attack_once(_TurnSession(1)))
                self.assertTrue(click.call_args_list[-1].kwargs["attack"])
                swipe.assert_not_called()

    def test_pc_clears_hover_before_observation_and_never_replays_after_failure(self):
        lease = DeviceLease("win32:123:456")
        lease.platform = Platform.WINDOWS
        lease.pointer_guard = MagicMock()
        for cleared in (True, False):
            with (self.subTest(cleared=cleared), lease.borrow(),
                  self.runner(["basic_follower"]) as (runner, device, session),
                  patch.object(device, "clear_card_hover", create=True, return_value=cleared) as clear,
                  patch.object(device, "wait_changed", wraps=device.wait_changed) as wait):
                if cleared:
                    runner._run_actions(session)
                    wait.assert_called_once()
                else:
                    with self.assertRaisesRegex(SolutionError, "悬停"):
                        runner._run_actions(session)
                    wait.assert_not_called()
                    self.assertEqual(session.played_counts, {})
                clear.assert_called_once_with()
                self.assertEqual(device.played, ["basic_follower"])

    def test_explicit_invalid_code_never_falls_back_to_the_battle_profile(self):
        with self.nightmare() as (runner, device, _session):
            for code in ("", "invalid", "2.5.e3ls", "2.5." + ".".join(["missing"] * 40)):
                with self.subTest(code=code), self.assertRaisesRegex(ValueError, "牌组码"):
                    BattleRunner(runner.backend, runner.layout, runner.catalog, runner.policy, deck_code=code)
            self.assertEqual(device.taps, [])
            self.assertEqual(device.sources, [])

    def test_folded_hand_allows_unique_cost_and_generated_follower(self):
        with self.nightmare(daily=True) as (runner, device, session):
            device.hand = ["90051130", "10001130"]
            device.energy = 1
            gems = device.hand_cost_gems
            with patch.object(device, "hand_cost_gems", side_effect=lambda f: () if device.played else gems(f)):
                runner._run_actions(session)
            self.assertEqual(device.played, ["90051130"])
            self.assertEqual(session.played_counts, {"90051130": 1})

    def test_discounted_alternative_cannot_be_excluded_by_its_catalog_cost(self):
        for daily, other_cost, redraw in ((False, "1", False), (True, "1", False),
                                          (True, None, False), (True, "1", True)):
            with self.subTest(daily=daily, cost=other_cost, redraw=redraw), self.nightmare(
                daily=daily,
            ) as (runner, device, session):
                device.hand = ["10251120", "10001130"]
                device.energy_after_first = 1
                if redraw:
                    device.deck_count, device.draw = 18, ["10001130"]
                swipe, recognize = device.swipe, device.recognize
                costs = []

                def shifted(*args):
                    device.hand.reverse()
                    return swipe(*args)

                def read(node, **kwargs):
                    if node == "识别_基础战斗手牌费用":
                        costs.append(kwargs["frame"])
                        value = other_cost if kwargs["override"][node]["roi"][0] > 200 else "1"
                        return SimpleNamespace(hit=True, best_result=SimpleNamespace(text=value)) if value else None
                    if not redraw and device.played and not runner._hand_expanded:
                        return SimpleNamespace(hit=False)
                    return recognize(node, **kwargs)

                with (
                    patch.object(device, "swipe", side_effect=shifted),
                    patch.object(device, "recognize", side_effect=read),
                ):
                    self.assertTrue(runner._play_one(session))
                self.assertEqual(device.played, ["10001130"])
                self.assertEqual(session.played_counts, {})
                self.assertEqual(runner._deck_tracker.played_total, {})
                self.assertGreaterEqual(len(costs), 4)
                self.assertIs(costs[0], costs[1])
                self.assertIs(costs[2], costs[3])
                self.assertIsNot(costs[0], costs[2])

    def test_real_hand_ocr_distinguishes_strategy_cards_from_other_titles(self):
        with self.nightmare(daily=True) as (runner, device, _session):
            raw = json.loads((PROJECT_ROOT / "tests/fixtures/screens/fight3.json").read_text(encoding="utf-8"))
            detail = SimpleNamespace(hit=True, all_results=tuple(SimpleNamespace(**entry) for entry in raw))
            gems = ((340, 598, True), (469, 585, True), (625, 581, False), (767, 585, False), (908, 599, True))
            with (
                patch.object(device, "layout", runner.layout, create=True),
                patch.object(device, "hand_cost_gems", return_value=gems),
                patch.object(runner._play_observer, "_cost_at", side_effect=[4, 3, 2, 3, 4]),
                patch.object(device, "recognize", return_value=detail),
            ):
                cards = runner._play_observer.battle_cards(object(), energy=1, hand_count=5)
            self.assertIsNotNone(cards)
            assert cards is not None
            self.assertEqual([c.card.card_id for c in cards],
                             ["10001130", "10002110", "10551310", "11152310", "10001130"])
            self.assertNotIn("10551310", runner.policy.playable_ids)
            self.assertIn("11152310", runner.policy.playable_ids)

    @contextmanager
    def runner(self, hand, *, profile=None, catalog=None, energy=3):
        catalog = CardCatalog.from_dict(catalog or catalog_data())
        profile = profile or profile_data()
        # Compete with the second combo card, but not the complete combo.
        profile["cards"]["basic_follower"]["play_priority"] = 150
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "profile.json"
            path.write_text(json.dumps(profile, ensure_ascii=False), encoding="utf-8")
            loaded = BattleProfileRepository(path.parent, catalog).load_path(path)
            device = _BattleDevice(catalog, hand, energy)
            layout = BoardLayout.load(PROJECT_ROOT / "assets/resource/layouts/default.json")
            runner = BattleRunner(cast(MaaBackend, device), layout, catalog, BattlePolicy(loaded, catalog))
            with patch("runtime.battle_runner.time.sleep"), patch("runtime.tracker_session.emit_deck_update"):
                yield runner, device, _TurnSession(loaded.safety.max_actions_per_turn)

    def test_combo_finishes_before_higher_priority_single_and_rebinds_hand_indexes(self):
        with self.runner(["setup_spell", "basic_follower", "leader_burn"]) as (runner, device, session):
            device.targeted["leader_burn"] = "enemy_leader"
            runner._run_actions(session)
            self.assertEqual(device.played, ["setup_spell", "leader_burn"])
            self.assertEqual(device.sources, [200, 400])
            self.assertIn(runner.layout.fixed_point("enemy_leader"), device.taps)
            self.assertEqual(device.hand, ["basic_follower"])

    def test_combo_preserves_step_target_override(self):
        profile = profile_data()
        profile["combos"][0]["steps"][1]["target"] = {"type": "ally_leader"}
        catalog = catalog_data()
        catalog["cards"][2]["allowed_targets"].append("ally_leader")
        with self.runner(["setup_spell", "leader_burn"], profile=profile, catalog=catalog) as (runner, device, session):
            device.targeted["leader_burn"] = "ally_leader"
            runner._run_actions(session)
            self.assertIn(runner.layout.fixed_point("ally_leader"), device.taps)
            self.assertNotIn(runner.layout.fixed_point("enemy_leader"), device.taps)

    def test_combo_does_not_continue_or_insert_single_when_energy_changes(self):
        with self.runner(["setup_spell", "basic_follower", "leader_burn"]) as (runner, device, session):
            device.energy_after_first = 1
            with self.assertRaisesRegex(SolutionError, "未确认出牌"):
                runner._run_actions(session)
            self.assertFalse(runner._deck_tracker.played_total)
            self.assertEqual(device.played, ["setup_spell"])

    def test_combo_with_repeated_card_rebinds_each_remaining_copy(self):
        profile = profile_data()
        profile["combos"][0]["steps"] = [{"card_id": "setup_spell"}, {"card_id": "setup_spell"}]
        with self.runner(["setup_spell", "basic_follower", "setup_spell"], profile=profile, energy=2) as (runner, device, session):
            runner._run_actions(session)
            self.assertEqual(device.played, ["setup_spell", "setup_spell"])
            self.assertEqual(device.sources, [200, 400])

    def test_insufficient_action_budget_selects_single_instead_of_starting_combo(self):
        profile = profile_data()
        profile["safety"]["max_actions_per_turn"] = 1
        with self.runner(["setup_spell", "leader_burn"], profile=profile) as (runner, device, session):
            runner._run_actions(session)
            self.assertEqual(device.played, ["leader_burn"])
            self.assertEqual(session.played_counts, {"leader_burn": 1})
            self.assertEqual(session.remaining_actions, 0)

    def test_lost_hand_after_confirmed_first_step_stops_incomplete_combo(self):
        profile = profile_data()
        profile["safety"]["max_actions_per_turn"] = 3
        with self.runner(["setup_spell", "leader_burn"], profile=profile) as (runner, device, session):
            observe = runner._observe_hand
            with (
                patch.object(runner, "_observe_hand", side_effect=lambda energy, **kw: None if device.played else observe(energy, **kw)),
                self.assertRaisesRegex(SolutionError, "组合尚未完成"),
            ):
                runner._run_actions(session)
            self.assertEqual(device.played, ["setup_spell"])
            self.assertEqual(session.played_counts, {"setup_spell": 1})
            self.assertEqual(session.remaining_actions, 2)

    def test_observation_failure_does_not_silently_abandon_combo(self):
        profile = profile_data()
        profile["safety"]["max_actions_per_turn"] = 3
        with self.runner(["setup_spell", "leader_burn"], profile=profile) as (runner, device, session):
            device.fail_observations_after_first = True
            with self.assertRaisesRegex(SolutionError, "未确认出牌"):
                runner._run_actions(session)
            self.assertFalse(runner._deck_tracker.played_total)
            self.assertEqual(device.played, ["setup_spell"])

    def test_brightness_change_only_is_not_committed_or_followed_by_another_card(self):
        with self.runner(["setup_spell", "leader_burn"]) as (runner, device, session):
            runner._goals = BattleGoals(spells=2)
            before = np.full((720, 1280, 3), 110, dtype=np.uint8)
            after = before + 3
            context = MagicMock()
            context.tasker.stopping = False
            context.wait_freezes.return_value = False
            pixels = MaaBackend(context, runner.layout)

            def brightness():
                return after if device.sources else before

            def swallowed():
                device.pending = None

            def changed(*args):
                self.assertTrue(pixels.wait_changed(*args))
                return True

            with (
                patch.object(device, "_commit", side_effect=swallowed),
                patch.object(device, "capture_frame", side_effect=brightness),
                patch.object(pixels, "capture_frame", return_value=after),
                patch.object(device, "wait_changed", side_effect=changed) as probe,
                patch.object(runner._tracker_session, "record_played") as record_played,
            ):
                with self.assertRaisesRegex(SolutionError, "未确认出牌"):
                    runner._run_actions(session)
                record_played.assert_not_called()
                probe.assert_called_once()
            self.assertEqual(runner._goals.spells, 2)
            self.assertEqual(device.sources, [200])

    def test_matching_observations_confirm_play_even_when_pixel_probe_times_out(self):
        with self.runner(["setup_spell", "leader_burn"]) as (runner, device, session):
            device.fail_changes = True
            with patch.object(runner._tracker_session, "record_played") as recorded:
                runner._run_actions(session)
            self.assertEqual([call.args[0] for call in recorded.call_args_list], ["setup_spell", "leader_burn"])

    def test_immediate_draw_of_same_card_requires_deck_and_energy_evidence(self):
        with self.runner(["setup_spell"], energy=1) as (runner, device, session):
            device.deck_count = 8
            device.draw = ["setup_spell"]
            runner._run_actions(session)
            self.assertEqual(runner._deck_tracker.played_total, {"setup_spell": 1})
            self.assertEqual(device.hand, ["setup_spell"])
            self.assertEqual(device.deck_count, 7)
        with self.runner(["setup_spell"], energy=1) as (runner, device, session):
            device.draw = ["setup_spell"]
            with self.assertRaisesRegex(SolutionError, "未确认出牌"):
                runner._run_actions(session)
            self.assertFalse(runner._deck_tracker.played_total)

    def test_energy_conflict_no_follower_or_missing_target_effect_do_not_count(self):
        catalog = catalog_data()
        catalog["cards"][2]["effects"] = {"leader_damage": 3}
        for card in ("basic_follower", "setup_spell", "leader_burn"):
            with self.subTest(card=card), self.runner([card], catalog=catalog) as (runner, device, session):
                if card == "setup_spell":
                    device.energy_after_first = 3
                with (
                    patch.object(device, "observe_board_state", return_value=ObservedBoardState(0, 0, ())),
                    self.assertRaisesRegex(SolutionError, "未确认出牌"),
                ):
                    runner._run_actions(session)
                self.assertFalse(runner._deck_tracker.played_total)
                self.assertEqual(device.played, [card])

    def test_cancel_during_confirmation_never_commits_or_follows_combo(self):
        with self.runner(["setup_spell", "leader_burn"]) as (runner, device, session):
            with (
                patch.object(device, "is_stopping", side_effect=lambda: bool(device.played)),
                self.assertRaisesRegex(SolutionError, "停止"),
            ):
                runner._run_actions(session)
            self.assertFalse(runner._deck_tracker.played_total)
            self.assertEqual(device.played, ["setup_spell"])

    def test_zero_cost_draw_without_other_evidence_cannot_advance(self):
        catalog = catalog_data()
        catalog["cards"][1]["base_cost"] = 0
        with self.runner(["setup_spell"], catalog=catalog, energy=0) as (runner, device, session):
            device.deck_count = 8
            device.draw = ["setup_spell"]
            with self.assertRaisesRegex(SolutionError, "未确认出牌"):
                runner._run_actions(session)
            self.assertFalse(runner._deck_tracker.played_total)
            self.assertEqual(device.played, ["setup_spell"])

    def test_visible_wrong_remaining_copy_rejects_apparent_play(self):
        with self.runner(["setup_spell", "leader_burn"]) as (runner, device, session):
            def wrong_card():
                device.pending = None
                device.hand.remove("leader_burn")
                device.energy -= 1

            with (
                patch.object(device, "_commit", side_effect=wrong_card),
                self.assertRaisesRegex(SolutionError, "未确认出牌"),
            ):
                runner._run_actions(session)
            self.assertFalse(runner._deck_tracker.played_total)
            self.assertEqual(device.sources, [200])

    def test_self_damage_uses_the_post_play_hand_layout(self):
        catalog = catalog_data()
        catalog["cards"][0]["effects"] = {"self_damage": 1}
        for remaining in ([], ["leader_burn"]):
            with self.subTest(remaining=remaining), self.runner(
                ["basic_follower", *remaining], catalog=catalog, energy=1
            ) as (runner, device, session):
                def health(*, hand_expanded=False):
                    if not device.played:
                        return LeaderHealth(20, 10)
                    return LeaderHealth(19, 10) if hand_expanded == bool(remaining) else None

                with patch.object(device, "read_leader_health", side_effect=health):
                    runner._run_actions(session)
                self.assertEqual(device.played, ["basic_follower"])
                self.assertEqual(runner._deck_tracker.played_total, {"basic_follower": 1})

    def test_target_damage_observed_without_settlement_records_one_play(self):
        catalog = catalog_data()
        catalog["cards"][2]["effects"] = {"leader_damage": 3, "self_damage": 2}
        with self.runner(["leader_burn"], catalog=catalog, energy=2) as (runner, device, session):
            device.targeted["leader_burn"] = "enemy_leader"
            with patch.object(device, "read_leader_health", side_effect=[LeaderHealth(20, 20), LeaderHealth(18, 17)]):
                runner._run_actions(session)
            self.assertEqual(runner._deck_tracker.played_total, {"leader_burn": 1})
            self.assertEqual(device.played, ["leader_burn"])

    def test_single_card_can_target_ally_leader(self):
        profile = profile_data()
        profile["cards"]["leader_burn"]["target"] = {"type": "ally_leader"}
        catalog = catalog_data()
        catalog["cards"][2]["allowed_targets"].append("ally_leader")
        with self.runner(["leader_burn"], profile=profile, catalog=catalog, energy=2) as (runner, device, session):
            device.targeted["leader_burn"] = "ally_leader"
            runner._run_actions(session)
            self.assertEqual(device.played, ["leader_burn"])
            self.assertIn(runner.layout.fixed_point("ally_leader"), device.taps)

    def test_unsupported_effective_targets_are_rejected_before_device_actions(self):
        for location in ("default", "rule", "combo"):
            for target_type in ("enemy_follower", "ally_follower"):
                with self.subTest(location=location, target=target_type):
                    catalog = catalog_data()
                    catalog["cards"][2]["allowed_targets"].append(target_type)
                    profile = profile_data()
                    target = {"type": target_type, "selector": "lowest_defense"}
                    if location == "default":
                        catalog["cards"][2]["default_target"] = target_type
                        del profile["cards"]["leader_burn"]["target"]
                    elif location == "rule":
                        profile["cards"]["leader_burn"]["target"] = target
                    else:
                        profile["combos"][0]["steps"][1]["target"] = target
                    with patch.object(_BattleDevice, "swipe") as swipe, patch.object(_BattleDevice, "tap") as tap:
                        with self.assertRaisesRegex(SolutionError, "暂不支持出牌目标"):
                            with self.runner([], profile=profile, catalog=catalog):
                                self.fail("Unsupported profile was allowed to run")
                        swipe.assert_not_called()
                        tap.assert_not_called()


if __name__ == "__main__":
    unittest.main()
