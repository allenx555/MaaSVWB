from __future__ import annotations

import sys
import unittest
from dataclasses import replace
from pathlib import Path
from typing import cast
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "agent"))

from battle_engine.models import BattleProfile, BattleState, CardCatalog, ObservedCard  # noqa: E402
from battle_engine.policy import BattlePolicy  # noqa: E402
from runtime.backend import LeaderHealth, MaaBackend, ObservedBoardState  # noqa: E402
from runtime.battle_runner import BattleOutcome, BattleRunner, TurnReady  # noqa: E402
from solution_engine.layout import BoardLayout  # noqa: E402
from solution_engine.models import SolutionError  # noqa: E402
from test_battle_engine import catalog_data, profile_data  # noqa: E402
from test_battle_integration import _BattleDevice  # noqa: E402


class _TacticsDevice(_BattleDevice):
    def __init__(self, catalog: CardCatalog, hand: list[str], bodies: int, energy: int, enemy_health: int = 20):
        super().__init__(catalog, hand, energy)
        self.bodies = list(range(bodies))
        self.next_body = bodies
        self.enemy_health = enemy_health
        self.ally_health = 20
        self.ward = True
        self.die_on_first_attack = True
        self.draw_on_death: str | None = None
        self.attack_attempts: list[int] = []
        self.actions: list[str] = []
        self.extra = False
        self.activate = True
        self.prevent_attack = False
        self.attack_values: dict[int, int] = {}
        self.layout = BoardLayout.load(PROJECT_ROOT / "assets/resource/layouts/default.json")

    def is_stopping(self):
        return False

    def verify(self, node, _frame):
        if node == "识别_基础战斗额外能量可用":
            return self.extra
        return node in {"识别_基础战斗胜利结算", "识别_地城返回按钮"} and self.enemy_health <= 0

    def probe(self, node, frame):
        return self.verify(node, frame)

    def read_leader_health(self, **_kwargs):
        return LeaderHealth(self.ally_health, self.enemy_health) if self.enemy_health > 0 else None

    def observe_board_state(self, **_kwargs):
        return ObservedBoardState(len(self.bodies), int(self.ward), (1,) if self.ward else (),
                                  tuple(self.attack_values.get(i, 1) for i in self.bodies))

    def tap(self, x, y):
        if (x, y) == self.layout.fixed_point("extra_energy"):
            self.actions.append("extra")
            if self.activate:
                self.energy += 1
                self.extra = False
        return super().tap(x, y)

    def _commit(self):
        card_id = self.pending
        assert card_id is not None
        super()._commit()
        self.actions.append(card_id)
        if self.catalog.cards[card_id].type == "follower":
            self.bodies.append(self.next_body)
            self.next_body += 1
        if card_id == "leader_burn":
            self.enemy_health -= 3

    def swipe(self, x1, y1, x2, y2, duration):
        if y1 != 465:
            return super().swipe(x1, y1, x2, y2, duration)
        index = next(i for i in range(len(self.bodies)) if
                     self.layout.indexed_point("ally_followers", len(self.bodies), i + 1)[0] == x1)
        identity = self.bodies[index]
        if identity in self.attack_attempts:
            raise AssertionError("An exhausted body was attempted again after resuming play")
        self.attack_attempts.append(identity)
        self.actions.append(f"attack:{identity}")
        if self.die_on_first_attack and len(self.attack_attempts) == 1:
            self.bodies.pop(index)
            self.ward = False
            if self.draw_on_death:
                self.hand.append(self.draw_on_death)
        elif not self.prevent_attack:
            self.enemy_health -= self.attack_values.get(identity, 1)
        return True


