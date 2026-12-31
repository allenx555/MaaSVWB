"""Offline checks for MCP match observations and single-dispatch inputs."""
from __future__ import annotations

import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from queue import Queue
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.maasvwb_mcp import battle, session
from battle_engine.models import ObservedCard
from battle_engine.observer import ObservedHandCard
from pipeline_nodes import (
    BATTLE_DEFEAT, BATTLE_END_CONFIRM, BATTLE_EXTRA_ENERGY, BATTLE_INTERRUPTION, BATTLE_MULLIGAN,
    BATTLE_MULLIGAN_NAMES, BATTLE_OPPONENT_TURN, BATTLE_PLAYER_TURN, BATTLE_TURN_ORDER, BATTLE_VICTORY,
    PUZZLE_OPERABLE, SUPER_EVOLVE_BUTTON, TUTORIAL_MULLIGAN_READY,
)
from routine.device import Cancelled
from runtime.backend import MaaBackend, ObservedBoardState
from runtime.hand_observer import BattleHand
from runtime.paths import load_layout


class BattleTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(battle, "time", wraps=battle.time)).sleep = Mock()
        self.backend = b = Mock(spec=MaaBackend)
        b.layout = load_layout(ROOT)
        self.frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        b.capture_frame.side_effect = lambda: self.frame.copy()
        b.is_stopping.return_value = False
        self.nodes = {}
        b.probe.side_effect = lambda node, frame: self.nodes.get(node, False)
        b.verify.side_effect = lambda node, frame: self.nodes.get(node, False) is True
        b.read_turn.return_value = BATTLE_PLAYER_TURN
        b.read_energy_points.return_value = (2, 3)
        b.read_hand_count.return_value = 2
        b.read_leader_health.return_value = None
        b.observe_board_state.return_value = ObservedBoardState(1, 2, (2,), (3,), (462, 813))
        b._follower_stat_peaks.return_value = (508,)
        self.match = battle.Battle(b)
        self.card = ObservedHandCard(ObservedCard("10001130", 1, True, 2), "A", (596, 665), 1)
        other = ObservedHandCard(ObservedCard(None, 2, False, 4), "B", (740, 665), 0)
        self.hand = Mock(return_value=BattleHand(True, (self.card, other)))
        self.match.hand.read_battle_hand = self.hand

    def act(self, view, action, **fields):
        step = dict(action=action, **fields)
        return self.match.dispatch(self.match.prepare(view, step), step)

    def test_disallowed_actions_and_parameters(self):
        for step in (dict(action="tap", x=20), dict(action="end_turn", index=1),
                     dict(action="play_card", index=True), dict(action="mulligan", index=5),
                     dict(action="attack", index=1, target="ally_leader"),
                     dict(action="select_target", target="enemy_follower"),
                     dict(action="select_target", target="enemy_leader", target_index=1),
                     dict(action="evolve", index=1, evolution_type="bad")):
            with self.subTest(step=step), self.assertRaises(ValueError):
                battle.validate_action(step)

    def test_mulligan_choice_and_confirmation(self):
        b = self.backend
        self.nodes.update({BATTLE_MULLIGAN: True, TUTORIAL_MULLIGAN_READY: True})
        b.read_turn.return_value = None
        titles = [SimpleNamespace(box=[430, 400, 100, 22], text="测试卡", score=.95)]
        b.recognize.side_effect = lambda node, frame: SimpleNamespace(
            hit=True, filtered_results={BATTLE_MULLIGAN_NAMES: titles,
                                        BATTLE_TURN_ORDER: [SimpleNamespace(text="后手")]}[node])
        view = self.match.read()
        opening = self.match.describe(view)
        self.assertEqual(opening["turn_order"], "后手")
        self.assertEqual([c["title"] for c in opening["opening"]], [None, "测试卡", None, None])
        after, evidence = self.act(view, "mulligan", index=2)
        self.assertEqual(evidence, "slot_changed")
        with self.assertRaisesRegex(ValueError, "已选择"):
            self.act(after, "mulligan", index=2)
        b.swipe.assert_called_once_with(476, 520, 476, 210, 450)

        def start(*args):
            self.nodes.clear()
            b.read_turn.return_value = BATTLE_PLAYER_TURN
            return True

        b.tap.side_effect = start
        playing, evidence = self.act(after, "confirm_mulligan")
        self.assertEqual((playing.phase, evidence), ("player", "mulligan_finished"))
        b.tap.assert_called_once_with(*b.layout.fixed_point("mulligan_confirm"))
        with self.assertRaises(ValueError):
            self.act(playing, "confirm_mulligan")

    def test_guard_rechecks_phase_board_and_local_pixels(self):
        view = self.match.read()
        for node, value in ((BATTLE_INTERRUPTION, None), (BATTLE_INTERRUPTION, True),
                            (PUZZLE_OPERABLE, True), (BATTLE_DEFEAT, True), (BATTLE_END_CONFIRM, True)):
            with self.subTest(node=node), patch.dict(self.nodes, {node: value}), self.assertRaises(ValueError):
                self.act(view, "end_turn")
        for method, value in (("read_turn", None), ("read_turn", BATTLE_OPPONENT_TURN),
                              ("read_energy_points", (3, 4)), ("read_hand_count", 3),
                              ("observe_board_state", None),
                              ("observe_board_state", ObservedBoardState(1, 2, (), (3,), (462, 813)))):
            with self.subTest(method=method), patch.object(self.backend, method, return_value=value), self.assertRaises(ValueError):
                self.act(view, "end_turn")
        self.frame[390:490, 510:600] = 250
        with self.assertRaisesRegex(ValueError, "局部"):
            self.act(view, "end_turn")
        self.backend.tap.assert_not_called()

    def test_last_second_turn_change_refuses_input(self):
        view = self.match.read()
        self.backend.read_turn.side_effect = [BATTLE_PLAYER_TURN, BATTLE_OPPONENT_TURN]
        with self.assertRaisesRegex(ValueError, "己方回合"):
            self.act(view, "end_turn")
        self.backend.tap.assert_not_called()

    def test_result_during_preflight_finishes_session_without_counting_a_move(self):
        commands = Queue()
        events = []

        def send(kind, **fields):
            events.append((kind, fields))
            if kind == "paused":
                self.nodes[BATTLE_DEFEAT] = True
                commands.put(dict(request="move", op="battle_action", pause_id=fields["pause_id"],
                                  step={"action": "end_turn"}))

        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        run = session.Session(folder, send, commands, until=None, idle=1)
        run.backend = self.backend
        self.backend.read_hand_count.return_value = 0
        run.run_battle()
        self.assertEqual([kind for kind, _ in events], ["paused", "progress"])
        result = events[-1][1]
        self.assertEqual((result["request"], result["completed_step"], result["last_action"]), ("move", 0, None))
        self.assertEqual(result["battle"], {"phase": "ended", "outcome": "defeat"})
        self.backend.tap.assert_not_called()

    def test_changes_during_hand_ocr_refuse_input(self):
        self.nodes[BATTLE_EXTRA_ENERGY] = True
        view = self.match.read()
        for node, value in ((BATTLE_EXTRA_ENERGY, False), (BATTLE_INTERRUPTION, True),
                            (BATTLE_END_CONFIRM, True), (BATTLE_OPPONENT_TURN, True)):
            with self.subTest(node=node), patch.dict(self.nodes):
                def change_during_ocr(*args, **kwargs):
                    self.nodes[node] = value
                    return self.hand.return_value

                self.hand.side_effect = change_during_ocr
                with self.assertRaises(ValueError):
                    self.match.prepare(view, {"action": "use_extra_energy"})
        self.backend.tap.assert_not_called()

    def test_mulligan_wait_does_not_reauthorize_confirmation(self):
        self.backend.read_turn.return_value = None
        self.nodes.update({BATTLE_MULLIGAN: True, TUTORIAL_MULLIGAN_READY: True, BATTLE_TURN_ORDER: True})
        view = self.match.read()
        with patch.object(battle.time, "monotonic", side_effect=[0, 4]):
            waiting, evidence = self.act(view, "confirm_mulligan")
        self.assertEqual((waiting.phase, evidence), ("waiting", "dispatched"))
        with self.assertRaises(ValueError):
            self.act(self.match.read(), "confirm_mulligan")
        self.backend.tap.assert_called_once()
        with patch.dict(self.nodes, {BATTLE_MULLIGAN: False}):
            self.backend.read_turn.return_value = BATTLE_OPPONENT_TURN
            self.assertEqual(self.match.read().phase, "opponent")
        self.backend.read_turn.return_value = None
        with self.assertRaisesRegex(RuntimeError, "另一局"):
            self.match.read()

    def test_new_mulligan_without_turn_order_ends_the_session_before_another_pause(self):
        commands = Queue()
        self.backend.read_hand_count.return_value = 0

        def send(kind, **fields):
            if kind == "paused":
                self.assertEqual(fields["battle"]["phase"], "player")
                self.backend.read_turn.return_value = None
                self.nodes.update({BATTLE_MULLIGAN: True, TUTORIAL_MULLIGAN_READY: True})
                commands.put(dict(request="refresh", op="battle_state", pause_id=fields["pause_id"]))

        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        run = session.Session(folder, send, commands, until=None, idle=1)
        run.backend = self.backend
        with self.assertRaisesRegex(RuntimeError, "另一局"):
            run.run_battle()
        self.backend.tap.assert_not_called()
        self.backend.swipe.assert_not_called()

    def test_exchange_text_alone_does_not_confirm_a_new_battle(self):
        self.match.read()
        self.nodes[BATTLE_MULLIGAN] = True
        self.backend.read_turn.return_value = None
        self.assertEqual(self.match.read().phase, "blocked")
        self.nodes[TUTORIAL_MULLIGAN_READY] = True
        self.backend.read_turn.return_value = BATTLE_PLAYER_TURN
        self.assertEqual(self.match.read().phase, "blocked")

    def test_hand_expansion_cost_and_slot_identity(self):
        with patch.object(self.match.hand, "read_battle_hand", return_value=BattleHand(False)):
            view = self.match.read()
            with self.assertRaises(ValueError):
                self.act(view, "play_card", index=1)
            self.act(view, "expand_hand")
        self.backend.tap.assert_called_once_with(*self.backend.layout.fixed_point("hand_expand"))
        view = self.match.read()
        hand = self.match.describe(view)["hand"]
        self.assertEqual(hand[0]["cost"], 2)
        self.assertEqual(hand[0]["known_rules"]["base_cost"], 4)
        self.assertIsNone(hand[1]["known_rules"])
        with self.assertRaises(ValueError):
            self.act(view, "play_card", index=2)
        changed = replace(self.card, card=replace(self.card.card, card_id=None))
        with patch.object(self.match.hand, "read_battle_hand", return_value=BattleHand(True, (changed,))):
            with self.assertRaises(ValueError):
                self.act(view, "play_card", index=1)
        _, evidence = self.act(view, "play_card", index=1)
        self.assertEqual(evidence, "dispatched")
        self.backend.swipe.assert_called_once_with(596, 665, 640, 430, 350)

    def test_ward_and_mixed_board_use_observed_centers(self):
        view = self.match.read()
        with self.assertRaisesRegex(ValueError, "守护"):
            self.act(view, "attack", index=1, target="enemy_leader")
        with self.assertRaises(ValueError):
            self.act(view, "attack", index=2, target="enemy_follower", target_index=2)
        self.act(view, "attack", index=1, target="enemy_follower", target_index=2)
        self.backend.swipe.assert_called_once_with(554, 465, 813, 265, 350)
        self.act(view, "select_target", target="enemy_follower", target_index=1)
        self.backend.tap.assert_called_once_with(462, 265)
        with patch.object(battle, "uses_pc_mouse", return_value=True):
            self.act(view, "select_target", target="ally_follower", target_index=1)
        self.backend.tap.assert_called_with(554, self.backend.layout.fixed_point("puzzle_attack_row")[1])

    def test_evolution_rechecks_turn_on_the_button_frame(self):
        b = self.backend
        view = self.match.read()
        b.recognize.return_value = SimpleNamespace(hit=True, box=SimpleNamespace(x=310, y=300, w=60, h=20))
        self.act(view, "evolve", index=1, evolution_type="super")
        b.open_card_details.assert_called_once_with(554, 465)
        self.assertEqual(b.recognize.call_args.args[0], SUPER_EVOLVE_BUTTON)
        b.tap.assert_called_once_with(340, 310)

        def expire(*args):
            b.read_turn.return_value = BATTLE_OPPONENT_TURN
            return True

        b.open_card_details.side_effect = expire
        with self.assertRaisesRegex(RuntimeError, "进化前"):
            self.act(view, "evolve", index=1)
        b.tap.assert_called_once()

    def test_extra_energy_requires_available_button_and_increment(self):
        with self.assertRaises(ValueError):
            self.act(self.match.read(), "use_extra_energy")
        self.nodes[BATTLE_EXTRA_ENERGY] = True
        self.backend.read_energy_points.side_effect = [(2, 3)] * 4 + [(3, 3)]
        after, evidence = self.act(self.match.read(), "use_extra_energy")
        self.assertEqual((after.energy, evidence), ((3, 3), "energy_increased"))
        self.backend.tap.assert_called_once_with(*self.backend.layout.fixed_point("extra_energy"))

    def test_end_turn_positive_prompt_at_most_once(self):
        b = self.backend
        b.read_energy_points.return_value = (10, 10)
        b.read_turn.side_effect = [BATTLE_PLAYER_TURN] * 6 + [BATTLE_OPPONENT_TURN]
        prompts = iter([False, False, False, True, True, True, False])
        b.probe.side_effect = lambda node, frame: next(prompts) if node == BATTLE_END_CONFIRM else False
        b.recognize.return_value = SimpleNamespace(
            hit=True, box=SimpleNamespace(x=700, y=510, w=100, h=80),
            filtered_results=[SimpleNamespace(text="结束回合", score=.98)])
        after, evidence = self.act(self.match.read(), "end_turn")
        self.assertEqual((after.phase, evidence), ("opponent", "turn_changed"))
        self.assertEqual(b.tap.call_args_list, [call(1170, 320), call(750, 550)])

    def test_end_turn_rejects_other_dialogs_and_ambiguous_buttons(self):
        b = self.backend
        for labels in (["结束游戏"], ["结束", "结束回合"]):
            with self.subTest(labels=labels), patch.dict(self.nodes):
                def end_turn(*args):
                    self.assertNotIn(BATTLE_END_CONFIRM, self.nodes, "unexpected second tap")
                    self.nodes[BATTLE_END_CONFIRM] = True
                    return True

                b.tap.side_effect = end_turn
                b.recognize.return_value = SimpleNamespace(
                    hit=True, box=SimpleNamespace(x=700, y=510, w=100, h=80),
                    filtered_results=[SimpleNamespace(text=text, score=.97) for text in labels])
                with self.assertRaisesRegex(RuntimeError, "确认按钮"):
                    self.act(self.match.read(), "end_turn")

    def test_end_turn_uses_the_first_two_result_frames(self):
        view = self.match.read()
        results = iter([BATTLE_VICTORY, BATTLE_DEFEAT])

        def capture():
            if self.backend.tap.called:
                self.nodes.clear()
                self.nodes[next(results, BATTLE_DEFEAT)] = True
            return self.frame.copy()

        self.backend.capture_frame.side_effect = capture
        after, evidence = self.act(view, "end_turn")
        self.assertEqual((after.phase, after.outcome, evidence), ("ended", "settled", "ended"))
        self.backend.tap.assert_called_once()

    def test_ambiguous_end_turn_is_never_repeated(self):
        self.backend.read_energy_points.return_value = (10, 10)
        view = self.match.read()
        with patch.object(battle.time, "monotonic", side_effect=[0, 1, 2, 13]):
            with self.assertRaisesRegex(RuntimeError, "未确认"):
                self.act(view, "end_turn")
        self.backend.tap.assert_called_once()

    def test_wait_respects_stop_and_conflicting_outcomes(self):
        self.nodes.update({BATTLE_DEFEAT: True, BATTLE_VICTORY: True})
        self.assertEqual(self.match.read().phase, "blocked")
        self.nodes.clear()
        self.backend.read_turn.return_value = BATTLE_OPPONENT_TURN
        self.backend.is_stopping.side_effect = [False, True]
        with self.assertRaises(Cancelled):
            self.match.read(15)
        self.backend.tap.assert_not_called()
        self.backend.swipe.assert_not_called()

    def test_offline_game_regions(self):
        import test_game_screens

        def check(backend, controller):
            match = battle.Battle(backend)
            own = match.describe(match.read())
            self.assertEqual((own["phase"], own["energy"]), ("player", (1, 1)))
            self.assertEqual([card["cost"] for card in own["hand"]], [4, 3, 2, 3, 4])
            controller.frame_name = "fight6"
            self.assertEqual(match.read().phase, "opponent")
            controller.frame_name = "settle"
            self.assertEqual(match.read().outcome, "settled")

        test_game_screens.GameScreenTests().run_probe(check)
