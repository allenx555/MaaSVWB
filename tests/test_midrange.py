from __future__ import annotations

import sys
import unittest
from dataclasses import replace
from pathlib import Path
from typing import cast
from unittest.mock import Mock, patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))

from battle_engine.models import BattleProfile, BattleProfileError, BattleState, ObservedCard
from battle_engine.policy import BattlePolicy
from battle_engine.repository import BattleProfileRepository, CardCatalogRepository
from battle_engine.models import CardRule
from battle_engine.observer import ObservedHandCard
from pipeline_nodes import BATTLE_HAND_NAMES
from runtime.hand_observer import CostHandObserver
from runtime.backend import MaaBackend, ObservedBoardState
from runtime.battle_runner import BattleRunner, _TurnSession
from runtime.paths import load_layout
from runtime.runner_cli import parse_args, task_entry
from test_battle_integration import _BattleDevice
from test_battle_tactics import _TacticsDevice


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
        hand = (ObservedCard(None, 1, True, 1, "other"), ObservedCard("10052310", 2, True, 2),
                ObservedCard("10551310", 3, True, 2), ObservedCard(None, 4, True, None, "follower"),
                ObservedCard("10153310", 5, True, 2))
        state = BattleState(2, 5, False, hand)
        self.assertIsNone(self.policy.choose_play_plan(state, extra_available=True))

    def test_coloured_spell_art_beside_the_gem_is_not_a_stat_badge(self):
        backend = MaaBackend(Mock(), load_layout(ROOT))
        image = np.zeros((720, 1280, 3), dtype=np.uint8)
        for x in (420, 550, 680):
            image[570:591, x-11:x+12] = (20, 180, 80)
            # All three have enough blue and red. Only the first has both
            # colours centred on the cost gem, as on a real follower.
            blue = x + (5 if x == 550 else -7)
            red = x + (5 if x == 680 else -7)
            image[615:640, blue:blue+14] = (200, 50, 20)
            image[648:673, red:red+14] = (20, 50, 200)
        self.assertEqual(backend.hand_cost_gems(image), (
            (420, 580, True), (550, 580, False), (680, 580, False),
        ))

    def test_wide_title_strip_is_limited_to_crowded_cost_hands(self):
        backend = Mock(layout=load_layout(ROOT))
        observer = CostHandObserver(backend, self.cards)
        frame = object()
        backend.recognize.return_value = None
        for count in (4, 5, 7, 4):
            backend.hand_cost_gems.return_value = [(250 + 106 * i, 582, True) for i in range(count)]
            with patch.object(observer, "_cost_at", return_value=2):
                hand = observer.read_battle_hand(frame, 3, hand_count=count)
            if hand is None:
                self.fail(f"Expected a readable hand with {count} cost gems")
            self.assertEqual(len(hand.cards), count)
            if count < 5:
                backend.recognize.assert_called_once_with(BATTLE_HAND_NAMES, frame=frame)
            else:
                backend.recognize.assert_called_once_with(
                    BATTLE_HAND_NAMES, frame=frame, override={BATTLE_HAND_NAMES: {"roi": [216, 545, 896, 90]}})
            backend.recognize.reset_mock()

    def test_clipped_title_is_tolerated_only_on_an_identical_unselected_slot(self):
        runner = BattleRunner(Mock(), load_layout(ROOT), self.cards, self.policy)
        hand = tuple(ObservedHandCard(ObservedCard(cid, i, True, 2, "follower"), cid,
                                      (x + 48, 665), 1, cost_center=(x, 580))
                     for i, (cid, x) in enumerate((("10001110", 400), ("10001130", 550)), 1))
        state = BattleState(3, 5, False, tuple(c.card for c in hand))
        image = np.zeros((720, 1280, 3), dtype=np.uint8)
        image[610:632, 400:620] = 128
        runner._last_hand_frame = image
        other = hand[1]
        clipped = replace(other, card=replace(other.card, card_id=None))

        def recheck(last, frame=image, selected=hand[0]):
            with patch.object(runner._play_observer, "battle_cards", return_value=(hand[0], last)):
                return runner._recheck_hand(frame, state, hand, selected, 2)

        self.assertEqual(recheck(clipped, image.copy()), (hand[0], clipped))
        self.assertIsNone(recheck(clipped, selected=other))
        self.assertIsNone(recheck(replace(clipped, cost_center=(565, 580))))
        for change in ({"card_id": "10001110"}, {"observed_cost": 1}, {"observed_type": "other"}):
            self.assertIsNone(recheck(replace(clipped, card=replace(clipped.card, **change))))
        different = image.copy()
        different[615, 580] = 255
        self.assertIsNone(recheck(clipped, different))
        image.fill(0)
        self.assertIsNone(recheck(clipped))

    def test_unknown_follower_uses_live_cost_and_never_creates_a_named_deck(self):
        device = _BattleDevice(self.cards, ["10001110", "10001130"], energy=3)
        runner = BattleRunner(cast(MaaBackend, device), load_layout(ROOT), self.cards, self.policy)
        session = _TurnSession(4)
        self.assertEqual(runner._deck_tracker.initial_counts, {})
        self.assertEqual(runner._deck_tracker.total_remaining, 40)
        with (
            patch.object(device, "hand_cost_gems", create=True,
                         side_effect=lambda frame: tuple((165 + 200 * i, 595, True) for i in range(len(device.hand)))),
            patch.object(runner._play_observer, "read_titles", return_value=None),
            patch.object(device, "read_hand_count", wraps=device.read_hand_count) as counts,
            patch("runtime.battle_runner.time.sleep"),
        ):
            runner._run_actions(session)
        self.assertEqual(device.played, ["10001110"])
        self.assertEqual(device.energy, 1)
        frames = [call.kwargs["frame"] for call in counts.call_args_list if "frame" in call.kwargs]
        self.assertEqual(len(frames), len(set(frames)))
        self.assertEqual(runner._deck_tracker.played_total, {})

    def test_summons_and_a_newly_visible_title_do_not_repeat_the_play(self):
        device = _BattleDevice(self.cards, ["10001110", "10001130"], energy=3)
        runner = BattleRunner(cast(MaaBackend, device), load_layout(ROOT), self.cards, self.policy)
        session = _TurnSession(4)
        titles = runner._play_observer.read_titles
        with (
            patch.object(device, "hand_cost_gems", create=True, side_effect=lambda frame:
                         ((120, 590, True),) if device.played else ((165, 590, True), (365, 590, True))),
            patch.object(runner._play_observer, "read_titles", side_effect=lambda f: titles(f) if device.played else ()),
            patch.object(device, "observe_board_state", side_effect=lambda **kw:
                         ObservedBoardState(2 if device.played else 0, 0, ())),
            patch("runtime.battle_runner.time.sleep"),
        ):
            runner._run_actions(session)
        self.assertEqual(device.played, ["10001110"])
        self.assertEqual(len(session.board.followers or []), 2)

    def test_recognized_title_keeps_its_rule_without_assuming_mechanics(self):
        key = "10001120"
        profile = replace(self.profile, cards={key: CardRule(enabled=False)})
        policy = BattlePolicy(profile, self.cards)
        device = _BattleDevice(self.cards, [key], energy=2)
        observer = CostHandObserver(cast(MaaBackend, device), self.cards)
        for follower in (True, False):
            with patch.object(device, "hand_cost_gems", create=True, return_value=((120, 590, follower),)), \
                    patch.object(observer, "_cost_at", return_value=2):
                hand = observer.battle_cards(object(), 2)
            assert hand
            self.assertEqual(hand[0].card.card_id, key)
            state = BattleState(2, 5, False, (hand[0].card,))
            self.assertIsNone(policy.choose_play_plan(state))
            self.assertEqual(self.policy.choose_play_plan(state) is not None, follower)

    def test_verified_zero_cost_card_is_not_a_name_only_entry(self):
        key = "10153310"
        definition = replace(self.cards.cards[key], base_cost=0)
        catalog = replace(self.cards, cards={key: definition})
        device = _BattleDevice(catalog, [key], energy=0)
        observer = CostHandObserver(cast(MaaBackend, device), catalog)
        with patch.object(device, "hand_cost_gems", create=True, return_value=((120, 590, False),)):
            cards = observer.battle_cards(object(), 0)
        assert cards
        state = BattleState(0, 5, False, (cards[0].card,), ally_health=4, enemy_health=3)
        plan = BattlePolicy(self.profile, catalog).choose_play_plan(state)
        self.assertEqual(plan and plan.reason, "lethal:direct_damage")

    def test_zero_energy_observes_once_until_a_draw_or_combat_changes_the_board(self):
        for changes in ("none", "combat", "draw"):
            with self.subTest(changes=changes):
                d = _TacticsDevice(self.cards, ["10001110", "10001130"], 4, 0)
                d.ward = d.die_on_first_attack = changes == "combat"
                d.deck_count = 20
                runner = BattleRunner(cast(MaaBackend, d), d.layout, self.cards, self.policy)
                original = d.swipe

                def attack(*args):
                    ok = original(*args)
                    if changes == "draw" and len(d.attack_attempts) == 1:
                        d.hand.append("10001110")
                        d.deck_count = 19
                    return ok

                with (
                    patch.object(d, "swipe", side_effect=attack),
                    patch.object(d, "hand_cost_gems", create=True, side_effect=lambda frame:
                                 tuple((120 + i * 200, 590, True) for i in range(len(d.hand)))),
                    patch.object(runner._play_observer, "read_titles", return_value=None) as titles,
                    patch("runtime.battle_runner.time.sleep"), patch("runtime.tracker_session.emit_deck_update"),
                ):
                    runner._execute_turn(3)
                self.assertEqual(len(d.attack_attempts), 4)
                titles.assert_not_called()
                self.assertEqual(len(d.taps), 1 if changes == "none" else 2)

    def test_live_cost_overrides_base_and_is_rechecked_before_swiping(self):
        device = _BattleDevice(self.cards, ["10001110"], energy=3)
        runner = BattleRunner(cast(MaaBackend, device), load_layout(ROOT), self.cards, self.policy)
        with (patch.object(device, "hand_cost_gems", create=True, return_value=((120, 590, True),)),
              patch.object(runner._play_observer, "_cost_at", side_effect=[1, 4, 4]),
              patch("runtime.battle_runner.time.sleep")):
            runner._run_actions(_TurnSession(4))
        self.assertEqual(device.sources, [])
        self.assertEqual(device.energy, 3)
