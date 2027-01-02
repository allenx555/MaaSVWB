from __future__ import annotations

from dataclasses import replace
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, call, patch

import numpy as np
from maa.define import OCRResult, Rect

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "agent"), str(ROOT / "tools")]

from pipeline_nodes import (
    BATTLE_DEFEAT, BATTLE_END_CONFIRM, BATTLE_PLAYER_TURN, TUTORIAL_BATTLE_INFO, TUTORIAL_CONFIRM_ENABLED,
    TUTORIAL_INSTRUCTION, TUTORIAL_INVOCATION, TUTORIAL_LIST, TUTORIAL_NAME, TUTORIAL_OK, TUTORIAL_REWARD,
    TUTORIAL_SPELLBOOST, TUTORIAL_TAB, TUTORIAL_TIMEOUT_RETRY,
)
from runtime.backend import MaaBackend
from runtime.puzzle_navigator import ListNavigationNodes, PuzzleNavigator
from runtime.tutorial import card_still_guided, panel, tutorial_edition, wait_prompt
from solution_engine.executor import SolutionExecutor
from solution_engine.layout import BoardLayout
from solution_engine.models import Solution, SolutionError
from solution_engine.repository import SolutionRepository
from tutorial_commands import outline


def dialogue(y: int, arrow: bool = False) -> np.ndarray:
    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    frame[y-37:y+37, 320:440] = (188, 165, 138)
    frame[[y-48, y+48], 450:960] = 180
    if arrow:
        frame[y+31:y+35, 952:960] = 255
    return frame


def typing_dialogue(length: int, y: int = 227) -> np.ndarray:
    frame = dialogue(y)
    frame[y-10:y+10, 460:460+length*18] = 235
    return frame


class TutorialCommandsTests(unittest.TestCase):
    def test_numbered_dialogue_variants_keep_their_own_instruction(self):
        rows = [[1, 7, 71], [2, 7, 54, "ON", "0:9:BTT_12@0:9:BTT_12_2"],
                [3, 7, 31, "AllyField", "12:0"]]
        labels = {"BTT_12": "获得了纹章", "BTT_12_2": "请启动护符"}
        prompts = outline(rows, labels)["steps"][0]["prompts"]
        self.assertEqual([p["touch"] for p in prompts], list(labels.values()))

    def test_skip_setup_keep_platform_prompts_and_stop_at_free_play(self):
        rows = [[1, 7, 1, "3:11"], [2, 7, 71, "BTT_01"], [3, 7, 54, "ON", "0:1:BTT_02"],
                [4, 7, 31, "AllyHand", "99:0"], [5, 7, 8, "9:25", "Super"],
                [6, 7, 35, "1"], [7, 7, 54, "ON", "BTT_03"], [8, 7, 6, "9:25", "2:0"]]
        result = outline(rows[::-1], {"BTT_01": "开场", "BTT_02": "请<platform def=点击 pc=鼠标悬停>",
                                      "BTT_03": "自由操作"})
        self.assertEqual([s["candidate"] for s in result["steps"]],
                         ["inspect_card", "evolve", "select_choice", "wait_free_play"])
        instruction = result["steps"][0]["prompts"][-1]
        self.assertEqual((instruction["touch"], instruction["mouse"]), ("请点击", "请鼠标悬停"))
        self.assertEqual(result["steps"][1]["evolution_type"], "super")
        self.assertEqual(result["steps"][2]["choice_index"], 2)
        self.assertEqual(result["review"][-1]["command"], 8)

    def test_materials_are_not_board_targets(self):
        rows = [[1, 7, 71], [2, 7, 32, "88:17"], [3, 7, 28, "91:22"], [4, 7, 34],
                [5, 7, 28, "20:18"]]
        fusion, target = outline(rows, {})["steps"]
        self.assertEqual(fusion["materials"][0]["args"], ["91:22"])
        self.assertEqual(target["candidate"], "select_target")
        with self.assertRaises(ValueError):
            outline(rows[:3], {})
        with self.assertRaises(ValueError):
            outline(rows[1:], {})

    def test_crest_prompt_is_not_merged_into_the_next_field_instruction(self):
        rows = [[1, 7, 71], [2, 7, 54, "ON", "BTT_01"], [3, 7, 31, "AllyCrest", "32:0"],
                [4, 7, 54, "ON", "BTT_02"], [5, 7, 31, "AllyField", "27:0"]]
        crest, field = outline(rows, {"BTT_01": "查看纹章", "BTT_02": "启动护符"})["steps"]
        self.assertEqual(crest["candidate"], "inspect_crest")
        self.assertEqual([p["touch"] for p in field["prompts"]], ["启动护符"])

    def test_selection_uses_only_a_matching_highlight_and_never_invents_slots(self):
        rows = [[1, 7, 71], [2, 7, 10, "ON", "27:0"], [3, 7, 54, "ON", "BTT_01"],
                [4, 7, 28, "99:27"], [5, 7, 28, "101:27"], [6, 7, 21, "ON", "42:1", "Ally"],
                [7, 7, 28, "72:42"], [8, 7, 10, "ON", "420:0"], [9, 7, 28, "72:42"],
                [10, 7, 28, "2:0"]]
        hand, other, ally, mismatch, face = outline(rows, {"BTT_01": "舍弃这张卡牌"})["steps"]
        self.assertEqual(hand["candidate"], "select_hand_card")
        self.assertNotIn("hand_index", hand)
        self.assertEqual(other["candidate"], "select_target")
        self.assertEqual(ally["target"], {"type": "ally_follower"})
        self.assertEqual(mismatch["candidate"], "select_target")
        self.assertEqual(face["target"], {"type": "enemy_leader"})

    def test_activation_is_distinct_from_inspection_and_target_selection(self):
        rows = [[1, 7, 71], [2, 7, 31, "AllyField", "27:0"], [3, 7, 54, "ON", "BTT_04"],
                [4, 7, 7, "89:27", "Select"], [5, 7, 28, "34:20"]]
        inspect, activate, target = outline(rows, {"BTT_04": "按下启动按钮"})["steps"]
        self.assertEqual(inspect["candidate"], "inspect_card")
        self.assertEqual(activate["candidate"], "confirm_activation")
        self.assertEqual(activate["prompts"][-1]["touch"], "按下启动按钮")
        self.assertEqual(target["candidate"], "select_target")

    def test_record_instructions_exclude_auto_close_and_opponent_card(self):
        rows = [[1, 7, 71], [2, 7, 54, "ON", "BTT_01"], [3, 7, 36, "ON"],
                [4, 7, 43, "Information"], [5, 7, 45, "10404110", "Ally"],
                [6, 7, 36, "OFF"], [7, 7, 45, "3", "Oppo"]]
        steps = outline(rows, {"BTT_01": "打开对战记录"})["steps"]
        self.assertEqual([s["candidate"] for s in steps],
                         ["open_battle_record", "show_battle_info", "inspect_invocation"])
        self.assertEqual(steps[0]["prompts"][-1]["touch"], "打开对战记录")

    def test_boost_indicator_has_its_own_instruction(self):
        rows = [[1, 8, 71], [2, 8, 54, "ON", "BTT_06"], [3, 8, 38],
                [4, 8, 54, "ON", "BTT_07"], [5, 8, 1, "3:12"]]
        show, play = outline(rows, {"BTT_06": "请点击这边的按钮", "BTT_07": "使用法术"})["steps"]
        self.assertEqual(show["candidate"], "show_spellboost")
        self.assertEqual([p["touch"] for p in play["prompts"]], ["使用法术"])


