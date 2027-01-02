"""Replay standalone menu routes through the same OCR reader and input guards as a real run."""
from __future__ import annotations

from pathlib import Path
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import numpy as np
from maa.define import OCRResult, Rect

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))

from daily.observation import Reader, Word
from pipeline_nodes import (
    BATTLE_PLAYER_TURN, DUNGEON_BLOCKED, DUNGEON_CHALLENGE, DUNGEON_DECK_CONFIRM,
    DUNGEON_LIST, PUZZLE_LIST, TUTORIAL_LIST,
)
from routine import Platform
from routine.device import DeviceLease, ItemBlocked
from runtime.backend import MaaBackend
from runtime.dungeon_runner import DungeonRunner
from runtime.dungeon_session import DungeonSession
from runtime.navigation import LiveScreen
from runtime.paths import load_layout
from runtime.puzzle_batch import PuzzleListScanner
from runtime.runner import run_solution
from runtime.solo_menu import open_solo_list
from runtime.windows_ready import READY, UNKNOWN, classify
from solution_engine.models import SolutionError


def label(x: int, y: int, text: str, score: float = 1.0) -> OCRResult:
    return OCRResult(Rect(x - 10, y - 10, 20, 20), score, text)


def pc_lease(platform: Platform) -> DeviceLease:
    lease = DeviceLease("win32:123:456")
    lease.platform = platform
    lease.pointer_guard = Mock()
    return lease


class SoloMenuTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("runtime.solo_menu.time.sleep"))
        self.events = self.enterContext(patch("runtime.solo_menu.emit_event"))
        self.context = Mock()
        self.context.tasker.stopping = False
        self.controller = self.context.tasker.controller
        self.controller.post_click.return_value.succeeded = True
        self.before_input = Mock()
        self.backend = MaaBackend(self.context, load_layout(ROOT), before_first_input=self.before_input)
        self.nav = [label(270, 681, "单人模式"), label(640, 681, "主界面"), label(886, 681, "商店")]
        self.labels = {
            "home": [label(144, 74, "收藏等级"), label(179, 215, "对战通行证 第19赛季"),
                     label(999, 533, "阶位对战")],
            "solo": [label(95, 52, "单人模式"), label(251, 489, "电脑对战"),
                     label(638, 489, "剧情"), label(1028, 488, "对战指南")],
            "guide": [label(147, 50, "对战指南"), label(681, 426, "对战教程"), label(959, 428, "盘面解谜")],
            "computer": [label(147, 50, "电脑對战"), label(691, 468, "练习"), label(968, 469, "地城试炼")],
            "decks": [label(148, 50, "编辑牌组"), label(1162, 56, "编辑列表"),
                      label(246, 110, "指定系列"), label(520, 111, "无限制"), label(763, 680, "卡牌")],
            PUZZLE_LIST: [label(149, 50, "盘面解谜"), label(163, 112, "盘面解谜")],
            TUTORIAL_LIST: [label(147, 50, "对战教程"), label(487, 111, "基础系列")],
            DUNGEON_LIST: [label(149, 50, "地城试炼"), label(860, 210, "第1层"), label(480, 434, "关卡1")],
        }
        self.frames = {}
        self.line_results = {}
        for name in [*self.labels, "loading"]:
            frame = np.zeros((720, 1280, 3), dtype=np.uint8)
            x = {"home": 640, "decks": 763}.get(name, 270)
            frame[664:690, x-22:x+22] = 255
            self.frames[name] = frame

        def recognize(node, frame, override):
            page = next(name for name, image in self.frames.items() if image is frame)
            if node == "识别_日常页面":
                hits = self.nav + self.labels.get(page, [])
                if "roi" in override.get(node, {}):
                    x, y, w, h = override[node]["roi"]
                    hits = [hit for hit in hits if x <= hit.box.x + hit.box.w // 2 < x + w
                            and y <= hit.box.y + hit.box.h // 2 < y + h]
                    hits = self.line_results.get((page, (x, y, w, h)), hits)
                return SimpleNamespace(hit=bool(hits), all_results=hits)
            return SimpleNamespace(hit=node == page)

        self.context.run_recognition.side_effect = recognize

    def replay(self, *pages):
        return self.enterContext(patch.object(self.backend, "capture_frame",
                                              side_effect=[self.frames[p] for p in pages]))

    def test_single_and_batch_reach_the_requested_list_before_selecting(self):
        for target, solution, button in (
            (PUZZLE_LIST, "puzzle_001", (959, 428)),
            (TUTORIAL_LIST, "tutorial_basic_battle_basics_play_card", (681, 426)),
        ):
            for batch in (False, True):
                self.controller.post_click.reset_mock()
                self.before_input.reset_mock()
                with (self.subTest(target=target, batch=batch),
                      patch.object(MaaBackend, "capture_frame", side_effect=[
                          self.frames[p] for p in ("home", "home", "home", "loading", "solo", "solo",
                                                   "guide", "guide", target)]),
                      patch("runtime.runner.PuzzleNavigator") as navigator):
                    navigator.return_value.confirm_categories.return_value = False
                    with self.assertRaisesRegex(SolutionError, "固定类别"):
                        run_solution(self.context, solution, require_list=batch, before_first_input=self.before_input)
                    navigator.return_value.confirm_categories.assert_called_once()
                    self.before_input.assert_called_once()
                    self.assertEqual(self.controller.post_click.call_args_list,
                                     [call(270, 681), call(1028, 488), call(*button)])

    def test_dungeon_uses_computer_not_guide_or_practice(self):
        self.replay("home", "solo", "solo", "computer", "computer", DUNGEON_LIST)
        self.assertTrue(open_solo_list(self.backend, self.frames["home"], DUNGEON_LIST))
        self.assertEqual(self.controller.post_click.call_args_list,
                         [call(270, 681), call(251, 489), call(968, 469)])
        self.assertEqual(self.events.call_count, 3)

    def test_dungeon_retries_loading_and_partial_home_before_the_ranked_tile_can_block_entry(self):
        runner = self._hd_dungeon_lists()
        self.frames["partial_home"] = self.frames["home"].copy()
        self.labels["partial_home"] = self.labels["home"][1:]
        original = self.context.run_recognition.side_effect

        def recognize(node, frame, override):
            if node == DUNGEON_BLOCKED and any(frame is self.frames[k] for k in ("home", "partial_home")):
                return SimpleNamespace(hit=True)  # 阶位对战 is visible on Home.
            return original(node, frame, override)

        self.context.run_recognition.side_effect = recognize
        capture = self.replay("loading", "partial_home", "home", "home", "solo", "solo",
                              "computer", "computer", DUNGEON_LIST, DUNGEON_BLOCKED)
        self.before_input.side_effect = lambda: self.assertEqual(capture.call_count, 4)
        with pc_lease(Platform.STEAM).borrow(), self.assertRaisesRegex(SolutionError, "消费"):
            runner.play_one()
        self.assertEqual(capture.call_count, 10)
        self.assertEqual(self.controller.post_click.call_args_list,
                         [call(270, 681), call(251, 489), call(968, 469)])
        self.battle.run.assert_not_called()

    def test_dungeon_never_clicks_if_home_stays_incomplete(self):
        self.labels["home"].pop(0)
        clock = [0.]

        def tick(seconds):
            clock[0] += seconds

        with (patch.object(self.backend, "capture_frame", return_value=self.frames["home"]),
              patch("runtime.solo_menu.time.monotonic", side_effect=lambda: clock[0]),
              patch("runtime.solo_menu.time.sleep", side_effect=tick),
              self.assertRaisesRegex(SolutionError, "单人模式")):
            open_solo_list(self.backend, self.frames["home"], DUNGEON_LIST)
        self.assertLess(clock[0], 13)
        self.controller.post_click.assert_not_called()
        self.before_input.assert_not_called()

    def test_dungeon_and_daily_recheck_one_missing_home_landmark_on_the_same_frame(self):
        image = self.frames["home"]
        level, banner, ranked = self.labels["home"]
        with pc_lease(Platform.STEAM).borrow():
            reader = self.backend.menu_reader
            menus = LiveScreen(self.backend, reader)
            for key, present, missing in (("level", banner, level), ("pass", level, banner)):
                self.labels["home"] = [present, ranked]
                roi = reader.regions[key]
                self.line_results["home", roi] = [missing]
                self.context.run_recognition.reset_mock()
                with self.subTest(key=key):
                    page = menus.read_solo_menu(image, "dungeon", allow_home=True)
                    assert page is not None
                    self.assertEqual((page.page, page.button), ("home", (270, 681)))
                    daily = menus.read_frame(image, 1)
                    self.assertEqual(daily.page, "home")
                    if key == "pass":
                        self.assertNotIn("free_pass", dict(daily.options))
                    reads = self.context.run_recognition.call_args_list
                    self.assertTrue(all(c.args[1] is image for c in reads))
                    self.assertEqual([c.args[2]["识别_日常页面"] for c in reads if c.args[2]],
                                     [{"roi": list(roi), "only_rec": False}] * 2)
        self.controller.post_screencap.assert_not_called()
        self.controller.post_click.assert_not_called()

    def test_partial_home_does_not_authorize_input_on_ambiguous_or_unsafe_reads(self):
        image = self.frames["home"]
        menus = LiveScreen(self.backend, self.backend.menu_reader)
        level, banner, ranked = self.labels["home"]
        self.labels["home"] = [level, ranked]
        roi = menus.reader.regions["pass"]
        for hits in ([], [label(179, 215, "对战通行证", .94)], [banner, banner], [banner, label(210, 250, "购买")],
                     [label(179, 215, "对战通行证购买")]):
            with self.subTest(hits=hits):
                self.line_results["home", roi] = hits
                self.assertIsNone(menus.read_solo_menu(image, "dungeon"))
                self.assertEqual(menus.read_frame(image, 1).page, "unknown")
        self.line_results["home", roi] = [banner]
        for extra in (label(640, 325, "确认购买"), label(648, 553, "消耗水晶"),
                      label(640, 315, "房间对战"), label(640, 681, "主界面")):
            with self.subTest(extra=extra), patch.dict(self.labels, home=[level, ranked, extra]):
                self.assertFalse(open_solo_list(self.backend, image, DUNGEON_LIST))
                self.assertNotEqual(menus.read_frame(image, 1).page, "home")
        image.fill(0)
        image[664:690, 248:292] = 255
        self.assertIsNone(menus.read_solo_menu(image, "dungeon", allow_home=True))
        self.assertNotEqual(menus.read_frame(image, 1).page, "home")
        self.controller.post_click.assert_not_called()

    def test_home_reread_rejects_conflicts_in_either_original_landmark(self):
        image = self.frames["home"]
        level, banner, ranked = self.labels["home"]
        with pc_lease(Platform.STEAM).borrow():
            menus = LiveScreen(self.backend, self.backend.menu_reader)
            for key, missing, visible in (
                ("level", level, [banner, label(210, 250, "购买")]),
                ("level", level, [banner, label(178, 250, "购"), label(205, 250, "买")]),
                ("level", level, [label(179, 215, "对战通行证购买")]),
                ("pass", banner, [level, label(132, 95, "消耗")]),
                ("pass", banner, [level, label(210, 250, "购买")]),
            ):
                with self.subTest(key=key, visible=visible):
                    self.labels["home"] = [ranked, *visible]
                    self.line_results["home", menus.reader.regions[key]] = [missing]
                    daily = menus.read_frame(image, 1)
                    self.assertEqual((daily.page, daily.options), ("unknown", ()))
                    self.assertIsNone(menus.read_solo_menu(image, "dungeon", allow_home=True))
                    self.assertFalse(open_solo_list(self.backend, image, DUNGEON_LIST))
        self.controller.post_click.assert_not_called()
        self.before_input.assert_not_called()

    def test_dungeon_rereads_missing_and_truncated_shop_labels_on_the_same_frame(self):
        # At 1152x648 full-frame OCR omits 商店 on Solo and reads only 店 on Computer.
        shop = self.nav.pop()
        self.labels["home"].append(shop)
        self.labels["computer"].append(label(895, 682, "店"))
        for page in ("solo", "computer"):
            self.line_results[page, (851, 665, 70, 30)] = [shop]
        self.replay("home", "solo", "solo", "computer", "computer", DUNGEON_LIST)
        self.assertTrue(open_solo_list(self.backend, self.frames["home"], DUNGEON_LIST))
        self.assertEqual(self.controller.post_click.call_args_list,
                         [call(270, 681), call(251, 489), call(968, 469)])

    def test_shop_and_computer_label_rereads_keep_the_detected_button_position(self):
        shop = self.nav.pop()
        self.labels["solo"][1] = label(251, 490, "电脑對战", .87)
        self.line_results["solo", (851, 665, 70, 30)] = [shop]
        self.line_results["solo", (110, 474, 275, 32)] = [label(247, 490, "电脑对战")]
        menus = LiveScreen(self.backend, self.backend.menu_reader)
        image = self.frames["solo"]
        page = menus.read_solo_menu(image, "dungeon")
        assert page is not None
        self.assertEqual((page.page, page.status, page.button), ("solo", "computer", (251, 490)))
        self.assertTrue(all(c.args[1] is image for c in self.context.run_recognition.call_args_list))
        self.controller.post_screencap.assert_not_called()

    def test_daily_rechecks_shop_and_computer_on_one_frame_before_entering_dungeon(self):
        shop = self.nav.pop()
        self.nav.append(label(893, 681, "店"))
        self.labels["solo"][1] = label(251, 492, "电脑对战", .9177)
        self.line_results["solo", (110, 476, 275, 32)] = [label(247, 492, "电脑对战", .999)]
        for source in ("solo", "computer"):
            self.line_results[source, (851, 665, 70, 30)] = [shop]
        for platform in Platform:
            reader = Reader(ROOT / "assets/resource/layouts/daily.json", platform=platform)
            live = LiveScreen(self.backend, reader)
            for source, target, point in (("solo", "computer", (251, 492)), ("computer", "dungeon", (968, 469))):
                with self.subTest(platform=platform, source=source):
                    self.context.run_recognition.reset_mock()
                    image = self.frames[source]
                    page = live.read_frame(image, 1)
                    self.assertEqual((page.page, page.status, page.button), (source, target, point))
                    calls = self.context.run_recognition.call_args_list
                    self.assertTrue(all(c.args[1] is image for c in calls))
                    self.assertEqual(len(calls), 3 if source == "solo" else 2)
        self.controller.post_screencap.assert_not_called()
        self.controller.post_click.assert_not_called()

    def test_daily_missions_recheck_split_shop_without_losing_progress(self):
        shop = self.nav.pop()
        self.nav.extend([label(893, 681, "店"), label(876, 681, "商"), label(1009, 681, "乐园")])
        self.labels["home"] = [label(120, 51, "任务"), label(549, 99, "常规"),
                               label(779, 580, "离下一个任务更新还有6小时0分钟"),
                               label(389, 159, "进度1/20"), label(471, 214, "使用20次随从"),
                               label(473, 378, "70金币"), label(779, 325, "完成"), label(1088, 325, "完成")]
        self.line_results["home", (851, 665, 70, 30)] = [shop]
        live = LiveScreen(self.backend, self.backend.menu_reader)
        page = live.read_frame(self.frames["home"], 1)
        self.assertEqual(page.page, "missions")
        self.assertEqual((page.missions[0].current, page.missions[0].coins), (1, 70))
        for extra in (label(640, 378, "70金币"), label(640, 322, "消耗金币"), label(640, 311, "确认购买")):
            with self.subTest(extra=extra), patch.dict(self.labels, home=[*self.labels["home"], extra]):
                self.assertNotEqual(live.read_frame(self.frames["home"], 1).page, "missions")
        self.frames["home"][:] = self.frames["solo"]  # The Home tab is no longer lit.
        self.assertNotEqual(live.read_frame(self.frames["home"], 1).page, "missions")
        self.controller.post_click.assert_not_called()

    def test_shop_reread_needs_one_complete_label_and_an_unobstructed_menu(self):
        shop = self.nav.pop()
        image = self.frames["solo"]
        menus = LiveScreen(self.backend, self.backend.menu_reader)
        for hits in ([], [label(895, 682, "店")], [label(886, 681, "商店", .94)], [shop, shop]):
            self.line_results["solo", (851, 665, 70, 30)] = hits
            with self.subTest(hits=hits):
                self.assertIsNone(menus.read_solo_menu(image, "dungeon"))
                self.assertEqual(menus.read_frame(image, 1).page, "unknown")
        self.line_results["solo", (851, 665, 70, 30)] = [shop]
        for extra in (label(886, 681, "购买"), label(640, 310, "确认购买"), label(640, 681, "主界面")):
            with self.subTest(extra=extra), patch.dict(self.labels, solo=[*self.labels["solo"], extra]):
                self.assertIsNone(menus.read_solo_menu(image, "dungeon"))
                self.assertNotEqual(menus.read_frame(image, 1).page, "solo")
        image.fill(85)
        self.assertIsNone(menus.read_solo_menu(image, "dungeon"))
        image.fill(0)
        image[665:683, 865:909] = 255  # Only the Shop tab is lit.
        self.assertIsNone(menus.read_solo_menu(image, "dungeon"))
        self.assertEqual(menus.read_frame(image, 1).page, "unknown")
        self.controller.post_click.assert_not_called()

    def test_android_menu_confirms_each_page_without_an_id_crop(self):
        self.labels["home"].append(label(70, 707, "Ver11.11.0 ID 000000000001", .945))
        self.labels["solo"].append(label(71, 707, "Ver11.11.0 ID 000000000002"))
        capture = self.replay("home", "loading", "solo", "solo", "computer", "computer", DUNGEON_LIST)
        self.assertTrue(open_solo_list(self.backend, self.frames["home"], DUNGEON_LIST))
        self.assertEqual(capture.call_count, 7)
        self.assertEqual(self.controller.post_click.call_args_list, [call(270, 681), call(251, 489), call(968, 469)])
        for node, _, override in (c.args for c in self.context.run_recognition.call_args_list):
            if node == "识别_日常页面":
                self.assertFalse(override)

    def test_return_to_puzzles_and_tutorials_uses_the_clients_floor_region(self):
        self.labels[DUNGEON_LIST][1] = label(418, 209, "第1层")
        for platform in (Platform.WINDOWS, Platform.STEAM):
            for target, button in ((PUZZLE_LIST, (959, 428)), (TUTORIAL_LIST, (681, 426))):
                self.controller.post_click.reset_mock()
                with self.subTest(platform=platform, target=target), pc_lease(platform).borrow():
                    self.replay(DUNGEON_LIST, "home", "home", "solo", "solo", "guide", "guide", target)
                    self.assertTrue(open_solo_list(self.backend, self.frames[DUNGEON_LIST], target))
                    self.assertEqual(self.controller.post_click.call_args_list,
                                     [call(640, 681), call(270, 681), call(1028, 488), call(*button)])
                self.controller.post_click.reset_mock()
                self.assertFalse(open_solo_list(self.backend, self.frames[DUNGEON_LIST], target))
                self.controller.post_click.assert_not_called()

    def test_batch_scanner_can_start_on_the_hd_dungeon_list(self):
        self.labels[DUNGEON_LIST][1] = label(418, 209, "第1层")
        self.replay(DUNGEON_LIST, DUNGEON_LIST, "home", "home", "solo", "solo",
                    "guide", "guide", PUZZLE_LIST, PUZZLE_LIST)
        with pc_lease(Platform.WINDOWS).borrow():
            scanner = PuzzleListScanner(self.backend, ROOT, ("puzzle_001",))
            self.assertIs(scanner._frame(allow_menu=True), self.frames[PUZZLE_LIST])
        self.assertEqual(self.controller.post_click.call_args_list,
                         [call(640, 681), call(270, 681), call(1028, 488), call(959, 428)])

    def test_only_standalone_dungeon_accepts_the_current_floor_above_one(self):
        self.labels[DUNGEON_LIST][1] = label(418, 209, "第2层")
        frame = self.frames[DUNGEON_LIST]
        with pc_lease(Platform.WINDOWS).borrow():
            reader = self.backend.menu_reader
            page = LiveScreen(self.backend, reader).read_solo_menu(frame, "dungeon")
            assert page is not None
            self.assertEqual((page.page, page.button), ("dungeon", (640, 400)))
            words = [Word.from_ocr(r.box, r.score, r.text) for r in self.nav + self.labels[DUNGEON_LIST]]
            self.assertEqual(reader.read(words, 1, 0, True).page, "unknown")

    def _hd_dungeon_lists(self):
        menu = [label(149, 50, "地城试炼"), label(969, 157, "玩法"),
                label(1087, 158, "任务"), label(1205, 158, "商店")]
        self.labels["last"] = menu + [label(171, 210, "第4层"), label(24, 434, "关卡7"), label(510, 435, "隐藏关卡")]
        self.labels["middle"] = menu + [label(659, 210, "第3层"), label(286, 434, "关卡5"),
                                        label(728, 435, "关卡6"), label(1197, 435, "关卡7")]
        self.labels[DUNGEON_LIST] = menu + [label(660, 210, "第1层"), label(288, 292, "完成"),
                                            label(285, 434, "关卡1"), label(727, 435, "关卡2"), label(1197, 434, "关卡3")]
        self.labels[DUNGEON_CHALLENGE] = [menu[0], label(660, 210, "第1层"), label(153, 434, "关卡1"),
                                          label(1032, 438, "通关奖励"), label(931, 532, "挑战")]
        for name in ("last", "middle", DUNGEON_BLOCKED, DUNGEON_CHALLENGE, DUNGEON_DECK_CONFIRM, BATTLE_PLAYER_TURN):
            self.frames[name] = self.frames[DUNGEON_LIST].copy()
        original = self.context.run_recognition.side_effect

        def recognize(node, frame, override):
            if node == DUNGEON_LIST and any(frame is self.frames[k] for k in ("middle", DUNGEON_CHALLENGE)):
                return SimpleNamespace(hit=True)
            if node in (DUNGEON_CHALLENGE, DUNGEON_DECK_CONFIRM) and frame is self.frames[node]:
                point = (931, 532) if node == DUNGEON_CHALLENGE else (766, 629)
                return SimpleNamespace(hit=True, box=label(*point, "button").box)
            return original(node, frame, override)

        self.context.run_recognition.side_effect = recognize
        self.controller.post_swipe.return_value.succeeded = True
        self.battle = Mock()
        return DungeonRunner(self.backend, self.backend.layout, self.battle, DungeonSession(1))

    def test_standalone_hd_waits_for_a_stable_list_and_rewinds_before_challenging(self):
        runner = self._hd_dungeon_lists()
        # The first frame at the last floor only confirms arrival from Computer.
        self.replay("computer", "computer", "last", "last", "last", "middle", "middle",
                    DUNGEON_LIST, DUNGEON_LIST, DUNGEON_CHALLENGE, DUNGEON_DECK_CONFIRM, BATTLE_PLAYER_TURN)
        with pc_lease(Platform.WINDOWS).borrow():
            runner.play_one()
        drag = call.post_swipe(210, 380, 1070, 380, 450)
        self.assertEqual(self.controller.method_calls, [
            call.post_click(968, 469), drag, drag, call.post_click(285, 434),
            call.post_click(931, 532), call.post_click(766, 629)])
        self.before_input.assert_called_once()
        self.battle.run.assert_called_once()

    def test_standalone_dungeon_never_repeats_stalled_drags_or_uses_an_interrupted_read(self):
        runner = self._hd_dungeon_lists()
        self.frames["missed"] = None
        with pc_lease(Platform.WINDOWS).borrow():
            self.replay("last", "last", "last", "last")
            with self.assertRaisesRegex(ItemBlocked, "未继续"):
                runner.play_one()
            self.controller.post_swipe.assert_called_once()
            self.controller.post_swipe.reset_mock()
            self.replay("last", "missed", "last", DUNGEON_BLOCKED)
            with self.assertRaisesRegex(SolutionError, "消费"):
                runner.play_one()
            self.controller.post_swipe.assert_not_called()
        self.controller.post_click.assert_not_called()
        self.battle.run.assert_not_called()

    def test_drag_cannot_authorize_a_challenge_that_appears_without_selecting_stage_one(self):
        runner = self._hd_dungeon_lists()
        self.replay("last", "last", DUNGEON_CHALLENGE)
        with pc_lease(Platform.WINDOWS).borrow(), self.assertRaisesRegex(SolutionError, "未确认地城模式"):
            runner.play_one()
        self.controller.post_swipe.assert_called_once()
        self.controller.post_click.assert_not_called()
        self.battle.run.assert_not_called()

    def test_rewound_challenge_must_show_floor_one_and_stage_one_on_the_click_frame(self):
        runner = self._hd_dungeon_lists()
        details = self.labels[DUNGEON_CHALLENGE]
        floor, stage = details[1:3]
        other_floor, other_stage = label(720, 210, "第2层"), label(160, 434, "关卡2")
        # The generic challenge node accepts any numbered stage on any floor.
        for labels in ([floor, other_stage], [other_floor, stage], [stage], [floor],
                       [floor, stage, other_stage], [floor, stage, other_floor]):
            with self.subTest(labels=[w.text for w in labels]), pc_lease(Platform.WINDOWS).borrow():
                self.controller.reset_mock()
                self.labels[DUNGEON_CHALLENGE] = [details[0], *labels, *details[3:]]
                self.replay("last", "last", DUNGEON_LIST, DUNGEON_LIST, DUNGEON_CHALLENGE,
                            DUNGEON_DECK_CONFIRM, BATTLE_PLAYER_TURN)
                with self.assertRaisesRegex(SolutionError, "第 1 层关卡 1"):
                    runner.play_one()
                self.controller.post_click.assert_called_once_with(285, 434)
                self.battle.run.assert_not_called()

    def test_rewind_waits_for_a_missing_first_label_instead_of_dragging_again(self):
        runner = self._hd_dungeon_lists()
        self.frames["partial"] = self.frames[DUNGEON_LIST].copy()
        self.labels["partial"] = [w for w in self.labels[DUNGEON_LIST] if w.text != "关卡1"]
        self.replay("last", "last", "middle", "middle", "partial", "partial", DUNGEON_LIST, DUNGEON_LIST,
                    DUNGEON_CHALLENGE, DUNGEON_DECK_CONFIRM, BATTLE_PLAYER_TURN)
        with pc_lease(Platform.WINDOWS).borrow():
            runner.play_one()
        self.assertEqual(self.controller.post_swipe.call_count, 2)
        self.assertEqual(self.controller.post_click.call_args_list, [call(285, 434), call(931, 532), call(766, 629)])
        self.battle.run.assert_called_once()

    def test_pc_dungeon_list_checks_floor_and_never_selects_shifted_stage_two(self):
        frame = self.frames[DUNGEON_LIST]
        row = [label(46, 292, "完成"), label(45, 435, "关卡1"), label(480, 434, "关卡2"),
               label(956, 434, "关卡3")]
        anchors = [label(149, 50, "地城试炼"), label(418, 209, "第1层")]
        runner = DungeonRunner(self.backend, self.backend.layout, Mock(), DungeonSession(1))
        for platform in (Platform.WINDOWS, Platform.STEAM):
            with self.subTest(platform=platform), pc_lease(platform).borrow():
                self.assertTrue(self.backend.verify(DUNGEON_LIST, frame))
                override = self.context.run_recognition.call_args.args[2]
                expected = Reader(ROOT / "assets/resource/layouts/daily.json", platform=platform)
                self.assertEqual(override["识别_地城楼层"]["roi"], list(expected.regions["floor"]))
                for words, button in ((row, (45, 435)), ([label(480, 434, "关卡1")], (640, 400)),
                                      (row[1:], None), (row[:-1], None), (row + [row[1]], None),
                                      (row + [label(640, 288, "消耗钥匙")], None)):
                    self.controller.post_click.reset_mock()
                    self.labels[DUNGEON_LIST] = anchors + words
                    self.assertEqual(runner._select_first_stage(frame), button is not None)
                    self.assertEqual(self.controller.post_click.call_args_list, [call(*button)] if button else [])
        self.assertTrue(self.backend.verify(DUNGEON_LIST, frame))
        self.assertEqual(self.context.run_recognition.call_args.args[2], {})

    def test_wrong_list_or_branch_goes_home_once_before_following_the_requested_route(self):
        for source, target, branch, point in (
            ("decks", PUZZLE_LIST, "guide", (959, 428)),
            ("decks", TUTORIAL_LIST, "guide", (681, 426)),
            ("decks", DUNGEON_LIST, "computer", (968, 469)),
            (PUZZLE_LIST, DUNGEON_LIST, "computer", (968, 469)),
            (TUTORIAL_LIST, PUZZLE_LIST, "guide", (959, 428)),
            (DUNGEON_LIST, TUTORIAL_LIST, "guide", (681, 426)),
            ("guide", DUNGEON_LIST, "computer", (968, 469)),
            ("computer", TUTORIAL_LIST, "guide", (681, 426)),
        ):
            self.controller.post_click.reset_mock()
            with self.subTest(source=source, target=target), patch.object(
                self.backend, "capture_frame", side_effect=[self.frames[key] for key in (
                    source, source, "loading", "home", "home", "solo", "solo", branch, branch, target)]
            ):
                self.assertTrue(open_solo_list(self.backend, self.frames[source], target))
                branch_point = (251, 489) if branch == "computer" else (1028, 488)
                self.assertEqual(self.controller.post_click.call_args_list, [
                    call(640, 681), call(270, 681), call(*branch_point), call(*point)])

    def test_localized_navigation_keeps_the_original_menu_title_for_recognition(self):
        self.replay("decks", "decks", "loading", "home", "home", "solo", "solo", "guide", "guide", PUZZLE_LIST)
        with patch("runtime.i18n._locale", "ja"):
            self.assertTrue(open_solo_list(self.backend, self.frames["decks"], PUZZLE_LIST))
        self.assertEqual(self.events.call_args_list[0], call("navigation", "编辑牌组 → ホーム"))
        self.assertEqual(self.controller.post_click.call_args_list, [
            call(640, 681), call(270, 681), call(1028, 488), call(959, 428)])

    def test_deck_list_is_distinct_from_a_deck_editor_or_save_prompt(self):
        image = self.frames["decks"]
        labels = self.labels["decks"]
        reader = Reader(ROOT / "assets/resource/layouts/daily.json", platform=Platform.WINDOWS)
        words = [Word.from_ocr(w.box, w.score, w.text) for w in self.nav + labels]
        self.assertEqual(classify(words, image, reader).name, READY)
        for unsafe in (labels[:1] + labels[2:], labels[:2] + labels[4:],
                       labels + [label(640, 330, "是否保存牌组")],
                       labels[:1] + [label(640, 330, "编辑列表")] + labels[2:]):
            with self.subTest(labels=unsafe), patch.dict(self.labels, decks=unsafe):
                self.assertFalse(open_solo_list(self.backend, image, PUZZLE_LIST))
        self.controller.post_click.assert_not_called()
        self.before_input.assert_not_called()

    def test_missing_shop_on_puzzle_list_and_pc_daily_handoff(self):
        self.nav[-1] = label(1009, 681, "乐园")
        image = self.frames[PUZZLE_LIST]
        words = [Word.from_ocr(w.box, w.score, w.text) for w in self.nav + self.labels[PUZZLE_LIST]]
        for platform in (Platform.WINDOWS, Platform.STEAM):
            reader = Reader(ROOT / "assets/resource/layouts/daily.json", platform=platform)
            page = LiveScreen(self.backend, reader).read_solo_menu(image, "tutorial", allow_home=True)
            assert page is not None
            self.assertEqual((page.page, page.status, page.button), ("menu", "盘面解密", (640, 681)))
            self.assertEqual(classify(words, image, reader).name, READY)
            self.assertEqual(classify(words, np.zeros_like(image), reader).name, UNKNOWN)
        self.controller.post_click.assert_not_called()

    def test_return_requires_the_matching_tab_unique_home_and_no_dialog(self):
        for extra in (
            [label(639, 680, "主界面")], [label(638, 285, "确认购买")], [label(672, 500, "取消")],
            [label(641, 312, "正在匹配")], [label(635, 244, "账号验证")], [label(642, 227, "登录奖励")],
            [label(640, 305, "结束回合")], [label(133, 49, "任务")],
        ):
            with self.subTest(extra=extra), patch.dict(self.labels, {PUZZLE_LIST: self.labels[PUZZLE_LIST] + extra}):
                self.assertFalse(open_solo_list(self.backend, self.frames[PUZZLE_LIST], TUTORIAL_LIST))
        self.assertFalse(open_solo_list(self.backend, self.frames[PUZZLE_LIST], PUZZLE_LIST))
        self.frames[PUZZLE_LIST][:697].fill(55)
        self.frames[PUZZLE_LIST][665:683, 865:909] = 255  # Shop, not Solo
        self.assertFalse(open_solo_list(self.backend, self.frames[PUZZLE_LIST], TUTORIAL_LIST))
        self.nav[1] = label(640, 681, "主界面", .91)
        self.assertFalse(open_solo_list(self.backend, self.frames[TUTORIAL_LIST], PUZZLE_LIST))
        self.controller.post_click.assert_not_called()
        self.before_input.assert_not_called()

    def test_login_pack_row_only_allows_home_and_a_purchase_prompt_blocks_it(self):
        shop = self.frames["loading"]
        shop.fill(0)
        shop[664:690, 864:908] = 255
        labels = [label(146, 50, "购买卡包"), label(1206, 113, "详情"),
                  label(655, 543, "登录奖励"), label(656, 572, "免费购买")]
        menus = LiveScreen(self.backend, Reader(ROOT / "assets/resource/layouts/daily.json"))
        self.labels["loading"] = labels
        page = menus.read_solo_menu(shop, "tutorial", allow_home=True)
        assert page is not None
        self.assertEqual((page.page, page.button), ("menu", (640, 681)))
        self.assertIsNone(menus.read_solo_menu(shop, "tutorial"))
        labels.append(label(638, 148, "购买卡包"))
        self.assertIsNone(menus.read_solo_menu(shop, "tutorial", allow_home=True))
        self.controller.post_click.assert_not_called()

    def test_menus_ignore_both_badges_and_keep_page_confirmation(self):
        self.labels[PUZZLE_LIST].append(label(1236, 4, "ID 000000000001"))
        self.labels["home"].extend([label(1236, 4, "ID 000000000002"), label(70, 708, "ID 000000000003")])
        for platform in Platform:
            self.controller.post_click.reset_mock()
            with self.subTest(platform=platform), pc_lease(platform).borrow():
                self.replay(PUZZLE_LIST, "home", "home", "solo", "solo", "computer", "computer", DUNGEON_LIST)
                self.assertTrue(open_solo_list(self.backend, self.frames[PUZZLE_LIST], DUNGEON_LIST))
                self.assertEqual(self.controller.post_click.call_args_list,
                                 [call(640, 681), call(270, 681), call(251, 489), call(968, 469)])

    def test_stuck_source_or_wrong_branch_never_skips_home_confirmation(self):
        clock = [0.]

        def tick(_):
            clock[0] += 2

        self.replay(PUZZLE_LIST, PUZZLE_LIST, PUZZLE_LIST, "solo", "solo", "guide", "guide")
        with (patch("runtime.solo_menu.time.sleep", side_effect=tick),
              patch("runtime.solo_menu.time.monotonic", side_effect=lambda: clock[0]),
              self.assertRaisesRegex(SolutionError, "游戏主页")):
            open_solo_list(self.backend, self.frames[PUZZLE_LIST], TUTORIAL_LIST)
        self.controller.post_click.assert_called_once_with(640, 681)
        self.before_input.assert_called_once()

    def test_ambiguous_dimmed_or_unsafe_pages_never_authorize_a_click(self):
        self.labels["home"].append(label(645, 309, "确认购买"))
        self.labels["guide"].append(label(940, 428, "盘面解密"))
        self.labels["computer"].append(label(638, 310, "消耗钥匙"))
        self.frames["solo"].fill(85)
        for page, target in (("home", PUZZLE_LIST), ("guide", PUZZLE_LIST), ("guide", DUNGEON_LIST),
                             ("computer", DUNGEON_LIST), ("solo", TUTORIAL_LIST)):
            self.assertFalse(open_solo_list(self.backend, self.frames[page], target))
        self.controller.post_click.assert_not_called()
        self.before_input.assert_not_called()

    def test_never_repeat_menu_tap_or_fall_back_to_board_if_list_is_missing(self):
        self.replay("guide", "guide")
        with (patch("runtime.runner.MaaBackend", return_value=self.backend),
              patch.object(self.backend, "wait_recognition", return_value=False) as wait,
              patch("runtime.runner.SolutionExecutor") as executor,
              self.assertRaisesRegex(SolutionError, "未确认目标列表")):
            run_solution(self.context, "tutorial_basic_battle_basics_play_card")
        wait.assert_called_once_with(TUTORIAL_LIST, 15_000, 300)
        executor.assert_not_called()
        self.controller.post_click.assert_called_once_with(681, 426)

    def test_stop_between_observations_prevents_input(self):
        def stop():
            self.context.tasker.stopping = True
            return self.frames["home"]

        self.enterContext(patch.object(self.backend, "capture_frame", side_effect=stop))
        with self.assertRaisesRegex(SolutionError, "停止"):
            open_solo_list(self.backend, self.frames["home"], DUNGEON_LIST)
        self.controller.post_click.assert_not_called()

    def test_stalled_or_wrong_menu_cannot_repeat_or_redirect_a_click(self):
        clock = [0.0]

        def tick(_):
            clock[0] += 2

        self.replay("home", "home", "computer", "computer", "home", "home", "home")
        with (patch("runtime.solo_menu.time.sleep", side_effect=tick),
              patch("runtime.solo_menu.time.monotonic", side_effect=lambda: clock[0]),
              self.assertRaisesRegex(SolutionError, "对战指南")):
            open_solo_list(self.backend, self.frames["home"], PUZZLE_LIST)
        self.controller.post_click.assert_called_once_with(270, 681)

    def test_reset_resume_and_later_batch_items_never_navigate_from_home_or_other_lists(self):
        for page in ("home", TUTORIAL_LIST):
            self.replay(page, page, page)
            with self.subTest(page=page), patch("runtime.runner.MaaBackend", return_value=self.backend):
                with self.assertRaises(SolutionError):
                    run_solution(self.context, "puzzle_001", reset_before_execute=True)
                with self.assertRaises(SolutionError):
                    run_solution(self.context, "puzzle_001", start_step=2)
                with self.assertRaises(SolutionError):
                    run_solution(self.context, "puzzle_001", require_list=True, allow_menu=False)
        self.controller.post_click.assert_not_called()
