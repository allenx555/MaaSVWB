from __future__ import annotations

import sys
import unittest
from dataclasses import replace
from pathlib import Path
from typing import cast
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))

from battle_engine.models import BattleProfile, BattleProfileError, BattleState, ObservedCard
from battle_engine.policy import BattlePolicy
from battle_engine.repository import BattleProfileRepository, CardCatalogRepository
from battle_engine.strategies import UNNAMED_CARD, UNNAMED_FOLLOWER
from runtime.backend import MaaBackend, ObservedBoardState
from runtime.battle_runner import BattleRunner, _TurnSession
from runtime.paths import load_layout
from runtime.runner_cli import parse_args, task_entry
from test_battle_integration import _BattleDevice


class MidrangeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cards = CardCatalogRepository.for_project(ROOT).load()
        cls.profiles = BattleProfileRepository.for_project(ROOT, cls.cards)
        cls.profile = cls.profiles.load("default_midrange")
        cls.policy = BattlePolicy(cls.profile, cls.cards)

    def test_dungeon_default_is_deckless_and_explicit_profile_wins(self):
        for flags, expected in (([], "default_midrange"), (["--profile", "aggro_nightmare"], "aggro_nightmare")):
            with patch("sys.argv", ["runner", "--task", "dungeon", "--execute", *flags]):
                entry, _, overrides = task_entry(parse_args(), None, None)
                params = overrides[entry]["custom_action_param"]
                self.assertEqual(params["profile"], expected)
                self.assertIsNone(params["deck_code"])
        self.assertFalse(self.profile.deck)
        self.assertFalse(self.profile.combos)
        with self.assertRaises(BattleProfileError):
            BattleProfile.from_dict(dict(schema_version=1, id="missing", name="missing", deck=[], cards={}))

    def test_curve_is_greedy_and_lethal_overrides_it(self):
        hand = (ObservedCard("10001110", 1, True, 2), ObservedCard("10153310", 2, True, 2),
                ObservedCard("10001130", 3, True, 3))
        state = BattleState(4, 4, False, hand, ally_health=10, enemy_health=10)
        self.assertEqual(self.policy.choose_mulligan_replacements(hand), ())
        plan = self.policy.choose_play_plan(state)
        assert plan is not None
        self.assertEqual(plan.steps[0].hand_index, 3)  # No search for a 2+2 combo.
        plan = self.policy.choose_play_plan(replace(state, enemy_health=5, ally_attacks=(2,)))
        assert plan is not None
        self.assertEqual(plan.attack_index, 1)
        plan = self.policy.choose_play_plan(replace(state, enemy_health=3, enemy_has_ward=True))
        assert plan is not None
        self.assertEqual(plan.steps[0].hand_index, 2)

    def test_no_guessing_at_unknown_spell_target_cost_or_self_damage(self):
        hand = (ObservedCard(UNNAMED_CARD, 1, True, 1), ObservedCard("10052310", 2, True, 2),
                ObservedCard("10551310", 3, True, 2), ObservedCard(UNNAMED_FOLLOWER, 4, True),
                ObservedCard("10153310", 5, True, 2))
        state = BattleState(2, 5, False, hand)
        self.assertIsNone(self.policy.choose_play_plan(state, extra_available=True))

    def test_unknown_follower_uses_live_cost_and_never_creates_a_named_deck(self):
        device = _BattleDevice(self.cards, ["10001110", "10001130"], energy=3)
        runner = BattleRunner(cast(MaaBackend, device), load_layout(ROOT), self.cards, self.policy)
        session = _TurnSession(4, followers=[], attack_flags=[])
        self.assertEqual(runner._deck_tracker.initial_counts, {})
        self.assertEqual(runner._deck_tracker.total_remaining, 40)
        with (
            patch.object(device, "hand_cost_gems", create=True,
                         side_effect=lambda frame: tuple((165 + 200 * i, 595, True) for i in range(len(device.hand)))),
            patch.object(runner._play_observer, "read_titles", return_value=None),
            patch("runtime.battle_runner.time.sleep"),
        ):
            runner._play_cards(session)
        self.assertEqual(device.played, ["10001110"])
        self.assertEqual(device.energy, 1)
        self.assertEqual(runner._deck_tracker.played_total, {})

    def test_summons_and_a_newly_visible_title_do_not_repeat_the_play(self):
        device = _BattleDevice(self.cards, ["10001110", "10001130"], energy=3)
        runner = BattleRunner(cast(MaaBackend, device), load_layout(ROOT), self.cards, self.policy)
        session = _TurnSession(4, followers=[], attack_flags=[])
        titles = runner._play_observer.read_titles
        with (
            patch.object(device, "hand_cost_gems", create=True, side_effect=lambda frame:
                         ((120, 590, True),) if device.played else ((165, 590, True), (365, 590, True))),
            patch.object(runner._play_observer, "read_titles", side_effect=lambda f: titles(f) if device.played else ()),
            patch.object(device, "observe_board_state", side_effect=lambda **kw:
                         ObservedBoardState(2 if device.played else 0, 0, ())),
            patch("runtime.battle_runner.time.sleep"),
        ):
            runner._play_cards(session)
        self.assertEqual(device.played, ["10001110"])
        self.assertEqual(len(session.followers or []), 2)

    def test_live_cost_overrides_base_and_is_rechecked_before_swiping(self):
        device = _BattleDevice(self.cards, ["10001110"], energy=3)
        runner = BattleRunner(cast(MaaBackend, device), load_layout(ROOT), self.cards, self.policy)
        with (patch.object(device, "hand_cost_gems", create=True, return_value=((120, 590, True),)),
              patch.object(runner._play_observer, "_cost_at", side_effect=[1, 4, 4]),
              patch("runtime.battle_runner.time.sleep")):
            runner._play_cards(_TurnSession(4))
        self.assertEqual(device.sources, [])
        self.assertEqual(device.energy, 3)
