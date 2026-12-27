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

from battle_engine.models import CardCatalog  # noqa: E402
from battle_engine.objectives import BattleGoals  # noqa: E402
from battle_engine.policy import BattlePolicy  # noqa: E402
from battle_engine.repository import BattleProfileRepository  # noqa: E402
from runtime.backend import LeaderHealth, MaaBackend, ObservedBoardState  # noqa: E402
from runtime.battle_runner import BattleRunner, _TurnSession  # noqa: E402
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

    def verify(self, _node, _frame):
        return False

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

    def recognize(self, _node, **_kwargs):
        return SimpleNamespace(hit=bool(self.hand), all_results=tuple(
            SimpleNamespace(text=self.catalog.cards[cid].name,
                            box=[150 + i * 200, 580, 100, 20])
            for i, cid in enumerate(self.hand)
        ))

    def observe_board_state(self, **_kwargs):
        return ObservedBoardState(sum(self.catalog.cards[cid].type == "follower" for cid in self.played), 0, ())

    def swipe(self, x1, _y1, _x2, _y2, _duration):
        index = (x1 - 200) // 200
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
            runner._play_cards(session)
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
            runner._play_cards(session)
            self.assertIn(runner.layout.fixed_point("ally_leader"), device.taps)
            self.assertNotIn(runner.layout.fixed_point("enemy_leader"), device.taps)

    def test_combo_does_not_continue_or_insert_single_when_energy_changes(self):
        with self.runner(["setup_spell", "basic_follower", "leader_burn"]) as (runner, device, session):
            device.energy_after_first = 1
            with self.assertRaisesRegex(SolutionError, "未确认出牌"):
                runner._play_cards(session)
            self.assertFalse(runner._deck_tracker.played_total)
            self.assertEqual(device.played, ["setup_spell"])

    def test_combo_with_repeated_card_rebinds_each_remaining_copy(self):
        profile = profile_data()
        profile["combos"][0]["steps"] = [{"card_id": "setup_spell"}, {"card_id": "setup_spell"}]
        with self.runner(["setup_spell", "basic_follower", "setup_spell"], profile=profile, energy=2) as (runner, device, session):
            runner._play_cards(session)
            self.assertEqual(device.played, ["setup_spell", "setup_spell"])
            self.assertEqual(device.sources, [200, 400])

    def test_insufficient_action_budget_selects_single_instead_of_starting_combo(self):
        profile = profile_data()
        profile["safety"]["max_actions_per_turn"] = 1
        with self.runner(["setup_spell", "leader_burn"], profile=profile) as (runner, device, session):
            runner._play_cards(session)
            self.assertEqual(device.played, ["leader_burn"])
            self.assertEqual(session.played_counts, {"leader_burn": 1})
            self.assertEqual(session.remaining_actions, 0)

    def test_lost_hand_after_confirmed_first_step_stops_incomplete_combo(self):
        profile = profile_data()
        profile["safety"]["max_actions_per_turn"] = 3
        with self.runner(["setup_spell", "leader_burn"], profile=profile) as (runner, device, session):
            observe = runner._observe_hand
            with (
                patch.object(runner, "_observe_hand", side_effect=lambda energy: None if device.played else observe(energy)),
                self.assertRaisesRegex(SolutionError, "组合尚未完成"),
            ):
                runner._play_cards(session)
            self.assertEqual(device.played, ["setup_spell"])
            self.assertEqual(session.played_counts, {"setup_spell": 1})
            self.assertEqual(session.remaining_actions, 2)

    def test_observation_failure_does_not_silently_abandon_combo(self):
        profile = profile_data()
        profile["safety"]["max_actions_per_turn"] = 3
        with self.runner(["setup_spell", "leader_burn"], profile=profile) as (runner, device, session):
            device.fail_observations_after_first = True
            with self.assertRaisesRegex(SolutionError, "未确认出牌"):
                runner._play_cards(session)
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
                    runner._play_cards(session)
                record_played.assert_not_called()
                probe.assert_called_once()
            self.assertEqual(runner._goals.spells, 2)
            self.assertEqual(device.sources, [200])

    def test_matching_observations_confirm_play_even_when_pixel_probe_times_out(self):
        with self.runner(["setup_spell", "leader_burn"]) as (runner, device, session):
            device.fail_changes = True
            with patch.object(runner._tracker_session, "record_played") as recorded:
                runner._play_cards(session)
            self.assertEqual([call.args[0] for call in recorded.call_args_list], ["setup_spell", "leader_burn"])

    def test_immediate_draw_of_same_card_requires_deck_and_energy_evidence(self):
        with self.runner(["setup_spell"], energy=1) as (runner, device, session):
            device.deck_count = 8
            device.draw = ["setup_spell"]
            runner._play_cards(session)
            self.assertEqual(runner._deck_tracker.played_total, {"setup_spell": 1})
            self.assertEqual(device.hand, ["setup_spell"])
            self.assertEqual(device.deck_count, 7)
        with self.runner(["setup_spell"], energy=1) as (runner, device, session):
            device.draw = ["setup_spell"]
            with self.assertRaisesRegex(SolutionError, "未确认出牌"):
                runner._play_cards(session)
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
                    runner._play_cards(session)
                self.assertFalse(runner._deck_tracker.played_total)
                self.assertEqual(device.played, [card])

    def test_cancel_during_confirmation_never_commits_or_follows_combo(self):
        with self.runner(["setup_spell", "leader_burn"]) as (runner, device, session):
            with (
                patch.object(device, "is_stopping", side_effect=lambda: bool(device.played)),
                self.assertRaisesRegex(SolutionError, "停止"),
            ):
                runner._play_cards(session)
            self.assertFalse(runner._deck_tracker.played_total)
            self.assertEqual(device.played, ["setup_spell"])

    def test_zero_cost_draw_without_other_evidence_cannot_advance(self):
        catalog = catalog_data()
        catalog["cards"][1]["base_cost"] = 0
        with self.runner(["setup_spell"], catalog=catalog, energy=0) as (runner, device, session):
            device.deck_count = 8
            device.draw = ["setup_spell"]
            with self.assertRaisesRegex(SolutionError, "未确认出牌"):
                runner._play_cards(session)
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
                runner._play_cards(session)
            self.assertFalse(runner._deck_tracker.played_total)
            self.assertEqual(device.sources, [200])

    def test_target_damage_observed_without_settlement_records_one_play(self):
        catalog = catalog_data()
        catalog["cards"][2]["effects"] = {"leader_damage": 3, "self_damage": 2}
        with self.runner(["leader_burn"], catalog=catalog, energy=2) as (runner, device, session):
            device.targeted["leader_burn"] = "enemy_leader"
            with patch.object(device, "read_leader_health", side_effect=[LeaderHealth(20, 20), LeaderHealth(18, 17)]):
                runner._play_cards(session)
            self.assertEqual(runner._deck_tracker.played_total, {"leader_burn": 1})
            self.assertEqual(device.played, ["leader_burn"])

    def test_single_card_can_target_ally_leader(self):
        profile = profile_data()
        profile["cards"]["leader_burn"]["target"] = {"type": "ally_leader"}
        catalog = catalog_data()
        catalog["cards"][2]["allowed_targets"].append("ally_leader")
        with self.runner(["leader_burn"], profile=profile, catalog=catalog, energy=2) as (runner, device, session):
            device.targeted["leader_burn"] = "ally_leader"
            runner._play_cards(session)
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