class TutorialNavigationTests(unittest.TestCase):
    def test_leo_title_accepts_the_observed_ocr_variant_before_selection(self):
        solution = SolutionRepository.for_project(ROOT).load("tutorial_unlimited_03_leo_witch")
        assert solution.navigation
        pattern = solution.navigation["name_pattern"]
        for title in ("莱奥巫师", "莱奧巫师"):
            self.assertRegex(title, pattern)
        for title in ("莱巫师", "法术巫师", "莱奥巫师的说明"):
            self.assertNotRegex(title, pattern)

    @patch("runtime.puzzle_navigator.time.sleep")
    def test_reread_only_the_clicked_title_on_the_highlighted_frame(self, _sleep):
        backend = MagicMock(spec=MaaBackend)
        backend.layout = BoardLayout.load(ROOT / "assets/resource/layouts/default.json")
        nodes = ListNavigationNodes(name=TUTORIAL_NAME, confirm_enabled=TUTORIAL_CONFIRM_ENABLED)
        nav = PuzzleNavigator(backend, nodes)
        nav._tutorial_series = "unlimited"
        before = np.zeros((720, 1280, 3), dtype=np.uint8)
        before[126:131, 248:374] = (138, 178, 251)
        after = before.copy()
        after[171:211, 45:48] = after[171:211, 531:534] = [247, 235, 90]
        title = SimpleNamespace(hit=True, box=Rect(77, 177, 89, 28))
        miss = SimpleNamespace(hit=False, box=None, filtered_results=[], all_results=[
            OCRResult(Rect(77, 177, 89, 28), .923, "莱奧巫师")])
        recovered = OCRResult(Rect(67, 176, 102, 30), .989, "莱奥巫师")
        local = SimpleNamespace(hit=True, box=recovered.box, filtered_results=[recovered])
        moved = OCRResult(Rect(77, 188, 89, 28), .99, "莱奥巫师")
        # Use a strict pattern to exercise the fallback independently of the catalog alias.
        args = ("^莱奥巫师$", 1135, 500, (430, 260), (430, 570), 0)
        for frame, retry, enabled, success in (
            (after, local, True, True),
            (after, local, False, False),
            (after, miss, True, False),
            (after, SimpleNamespace(hit=True, box=moved.box, filtered_results=[moved]), True, False),
            (after, SimpleNamespace(hit=True, box=recovered.box, filtered_results=[recovered, moved]), True, False),
            (before, None, True, False),
        ):
            with self.subTest(retry=retry, enabled=enabled):
                backend.reset_mock()
                backend.capture_frame.side_effect = [before, before, frame]
                backend.recognize.side_effect = [title, title, miss] + ([retry] if retry else [])
                backend.verify.side_effect = lambda node, image: node == TUTORIAL_LIST or enabled
                if success:
                    self.assertEqual(nav.select_puzzle(*args), "selected")
                    self.assertEqual(backend.tap.call_args_list, [call(121, 191), call(1135, 500)])
                    self.assertIs(backend.verify.call_args.args[1], after)
                else:
                    with self.assertRaises(SolutionError):
                        nav.select_puzzle(*args)
                    backend.tap.assert_called_once_with(121, 191)
                self.assertEqual(backend.capture_frame.call_count, 3)
                self.assertEqual(backend.recognize.call_count, 4 if retry else 3)
                if retry:
                    read = backend.recognize.call_args
                    self.assertIs(read.kwargs["frame"], after)
                    self.assertEqual(read.args[1][TUTORIAL_NAME]["expected"], args[0])
                    self.assertEqual(read.args[1][TUTORIAL_NAME]["roi"], [61, 165, 121, 52])
                    self.assertEqual(read.args[1][TUTORIAL_NAME]["threshold"], .9)
                backend.swipe.assert_not_called()

    def test_title_recheck_rejects_truncation_ambiguity_and_wrong_edition(self):
        backend = MagicMock(spec=MaaBackend)
        backend.layout = BoardLayout.load(ROOT / "assets/resource/layouts/default.json")
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        frame[300:340, 45:48] = frame[300:340, 531:534] = [247, 235, 90]
        backend.capture_frame.return_value = frame
        backend.verify.return_value = True
        nav = PuzzleNavigator(backend, ListNavigationNodes(name=TUTORIAL_NAME))
        longer = OCRResult(Rect(77, 307, 90, 26), .99, "解放奥义")
        backend.recognize.side_effect = [SimpleNamespace(hit=False, filtered_results=[], all_results=[longer])]
        self.assertIsNone(nav._find_visible(TUTORIAL_NAME, "^奥义$", None, clicked=Rect(77, 307, 45, 26)))
        self.assertEqual(backend.recognize.call_count, 1)

        row = OCRResult(Rect(77, 307, 90, 26), .99, "中速梦魇")
        other = OCRResult(Rect(77, 435, 90, 26), .99, row.text)
        backend.recognize.side_effect = [SimpleNamespace(hit=True, box=row.box, filtered_results=[row, other])]
        self.assertIsNone(nav._find_visible(TUTORIAL_NAME, "^中速梦魇$", None, clicked=row.box))

        nav = PuzzleNavigator(backend, ListNavigationNodes(name=TUTORIAL_NAME), tutorial_edition="第7弹")
        miss = SimpleNamespace(hit=False, filtered_results=[], all_results=[])
        title = SimpleNamespace(hit=True, box=row.box, filtered_results=[row])
        # Neither an exact hit nor a recovered title may override a mismatched badge.
        for reads in ([title, miss], [miss, title, miss]):
            backend.recognize.side_effect = reads
            self.assertIsNone(nav._find_visible(TUTORIAL_NAME, "^中速梦魇$", None, clicked=row.box))
            badge = backend.recognize.call_args
            self.assertEqual(badge.args[1][TUTORIAL_NAME]["expected"], "第7弹")
            self.assertIs(badge.kwargs["frame"], frame)

    @patch("runtime.puzzle_navigator.time.sleep")
    def test_series_requires_two_selected_frames_before_search_and_rechecks_on_scroll(self, _sleep):
        backend = MagicMock(spec=MaaBackend)
        backend.layout = BoardLayout.load(ROOT / "assets/resource/layouts/default.json")
        backend.is_stopping.return_value = False
        backend.verify.return_value = True
        box = Rect(422, 99, 103, 25)
        backend.recognize.return_value = SimpleNamespace(hit=True, box=box, filtered_results=[box])
        nodes = ListNavigationNodes(name=TUTORIAL_NAME, tab=TUTORIAL_TAB)
        categories = [dict(display_name="基础系列", pattern="基础系列", scope="tab")]
        rotation = np.zeros((720, 1280, 3), dtype=np.uint8)
        basic, unlimited = rotation.copy(), rotation.copy()
        rotation[126:131, 72:198] = (255, 200, 162)
        basic[126:131, 424:550] = (210, 223, 137)
        unlimited[126:131, 248:374] = (138, 178, 251)
        top, bottom = (430, 260), (430, 570)
        for sequence, taps, ready in (
            ([basic, basic], 0, True),
            ([rotation, rotation, rotation, basic, basic], 1, True),
            ([rotation] * 4 + [basic, basic], 2, True),
            ([rotation] * 6, 2, False),
            ([rotation, rotation, unlimited, unlimited], 1, False),
            ([basic, rotation | basic, basic, basic], 0, True),
        ):
            with self.subTest(taps=taps, ready=ready):
                backend.reset_mock()
                backend.capture_frame.side_effect = sequence
                nav = PuzzleNavigator(backend, nodes)
                self.assertEqual(nav.confirm_categories(categories, top, bottom, 8), ready)
                self.assertEqual(backend.capture_frame.call_count, len(sequence))
                self.assertEqual(backend.tap.call_count, taps)
                if ready:
                    backend.capture_frame.side_effect = [rotation]
                    with self.assertRaisesRegex(SolutionError, "选中系列"):
                        nav.find_in_scroll_list(TUTORIAL_NAME, "对战的基础", top, bottom, 8)
                backend.swipe.assert_not_called()

    @patch("runtime.puzzle_navigator.time.sleep")
    def test_translated_tab_still_requires_the_correct_region(self, _sleep):
        backend = MagicMock(spec=MaaBackend)
        backend.layout = BoardLayout.load(ROOT / "assets/resource/layouts/default.json")
        backend.is_stopping.return_value = False
        backend.verify.return_value = True
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        frame[126:131, 248:374] = (138, 178, 251)
        backend.capture_frame.side_effect = [frame, frame]
        box = Rect(254, 99, 103, 25)
        backend.recognize.return_value = SimpleNamespace(hit=True, box=box, filtered_results=[box])
        nav = PuzzleNavigator(backend, ListNavigationNodes(name=TUTORIAL_NAME, tab=TUTORIAL_TAB))
        tab = dict(scope="tab", tab_id="unlimited", display_name="無限制", pattern="^無限制$")
        self.assertTrue(nav._select_tutorial_tab(tab))
        self.assertEqual(nav._tutorial_series, "unlimited")
        self.assertEqual(backend.recognize.call_args.args[1], {TUTORIAL_TAB: {"expected": "^無限制$"}})
        self.assertFalse(nav._select_tutorial_tab({**tab, "tab_id": "unknown"}))
        backend.tap.assert_not_called()

    @patch("runtime.puzzle_navigator.time.sleep")
    def test_scroll_inertia_keeps_title_and_edition_together(self, _sleep):
        backend = MagicMock()
        backend.capture_frame.return_value = np.zeros((720, 1280, 3), dtype=np.uint8)
        nav = PuzzleNavigator(backend, ListNavigationNodes(name=TUTORIAL_NAME),
                              tutorial_edition=tutorial_edition("tutorial_spec_11_enhance_royal"))
        # A 310 px drag can move the title from below the list to y=170,
        # leaving its edition badge above the viewport.
        center = 635

        def scroll(x1, y1, x2, y2, duration):
            nonlocal center
            center += round((y2 - y1) * 1.5)
            return True

        def recognize(node, overrides, *, frame):
            params = overrides[node]
            if "roi" in params:
                return SimpleNamespace(hit=params["expected"] == "最新弹" and center - 38 >= 150)
            if not 165 <= center <= 580:
                return None
            row = OCRResult(Rect(80, center - 11, 168, 22), 0.99, "爆能强化皇家护卫")
            return SimpleNamespace(hit=True, box=row.box, filtered_results=[row])

        backend.swipe.side_effect = scroll
        backend.recognize.side_effect = recognize
        match = nav.find_in_scroll_list(TUTORIAL_NAME, "^爆能强化皇家护卫$", (430, 260), (430, 570), 1)
        self.assertIsNotNone(match)
        backend.swipe.assert_called_once()

    @patch("runtime.puzzle_navigator.time.sleep")
    def test_search_reverses_at_the_end_even_if_the_preview_animates(self, _sleep):
        backend = MagicMock()
        nav = PuzzleNavigator(backend, ListNavigationNodes(name=TUTORIAL_NAME))
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        animated = frame.copy()
        animated[:, 580:] = 200
        found = SimpleNamespace(hit=True, box=Rect(90, 194, 120, 22))
        backend.capture_frame.side_effect = [frame, animated, frame, animated, animated]
        backend.recognize.side_effect = [None, None, None, found, found]
        result = nav.find_in_scroll_list(TUTORIAL_NAME, "亡者梦[魇魔]", (430, 260), (430, 570), 25)
        self.assertIsNotNone(result)
        self.assertEqual(backend.swipe.call_count, 3)
        backend.swipe.assert_called_with(430, 260, 430, 480, 900)

    def test_same_name_needs_badge_on_the_same_row(self):
        self.assertEqual(tutorial_edition("tutorial_spec_11_midrange_nightmare"), "最新弹")
        edition = tutorial_edition("tutorial_spec_07_midrange_nightmare")
        self.assertEqual(edition, "第7弹")
        backend = MagicMock()
        nav = PuzzleNavigator(backend, ListNavigationNodes(name=TUTORIAL_NAME), tutorial_edition=edition)
        row1 = OCRResult(Rect(90, 194, 120, 22), 0.96, "中速梦魇")
        row2 = OCRResult(Rect(90, 322, 120, 22), 0.98, "中速梦魇")
        result = SimpleNamespace(hit=True, box=row1.box, filtered_results=[row1, row2])

        def recognize(node, overrides, *, frame):
            params = overrides[node]
            if "roi" not in params:
                return result
            return SimpleNamespace(hit=params["expected"] == "第7弹" and params["roi"][1] > 240)

        backend.recognize.side_effect = recognize
        match = nav._find_visible(TUTORIAL_NAME, "^中速梦魇$", None)
        self.assertIsNotNone(match)
        assert match is not None
        self.assertEqual(match.box.y, 322)
        result.filtered_results = [row1]
        self.assertIsNone(nav._find_visible(TUTORIAL_NAME, "^中速梦魇$", None))


