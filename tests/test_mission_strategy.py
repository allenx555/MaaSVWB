from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock, patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))

from battle_engine.models import BattleState, ObservedCard
from battle_engine.objectives import BattleGoals
from battle_engine.observer import HandText
from battle_engine.policy import BattlePolicy
from battle_engine.repository import BattleProfileRepository, CardCatalogRepository
from daily.observation import Mission
from daily.planner import MatchChoice, choose_match
from pipeline_nodes import BATTLE_PLAYER_TURN
from runtime.backend import MaaBackend, ObservedBoardState
from battle_engine.turn_board import Attack, Follower, TurnBoard
from runtime.battle_runner import BattleRunner, _TurnSession
from runtime.dungeon_selection import DUNGEON_SUPPLEMENTS, NIGHTMARE_OPTIONS
from battle_engine.strategies import BattleOptions
from solution_engine.layout import BoardLayout


def target(label, current, total, **changes):
    return replace(Mission(label, "manual", label, current, total, "battle", 0.99), **changes)


def hand(*ids):
    return tuple(ObservedCard(cid, index, True) for index, cid in enumerate(ids, 1))


class MissionStrategyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cards = CardCatalogRepository.for_project(ROOT).load()
        cls.profile = BattleProfileRepository.for_project(ROOT, cls.cards).load("aggro_nightmare")
        cls.plain = BattlePolicy(cls.profile, cls.cards)
        cls.daily = BattlePolicy(cls.profile, cls.cards, options=NIGHTMARE_OPTIONS)
        cls.layout = BoardLayout.load(ROOT / "assets/resource/layouts/default.json")

    def choose(self, goals, energy, *ids, policy=None, **changes):
        state = BattleState(energy, 5, False, hand(*ids), ally_health=16, enemy_health=14, goals=goals)
        plan = (policy or self.daily).choose_play_plan(replace(state, **changes))
        return plan.steps[0].card_id if plan else None

    def test_overlap_only_counts_largest_remaining_need_and_excludes_pvp(self):
        tasks = (target("使用20次随从", 2, 20), target("使用法术10次", 7, 10),
                 target("使用8次法术", 4, 8), target("在对战中累计使用护符3次", 1, 3),
                 target("抽取30张卡牌", 10, 30), target("进化或超进化10次", 1, 10),
                 target("使用卡牌50次", 30, 50), target("在随机对战中使用90次法术", 0, 90, mode="pvp"),
                 target("使用80次随从", 0, 80, confidence=0.6), target("不使用法术", 0, 1))
        choice = choose_match(tasks, ("dungeon",), {"dungeon"}, set())
        assert choice is not None
        self.assertEqual(choice.battle_goals(), BattleGoals(followers=18, spells=4, amulets=2,
                                                           draws=20, evolutions=9, plays=20))
        self.assertEqual(MatchChoice("dungeon", tasks).battle_goals(), choice.battle_goals())

    def test_victories_and_no_mission_keep_original_priority(self):
        goals = MatchChoice("dungeon", (target("在对战中胜利3次", 0, 3),)).battle_goals()
        self.assertFalse(goals.active)
        for policy in (self.plain, self.daily):
            self.assertEqual(self.choose(goals, 3, "10153310", "10153140", policy=policy), "10153140")
            self.assertEqual(self.choose(BattleGoals(spells=1), 3, "10153310", "10153140",
                                         policy=policy), "10153310")

    def test_direct_lethal_and_hp_limits_take_precedence_over_goals(self):
        self.assertEqual(self.choose(BattleGoals(followers=3), 3, "10153140", "10153310",
                                     enemy_health=3), "10153310")
        for hp in (None, 1, 2):
            self.assertEqual(self.choose(BattleGoals(spells=1), 3, "10153310", "10153140",
                                         ally_health=hp), "10153140")
        self.assertIsNone(self.choose(BattleGoals(spells=2), 2, "10552310", ally_health=8))
        self.assertIsNone(self.choose(BattleGoals(spells=2), 3, "11152310", ally_health=3))

    def test_plans_across_hand_and_caps_remaining_plays(self):
        goals = BattleGoals(followers=2)
        ids = ("10153140", "10251120", "10851120")
        self.assertIn(self.choose(goals, 3, *ids), ids[1:])
        self.assertEqual(self.choose(goals, 3, *ids, board_slots=1), ids[0])
        self.assertEqual(self.choose(goals, 3, *ids, remaining_actions=1), ids[0])
        self.assertEqual(self.choose(replace(goals, followers=1), 3, *ids), ids[0])
        self.assertIsNone(self.choose(goals, 3, *ids, board_slots=0))
        mixed = BattleGoals(followers=1, spells=1, plays=2)
        self.assertEqual(self.choose(mixed, 3, *ids, "10153310"), "10153310")
        left = mixed.after_play(self.cards.cards["10153310"])
        self.assertEqual(left, BattleGoals(followers=1, plays=1))
        self.assertEqual(left.after_play(self.cards.cards[ids[1]]), BattleGoals())

    def test_draw_and_evolution_are_opportunities_not_automatic_credit(self):
        draw = BattleGoals(draws=1)
        self.assertEqual(self.choose(draw, 4, "10253120", "10651110"), "10651110")
        for hp in (1, None):
            self.assertIsNone(self.choose(draw, 2, "10651110", ally_health=hp))
        self.assertEqual(draw.after_play(self.cards.cards["10651110"]), draw)
        evolve = BattleGoals(evolutions=1)
        self.assertEqual(self.choose(evolve, 2, "10153310", "10501110"), "10501110")
        self.assertEqual(self.choose(evolve, 2, "10153310", "10501110", board_slots=4), "10153310")
        self.assertEqual(evolve.after_evolution(), BattleGoals())

    def test_mulligan_handles_unknown_cards_and_keeps_useful_cards(self):
        seen = hand("10251120", "10153310", "10253120", "not_in_deck")
        self.assertEqual(self.plain.choose_mulligan_replacements(seen), ())
        self.assertEqual(self.daily.choose_mulligan_replacements(seen, goals=BattleGoals(spells=5)), (3,))
        self.assertEqual(self.daily.choose_mulligan_replacements(hand("10052110", "10651110", "10253120"),
                         goals=BattleGoals(draws=1)), (3,))

    def test_supplements_are_local_to_daily_and_no_target_is_guessed(self):
        for cid in DUNGEON_SUPPLEMENTS:
            with self.subTest(card=cid):
                card = self.cards.cards[cid]
                self.assertGreater(card.base_cost, 0)
                self.assertEqual(card.default_target.type, "none")
                self.assertIsNone(self.choose(BattleGoals(), card.base_cost, cid, policy=self.plain))
                self.assertEqual(self.choose(BattleGoals(), card.base_cost, cid), cid)
        self.assertIsNone(self.choose(BattleGoals(spells=2), 6, "10052310", "10551310", "10051310"))

    def test_daily_observer_rejects_short_ambiguous_names_and_does_not_assume_deck(self):
        runner = BattleRunner(MagicMock(), self.layout, self.cards, self.daily, goals=BattleGoals(spells=2))
        texts = tuple(HandText(t, x, 574, 88, 18) for x, t in enumerate(
            ("怪物的复活", "黑夜鬼人", "激震的歌利亚", "残虐", "卡牌"), 1))
        seen = runner._play_observer.parse_battle_cards(tuple(replace(t, x=t.x * 140) for t in texts), 3)
        self.assertEqual([(s.card.card_id, s.card.playable) for s in seen],
                         [("11152310", True), ("10051120", True), ("10001130", False)])
        self.assertEqual(runner._deck_tracker.remaining, {})
        runner._goals = BattleGoals()
        with patch("runtime.tracker_session.emit_deck_update"):
            runner.reset_tracker()
        self.assertEqual(runner._goals, BattleGoals(spells=2))

    def test_extra_card_pool_alone_does_not_change_mulligan_tracker_or_self_damage(self):
        policy = BattlePolicy(self.profile, self.cards, options=BattleOptions(extra_cards=DUNGEON_SUPPLEMENTS))
        runner = BattleRunner(MagicMock(), self.layout, self.cards, policy)
        self.assertTrue(runner._deck_tracker.initial_counts)
        self.assertIn("10051120", policy.playable_ids)
        self.assertIsNotNone(policy.choose_play_plan(BattleState(3, 5, False, hand("10051120"))))
        self.assertIsNone(self.daily.choose_play_plan(BattleState(3, 5, False, hand("10051120"))))
        self.assertEqual(policy.choose_mulligan_replacements(hand("10052110")), (1,))
        self.assertEqual(self.daily.choose_mulligan_replacements(hand("10052110")), ())

    def test_crowded_hand_accepts_only_unique_high_confidence_prefixes(self):
        runner = BattleRunner(MagicMock(), self.layout, self.cards, self.daily)
        texts = tuple(HandText(name, 250 + i * 95, 570, 68, 18, score)
                      for i, (name, score) in enumerate([
                          ("激震的", 0.99), ("煌响使者", 0.99), ("奥夜花", 1.0), ("怪物的", 0.98),
                          ("激震的歌", 0.86), ("捕食昊", 0.88), ("煌响使者", 0.97), ("不屈的", 0.87)]))
        self.assertEqual([item.card.card_id for item in runner._play_observer.parse_battle_cards(texts, 4)],
                         ["10001130", "10002110", "11152310", "10002110"])
        self.assertEqual(runner._play_observer.parse_battle_cards(texts[:1], 4), ())
        self.assertEqual(runner._read_mulligan(texts, source_y=400), ())

    def test_amulet_between_followers_does_not_shift_ward_target(self):
        frame = np.full((720, 1280, 3), [190, 80, 45], dtype=np.uint8)
        for x in (340, 490, 790, 940):
            frame[258:302, x+38:x+55] = [25, 45, 180]
        frame[258:302, 678:695] = [55, 94, 140]  # countdown, not a red health badge
        for x in (340, 640, 790):
            for dx in (-40, 40):
                frame[175:256, x+dx-8:x+dx+8] = [44, 246, 195]
        frame[185:257, 900:922] = [44, 246, 195]  # only one side is lit
        backend = MaaBackend(MagicMock(), self.layout)
        with patch.object(backend, "capture_frame", return_value=frame) as capture:
            board = backend.observe_board_state()
            capture.assert_called_once()
        assert board is not None
        self.assertEqual(board.enemy_count, 4)
        self.assertEqual(board.enemy_ward_indexes, (1, 3))
        self.assertAlmostEqual(board.enemy_centers[2], 790, delta=2)

    def test_partial_defence_badge_requires_a_new_frame(self):
        frame = np.full((720, 1280, 3), [190, 80, 45], dtype=np.uint8)
        frame[270:288, 678:695] = [25, 45, 180]
        backend = MaaBackend(MagicMock(), self.layout)
        with patch.object(backend, "capture_frame", return_value=frame):
            self.assertIsNone(backend.observe_board_state())

    def test_skip_evolution_needing_manual_enemy_selection(self):
        backend = MagicMock()
        runner = BattleRunner(backend, self.layout, self.cards, self.daily, goals=BattleGoals(evolutions=1))
        session = _TurnSession(1, board=TurnBoard([Follower("10751120", False, Attack.BLOCKED),
                                                  Follower("10001130", False, Attack.BLOCKED)]))
        backend.is_stopping.return_value = backend.probe.return_value = False
        backend.verify.side_effect = lambda node, frame: node == BATTLE_PLAYER_TURN
        backend.read_energy_points.return_value = (1, 6)
        backend.observe_board_state.return_value = ObservedBoardState(2, 1, ())
        with patch("runtime.battle_runner.time.sleep"):
            self.assertTrue(runner._try_evolve(session))
        backend.open_card_details.assert_called_once_with(*self.layout.indexed_point("ally_followers", 2, 2))
        self.assertEqual(runner._goals.evolutions, 0)

    def test_attack_uses_observed_center_when_a_slot_is_missing(self):
        backend = MagicMock()
        runner = BattleRunner(backend, self.layout, self.cards, self.daily)
        backend.probe.return_value = backend.verify.return_value = False
        backend.observe_board_state.return_value = ObservedBoardState(1, 4, (3,), (2,), (340, 490, 790, 940))
        with patch("runtime.battle_runner.time.sleep"):
            self.assertTrue(runner._attack_once(_TurnSession(1)))
        self.assertEqual(backend.swipe.call_args.args[2], 790)
