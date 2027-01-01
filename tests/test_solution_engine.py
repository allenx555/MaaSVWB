from __future__ import annotations

import json
import logging
import re
import sys
import tempfile
import unittest
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "agent"))

from battle_controls import BattleControls, CardInfo, Selection, controls  # noqa: E402
from pipeline_nodes import DISCARD_PROMPT, TUTORIAL_MULLIGAN_READY  # noqa: E402
from solution_engine.attack import AttackCheck, AttackState  # noqa: E402
from solution_engine.executor import SolutionExecutor  # noqa: E402
from solution_engine.layout import BoardLayout  # noqa: E402
from solution_engine.models import Solution, SolutionError  # noqa: E402
from solution_engine.repository import SolutionRepository  # noqa: E402


class FakeBackend:
    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.change_success = True
        self.hand_counts: list[int | None] = []
        self.hand_expanded_states: list[bool | None] = []
        self.hand_probe_points: list[tuple[int, int]] = []
        self.follower_counts: dict[str, list[int | None]] = {
            "ally": [],
            "enemy": [],
        }
        self.energy_points: list[tuple[int, int] | None] = []

    def is_stopping(self) -> bool:
        return False

    def tap(self, x: int, y: int) -> bool:
        self.calls.append(("tap", x, y))
        return True

    open_card_details = tap

    def clear_card_hover(self) -> bool:
        return True

    def tutorial_card_pending(self, prompt: str, source_x: int) -> bool:
        return False

    def inspect_card(self, x: int, y: int) -> bool:
        self.calls.append(("inspect_card", x, y))
        return True

    def wait_tutorial_prompt(self, prompt: str, *, free_play: bool = False,
                             advance_prompt: bool = False, play_card: bool = False) -> bool:
        self.calls.append(("tutorial_prompt", prompt, free_play))
        return True

    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int) -> bool:
        self.calls.append(("swipe", x1, y1, x2, y2, duration_ms))
        return True

    def click_selection(self, source, target, *, attack: bool) -> bool:
        self.calls.append(("click_selection", source, target, attack))
        return True

    def key(self, keycode: int) -> bool:
        self.calls.append(("key", keycode))
        return True

    def verify(self, pipeline_node: str) -> bool:
        self.calls.append(("verify", pipeline_node))
        return True

    def wait_recognition(
        self, pipeline_node: str, timeout_ms: int, interval_ms: int = 500
    ) -> bool:
        return pipeline_node != "识别_基础战斗结束回合确认"

    def confirm_activation_if_shown(self) -> bool:
        return True

    def wait_recognition_gone(
        self, pipeline_node: str, timeout_ms: int, interval_ms: int = 500
    ) -> bool:
        return True

    def capture_frame(self):
        return object()

    def wait_recognition_frame(self, pipeline_node: str, timeout_ms: int, interval_ms: int = 500):
        return self.capture_frame() if self.wait_recognition(pipeline_node, timeout_ms, interval_ms) else None

    def read_hand_count(self, *, frame=None) -> int | None:
        return self.hand_counts.pop(0) if self.hand_counts else None

    def wait_hand_card_cost(self, count: int, index: int, cost: int) -> bool:
        self.calls.append(("wait_hand_card_cost", count, index, cost))
        return True

    def puzzle_play_unchanged(self, before, hand_count: int) -> bool:
        return False

    def wait_attack_ready(self, check: AttackCheck, retry_of: AttackState | None = None) -> AttackState:
        return AttackState(self.capture_frame(), 7, (688,), (535, 688, 838))

    def wait_attack_result(self, check: AttackCheck, before: AttackState, timeout_ms: int) -> bool:
        return True

    def read_energy_points(self) -> tuple[int, int] | None:
        return self.energy_points.pop(0) if self.energy_points else None

    def read_follower_count(self, side: str) -> int | None:
        counts = self.follower_counts[side]
        return counts.pop(0) if counts else None

    def hand_is_expanded(self, point) -> bool | None:
        self.hand_probe_points.append(point)
        return (
            self.hand_expanded_states.pop(0)
            if self.hand_expanded_states
            else None
        )

    def replay_mumu_script(self, script_name: str) -> bool:
        self.calls.append(("replay_mumu_script", script_name))
        return True

    def tap_recognition(
        self, pipeline_node: str, timeout_ms: int, interval_ms: int = 250,
        *, expected_text: str | None = None, text_node: str | None = None,
        on_timeout: Callable[[], None] | None = None,
    ) -> bool:
        self.calls.append(
            ("tap_recognition", pipeline_node, timeout_ms, interval_ms)
        )
        return True

    def wait_changed(
        self, reference, roi, timeout_ms: int, threshold: float, settle_ms: int
    ) -> bool:
        return self.change_success

    def skip_dialogue(
        self,
        pipeline_node: str,
        click_x: int,
        click_y: int,
        max_clicks: int,
        interval_ms: int,
        stable_hits: int,
        ready_grace_ms: int = 0,
    ) -> bool:
        self.calls.append(
            (
                "skip_dialogue",
                pipeline_node,
                click_x,
                click_y,
                max_clicks,
                interval_ms,
                stable_hits,
                ready_grace_ms,
            )
        )
        return True


class SolutionEngineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.solution_dir = PROJECT_ROOT / "assets" / "resource" / "solutions"
        self.layout = BoardLayout.load(
            PROJECT_ROOT / "assets" / "resource" / "layouts" / "default.json"
        )

    def test_demo_solution_loads_and_executes(self) -> None:
        solution = SolutionRepository(PROJECT_ROOT / "docs" / "examples").load(
            "puzzle_demo"
        )
        backend = FakeBackend()
        with patch("solution_engine.executor.time.sleep"):
            SolutionExecutor(
                backend, logging.getLogger("test"), self.layout
            ).execute(solution)
        self.assertEqual(backend.calls[0], ("tap", 1025, 665))
        self.assertEqual(backend.calls[1], ("swipe", 420, 665, 640, 430, 350))
        self.assertEqual(backend.calls[-1], ("tap", 1170, 320))

    def test_battle_setup_actions_use_calibrated_layout_and_read_energy(self) -> None:
        solution = Solution.from_dict(
            {
                "id": "battle_setup",
                "name": "battle setup",
                "category": "tutorial",
                "reference_resolution": [1280, 720],
                "steps": [
                    {"action": "confirm_mulligan"},
                    {
                        "action": "read_energy",
                        "current_energy": 1,
                        "max_energy": 1,
                    },
                    {"action": "use_extra_energy"},
                    {"action": "end_turn"},
                ],
            }
        )
        backend = FakeBackend()
        backend.energy_points = [(1, 1)]

        SolutionExecutor(backend, logging.getLogger("test"), self.layout).execute(
            solution
        )

        self.assertEqual(
            backend.calls,
            [
                ("tap_recognition", TUTORIAL_MULLIGAN_READY, 3_000, 200),
                ("tap", 1165, 515),
                ("tap", 1170, 320),
            ],
        )

    def test_resuming_at_mulligan_confirmation_rechecks_the_button(self) -> None:
        solution = SolutionRepository.for_project(PROJECT_ROOT).load("tutorial_basic_battle_basics_mulligan")
        backend = FakeBackend()
        with patch.object(backend, "tap_recognition", return_value=False) as confirm:
            with self.assertRaisesRegex(SolutionError, "第 2 步换牌确认失败"):
                SolutionExecutor(backend, layout=self.layout).execute(solution, start_step=2)
        confirm.assert_called_once_with(TUTORIAL_MULLIGAN_READY, 3_000, 200)
        self.assertEqual(backend.calls, [])

    def test_mulligan_without_replacements_is_rejected_when_loading(self) -> None:
        with self.assertRaisesRegex(SolutionError, "mulligan 需要"):
            Solution.from_dict(
                {
                    "id": "missing_replacements",
                    "name": "未选择换牌",
                    "category": "tutorial",
                    "reference_resolution": [1280, 720],
                    "steps": [{"action": "mulligan"}],
                }
            )

    def test_step_action_is_required_when_loading(self) -> None:
        with self.assertRaisesRegex(SolutionError, "第 1 步 action"):
            Solution.from_dict(
                {
                    "id": "missing_action",
                    "name": "missing action",
                    "category": "tutorial",
                    "reference_resolution": [1280, 720],
                    "steps": [{"duration_ms": 100}],
                }
            )

    def test_read_energy_rejects_unexpected_value(self) -> None:
        solution = Solution.from_dict(
            {
                "id": "energy_mismatch",
                "name": "energy mismatch",
                "category": "tutorial",
                "reference_resolution": [1280, 720],
                "steps": [{"action": "read_energy", "current_energy": 2}],
            }
        )
        backend = FakeBackend()
        backend.energy_points = [(1, 1)]

        with self.assertRaisesRegex(SolutionError, "与预期 2 不一致"):
            SolutionExecutor(backend, layout=self.layout).execute(solution)

    def test_change_postcondition_stops_failed_solution(self) -> None:
        solution = Solution.from_dict(
            {
                "id": "change_failure",
                "name": "change failure",
                "category": "puzzle",
                "reference_resolution": [1280, 720],
                "steps": [
                    {
                        "action": "end_turn",
                        "change_roi": "battle_board",
                        "post_timeout_ms": 500,
                    }
                ],
            }
        )
        backend = FakeBackend()
        backend.change_success = False
        with self.assertRaisesRegex(SolutionError, "盘面没有发生预期变化"):
            SolutionExecutor(backend, layout=self.layout).execute(solution)

    def test_targeted_spell_uses_hand_and_target_indexes(self) -> None:
        solution = Solution.from_dict(
            {
                "id": "targeted_spell",
                "name": "targeted spell",
                "category": "puzzle",
                "reference_resolution": [1280, 720],
                "steps": [
                    {
                        "action": "play_card",
                        "hand_index": 2,
                        "hand_count": 3,
                        "target_delay_ms": 0,
                        "target": {
                            "type": "enemy_follower",
                            "index": 1,
                            "count": 2,
                        },
                    }
                ],
            }
        )
        backend = FakeBackend()
        SolutionExecutor(backend, layout=self.layout).execute(solution)
        self.assertEqual(
            backend.calls,
            [
                ("tap", 1025, 665),
                ("swipe", 640, 665, 640, 430, 350),
                ("tap", 550, 265),
            ],
        )

    def test_pending_hand_selection_checks_count_before_clicking(self) -> None:
        solution = Solution.from_dict({
            "id": "select", "name": "select", "category": "puzzle",
            "reference_resolution": [1280, 720],
            "steps": [{"action": "select_hand_card", "hand_index": 2, "hand_count": 2}],
        })
        backend = FakeBackend()
        backend.hand_counts = [1]
        with self.assertRaises(SolutionError):
            SolutionExecutor(backend, layout=self.layout).execute(solution)
        self.assertEqual(backend.calls, [])
        backend.hand_counts = [2]
        with patch.object(backend, "wait_recognition", return_value=False) as wait:
            SolutionExecutor(backend, layout=self.layout).execute(solution)
        wait.assert_not_called()
        self.assertEqual(backend.calls, [("tap", 760, 360)])
        solution.steps[0]["source_hand_count"] = 3
        backend.hand_counts = [3]
        SolutionExecutor(backend, layout=self.layout).execute(solution)
        self.assertEqual(backend.calls[-1], ("tap", 760, 360))

    def test_discard_requires_the_prompt_even_when_the_hand_count_matches(self) -> None:
        solution = SolutionRepository.for_project(PROJECT_ROOT).load("spec_discard_dragon_01")
        backend = FakeBackend()
        backend.hand_counts = [2, 2]
        executor = SolutionExecutor(backend, layout=self.layout)
        with patch.object(backend, "wait_recognition_frame", return_value=None) as wait:
            with self.assertRaisesRegex(SolutionError, "第 2 步未识别到弃牌提示"):
                executor.execute(solution, start_step=2)
        wait.assert_called_once_with(DISCARD_PROMPT, 5_000, 200)
        self.assertEqual(backend.calls, [])
        with patch("solution_engine.executor.time.sleep"):
            executor.execute_checked_step(solution, solution.steps[1], 2)
        self.assertEqual(backend.calls, [("tap", 510, 360)])

    def test_discard_flag_only_accepts_booleans_on_single_hand_selection(self) -> None:
        for action, discard in (("select_hand_card", 1), ("select_hand_cards", True), ("play_card", False)):
            with self.subTest(action=action), self.assertRaisesRegex(SolutionError, "discard"):
                Solution.from_dict({
                    "id": "invalid_discard", "name": "discard", "category": "puzzle",
                    "reference_resolution": [1280, 720],
                    "steps": [{"action": action, "hand_index": 1, "hand_count": 2, "discard": discard}],
                })

    def test_targeted_spell_reexpands_hand_before_next_card(self) -> None:
        solution = Solution.from_dict(
            {
                "id": "targeted_spell_then_card",
                "name": "targeted spell then card",
                "category": "puzzle",
                "reference_resolution": [1280, 720],
                "steps": [
                    {
                        "action": "play_card",
                        "hand_index": 1,
                        "hand_count": 2,
                        "target_delay_ms": 0,
                        "target": {
                            "type": "enemy_follower",
                            "index": 1,
                            "count": 1,
                        },
                    },
                    {
                        "action": "play_card",
                        "hand_index": 2,
                        "hand_count": 2,
                        "expand_delay_ms": 0,
                    },
                ],
            }
        )
        backend = FakeBackend()
        SolutionExecutor(backend, layout=self.layout).execute(solution)
        self.assertEqual(
            backend.calls,
            [
                ("tap", 1025, 665),
                ("swipe", 600, 665, 640, 430, 350),
                ("tap", 640, 265),
                ("tap", 1025, 665),
                ("swipe", 750, 665, 640, 430, 350),
            ],
        )

    def test_hand_cost_requires_a_valid_slot_and_cost_on_play_card(self) -> None:
        card = dict(action="play_card", hand_index=2, hand_count=2, hand_cost=1)
        for invalid in (dict(hand_cost=True), dict(hand_cost=1.5), dict(hand_cost=-1), dict(hand_cost=21),
                        dict(hand_index=3), dict(action="attack")):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(SolutionError, "hand_cost"):
                Solution.from_dict(dict(id="bad_cost", name="bad cost", category="puzzle",
                                        reference_resolution=[1280, 720], steps=[card | invalid]))

    @patch("solution_engine.executor.time.sleep")
    def test_mars_uses_the_observed_hand_after_the_first_knight_attacks(self, _sleep) -> None:
        solution = SolutionRepository(self.solution_dir).load("spec_collaboration_2_02")
        for expanded in (True, False):
            with self.subTest(expanded=expanded):
                backend = FakeBackend()
                backend.hand_counts = [3]
                backend.hand_expanded_states = [expanded]
                executor = SolutionExecutor(backend, layout=self.layout, pc_mouse=True)
                executor.execute_checked_step(solution, solution.steps[3], 4)
                expand = [] if expanded else [("tap", *self.layout.fixed_point("hand_expand"))]
                self.assertEqual(backend.calls, [
                    *expand, ("wait_hand_card_cost", 3, 1, 1),
                    ("swipe", *self.layout.indexed_point("hand", 3, 1), *self.layout.fixed_point("play_area"), 350),
                ])

    @patch("solution_engine.executor.time.sleep")
    def test_barbaros_checks_the_generated_card_after_expanding_before_dragging(self, sleep) -> None:
        solution = SolutionRepository(self.solution_dir).load("spec_barbaros_01")
        for pc_mouse in (True, False):
            with self.subTest(pc_mouse=pc_mouse):
                backend = FakeBackend()
                backend.hand_counts = [2, 2]
                backend.hand_expanded_states = [False, False]
                executor = SolutionExecutor(backend, layout=self.layout, pc_mouse=pc_mouse)
                executor.execute(solution)
                self.assertEqual(backend.calls, [
                    ("tap", 1025, 665), ("swipe", 600, 665, 640, 430, 350), ("tap", 640, 265),
                    ("tap", 1025, 665), ("wait_hand_card_cost", 2, 2, 1),
                    ("swipe", 750, 665, 640, 430, 350), ("tap", 640, 265),
                ])
                sleep.assert_any_call(4.0)

    @patch("solution_engine.executor.time.sleep")
    def test_barbaros_coins_require_zero_cost_even_when_the_count_matches(self, _sleep) -> None:
        solution = SolutionRepository(self.solution_dir).load("spec_barbaros_02")
        for number, count in ((5, 2), (7, 1)):
            with self.subTest(number=number):
                backend = FakeBackend()
                backend.hand_counts = [count]
                backend.hand_expanded_states = [True]
                with (patch.object(backend, "wait_hand_card_cost", return_value=False) as confirm,
                      self.assertRaisesRegex(SolutionError, f"第 {number} 步.*费用为 0")):
                    SolutionExecutor(backend, layout=self.layout).execute(solution, start_step=number)
                confirm.assert_called_once_with(count, 1, 0)
                self.assertEqual(backend.calls, [])

    @patch("solution_engine.executor.time.sleep")
    def test_only_the_authored_final_play_before_list_return_checks_for_a_missed_card(self, _sleep) -> None:
        solution = SolutionRepository(self.solution_dir).load("spec_ougi_02")
        last = len(solution.steps)
        backend = FakeBackend()
        executor = SolutionExecutor(backend, layout=self.layout)
        with patch.object(backend, "puzzle_play_unchanged", return_value=True) as check:
            executor.execute(replace(solution, navigation=None), start_step=last)
            executor.execute_checked_step(solution, dict(solution.steps[-1]), last)
            check.assert_not_called()
            with self.assertRaisesRegex(SolutionError, f"第 {last} 步出牌未生效"):
                executor.execute(solution, start_step=last)
            check.assert_called_once()

    @patch("solution_engine.executor.time.sleep")
    def test_low_board_change_attacks_check_enemy_health(self, _sleep) -> None:
        for name, index in (("spec_amulet_bishop_2_02", 8), ("spec_midrange_nightmare_01", 1)):
            with self.subTest(name=name):
                solution = SolutionRepository(self.solution_dir).load(name)
                backend = FakeBackend()
                backend.follower_counts["ally"] = [3]
                executor = SolutionExecutor(backend, layout=self.layout)
                with patch.object(backend, "wait_changed", return_value=True) as change:
                    executor.execute_checked_step(solution, solution.steps[index - 1], index)
                self.assertEqual(backend.calls[0][3:5], self.layout.fixed_point("enemy_leader"))
                self.assertEqual(change.call_args.args[1], self.layout.region("enemy_leader_health"))

    def test_live_hand_count_mismatch_stops_solution(self) -> None:
        solution = Solution.from_dict(
            {
                "id": "live_hand_count",
                "name": "live hand count",
                "category": "puzzle",
                "reference_resolution": [1280, 720],
                "steps": [
                    {
                        "action": "play_card",
                        "hand_index": 2,
                        "hand_count": 3,
                        "expand_delay_ms": 0,
                    }
                ],
            }
        )
        backend = FakeBackend()
        backend.hand_counts = [4]
        backend.hand_expanded_states = [False]
        with self.assertRaisesRegex(SolutionError, "与脚本预期的 3 张不一致"):
            SolutionExecutor(backend, layout=self.layout).execute(solution)
        self.assertEqual(backend.calls, [])

    def test_collapsed_hand_is_reexpanded_after_ordinary_card(self) -> None:
        solution = Solution.from_dict(
            {
                "id": "ordinary_card_collapses_hand",
                "name": "ordinary card collapses hand",
                "category": "puzzle",
                "reference_resolution": [1280, 720],
                "steps": [
                    {"action": "play_card", "hand_index": 1, "hand_count": 2},
                    {"action": "play_card", "hand_index": 1, "hand_count": 1},
                ],
            }
        )
        backend = FakeBackend()
        backend.hand_expanded_states = [False, False]
        with patch("solution_engine.executor.time.sleep"):
            SolutionExecutor(backend, layout=self.layout).execute(solution)
        self.assertEqual(
            backend.calls,
            [
                ("tap", 1025, 665),
                ("swipe", 600, 665, 640, 430, 350),
                ("tap", 1025, 665),
                ("swipe", 675, 665, 640, 430, 350),
            ],
        )

    def test_puzzles_and_tutorials_share_selection_for_plays_and_attacks(self):
        for category in ("puzzle", "tutorial"):
            solution = Solution.from_dict({
                "id": "selection", "name": "selection", "category": category,
                "reference_resolution": [1280, 720],
                "steps": [
                    {"action": "play_card", "hand_count": 2, "hand_index": 1, "expand_hand": False},
                    {"action": "attack", "ally_count": 1, "attacker_index": 1,
                     "target": {"type": "enemy_leader"}},
                ],
            })
            for mode in Selection:
                with self.subTest(category=category, mode=mode):
                    backend = FakeBackend()
                    token = controls.set(BattleControls(CardInfo.HOVER, mode))
                    try:
                        SolutionExecutor(backend, layout=self.layout, pc_mouse=True).execute(solution)
                    finally:
                        controls.reset(token)
                    if mode == Selection.CLICK:
                        self.assertEqual(backend.calls, [
                            ("click_selection", (600, 665), (640, 430), False),
                            ("click_selection", (640, 405), (640, 70), True),
                        ])
                    else:
                        self.assertEqual(backend.calls, [
                            ("swipe", 600, 665, 640, 430, 350),
                            ("swipe", 640, 405, 640, 70, 300),
                        ])

    def test_rightmost_card_uses_leftmost_expansion_probe(self) -> None:
        solution = Solution.from_dict(
            {
                "id": "rightmost_card_probe",
                "name": "rightmost card probe",
                "category": "puzzle",
                "reference_resolution": [1280, 720],
                "steps": [
                    {
                        "action": "play_card",
                        "hand_index": 5,
                        "hand_count": 5,
                        "expand_delay_ms": 0,
                    }
                ],
            }
        )
        backend = FakeBackend()
        backend.hand_counts = [5]
        backend.hand_expanded_states = [False]

        SolutionExecutor(backend, layout=self.layout).execute(solution)

        self.assertEqual(backend.hand_probe_points, [(420, 665)])
        self.assertEqual(
            backend.calls,
            [
                ("tap", 1025, 665),
                ("swipe", 960, 665, 640, 430, 350),
            ],
        )

    def test_tutorial_can_replay_mumu_script(self) -> None:
        solution = Solution.from_dict(
            {
                "id": "tutorial_recording",
                "name": "tutorial recording",
                "category": "tutorial",
                "reference_resolution": [1280, 720],
                "steps": [
                    {
                        "action": "replay_mumu_script",
                        "script_name": "tutorial_spec_latest_barbaros.mmor",
                    }
                ],
            }
        )
        backend = FakeBackend()

        SolutionExecutor(backend, layout=self.layout).execute(solution)

        self.assertEqual(
            backend.calls,
            [("replay_mumu_script", "tutorial_spec_latest_barbaros.mmor")],
        )

    def test_choice_uses_semantic_index_and_reexpands_hand(self) -> None:
        solution = Solution.from_dict(
            {
                "id": "choice_then_card",
                "name": "choice then card",
                "category": "puzzle",
                "reference_resolution": [1280, 720],
                "steps": [
                    {
                        "action": "play_card",
                        "hand_index": 1,
                        "hand_count": 2,
                        "expand_delay_ms": 0,
                    },
                    {
                        "action": "select_choice",
                        "choice_index": 2,
                        "choice_count": 2,
                    },
                    {
                        "action": "play_card",
                        "hand_index": 1,
                        "hand_count": 1,
                        "expand_delay_ms": 0,
                    },
                ],
            }
        )
        backend = FakeBackend()
        SolutionExecutor(backend, layout=self.layout).execute(solution)
        self.assertEqual(
            backend.calls,
            [
                ("tap", 1025, 665),
                ("swipe", 600, 665, 640, 430, 350),
                ("tap", 770, 415),
                ("tap", 1025, 665),
                ("swipe", 675, 665, 640, 430, 350),
            ],
        )

    def test_evolve_supports_normal_and_super_modes(self) -> None:
        solution = Solution.from_dict(
            {
                "id": "evolution_modes",
                "name": "evolution modes",
                "category": "puzzle",
                "reference_resolution": [1280, 720],
                "steps": [
                    {
                        "action": "evolve",
                        "evolution_type": "normal",
                        "target": {
                            "type": "ally_follower",
                            "index": 1,
                            "count": 1,
                        },
                        "detail_delay_ms": 0,
                    },
                    {
                        "action": "evolve",
                        "evolution_type": "super",
                        "target": {
                            "type": "ally_follower",
                            "index": 2,
                            "count": 2,
                        },
                        "detail_delay_ms": 0,
                    },
                ],
            }
        )
        backend = FakeBackend()

        SolutionExecutor(backend, layout=self.layout).execute(solution)

        self.assertEqual(
            backend.calls,
            [
                ("tap", 640, 465),
                ("tap_recognition", "识别_进化按钮", 5000, 250),
                ("tap", 730, 465),
                ("tap_recognition", "识别_超进化按钮", 5000, 250),
            ],
        )

    @patch("solution_engine.executor.time.sleep")
    def test_pc_puzzle_effects_select_the_follower_image_without_moving_touch_targets(self, _sleep) -> None:
        repository = SolutionRepository(self.solution_dir)
        for puzzle, step, x, touch_y, mouse_y in (
            ("spec_rodeo_bishop_02", 2, 720, 465, 405),  # 护符启动
            ("puzzle_046", 8, 730, 465, 405),  # 进化后选择己方随从
            ("spec_barbaros_02", 2, 720, 465, 405),  # 出牌选择己方随从
            ("puzzle_046", 4, 550, 265, 265),  # 敌方目标不变
        ):
            solution = repository.load(puzzle)
            effect = replace(solution, steps=(solution.steps[step - 1],))
            for mouse, y in ((False, touch_y), (True, mouse_y)):
                with self.subTest(puzzle=puzzle, step=step, mouse=mouse):
                    backend = FakeBackend()
                    SolutionExecutor(backend, layout=self.layout, pc_mouse=mouse).execute(effect)
                    self.assertEqual(backend.calls[-1], ("tap", x, y))

    @patch("solution_engine.executor.time.sleep")
    def test_pc_play_clears_the_soldier_tooltip_before_evolving_the_leftmost_follower(self, _sleep) -> None:
        solution = SolutionRepository(self.solution_dir).load("spec_enhance_royal_02")
        opening = replace(solution, steps=solution.steps[:2])
        backend = FakeBackend()
        executor = SolutionExecutor(backend, layout=self.layout, pc_mouse=True)
        with patch.object(backend, "clear_card_hover", return_value=False):
            with self.assertRaisesRegex(SolutionError, "悬停指针"):
                executor.execute(opening)
        self.assertEqual(backend.calls[-1][0], "swipe")
        backend.calls.clear()
        executor.execute(opening)
        self.assertEqual(backend.calls[-2], ("tap", 400, 465))
        self.assertEqual(backend.calls[-1][:2], ("tap_recognition", "识别_教程超进化按钮"))

    def test_activate_amulet_clicks_button_and_effect_target(self) -> None:
        solution = Solution.from_dict(
            {
                "id": "activate_amulet",
                "name": "activate amulet",
                "category": "puzzle",
                "reference_resolution": [1280, 720],
                "steps": [
                    {
                        "action": "activate_amulet",
                        "amulet_index": 2,
                        "ally_count": 3,
                        "target": {
                            "type": "enemy_follower",
                            "index": 4,
                            "count": 4,
                        },
                        "detail_delay_ms": 0,
                        "target_delay_ms": 0,
                    }
                ],
            }
        )
        backend = FakeBackend()

        SolutionExecutor(backend, layout=self.layout).execute(solution)

        self.assertEqual(
            backend.calls,
            [
                ("tap", 640, 465),
                ("tap_recognition", "识别_启动按钮", 5000, 250),
                ("tap", 880, 265),
            ],
        )

    @patch("solution_engine.executor.time.sleep")
    def test_amulet_without_confirmation_preserves_hand_count_failure(self, _sleep) -> None:
        solution = SolutionRepository(self.solution_dir).load("spec_evidence_royal_01")
        backend = FakeBackend()
        backend.hand_counts = [1]
        with self.assertRaisesRegex(SolutionError, "第 2 步实时手牌为 1 张.*上一动作可能未成功结算$"):
            SolutionExecutor(backend, layout=self.layout, pc_mouse=True).execute(solution)
        self.assertFalse(any(call[0] == "swipe" for call in backend.calls))

    def test_first_puzzle_uses_semantic_indexes(self) -> None:
        solution = SolutionRepository(self.solution_dir).load("puzzle_001")
        navigation = solution.navigation
        assert navigation is not None
        self.assertEqual(
            navigation["display_name"],
            "同时学习【守护】【突进】【疾驰】吧！",
        )
        self.assertEqual(
            [item["display_name"] for item in navigation["categories"]],
            ["盘面解密", "指定系列", "基本能力①"],
        )
        backend = FakeBackend()
        with patch("solution_engine.executor.time.sleep"):
            SolutionExecutor(backend, layout=self.layout).execute(solution)
        self.assertEqual(
            backend.calls,
            [
                ("tap", 1025, 665),
                ("swipe", 750, 665, 640, 430, 350),
                ("swipe", 675, 665, 640, 430, 350),
                ("swipe", 550, 405, 640, 265, 300),
                ("swipe", 640, 405, 640, 70, 300),
            ],
        )

    def test_navigation_requires_name_fields(self) -> None:
        with self.assertRaises(SolutionError):
            Solution.from_dict(
                {
                    "id": "bad_navigation",
                    "name": "bad navigation",
                    "category": "puzzle",
                    "reference_resolution": [1280, 720],
                    "navigation": {"display_name": "missing pattern"},
                    "steps": [{"action": "wait", "duration_ms": 1}],
                }
            )

    def test_original_nightmare_puzzles_select_the_unlimited_tab(self) -> None:
        catalog = json.loads(
            (PROJECT_ROOT / "assets/catalog/puzzle_catalog.json").read_text(encoding="utf-8")
        )
        items = {item["id"]: item for item in catalog["items"]}
        repository = SolutionRepository(self.solution_dir)
        for number in ("01", "02"):
            original = items[f"spec_midrange_nightmare_{number}"]
            newer = items[f"spec_midrange_nightmare_2_{number}"]
            self.assertEqual(original["name"], newer["name"])
            self.assertEqual((original["series"], newer["series"]), ("无限制", "指定系列"))
            navigation = repository.load(original["id"]).navigation
            assert navigation is not None
            _, series, group = navigation["categories"]
            self.assertEqual((series["scope"], group["scope"]), ("tab", "list"))
            for field, category in (("series", series), ("group", group)):
                self.assertRegex(original[field], category["pattern"])
                self.assertNotRegex(newer[field], category["pattern"])

    def test_amulet_bishop_2_category_requires_separate_suffix(self) -> None:
        for solution_id in (
            "spec_amulet_bishop_2_01",
            "spec_amulet_bishop_2_02",
        ):
            solution = SolutionRepository(self.solution_dir).load(solution_id)
            assert solution.navigation is not None
            category = solution.navigation["categories"][-1]
            self.assertEqual(category["pattern"], "^护符主教$")
            self.assertIsNotNone(
                re.fullmatch(category["suffix_pattern"], "护符主教②")
            )
            self.assertIsNone(
                re.fullmatch(category["suffix_pattern"], "护符主教①")
            )

    def test_attack_uses_follower_indexes(self) -> None:
        for attacker, allies, target, enemies, start_x, end_x in (
            (2, 3, 2, 2, 640, 730),
            (1, 5, 5, 5, 320, 960),
        ):
            with self.subTest(allies=allies, enemies=enemies):
                solution = Solution.from_dict({
                    "id": "attack_test",
                    "name": "attack test",
                    "category": "puzzle",
                    "reference_resolution": [1280, 720],
                    "steps": [{
                        "action": "attack",
                        "attacker_index": attacker,
                        "ally_count": allies,
                        "target": {"type": "enemy_follower", "index": target, "count": enemies},
                    }],
                })
                backend = FakeBackend()
                SolutionExecutor(backend, layout=self.layout).execute(solution)
                self.assertEqual(backend.calls, [("swipe", start_x, 405, end_x, 265, 300)])

    def test_attack_detects_missing_ally_and_target_counts(self) -> None:
        solution = Solution.from_dict(
            {
                "id": "detected_counts",
                "name": "detected counts",
                "category": "puzzle",
                "reference_resolution": [1280, 720],
                "steps": [
                    {
                        "action": "attack",
                        "attacker_index": 1,
                        "target": {
                            "type": "enemy_follower",
                            "index": 1,
                        },
                    }
                ],
            }
        )
        backend = FakeBackend()
        backend.follower_counts["ally"] = [5]
        backend.follower_counts["enemy"] = [1]

        SolutionExecutor(backend, layout=self.layout).execute(solution)

        self.assertEqual(backend.calls, [("swipe", 320, 405, 640, 265, 300)])

    def test_skip_dialogue_uses_global_layout_point(self) -> None:
        solution = Solution.from_dict(
            {
                "id": "skip_dialogue_test",
                "name": "skip dialogue test",
                "category": "tutorial",
                "reference_resolution": [1280, 720],
                "steps": [
                    {
                        "action": "skip_dialogue",
                        "pipeline_node": "识别_教程主战者框可操作",
                        "max_clicks": 30,
                        "interval_ms": 350,
                        "stable_hits": 2,
                    }
                ],
            }
        )
        backend = FakeBackend()
        SolutionExecutor(backend, layout=self.layout).execute(solution)
        self.assertEqual(
            backend.calls,
            [
                (
                    "skip_dialogue",
                    "识别_教程主战者框可操作",
                    640,
                    635,
                    30,
                    350,
                    2,
                    0,
                )
            ],
        )

    def test_path_traversal_is_rejected(self) -> None:
        with self.assertRaises(SolutionError):
            SolutionRepository(self.solution_dir).load("../secret")

    def test_source_project_layout_is_discovered(self) -> None:
        repository = SolutionRepository.for_project(PROJECT_ROOT)
        self.assertEqual(repository.root, self.solution_dir.resolve())

    def test_packaged_project_layout_is_discovered(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            solution_dir = Path(temp_dir) / "resource" / "solutions"
            solution_dir.mkdir(parents=True)
            repository = SolutionRepository.for_project(Path(temp_dir))
            self.assertEqual(repository.root, solution_dir.resolve())

    def test_file_id_must_match_filename(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "expected.json"
            path.write_text(
                json.dumps(
                    {
                        "id": "different",
                        "name": "test",
                        "category": "puzzle",
                        "reference_resolution": [1280, 720],
                        "steps": [{"action": "wait", "duration_ms": 0}],
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaises(SolutionError):
                SolutionRepository(Path(temp_dir)).load("expected")


if __name__ == "__main__":
    unittest.main()