class BattleTacticsTests(unittest.TestCase):
    def make_runner(self, hand, *, bodies=1, energy=3, enemy_health=20, limit=30, uses=3,
                    traits=(), extra=False, resume=True):
        raw_catalog = catalog_data()
        raw_catalog["cards"][0]["traits"] = list(traits)
        raw_catalog["cards"][2]["effects"] = {"leader_damage": 3}
        catalog = CardCatalog.from_dict(raw_catalog)
        data = profile_data()
        data["combos"] = []
        data["attack"]["resume_play"] = resume
        data["use_extra_energy"] = extra
        data["evolution"]["enabled"] = False
        data["cards"]["setup_spell"]["max_uses_per_turn"] = uses
        data["safety"]["max_actions_per_turn"] = limit
        profile = BattleProfile.from_dict(data)
        device = _TacticsDevice(catalog, hand, bodies, energy, enemy_health)
        device.extra = extra
        runner = BattleRunner(cast(MaaBackend, device), device.layout, catalog, BattlePolicy(profile, catalog))
        return runner, device

    def run_turn(self, runner):
        with patch("runtime.battle_runner.time.sleep"), patch("runtime.tracker_session.emit_deck_update"):
            return runner._execute_turn()

    def test_failed_first_board_read_recovers_without_losing_an_attack(self):
        for resume in (True, False):
            runner, device = self.make_runner([], bodies=1, energy=0, resume=resume)
            device.ward = device.die_on_first_attack = False
            observe = device.observe_board_state
            with patch.object(device, "observe_board_state",
                              side_effect=lambda **kw: None if probe.call_count == 1 else observe(**kw)) as probe:
                self.run_turn(runner)
            self.assertEqual(device.attack_attempts, [0])

    def test_uncertain_attack_result_cannot_reopen_an_exhausted_slot(self):
        runner, device = self.make_runner([], bodies=2, energy=0)
        device.ward = device.die_on_first_attack = False
        observe = device.observe_board_state
        with patch.object(device, "observe_board_state",
                          side_effect=lambda **kw: None if device.attack_attempts else observe(**kw)):
            self.run_turn(runner)
        self.assertEqual(device.attack_attempts, [0])

    def test_attack_opens_slot_then_only_storm_can_hit_leader_without_repeating_old_ones(self):
        for traits in ((), ("rush",), ("storm",), ("conditional_storm",)):
            with self.subTest(traits=traits):
                runner, device = self.make_runner(["basic_follower"], bodies=5, energy=1, traits=traits)
                self.assertIsNone(self.run_turn(runner))
                self.assertEqual(device.played, ["basic_follower"])
                expected = [0, 1, 2, 3, 4] + ([5] if traits and "rush" not in traits else [])
                self.assertEqual(device.attack_attempts, expected)

    def test_last_words_card_can_be_played_for_lethal_immediately_after_attack(self):
        runner, device = self.make_runner([], energy=2, enemy_health=3)
        device.draw_on_death = "leader_burn"
        self.assertEqual(self.run_turn(runner), BattleOutcome.VICTORY)
        self.assertEqual(device.played, ["leader_burn"])
        self.assertEqual(device.attack_attempts, [0])

    def test_attack_and_burn_beat_higher_priority_follower_and_leave_pp_unused(self):
        runner, device = self.make_runner(["basic_follower", "leader_burn"], bodies=2, enemy_health=5,
                                          energy=3, extra=True)
        runner.policy = BattlePolicy(replace(runner.policy.profile, play_mode="maximize_energy"), runner.catalog)
        device.ward = device.die_on_first_attack = False
        device.attack_values = {1: 2}
        self.assertEqual(self.run_turn(runner), BattleOutcome.VICTORY)
        self.assertEqual(device.actions, ["attack:1", "leader_burn"])
        self.assertEqual(device.energy, 1)

    def test_unconfirmed_attack_never_spends_based_on_predicted_health(self):
        runner, device = self.make_runner(["basic_follower", "leader_burn"], energy=2, enemy_health=5)
        runner.policy = BattlePolicy(replace(runner.policy.profile, cards={
            **runner.policy.profile.cards, "basic_follower": replace(
                runner.policy.profile.cards["basic_follower"], play_priority=900),
        }), runner.catalog)
        device.ward = device.die_on_first_attack = False
        device.attack_values = {0: 2}
        device.prevent_attack = True
        self.assertIsNone(self.run_turn(runner))
        self.assertEqual(device.actions, ["attack:0", "basic_follower"])

    def test_generic_extra_energy_after_attack_and_on_empty_pp(self):
        for energy, bodies, hand, expected in (
            (1, 1, ["leader_burn"], ["attack:0", "extra", "leader_burn"]),
            (1, 0, ["basic_follower", "setup_spell"], ["basic_follower", "extra", "setup_spell"]),
            (1, 0, ["basic_follower"], ["basic_follower"]),
            (1, 0, [], []),
        ):
            with self.subTest(hand=hand):
                runner, device = self.make_runner(hand, bodies=bodies, energy=energy, enemy_health=4, extra=True)
                device.ward = device.die_on_first_attack = False
                self.run_turn(runner)
                self.assertEqual(device.actions, expected)

    def test_failure_to_verify_bonus_does_not_retry_or_swipe(self):
        runner, device = self.make_runner(["leader_burn"], bodies=0, energy=1, enemy_health=3, extra=True)
        device.activate = False
        with self.assertRaisesRegex(SolutionError, "未确认能量增加"):
            self.run_turn(runner)
        self.assertEqual(device.actions, ["extra"])

    def test_per_card_use_limit_survives_attack_and_draw(self):
        runner, device = self.make_runner(["setup_spell"], uses=1)
        device.draw_on_death = "setup_spell"
        self.run_turn(runner)
        self.assertEqual(device.played, ["setup_spell"])
        self.assertEqual(device.hand, ["setup_spell"])

    def test_action_budget_is_shared_across_resumed_play_and_attacks(self):
        runner, device = self.make_runner(["basic_follower"], bodies=5, energy=1, limit=3)
        self.run_turn(runner)
        self.assertEqual(len(device.played) + len(device.attack_attempts), 3)
        self.assertEqual(device.played, ["basic_follower"])

    def test_no_progress_attack_does_not_restart_endlessly(self):
        runner, device = self.make_runner([], bodies=1, energy=0)
        device.die_on_first_attack = False
        self.run_turn(runner)
        self.assertEqual(device.attack_attempts, [0])

    def test_storm_lethal_does_not_spend_last_attack_on_evolution(self):
        runner, device = self.make_runner(["basic_follower"], bodies=0, energy=1, enemy_health=1,
                                          limit=2, traits=("storm",))
        device.ward = device.die_on_first_attack = False
        body = runner.catalog.cards["basic_follower"]
        device.catalog = replace(runner.catalog, cards={
            **runner.catalog.cards, body.id: replace(body, effects=replace(body.effects, storm_attack=1)),
        })
        profile = replace(runner.policy.profile, evolution=replace(
            runner.policy.profile.evolution, enabled=True, after_play=True,
        ))
        runner = BattleRunner(cast(MaaBackend, device), device.layout, device.catalog, BattlePolicy(profile, device.catalog))
        with patch.object(runner, "_try_evolve", return_value=True):
            self.assertEqual(self.run_turn(runner), BattleOutcome.VICTORY)
        self.assertEqual(device.actions, ["basic_follower", "attack:0"])

    def test_interleaved_turn_evolves_at_most_once(self):
        runner, device = self.make_runner(["basic_follower"], bodies=2)
        runner.policy = BattlePolicy(replace(runner.policy.profile, evolution=replace(
            runner.policy.profile.evolution, enabled=True, after_play=True,
        )), runner.catalog)
        with patch.object(runner, "_try_evolve", return_value=True) as evolve:
            self.run_turn(runner)
        evolve.assert_called_once()

    def test_observed_settlement_returns_without_end_turn_click(self):
        runner, _device = self.make_runner([])
        with (
            patch.object(runner, "_wait_for_turn_or_settlement", return_value=TurnReady(3, 3)),
            patch.object(runner, "_execute_turn", return_value=BattleOutcome.VICTORY),
            patch.object(runner, "_end_turn") as end,
        ):
            self.assertEqual(runner._play_until_settlement(), BattleOutcome.VICTORY)
        end.assert_not_called()


if __name__ == "__main__":
    unittest.main()
