"""Live list order using scripted OCR frames and the real batch journal."""
from __future__ import annotations

from contextlib import closing, nullcontext
from pathlib import Path
import re
import sys
import tempfile
from types import SimpleNamespace
from typing import Any
import unittest
from unittest.mock import Mock, patch

from maa.define import OCRResult, Rect
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))

from pipeline_nodes import (
    PUZZLE_CATEGORY, PUZZLE_COMPLETED, PUZZLE_NAME, PUZZLE_REWARD_CLAIMED, PUZZLE_TAB,
)
from routine.batch import batch_plan, execute_batch
from routine.device import InputBlocked
from routine.journal import Journal
from routine.runner import RoutineRunner
from runtime.backend import MaaBackend
from runtime.paths import load_layout
from runtime.puzzle_batch import PuzzleListScanner
from runtime.puzzle_identity import puzzle_catalog
from runtime.puzzle_navigator import PuzzleNavigator
from runtime.runner import run_solution
from solution_engine.models import SolutionError


def word(text: str, y: int, x: int = 88) -> OCRResult:
    return OCRResult(Rect(x, y, 100, 22), 1.0, text)


def page(*words: OCRResult, top=True, standalone=False, expanded=True, shade=0):
    frame = np.full((720, 1280, 3), shade, np.uint8)
    if standalone:
        frame[125:131, 320:538] = [250, 218, 123]
    else:
        frame[184:186, 45:283] = [190, 224, 240]
    if top:
        y = 151 if standalone else 214
        frame[y:y + 8, 550:552] = 190
    return SimpleNamespace(words=words, image=frame, expanded=expanded)