@patch("runtime.tutorial.time.sleep")
class TutorialRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.backend = MagicMock()
        self.backend.is_stopping.return_value = False
        self.backend.layout = BoardLayout.load(ROOT / "assets/resource/layouts/default.json")
        self.backend.recognize.return_value = None
        self.backend.verify.return_value = False

    def test_record_stops_when_expected_invocation_card_is_missing(self, _sleep):
        solution = Solution.from_dict(dict(
            id="record", name="对战记录", category="tutorial", reference_resolution=[1280, 720],
            steps=[{"action": "open_battle_record"}, {"action": "show_battle_info"},
                   {"action": "inspect_invocation", "card_name": "圣德芬"}, {"action": "end_turn"}],
        ))
        self.backend.tap_recognition.side_effect = [True, False]
        with self.assertRaisesRegex(SolutionError, "查看瞬念召唤卡牌"):
            SolutionExecutor(self.backend, layout=self.backend.layout).execute(solution)
        self.backend.tap.assert_called_once_with(*self.backend.layout.fixed_point("battle_record"))
        self.backend.tap_recognition.assert_any_call(TUTORIAL_BATTLE_INFO, 5000)
        self.backend.tap_recognition.assert_called_with(TUTORIAL_INVOCATION, 5000, expected_text="圣德芬")

    def test_free_play_end_turn_stops_if_the_unused_cards_prompt_remains(self, _sleep):
        solution = Solution.from_dict(dict(
            id="free_play", name="自由操作", category="tutorial", reference_resolution=[1280, 720],
            steps=[{"action": "end_turn"}, {"action": "use_extra_energy"}],
        ))
        self.backend.wait_recognition.return_value = True
        self.backend.wait_recognition_gone.return_value = False
        with self.assertRaisesRegex(SolutionError, "等待结束回合确认消失"):
            SolutionExecutor(self.backend, layout=self.backend.layout).execute(solution)
        self.backend.tap_recognition.assert_called_once_with(BATTLE_END_CONFIRM, 1500)
        self.backend.tap.assert_called_once_with(*self.backend.layout.fixed_point("end_turn"))

    def test_only_advance_dialogue_then_wait_for_the_requested_instruction(self, _sleep):
        sheet = dialogue(633)
        self.assertIsNone(panel(np.full_like(sheet, [188, 165, 138])))
        self.backend.capture_frame.side_effect = [dialogue(360, True), sheet, sheet, sheet]
        self.backend.recognize.side_effect = [
            SimpleNamespace(all_results=[OCRResult(Rect(460, 605, 240, 24), 0.98, t)])
            for t in ("结束回合", "请使用『随从』", "请使用『随从』")
        ]
        self.assertTrue(wait_prompt(self.backend, "使用随从"))
        self.backend.tap.assert_called_once_with(*self.backend.layout.fixed_point("puzzle_prompt_blank"))

    def test_typing_taps_follow_new_text_and_stop_at_the_instruction(self, sleep):
        frames = [typing_dialogue(i) for i in (2, 4, 6, 6)]
        self.backend.capture_frame.side_effect = [
            *frames, dialogue(227, True), typing_dialogue(2), typing_dialogue(4),
            typing_dialogue(5), typing_dialogue(5),
        ]
        taps = []
        self.backend.tap.side_effect = lambda *_: taps.append(self.backend.capture_frame.call_count) or True
        text = [
            "这个", "这个效果", "这个效果可以", "这个效果可以", "请你", "请你攻击", "请你攻击吧", "请你攻击吧",
        ]

        def clock():
            return .05 * self.backend.capture_frame.call_count + sum(c.args[0] for c in sleep.call_args_list)

        with (patch("runtime.tutorial.time.monotonic", side_effect=clock),
              patch("runtime.tutorial._text", side_effect=text)):
            self.assertTrue(wait_prompt(self.backend, "攻击"))
        self.assertEqual(taps, [2, 3, 5])
        blank = self.backend.layout.fixed_point("puzzle_prompt_blank")
        self.assertEqual(self.backend.tap.call_args_list, [call(*blank)] * 3)
        for pause in sleep.call_args_list[:5]:
            self.assertAlmostEqual(pause.args[0], .13)

    def test_typing_needs_consecutive_visible_text_growth_without_a_highlight(self, _sleep):
        short, long = typing_dialogue(2), typing_dialogue(5)
        raised = long.copy()
        raised[350:699, [700, 940]] = (245, 201, 116)
        fading = short.copy()
        fading[576:704, [605, 767]] = (145, 171, 91)
        covered = long.copy()
        covered[175:279, 320:440] = 0
        covered[21, 60:400, 0] = 120
        covered[110:270, 433, 0] = 125
        for reason, frames, second in (
            ("OCR noise", [short, short], "这是新文字"),
            ("another phrase", [short, long], "另一段对白"),
            ("failed capture", [short, None, long], "这是新文字"),
            ("missing panel", [short, np.zeros_like(short), long], "这是新文字"),
            ("moved panel", [short, typing_dialogue(5, 633)], "这是新文字"),
            ("highlight", [short, raised], "这是新文字"),
            ("fading highlight", [fading, long], "这是新文字"),
            ("covered portrait", [short, covered], "这是新文字"),
        ):
            with self.subTest(reason=reason):
                self.backend.capture_frame.side_effect = [*frames, raised, raised]
                with patch("runtime.tutorial._text", side_effect=["这是", second, "请出牌", "请出牌"]):
                    self.assertTrue(wait_prompt(self.backend, "请出牌", play_card=True))
                self.backend.tap.assert_not_called()

    def test_dim_compact_hand_stops_typing_without_authorizing_a_drag(self, _sleep):
        # HD "使用卡牌": the compact card glows before the taller drag frame appears.
        compact = [typing_dialogue(n) for n in (3, 5, 7, 9, 9)]
        for frame in compact:
            frame[576:704, [605, 767]] = (145, 171, 91)
        raised = compact[-1].copy()
        raised[350:699, [540, 830]] = (245, 201, 116)
        self.backend.capture_frame.side_effect = [*compact, raised]
        text = ["那么来", "那么来实际", "那么来实际操作"] + ["那么来实际操作请尝试拖动卡牌"] * 3
        with patch("runtime.tutorial._text", side_effect=text):
            self.assertTrue(wait_prompt(self.backend, "尝试拖动卡牌", play_card=True))
        self.backend.tap.assert_not_called()
        self.assertEqual(self.backend.capture_frame.call_count, 6)
        self.backend.capture_frame.side_effect = [compact[-1], compact[-1]]
        with patch("runtime.tutorial._text", return_value=text[-1]):
            self.assertFalse(card_still_guided(self.backend, "尝试拖动卡牌", 675))

    def test_cost_glow_alone_does_not_block_typing_taps(self, _sleep):
        first, next_line = typing_dialogue(2), typing_dialogue(4)
        next_line[575:706, 605:610] = (145, 171, 91)
        next_line[570:622, 765:770] = (145, 171, 91)
        self.backend.capture_frame.side_effect = [first, next_line, dialogue(227), dialogue(227)]
        with patch("runtime.tutorial._text", side_effect=["使用", "使用卡牌", "请攻击", "请攻击"]):
            self.assertTrue(wait_prompt(self.backend, "请攻击"))
        self.backend.tap.assert_called_once_with(*self.backend.layout.fixed_point("puzzle_prompt_blank"))

    def test_finish_limits_typing_taps_per_arrow_and_uses_safe_blanks(self, _sleep):
        mulligan = [np.roll(typing_dialogue(i, 107), 190, axis=1) for i in range(1, 6)]
        right = [np.roll(typing_dialogue(i), 167, axis=1) for i in range(1, 3)]
        self.backend.capture_frame.side_effect = [
            *mulligan, np.roll(dialogue(107, True), 190, axis=1), *right, np.zeros_like(right[0]),
        ]
        self.backend.verify.side_effect = lambda node, _: node == TUTORIAL_LIST
        with patch("runtime.tutorial._text", side_effect=["一" * i for i in (1, 2, 3, 4, 5, 1, 2)]):
            self.assertTrue(wait_prompt(self.backend, "", finish=True))
        blank = self.backend.layout.fixed_point
        self.assertEqual(self.backend.tap.call_args_list, [
            *([call(*blank("mulligan_prompt_blank"))] * 4), call(*blank("battle_blank_right")),
        ])

    def test_failed_typing_tap_stops_immediately(self, _sleep):
        self.backend.capture_frame.side_effect = [typing_dialogue(2), typing_dialogue(4)]
        self.backend.tap.return_value = False
        with patch("runtime.tutorial._text", side_effect=["现在", "现在开始"]):
            self.assertFalse(wait_prompt(self.backend, "使用随从"))
        self.backend.tap.assert_called_once()

    def test_stop_during_typing_ocr_prevents_the_tap(self, _sleep):
        self.backend.capture_frame.side_effect = [typing_dialogue(2), typing_dialogue(4)]
        with patch("runtime.tutorial._text", side_effect=["现在", "现在开始"]) as read:
            self.backend.is_stopping.side_effect = lambda: read.call_count == 2
            self.assertFalse(wait_prompt(self.backend, "使用随从"))
        self.backend.tap.assert_not_called()

    def test_typing_does_not_spend_or_bypass_the_page_limit(self, _sleep):
        page = [typing_dialogue(2), typing_dialogue(4), dialogue(227, True)]
        self.backend.capture_frame.side_effect = page * 33
        with (patch("runtime.tutorial._text", side_effect=["现在", "现在开始"] * 33),
              self.assertRaisesRegex(SolutionError, "教学对话推进超限")):
            wait_prompt(self.backend, "使用随从")
        self.assertEqual(self.backend.tap.call_count, 33 + 32)

    def test_required_dialogue_waits_for_arrow_before_tapping(self, _sleep):
        start, middle, arrow = typing_dialogue(2), typing_dialogue(4), dialogue(227, True)
        board = np.zeros_like(start)
        for free_play in (False, True):
            with self.subTest(free_play=free_play):
                self.backend.reset_mock()
                self.backend.capture_frame.side_effect = [start, middle, arrow] + [board] * 5
                self.backend.verify.side_effect = lambda node, _: node == BATTLE_PLAYER_TURN
                text = ["现在", "现在开始", "现在开始自由操作"] if free_play else ["用普通攻击"]
                with patch("runtime.tutorial._text", side_effect=text):
                    self.assertTrue(wait_prompt(self.backend, "自由操作" if free_play else "用普通攻击",
                                                free_play=free_play, advance_prompt=not free_play))
                self.backend.tap.assert_called_once()

    def test_split_instruction_keeps_reading_order_across_frames(self, _sleep):
        first = OCRResult(Rect(453, 605, 390, 24), 0.98, "接下来，用『洋葱军团兵』进行攻击，")
        left = OCRResult(Rect(458, 638, 161, 24), 0.99, "通过【攻击时】")
        # Native recognition may deserialize a box as a list instead of Rect.
        right = SimpleNamespace(box=[619, 637, 203, 27], text="能力发动魔力增幅。")
        self.backend.capture_frame.side_effect = [dialogue(633), dialogue(633)]
        self.backend.recognize.side_effect = [
            SimpleNamespace(all_results=[first, right, left]),
            SimpleNamespace(all_results=[first, left, right]),
        ]
        self.assertTrue(wait_prompt(self.backend, "进行攻击通过攻击时能力"))
        self.assertEqual(self.backend.recognize.call_count, 2)
        self.backend.tap.assert_not_called()

    def test_overlapping_fairy_instruction_rereads_only_the_affected_line_on_each_frame(self, _sleep):
        solution = SolutionRepository.for_project(ROOT).load("tutorial_spec_05_fairy_elf")
        prompt = solution.steps[14]["tutorial_prompt"]
        frames = [dialogue(227), dialogue(227)]
        for frame in frames:
            frame[350:699, [700, 940]] = (245, 201, 116)
        self.backend.capture_frame.side_effect = frames
        results = []
        for extra in ("目", "用"):
            results.append(SimpleNamespace(all_results=[
                OCRResult(Rect(448, 195, 65, 30), 0.99, "很好。"),
                SimpleNamespace(box=[541, 228, 95, 31], text=f"{extra}『妖精』"),
                OCRResult(Rect(452, 230, 100, 28), 1.0, "立即使用"),
            ]))
            results.append(SimpleNamespace(all_results=[
                OCRResult(Rect(452, 228, 184, 31), 0.99, "立即使用『妖精』"),
            ]))
        self.backend.recognize.side_effect = results
        self.assertTrue(wait_prompt(self.backend, prompt, play_card=True))
        self.assertEqual(self.backend.capture_frame.call_count, 2)
        self.assertEqual(self.backend.recognize.call_count, 4)
        node = TUTORIAL_INSTRUCTION
        for frame, reread in zip(frames, self.backend.recognize.call_args_list[1::2]):
            self.assertIs(reread.kwargs["frame"], frame)
            self.assertEqual(reread.args, (node, {node: {"roi": [452, 228, 184, 31], "only_rec": True}}))
        self.backend.tap.assert_not_called()

    def test_overlapping_line_preserves_the_original_when_rereading_is_unreliable(self, _sleep):
        self.backend.capture_frame.return_value = dialogue(227)
        original = SimpleNamespace(all_results=[
            OCRResult(Rect(455, 230, 65, 30), 0.99, "请使用"),
            OCRResult(Rect(516, 228, 150, 32), 0.99, "『月影指环』"),
        ])
        bad = OCRResult(Rect(455, 228, 211, 32), 0.4, "请使用『影指环』")
        self.backend.recognize.side_effect = [original, None, original, SimpleNamespace(all_results=[bad])]
        self.assertTrue(wait_prompt(self.backend, "使用月影指环"))
        self.assertEqual(self.backend.capture_frame.call_count, 2)
        self.assertEqual(self.backend.recognize.call_count, 4)
        self.backend.tap.assert_not_called()

    def test_overlapping_instruction_still_requires_two_matching_frames(self, _sleep):
        self.backend.capture_frame.return_value = dialogue(227)
        self.backend.is_stopping.side_effect = [False, False, True]
        split = SimpleNamespace(all_results=[
            OCRResult(Rect(458, 229, 68, 28), 0.99, "请攻击"),
            OCRResult(Rect(535, 228, 48, 30), 0.99, "对方"),
            OCRResult(Rect(574, 230, 86, 28), 0.99, "主战者"),
        ])
        line = Rect(458, 228, 202, 30)
        self.backend.recognize.side_effect = [
            split, SimpleNamespace(all_results=[OCRResult(line, 0.99, "请攻击对方主战者")]),
            split, SimpleNamespace(all_results=[OCRResult(line, 0.99, "请攻击对方随从")]),
        ]
        self.assertFalse(wait_prompt(self.backend, "攻击对方主战者"))
        self.assertEqual(self.backend.recognize.call_count, 4)
        self.assertEqual(self.backend.recognize.call_args.args[1][TUTORIAL_INSTRUCTION]["roi"], list(line))
        self.backend.tap.assert_not_called()

    def test_buff_elf_opening_accepts_hd_ocr_noise_before_the_card_name(self, _sleep):
        solution = SolutionRepository.for_project(ROOT).load("tutorial_spec_08_buff_elf")
        prompt = solution.steps[0]["tutorial_prompt"]
        sheet = dialogue(227)
        sheet[350:699, [215, 500]] = (245, 201, 116)
        self.backend.capture_frame.return_value = sheet
        for text, expected in (("使用『引路船工』。", True), ("使用月引路船工", True),
                               ("让『引路船工』进化。", False), ("使用『虫风花』。", False)):
            with self.subTest(text=text):
                self.backend.is_stopping.side_effect = [False, False, True]
                self.backend.recognize.return_value = SimpleNamespace(
                    all_results=[OCRResult(Rect(460, 232, 240, 24), 0.98, text)]
                )
                self.assertEqual(wait_prompt(self.backend, prompt, play_card=True), expected)
        self.backend.tap.assert_not_called()

    def test_hd_split_card_name_stays_stable_across_ocr_frames(self, _sleep):
        solution = SolutionRepository.for_project(ROOT).load("tutorial_basic_01_fairy_elf")
        sheet = dialogue(227)
        sheet[350:699, [215, 500]] = (245, 201, 116)
        self.backend.capture_frame.return_value = sheet
        self.backend.is_stopping.side_effect = [False, False, True]
        self.backend.recognize.side_effect = [
            SimpleNamespace(all_results=[
                OCRResult(Rect(510, 231, 175, 25), 0.91, "月『妖精驯服者』。"),
                OCRResult(Rect(458, 232, 50, 25), 0.99, "使用"),
            ]),
            SimpleNamespace(all_results=[OCRResult(Rect(458, 232, 227, 25), 0.99, "使用『妖精驯服者』。")]),
        ]
        self.assertTrue(wait_prompt(self.backend, solution.steps[0]["tutorial_prompt"], play_card=True))
        self.backend.tap.assert_not_called()

    def test_card_name_starting_with_moon_keeps_its_first_character(self, _sleep):
        self.backend.capture_frame.return_value = dialogue(227)
        self.backend.is_stopping.side_effect = [False, False, True]
        self.backend.recognize.return_value = SimpleNamespace(
            all_results=[OCRResult(Rect(458, 232, 205, 25), 0.99, "使用『月影指环』。")]
        )
        self.assertTrue(wait_prompt(self.backend, "使用月影指环"))

    def test_card_retry_needs_the_same_highlight_and_instruction_after_drag(self, _sleep):
        highlighted = dialogue(227)
        highlighted[350:699, [405, 688]] = (245, 201, 116)
        with patch("runtime.tutorial._text", return_value="请使用魔女的炼金炉"):
            self.backend.capture_frame.return_value = highlighted
            self.assertTrue(card_still_guided(self.backend, "使用魔女", 540))
            self.assertFalse(card_still_guided(self.backend, "使用魔女", 800))
            self.assertFalse(card_still_guided(self.backend, "使用怨灵", 540))
            self.backend.capture_frame.side_effect = [highlighted, dialogue(227)]
            self.assertFalse(card_still_guided(self.backend, "使用魔女", 540))

    def test_pc_evolve_tooltip_only_covers_the_top_half_of_the_portrait(self, _sleep):
        sheet = dialogue(227)
        sheet[:235, 320:440] = (40, 30, 22)
        sheet[235:265, 320:440] = (203, 190, 142)
        self.assertEqual(panel(sheet), (640, 227, False))
        sheet[179, 450:960] = 0
        self.assertIsNone(panel(sheet))

    def test_pc_hand_tooltip_can_cover_the_portrait_only_for_a_play_instruction(self, _sleep):
        sheet = dialogue(227)
        sheet[175:279, 320:440] = 0
        sheet[21, 60:400, 0] = 120
        sheet[110:270, 433, 0] = 125
        sheet[336:708, [485, 720]] = (250, 200, 60)
        self.assertIsNone(panel(sheet))
        with patch("runtime.tutorial._text", return_value="尝试一下使用跑酷吧"):
            self.backend.capture_frame.side_effect = [sheet, sheet]
            self.assertTrue(wait_prompt(self.backend, "使用跑酷", play_card=True))
        self.backend.tap.assert_not_called()
        sheet[21, 60:400, 0] = 0
        self.assertIsNone(panel(sheet, play_card=True))

    def test_mulligan_retries_only_the_unmoved_card_and_stops_before_confirm(self, _sleep):
        solution = SolutionRepository.for_project(ROOT).load("tutorial_basic_battle_basics_mulligan")
        self.backend.wait_recognition.return_value = True
        self.backend.verify.return_value = True
        self.backend.wait_changed.side_effect = [False, True, True, False, False]
        with self.assertRaisesRegex(SolutionError, "第 4 张牌未移走"):
            SolutionExecutor(self.backend, layout=self.backend.layout).execute(solution)
        xs = [args[0] for args, _ in self.backend.swipe.call_args_list]
        self.assertEqual(xs, [273, 273, 476, 884, 884])
        self.backend.tap.assert_not_called()

    def test_mulligan_advances_between_rows_without_hovering_an_opening_card(self, _sleep):
        explanation = np.roll(dialogue(107, True), 190, axis=1)
        instruction = np.roll(dialogue(107), 190, axis=1)
        self.backend.capture_frame.side_effect = [explanation, instruction, instruction]
        with patch("runtime.tutorial._text", return_value="将高费用的卡牌移动至上方框内"):
            self.assertTrue(wait_prompt(self.backend, "将高费用的卡牌移"))
        _, y = self.backend.tap.call_args.args
        self.assertTrue(331 < y < 380)

    def test_right_dialogue_advances_outside_the_long_card_detail_panel(self, _sleep):
        explanation = np.roll(dialogue(227, True), 167, axis=1)
        instruction = dialogue(227)
        self.backend.capture_frame.side_effect = [explanation, instruction, instruction]
        with patch("runtime.tutorial._text", return_value="使用卡特斯罗特"):
            self.assertTrue(wait_prompt(self.backend, "使用卡特斯罗特"))
        self.backend.tap.assert_called_once()
        x, y = self.backend.tap.call_args.args
        self.assertTrue(470 < x < 1140 and 177 < y < 277)

    def test_centered_dialogue_retries_on_sheet_only_if_the_page_did_not_turn(self, sleep):
        first = dialogue(397, True)
        second = first.copy()
        second[380:401, 480:815] = 215
        instruction = dialogue(397)
        self.backend.capture_frame.side_effect = [first, first, second, second, second, second, instruction, instruction]
        with (patch("runtime.tutorial.time.monotonic", side_effect=lambda: sum(c.args[0] for c in sleep.call_args_list)),
              patch("runtime.tutorial._text", return_value="选择生命值为3的随从吧")):
            self.assertTrue(wait_prompt(self.backend, "生命值为3"))
        blank = self.backend.layout.fixed_point("puzzle_prompt_blank")
        self.assertEqual([call.args for call in self.backend.tap.call_args_list], [blank, blank, (640, 397)])

    def test_guided_attack_waits_for_the_rest_of_the_sentence(self, _sleep):
        self.backend.capture_frame.return_value = dialogue(633)
        with patch("runtime.tutorial._text", side_effect=[
            "可以立即攻击", "可以立即攻击主战者", "可以立即攻击主战者吧", "可以立即攻击主战者吧",
        ]):
            self.assertTrue(wait_prompt(self.backend, "可以立即攻击"))
        self.assertEqual(self.backend.capture_frame.call_count, 4)

    def test_instruction_must_stay_in_one_panel_despite_hand_title_noise(self, _sleep):
        self.backend.capture_frame.side_effect = [dialogue(227), dialogue(633), dialogue(633)]
        with patch("runtime.tutorial._text", side_effect=[
            "查看大地之魔片", "薇儿的审讯查看大地之魔片", "查看大地之魔片",
        ]):
            self.assertTrue(wait_prompt(self.backend, "查看大地之魔片"))
        self.assertEqual(self.backend.capture_frame.call_count, 3)
        self.backend.tap.assert_not_called()

    def test_late_dialogue_allows_the_next_instruction_but_cannot_extend_forever(self, _sleep):
        now = 0

        def capture():
            nonlocal now
            now += 4
            if now >= 68 and not endless:
                return dialogue(633)
            return dialogue(397 if now % 8 else 227, True)

        self.backend.capture_frame.side_effect = capture
        with (patch("runtime.tutorial.time.monotonic", side_effect=lambda: now),
              patch("runtime.tutorial._text", return_value="请点击羽翼石像查看能力")):
            endless = False
            self.assertTrue(wait_prompt(self.backend, "羽翼石像查看能力"))
            now = 0
            endless = True
            with self.assertRaisesRegex(SolutionError, "未等到教程指引"):
                wait_prompt(self.backend, "羽翼石像查看能力")
            self.assertLessEqual(now, 100)

    def test_continue_arrow_can_appear_after_the_card_name(self, sleep):
        sheet = dialogue(227)
        elapsed = 0.0

        def advance(seconds):
            nonlocal elapsed
            elapsed += seconds

        def capture():
            if not self.backend.tap.called and elapsed >= 1.0:
                return dialogue(227, True)
            return sheet

        sleep.side_effect = advance
        self.backend.capture_frame.side_effect = capture
        with patch("runtime.tutorial._text", side_effect=lambda *_:
                   "使用妖精驯服者" if self.backend.tap.called else "比如这张卡牌妖精驯服者"):
            self.assertTrue(wait_prompt(self.backend, "妖精驯服者"))
        self.backend.tap.assert_called_once()

    def test_arrow_only_move_waits_for_the_last_spoken_instruction_to_close(self, _sleep):
        board = np.zeros((720, 1280, 3), dtype=np.uint8)
        self.backend.capture_frame.side_effect = [
            dialogue(227, True), board, dialogue(633), dialogue(633, True), *([board] * 5)
        ]
        with patch("runtime.tutorial._text", side_effect=["上一句", "用普通攻击打倒"]):
            self.assertTrue(wait_prompt(self.backend, "用普通攻击", advance_prompt=True))
        self.assertEqual(self.backend.tap.call_count, 2)
        self.assertEqual(self.backend.capture_frame.call_count, 9)

    def test_free_play_needs_explicit_release_and_stable_player_turn(self, _sleep):
        board = np.zeros((720, 1280, 3), dtype=np.uint8)
        self.backend.capture_frame.side_effect = [board] * 6 + [dialogue(227, True)] + [board] * 5
        self.backend.verify.side_effect = lambda node, frame: node == BATTLE_PLAYER_TURN
        with patch("runtime.tutorial._text", return_value="从现在起可以自由操作"):
            self.assertTrue(wait_prompt(self.backend, "自由操作", free_play=True))
        self.backend.tap.assert_called_once()
        self.assertEqual(self.backend.capture_frame.call_count, 12)

    def test_free_play_opens_a_collapsed_hand_before_dragging_the_last_card(self, _sleep):
        repository = SolutionRepository.for_project(ROOT)
        for lesson, count in (("tutorial_basic_01_puppet_nemesis", 5), ("tutorial_unlimited_02_ward_bishop", 3)):
            solution = repository.load(lesson)
            start = next(i for i, step in enumerate(solution.steps) if step["action"] == "wait_free_play")
            opening = replace(solution, steps=solution.steps[start:start + 2])
            for expanded in (False, True):
                with self.subTest(lesson=lesson, expanded=expanded):
                    self.backend.reset_mock()
                    self.backend.read_hand_count.return_value = count
                    self.backend.hand_is_expanded.return_value = expanded
                    layout = self.backend.layout
                    SolutionExecutor(self.backend, layout=layout).execute(opening)
                    inputs = [(name, args[:2]) for name, args, _ in self.backend.method_calls
                              if name in ("tap", "swipe")]
                    expected = [] if expanded else [("tap", layout.fixed_point("hand_expand"))]
                    self.assertEqual(inputs, [*expected, ("swipe", layout.indexed_point("hand", count, count))])

    def test_crest_row_moves_up_only_above_the_spellboost_button(self, _sleep):
        solution = Solution.from_dict(dict(
            id="crests", name="查看纹章", category="tutorial", reference_resolution=[1280, 720],
            steps=[dict(action="inspect_crest", crest_index=2)],
        ))
        for visible, center_y in ((False, 624), (True, 578)):
            with self.subTest(spellboost=visible):
                self.backend.reset_mock()
                self.backend.verify.return_value = visible
                SolutionExecutor(self.backend, layout=self.backend.layout).execute(solution)
                self.backend.verify.assert_called_once_with(TUTORIAL_SPELLBOOST)
                self.backend.inspect_card.assert_called_once()
                x, y = self.backend.inspect_card.call_args.args
                self.assertAlmostEqual(x, 121, delta=12)
                self.assertAlmostEqual(y, center_y, delta=14)

    def test_seven_card_fan_uses_the_exposed_area_on_the_right(self, _sleep):
        self.backend.read_hand_count.return_value = 7
        self.backend.hand_is_expanded.return_value = True
        solution = Solution.from_dict(dict(
            id="fan", name="中速梦魇", category="tutorial", reference_resolution=[1280, 720],
            steps=[dict(action="inspect_card", hand_count=7, hand_index=5),
                   dict(action="inspect_card", hand_count=7, hand_index=6),
                   dict(action="play_card", hand_count=7, hand_index=7)],
        ))
        SolutionExecutor(self.backend, layout=self.backend.layout).execute(solution)
        # The Steam fan still hovers the fourth card near x=730.
        fifth, sixth = self.backend.inspect_card.call_args_list
        self.assertIn(fifth.args[0], range(750, 810))
        self.assertIn(sixth.args[0], range(855, 940))
        self.assertIn(self.backend.swipe.call_args.args[0], range(960, 1080))

    def test_failed_sync_blocks_the_card_drag(self, _sleep):
        solution = SolutionRepository.for_project(ROOT).load("tutorial_basic_battle_basics_play_card")
        self.backend.wait_tutorial_prompt.return_value = False
        with self.assertRaises(SolutionError):
            SolutionExecutor(self.backend, layout=self.backend.layout).execute(solution)
        self.backend.swipe.assert_not_called()
        self.backend.tap.assert_not_called()

    def test_fusion_requires_the_material_hint_before_tapping_cards(self, _sleep):
        solution = Solution.from_dict(dict(
            id="fusion", name="双素材", category="tutorial", reference_resolution=[1280, 720],
            steps=[dict(action="fuse_card", hand_count=7, hand_index=2, expand_hand=False,
                        choice_count=4, choice_indices=[3, 4], material_prompt="就能制作创造物")],
        ))
        self.backend.read_hand_count.return_value = 7
        self.backend.wait_tutorial_prompt.return_value = False
        with self.assertRaisesRegex(SolutionError, "融合素材"):
            SolutionExecutor(self.backend, layout=self.backend.layout).execute(solution)
        self.backend.wait_tutorial_prompt.assert_called_once_with("就能制作创造物")
        self.backend.tap.assert_not_called()

    def test_explanation_only_taps_once_even_if_the_button_stays_visible(self, _sleep):
        self.backend.capture_frame.return_value = np.zeros((720, 1280, 3), dtype=np.uint8)
        self.backend.verify.side_effect = lambda node, _: node == TUTORIAL_OK
        self.backend.recognize.return_value = SimpleNamespace(hit=True, box=Rect(610, 620, 54, 30))
        self.backend.probe.side_effect = [False, None, False] + [True] * 24
        self.backend.is_stopping.side_effect = lambda: self.backend.tap.call_count > 2
        with self.assertRaisesRegex(SolutionError, "教程说明页未关闭"):
            wait_prompt(self.backend, "使用随从")
        self.backend.tap.assert_called_once_with(637, 635)
        self.backend.clear_card_hover.assert_called_once()

    def test_explanation_waits_for_the_click_before_moving_and_observes_dismissal(self, sleep):
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        ok = SimpleNamespace(hit=True, box=Rect(610, 620, 54, 30))
        self.backend.capture_frame.return_value = frame
        self.backend.recognize.side_effect = lambda node, **_: ok if node == TUTORIAL_OK else None
        self.backend.verify.side_effect = lambda node, _: node == (
            TUTORIAL_LIST if self.backend.tap.called else TUTORIAL_OK
        )
        self.backend.probe.side_effect = [True, False, True, False, False]
        self.backend.tap.side_effect = lambda *_: sleep.reset_mock() or True
        self.backend.clear_card_hover.side_effect = lambda: self.assertTrue(sleep.called) or True
        self.assertTrue(wait_prompt(self.backend, "", finish=True))
        self.backend.tap.assert_called_once_with(637, 635)
        self.assertEqual(self.backend.probe.call_count, 5)

    def test_explanation_ignores_a_transient_ok(self, _sleep):
        self.backend.capture_frame.return_value = np.zeros((720, 1280, 3), dtype=np.uint8)
        self.backend.verify.side_effect = lambda node, _: node == TUTORIAL_OK
        self.backend.is_stopping.side_effect = lambda: self.backend.recognize.called
        self.assertFalse(wait_prompt(self.backend, "使用随从"))
        self.backend.tap.assert_not_called()

    def test_finish_needs_list_and_rejects_loss(self, _sleep):
        board = np.zeros((720, 1280, 3), dtype=np.uint8)
        self.backend.capture_frame.return_value = board
        self.backend.verify.side_effect = lambda node, frame: node == BATTLE_DEFEAT
        with self.assertRaisesRegex(SolutionError, "战斗失败"):
            wait_prompt(self.backend, "", finish=True)
        self.backend.verify.side_effect = lambda node, frame: node == TUTORIAL_LIST
        self.assertTrue(wait_prompt(self.backend, "", finish=True))
        self.backend.tap.assert_not_called()

    def test_result_timeout_retries_once_and_still_requires_the_list(self, _sleep):
        self.backend.capture_frame.return_value = np.zeros((720, 1280, 3), dtype=np.uint8)
        retry = SimpleNamespace(hit=True, box=Rect(736, 516, 64, 36))
        self.backend.recognize.side_effect = lambda node, **_: retry if node == TUTORIAL_TIMEOUT_RETRY else None
        self.backend.verify.side_effect = lambda node, _: node == TUTORIAL_LIST and self.backend.tap.called
        self.assertTrue(wait_prompt(self.backend, "", finish=True))
        self.backend.tap.assert_called_once_with(768, 534)

        self.backend.tap.reset_mock()
        self.backend.verify.side_effect = None
        with self.assertRaisesRegex(SolutionError, "重试后仍然超时"):
            wait_prompt(self.backend, "", finish=True)
        self.backend.tap.assert_called_once_with(768, 534)

    def test_reward_may_ignore_early_input_but_must_close(self, _sleep):
        self.backend.capture_frame.return_value = np.zeros((720, 1280, 3), dtype=np.uint8)
        self.backend.verify.side_effect = lambda node, _: node == (
            TUTORIAL_LIST if self.backend.tap.call_count == 2 else TUTORIAL_REWARD
        )
        self.assertTrue(wait_prompt(self.backend, "", finish=True))
        self.assertEqual(self.backend.tap.call_count, 2)

        self.backend.tap.reset_mock()
        self.backend.verify.side_effect = lambda node, _: node == TUTORIAL_REWARD
        with self.assertRaisesRegex(SolutionError, "奖励页未关闭"):
            wait_prompt(self.backend, "", finish=True)
        self.assertEqual(self.backend.tap.call_count, 3)

    def test_inspect_hand_preserves_y_and_only_clicks_on_touch(self, _sleep):
        with patch("runtime.backend.uses_pc_mouse", side_effect=[False, True]):
            MaaBackend.inspect_card(self.backend, 620, 665)
            MaaBackend.inspect_card(self.backend, 620, 665)
        self.backend.tap.assert_called_once_with(620, 665)
        self.backend._hover.assert_called_once_with((620, 665))

    def test_reject_ambiguous_tutorial_steps(self, _sleep):
        for step in (dict(action="mulligan", choice_indices=[2, 2]),
                     dict(action="confirm_activation"),
                     dict(action="inspect_crest", crest_index=0),
                     dict(action="inspect_crest", crest_index=True),
                     dict(action="attack", advance_prompt=True),
                     dict(action="attack", material_prompt="不适用于攻击"),
                     dict(action="attack", tutorial_prompt="操作", advance_prompt="yes"),
                     dict(action="inspect_card", hand_count=4, hand_index=5),
                     dict(action="play_card", tutorial_prompt=".*"),
                     dict(action="play_card", tutorial_prompt="[")):
            with self.subTest(step=step), self.assertRaises(SolutionError):
                Solution.from_dict(dict(id="bad", category="tutorial", name="错误",
                                        reference_resolution=[1280, 720], steps=[step]))