class PuzzleBatchTests(unittest.TestCase):
    def setUp(self):
        self.backend = Mock(spec=MaaBackend, layout=load_layout(ROOT))
        self.backend.is_stopping.return_value = False
        self.backend.capture_frame.side_effect = lambda: self.current.image
        self.backend.verify.return_value = True
        self.backend.recognize.side_effect = self.recognize
        self.backend.category_expanded.side_effect = lambda *args, **kwargs: self.current.expanded
        self.context = Mock()
        self.context.tasker.stopping = False
        for mock in (patch("runtime.puzzle_batch.time.sleep"), patch("routine.runner.emit_event"),
                     patch("routine.batch.MaaBackend", return_value=self.backend)):
            mock.start()
            self.addCleanup(mock.stop)

    def recognize(self, node, override, *, frame):
        self.assertIs(frame, self.current.image)
        params = override[node]
        words = self.current.words
        if node == PUZZLE_TAB:
            words = (word("盘面解谜", 105), word("解谜", 105, 410), word("指定系列", 156))
        elif node not in (PUZZLE_CATEGORY, PUZZLE_NAME, PUZZLE_COMPLETED, PUZZLE_REWARD_CLAIMED):
            self.fail(node)
        x, y, w, h = params.get("roi", [45, 190, 500, 410] if node == PUZZLE_CATEGORY else [0, 0, 1280, 720])
        inside = [hit for hit in words if x <= hit.box.x < x + w and y <= hit.box.y < y + h]
        expected = params.get("expected", "完成" if node == PUZZLE_COMPLETED else "已领取")
        hits = [hit for hit in inside if re.search(expected, hit.text)]
        return SimpleNamespace(hit=bool(hits), box=hits[0].box if hits else None,
                               all_results=inside, filtered_results=hits)

    def batch(self, names, solve=None, *, auto=True, **options):
        plan = batch_plan(ROOT, "puzzle", ",".join(names), scan_puzzle_list=auto, **options)
        with (tempfile.TemporaryDirectory() as folder, closing(Journal(Path(folder), plan, "offline")) as journal,
              patch("routine.batch.run_solution", side_effect=solve) if solve else nullcontext()):
            run = RoutineRunner(plan, journal, lambda: False)
            ok = execute_batch(self.context, run, run.stopped)
            self.assertEqual(ok, run.finish(ok) == 0)
            return run

    def test_batch_failure_options_are_bounded_and_puzzle_only(self):
        invalid: list[dict[str, Any]] = [
            {"puzzle_retries": -1}, {"puzzle_retries": 4}, {"puzzle_retries": True}, {"skip_failed_puzzles": 1},
        ]
        for options in invalid:
            with self.subTest(options=options), self.assertRaises(ValueError):
                batch_plan(ROOT, "puzzle", "puzzle_001", **options)
        puzzle_only: list[dict[str, Any]] = [{"puzzle_retries": 1}, {"skip_failed_puzzles": True}]
        for options in puzzle_only:
            with self.subTest(options=options), self.assertRaises(ValueError):
                batch_plan(ROOT, "tutorial", "tutorial_basic_battle_basics_play_card", **options)

    def scripted_attempts(self, actions):
        self.current = page(word("基本能力①", 240), word("【入场曲】", 369), word("【守护】【突进】【疾驰】吧！", 460))
        self.backend.probe.return_value = True  # Back at the puzzle list after every attempt.
        self.enterContext(patch("runtime.runner.MaaBackend", return_value=self.backend))
        self.enterContext(patch("runtime.runner.emit_event"))
        self.enterContext(patch("runtime.runner._play_solution", side_effect=actions))
        return self.enterContext(patch("runtime.runner._enter_solution", return_value=True))

    def test_auto_retries_the_same_id_before_scanning_the_remaining_rows(self):
        first, second = "spec_basic_1_01", "puzzle_001"
        enter = self.scripted_attempts([SolutionError("攻击未生效"), SolutionError("仍未生效"),
                                        SolutionError("手牌数量不符"), None])
        run = self.batch((second, first), puzzle_retries=1, skip_failed_puzzles=True)
        self.assertEqual([c.args[2].id for c in enter.call_args_list], [first, first, second, second])
        self.assertEqual([c.kwargs["visible_only"] for c in enter.call_args_list], [True, False, True, False])
        self.assertTrue(all(c.kwargs["skip_completed"] and c.kwargs["require_list"]
                            and not c.kwargs["allow_menu"] for c in enter.call_args_list))
        self.assertEqual(run.state, "partial")
        self.assertEqual(run.finish(False), 2)
        self.assertEqual(run.results[first].state, "partial")
        self.assertIn("仍未生效", run.results[first].message)
        self.assertEqual(run.results[second].reason, "solved")
        self.backend.tap.assert_not_called()

    def test_manual_selection_can_skip_without_retry_or_stop_after_three_retries(self):
        names = ("puzzle_001", "spec_basic_1_01")
        enter = self.scripted_attempts([SolutionError("未通关"), None])
        run = self.batch(names, auto=False, skip_failed_puzzles=True)
        self.assertEqual([c.args[2].id for c in enter.call_args_list], list(names))
        self.assertEqual([item.state for item in run.results.values()], ["partial", "succeeded"])
        enter = self.scripted_attempts(SolutionError("未通关"))
        run = self.batch(names, auto=False, puzzle_retries=3)
        self.assertEqual([c.args[2].id for c in enter.call_args_list], [names[0]] * 4)
        self.assertEqual([c.kwargs["allow_menu"] for c in enter.call_args_list], [True, False, False, False])
        self.assertEqual([item.state for item in run.results.values()], ["failed", "skipped"])
        self.assertEqual(run.state, "failed")

    def test_stop_or_input_guard_prevents_recovery_even_with_skip_enabled(self):
        def stop(*_):
            self.context.tasker.stopping = True
            raise SolutionError("已停止")

        for error, state in ((InputBlocked("失去前台"), "blocked"), (stop, "cancelled")):
            with self.subTest(state=state):
                enter = self.scripted_attempts(error)
                self.backend.is_stopping.side_effect = lambda: self.context.tasker.stopping
                run = self.batch(("puzzle_001", "spec_basic_1_01"), auto=False,
                                 puzzle_retries=3, skip_failed_puzzles=True)
                self.assertEqual(run.state, state)
                enter.assert_called_once()
                self.backend.capture_frame.assert_not_called()
                self.backend.tap.assert_not_called()

    def test_unexpected_item_error_keeps_the_cause_and_does_not_skip_ahead(self):
        first, second = "puzzle_001", "spec_basic_1_01"
        with self.assertLogs(level="ERROR"):
            run = self.batch((first, second), RuntimeError("识别服务中断"), auto=False, skip_failed_puzzles=True)
        self.assertEqual(run.state, "failed")
        self.assertIn("识别服务中断", run.reason)
        self.assertEqual(run.results[first].message, run.reason)
        self.assertEqual(run.results[second].state, "skipped")

    def test_top_row_plays_before_catalog_first_and_list_is_read_again_after_each_return(self):
        self.current = page(word("基本能力①", 240), expanded=False)
        rows = page(word("基本能力①", 240), word("学习【超进化时】吧！", 451),
                    word("【入场曲】【进化时】吧！", 375))
        next_group = page(word("基本能力②", 240), word("学习【毁灭】吧！", 364))
        complete = page(word("基本能力①", 240), word("完成", 335), word("已领取", 365, 430),
                        word("【守护】【突进】【疾驰】吧！", 375))
        played = []

        def expand(x, y):
            self.assertEqual((x, y), (138, 251))
            self.current = rows
            return True

        def solve(context, name, **options):
            self.assertTrue(options["visible_only"] and options["require_list"] and options["skip_completed"])
            self.assertFalse(options["allow_menu"])
            played.append(name)
            self.current = next_group if len(played) == 1 else complete
            return True

        self.backend.tap.side_effect = expand
        run = self.batch(("puzzle_001", "spec_basic_1_01", "spec_basic_2_01"), solve)
        self.assertEqual(played, ["spec_basic_1_01", "spec_basic_2_01"])
        self.assertEqual(run.results["puzzle_001"].reason, "already_claimed")
        self.assertEqual(run.state, "succeeded")
        self.backend.tap.assert_called_once()
        self.backend.swipe.assert_not_called()

    def test_scroll_back_from_middle_then_follow_the_visible_order_even_with_a_locked_copy(self):
        ids = ("puzzle_001", "spec_basic_1_01")
        self.current = page(word("基本能力①", 240), word("【守护】【突进】【疾驰】吧！", 375), top=False)

        def scroll(x, y, end_x, end_y, duration):
            self.assertLess(y, end_y)
            self.current = page(word("基本能力①", 240), word("【入场曲】", 369),
                                word("【入场曲】", 447), word("完成后解锁", 474), shade=75)
            return True

        self.backend.swipe.side_effect = scroll
        row = PuzzleListScanner(self.backend, ROOT, ids).select_first(ids)
        self.assertEqual(row.solution_id, "spec_basic_1_01")
        self.assertFalse(row.completed)
        self.backend.swipe.assert_called_once()

    def test_completed_tab_is_verified_after_playing_the_unfinished_tab(self):
        done = page(word("全部完成", 208, 51), word("基本能力①", 240), word("完成", 335),
                    word("【守护】【突进】【疾驰】吧！", 375), word("已领取", 365, 430))
        self.current = done
        other = page(word("超越圣域", 175), standalone=True)

        def switch(x, y):
            self.current = other if x > 300 else done
            return True

        self.backend.tap.side_effect = switch
        solve = Mock(return_value=True)
        run = self.batch(("puzzle_001", "puzzle_049"), solve)
        self.assertEqual(solve.call_count, 1)
        self.assertEqual(solve.call_args.args[1], "puzzle_049")
        self.assertEqual(run.results["puzzle_001"].reason, "already_claimed")
        self.assertEqual(self.backend.tap.call_count, 3)
        self.backend.swipe.assert_not_called()

    def test_standalone_skips_only_visible_completed_rows_then_scrolls_for_remaining(self):
        self.current = page(word("完成", 147, 53), word("超越圣域", 176), standalone=True)

        def scroll(x, y, end_x, end_y, duration):
            self.assertGreater(y, end_y)
            self.current = page(word("善恶的抉择", 285), standalone=True, top=False, shade=70)
            return True

        self.backend.swipe.side_effect = scroll
        solve = Mock(return_value=True)
        run = self.batch(("puzzle_047", "puzzle_049"), solve)
        self.assertEqual(run.results["puzzle_049"].reason, "already_completed")
        self.assertEqual(run.results["puzzle_047"].reason, "solved")
        self.backend.swipe.assert_called_once()
        self.assertNotIn(PUZZLE_REWARD_CLAIMED, [c.args[0] for c in self.backend.recognize.call_args_list])

    def test_missing_rows_stop_at_stationary_end_without_claiming_success_or_reversing(self):
        self.current = page(word("基本能力①", 240), word("无法辨认", 365))
        solve = Mock()
        run = self.batch(("puzzle_001",), solve)
        self.assertEqual(run.state, "blocked")
        self.assertIn("核实", run.reason)
        self.assertEqual(run.results["puzzle_001"].state, "skipped")
        self.assertEqual(self.backend.swipe.call_count, 2)
        self.assertTrue(all(c.args[1] > c.args[3] for c in self.backend.swipe.call_args_list))
        solve.assert_not_called()

    def scroll_with_inertia(self, x, y, end_x, end_y, duration):
        offset = round((end_y - y) * 1.5)
        shifted = (word(hit.text, hit.box.y + offset, hit.box.x) for hit in self.current.words)
        self.current = page(*shifted, top=False, shade=70)
        return True

    def test_single_search_reverses_at_end_without_skipping_a_group(self):
        scanner = PuzzleListScanner(self.backend, ROOT, ("spec_enhance_royal_01",))
        nav = PuzzleNavigator(self.backend, identity=scanner.entries["spec_enhance_royal_01"].identity)
        self.current = page(word("爆能强化皇家护卫", 160), top=False)

        def at_end(x, y, end_x, end_y, duration):
            if y > end_y:
                return True
            return self.scroll_with_inertia(x, y, end_x, end_y, duration)

        self.backend.swipe.side_effect = at_end
        self.assertIsNotNone(nav.find_in_scroll_list(
            PUZZLE_CATEGORY, "^爆能强化皇家护卫$", scanner.top, scanner.bottom, 8))
        self.assertEqual(self.backend.swipe.call_count, 3)

    def test_repositioning_keeps_numbered_header_visible_for_single_selection(self):
        name = "spec_amulet_bishop_2_02"
        scanner = PuzzleListScanner(self.backend, ROOT, (name,))
        entry = scanner.entries[name]
        assert entry.category is not None
        nav = PuzzleNavigator(self.backend, identity=entry.identity)
        self.current = page(word("护符主教②", 434), word("熟练运用护符主教吧！", 650))
        self.backend.swipe.side_effect = self.scroll_with_inertia
        self.assertTrue(nav.activate_category(
            entry.category, scanner.top, scanner.bottom, 1, entry.identity.title_pattern))
        self.backend.swipe.assert_called_once()
        self.backend.tap.assert_not_called()

    def test_batch_scroll_keeps_low_header_and_clipped_row_in_reach(self):
        self.backend.swipe.side_effect = self.scroll_with_inertia
        for name, group, title in (
            ("spec_enhance_royal_02", word("爆能强化皇家护卫", 446), word("熟练运用爆能强化皇家护卫吧！", 662)),
            ("spec_basic_1_02", word("基本能力①", 240), word("学习【超进化时】吧！", 586)),
        ):
            with self.subTest(name=name):
                self.current = page(group, title)
                self.backend.swipe.reset_mock()
                scanner = PuzzleListScanner(self.backend, ROOT, (name,))
                self.assertEqual(scanner.select_first((name,)).solution_id, name)
                self.backend.swipe.assert_called_once()
                self.backend.tap.assert_not_called()

    def test_long_group_can_continue_below_its_header_after_verified_skips(self):
        self.current = page(word("基本能力①", 240), word("完成", 330), word("【入场曲】", 369),
                            word("已领取", 364, 430))

        def scroll(x, y, end_x, end_y, duration):
            self.assertGreater(y, end_y)
            self.current = page(word("学习【超进化时】吧！", 300), word("基本能力②", 488), top=False, shade=50)
            return True

        self.backend.swipe.side_effect = scroll
        solve = Mock(return_value=True)
        run = self.batch(("spec_basic_1_02", "spec_basic_1_01"), solve)
        self.assertEqual(run.state, "succeeded")
        self.backend.swipe.assert_called_once()
        self.assertEqual(solve.call_args.args[1], "spec_basic_1_02")
        self.assertEqual(run.results["spec_basic_1_01"].reason, "already_claimed")
        self.assertEqual(run.results["spec_basic_1_02"].reason, "solved")

    def test_unrequested_group_still_bounds_the_requested_row_and_reward(self):
        for neighbor in ("协作②", "协作2", "协作"):
            with self.subTest(neighbor=neighbor):
                self.current = page(word("协作①", 215), word(neighbor, 345), word("完成", 423),
                                    word("已领取", 460, 430), word("学习【协作】吧！", 465))
                solve = Mock()
                run = self.batch(("spec_collaboration_1_01",), solve)
                self.assertEqual(run.state, "blocked")
                self.assertEqual(run.results["spec_collaboration_1_01"].state, "skipped")
                solve.assert_not_called()
                self.backend.tap.assert_not_called()

    def test_last_basic_row_remains_unique_when_the_five_row_header_scrolls_away(self):
        ids = ("spec_basic_1_04",)
        self.current = page(word("基本能力①", 240), word("学习【超进化时】吧！", 540))

        def scroll(*args):
            self.current = page(word("同时学习【爆能强化】【模式】吧！", 324),
                                word("爆能强化皇家护卫", 435), top=False, shade=70)
            return True

        self.backend.swipe.side_effect = scroll
        scanner = PuzzleListScanner(self.backend, ROOT, ids)
        row = scanner.select_first(ids)
        self.assertEqual((row.solution_id, row.completed), (ids[0], False))
        identity = scanner.entries[row.solution_id].identity
        self.assertFalse(identity.repeated)
        self.assertEqual(identity.opening["hand_count"], 2)
        self.backend.swipe.assert_called_once()

    def test_ambiguous_group_cannot_certify_a_repeated_title(self):
        self.current = page(word("协作①", 215), word("完成", 300), word("已领取", 330, 430),
                            word("学习【协作】吧！", 340), word("协作1", 460))
        solve = Mock()
        run = self.batch(("spec_collaboration_1_01",), solve)
        self.assertEqual(run.state, "blocked")
        self.backend.tap.assert_not_called()
        self.backend.swipe.assert_not_called()
        solve.assert_not_called()

    def test_repeated_title_is_repositioned_with_its_header_for_the_runner(self):
        ids = ("spec_collaboration_1_01", "spec_collaboration_1_02")
        self.current = page(word("协作①", 345), word("完成", 444), word("已领取", 469, 430),
                            word("学习【协作】吧！", 480), word("熟练运用【协作】吧！", 590))

        def scroll(x, y, end_x, end_y, duration):
            distance = y - end_y
            self.current = page(word("协作①", 345 - distance), word("完成", 444 - distance),
                                word("已领取", 469 - distance, 430), word("学习【协作】吧！", 480 - distance),
                                word("熟练运用【协作】吧！", 590 - distance), top=False, shade=70)
            return True

        self.backend.swipe.side_effect = scroll
        scanner = PuzzleListScanner(self.backend, ROOT, ids)
        first = scanner.select_first(ids)
        self.assertEqual((first.solution_id, first.completed), (ids[0], True))
        self.backend.swipe.assert_not_called()
        second = scanner.select_first(ids[1:])
        self.assertEqual((second.solution_id, second.completed), (ids[1], False))
        self.backend.swipe.assert_called_once()
        entry = scanner.entries[second.solution_id]
        navigator = PuzzleNavigator(self.backend, identity=entry.identity)
        # Re-run the runner's visible-only selection and check both taps on the new viewport.
        center = self.current.words[-1].box.y + 11
        for region in ("puzzle_row_left", "puzzle_row_right"):
            x, _, w, h = self.backend.layout.region(region)
            self.current.image[center-h//2:center+h//2, x:x+w] = [255, 210, 100]
        confirm_x, confirm_y = self.backend.layout.fixed_point("puzzle_confirm")
        result = navigator.select_puzzle(entry.identity.title_pattern, confirm_x, confirm_y,
                                         scanner.top, scanner.bottom, 0, skip_completed=True,
                                         visible_category=entry.category)
        self.assertEqual(result, "selected")
        self.assertEqual([c.args for c in self.backend.tap.call_args_list], [(138, center), (confirm_x, confirm_y)])
        self.backend.swipe.assert_called_once()

    def test_expanding_at_the_scroll_limit_realigns_a_clipped_repeated_title(self):
        ids = ("spec_collaboration_1_02",)
        self.current = page(word("协作①", 530), expanded=False)

        def expanded(header_y):
            return page(word("协作①", header_y), word("学习【协作】吧！", header_y + 125),
                        word("熟练运用【协作】吧！", header_y + 240), top=False, shade=header_y // 3)

        def scroll(x, y, end_x, end_y, duration):
            if self.current.expanded:
                self.current = expanded(max(175, self.current.words[0].box.y - (y - end_y)))
            else:
                # The collapsed list only has 120 px of scroll range left.
                self.current = page(word("协作①", 410), top=False, expanded=False, shade=80)
            return True

        def expand(x, y):
            self.current = expanded(410)
            return True

        self.backend.swipe.side_effect = scroll
        self.backend.tap.side_effect = expand
        row = PuzzleListScanner(self.backend, ROOT, ids).select_first(ids)
        self.assertEqual((row.solution_id, row.completed), (ids[0], False))
        self.backend.tap.assert_called_once_with(138, 421)
        self.assertEqual([c.args[1] - c.args[3] for c in self.backend.swipe.call_args_list], [200, 120])

    def test_headerless_duplicate_cannot_certify_completion_after_an_overshoot(self):
        ids = ("spec_collaboration_1_02",)
        self.current = page(word("协作①", 345), word("熟练运用【协作】吧！", 590))

        def scroll(x, y, end_x, end_y, duration):
            if y > end_y:
                self.current = page(word("完成", 310), word("已领取", 340, 430),
                                    word("熟练运用【协作】吧！", 350), top=False, shade=70)
            else:
                self.current = page(word("协作①", 235), word("熟练运用【协作】吧！", 480),
                                    top=False, shade=40)
            return True

        self.backend.swipe.side_effect = scroll
        row = PuzzleListScanner(self.backend, ROOT, ids).select_first(ids)
        self.assertEqual((row.solution_id, row.completed), (ids[0], False))
        self.assertEqual(self.backend.swipe.call_count, 2)
        self.backend.tap.assert_not_called()

    def test_repeated_title_stops_if_the_header_does_not_return(self):
        self.current = page(word("协作①", 345), word("熟练运用【协作】吧！", 590))

        def scroll(*args):
            self.current = page(word("完成", 310), word("已领取", 340, 430),
                                word("熟练运用【协作】吧！", 350), top=False, shade=70)
            return True

        self.backend.swipe.side_effect = scroll
        solve = Mock()
        run = self.batch(("spec_collaboration_1_02",), solve)
        self.assertEqual(run.state, "blocked")
        self.assertEqual(self.backend.swipe.call_count, 2)
        self.backend.tap.assert_not_called()
        solve.assert_not_called()

    def test_completed_without_claim_is_not_skipped_and_a_failure_stops_the_queue(self):
        self.current = page(word("基本能力①", 240), word("完成", 330), word("【入场曲】", 369),
                            word("领取", 364, 430), word("【守护】【突进】【疾驰】吧！", 460))
        solve = Mock(side_effect=SolutionError("未确认目标关卡已选中"))
        run = self.batch(("puzzle_001", "spec_basic_1_01"), solve)
        self.assertEqual(run.state, "failed")
        self.assertEqual(run.results["spec_basic_1_01"].reason, "solution_failed")
        self.assertEqual(run.results["puzzle_001"].state, "skipped")
        solve.assert_called_once()
        self.backend.swipe.assert_not_called()

    def test_losing_the_list_after_play_does_not_navigate_from_home_again(self):
        self.current = page(word("基本能力①", 240), word("【入场曲】", 369))

        def lose_list(*args, **kwargs):
            self.backend.verify.return_value = False
            return True

        with patch("runtime.puzzle_batch.open_solo_list") as menu:
            run = self.batch(("puzzle_001", "spec_basic_1_01"), lose_list)
        menu.assert_not_called()
        self.assertEqual(run.state, "blocked")
        self.assertEqual(run.results["spec_basic_1_01"].reason, "solved")
        self.assertEqual(run.results["puzzle_001"].state, "skipped")
        self.backend.swipe.assert_not_called()

    def test_stop_during_selection_prevents_entry(self):
        self.current = page(word("基本能力①", 240), word("【入场曲】", 375))

        def stop(*args, **kwargs):
            self.context.tasker.stopping = True
            return True

        self.backend.category_expanded.side_effect = stop
        solve = Mock()
        run = self.batch(("spec_basic_1_01",), solve)
        self.assertEqual(run.state, "cancelled")
        self.assertEqual(run.results["spec_basic_1_01"].state, "skipped")
        solve.assert_not_called()

    def test_visible_row_cannot_start_a_new_search_after_it_disappears(self):
        self.current = page(word("基本能力①", 240), word("【入场曲】", 375))
        with patch("runtime.runner.MaaBackend", return_value=self.backend), self.assertRaisesRegex(
                SolutionError, "未能在列表中识别"):
            run_solution(self.context, "puzzle_001", category="puzzle", skip_completed=True,
                         visible_only=True, require_list=True, allow_menu=False)
        self.backend.tap.assert_not_called()
        self.backend.swipe.assert_not_called()

    def test_explicit_full_catalog_never_enables_list_scanning_implicitly(self):
        names = tuple(reversed([item["id"] for item in puzzle_catalog()]))
        solve = Mock(return_value=True)
        run = self.batch(names, solve, auto=False)
        self.assertEqual(run.state, "succeeded")
        self.assertEqual([c.args[1] for c in solve.call_args_list], list(names))
        self.backend.capture_frame.assert_not_called()
