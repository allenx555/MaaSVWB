"""Daily dungeon navigation from a cleared, horizontally scrolled list."""
from contextlib import closing
from dataclasses import replace
from pathlib import Path
import sys
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_daily as daily
from test_daily import card, dungeon_route, step, word
from daily.dungeon_pages import moved_toward_start
from daily.screen import Word


def scrolled(expect: str | None = "scroll_dungeon", *, stage=7, x=24) -> dict:
    # CN HD opens on the last cleared stage, with the floor at the left edge.
    other = "隐藏关卡" if stage == 7 else f"关卡{stage + 1}"
    labels = [word(149, 50, "地城试炼"),
              word(969, 157, "玩法"), word(1087, 158, "任务"), word(1205, 158, "商店"),
              word(171, 210, f"第{(stage + 1) // 2}层"), word(x, 434, f"关卡{stage}"),
              word(x + 487, 435, other), word(269, 678, "单人模式"), word(639, 681, "主界面"),
              word(886, 681, "商店")]
    return dict(ocr=labels, expect=expect, nav_lit=True, cues=["dungeon_tab_lit"])


def rewound() -> dict:
    # CN HD, 1920x1080 normalised to 1280x720. The fixed (640, 400) falls in the gap.
    frame = scrolled("dungeon_first")
    frame["ocr"][4:7] = [
        word(660, 210, "第1层"), word(288, 292, "完成"), word(728, 292, "完成"),
        word(285, 434, "关卡1"), word(727, 435, "关卡2"), word(1197, 434, "关卡3"),
    ]
    return dict(frame, point=[285, 434])


class DailyDungeon(daily.DailyReplayCase):
    def setUp(self):
        super().setUp()
        self.reader = daily.Reader(daily.ROOT / "assets/resource/layouts/daily.json", platform=daily.Platform.WINDOWS)

    def test_missions_rewind_from_hidden_stage_before_selecting_stage_one(self):
        followers = card(471, "使用30次随从", "24/30", coins=100)
        followers[2] = word(466, 258, "一奖励")
        wins = card(779, "在对战中胜利4次", "1/4", coins=150)
        wins[4] = word(780, 404, "乙太80个")
        goals = [*followers, *wins, word(866, 346, "80"), word(1088, 325, "完成")]
        done = [word(x, 325, "完成") for x in (470, 780, 1088)]
        route = dungeon_route(select_deck=True)
        route[3:3] = [scrolled(), scrolled(stage=5), scrolled(stage=3)]
        steps = [step("missions", "home", goals), *route,
                 step("home", "return_dungeon", [word(310, 88, "胜利"), word(1150, 630, "返回乐园")]),
                 step("home", "missions"), step("missions", "home", done)]
        run, io = self.play("advance_solo_missions", [*steps, step("home")])
        self.assertEqual(io.actions, [s["expect"] for s in steps])
        self.assertEqual([m["outcome"] for m in run.matches], ["victory"])
        self.assertEqual(len(run.matches[0]["targets"]), 2)
        self.assertEqual(run.results["advance_solo_missions"].state, "succeeded")

    def test_hd_rewind_stops_on_the_cleared_first_card_after_two_drags(self):
        middle = scrolled()
        middle["ocr"][4:7] = [word(659, 210, "第3层"), word(286, 434, "关卡5"),
                              word(728, 435, "关卡6"), word(1197, 435, "关卡7")]
        route = dungeon_route(select_deck=True)
        route[3:4] = [scrolled(), middle, rewound()]
        route.append(step("home", "return_dungeon", [word(310, 88, "胜利"), word(1150, 630, "返回乐园")]))
        run, io = self.play("dungeon_once", [*route, step("home")])
        self.assertEqual(io.actions, [s["expect"] for s in route])
        self.assertEqual([m["outcome"] for m in run.matches], ["victory"])

    def test_rewound_first_card_needs_the_matching_cleared_row_and_pc_tap_region(self):
        frame = rewound()
        labels = frame["ocr"]
        first = daily.Replay(self.reader, [frame]).read()
        self.assertEqual((first.page, first.status, first.button), ("dungeon", "ready", (285, 434)))
        moving = labels[:4] + [word(226, 210, "第1层"), word(1135, 210, "第2层"), word(295, 293, "完成"),
                               word(287, 434, "关卡2"), word(764, 434, "关卡3"), word(1203, 435, "关卡4")]
        self.assertIsNone(daily.Replay(self.reader, [dict(frame, ocr=moving)]).read().button)
        for bad in (labels[:5] + labels[6:], labels[:7] + labels[8:], labels[:9] + labels[10:], labels + [labels[7]],
                    labels[:7] + [word(285, 434, "关卡1", .79)] + labels[8:],
                    labels[:4] + labels[5:], labels + [word(480, 434, "关卡1")],
                    labels[:4] + [word(660, 210, "第2层")] + labels[5:],
                    labels[:7] + [word(285, 434, "关卡1", .91)] + labels[8:],
                    labels + [word(640, 320, "消耗钥匙")], labels + [word(600, 345, "未解锁")],
                    labels + [word(1032, 438, "通关奖励")], labels + [word(931, 532, "挑战")]):
            with self.subTest(labels=bad):
                observed = daily.Replay(self.reader, [dict(frame, ocr=bad)]).read()
                self.assertIsNone(observed.button)
                self.assertNotEqual(observed.status, "scrolled")
        self.assertIsNone(daily.Replay(self.reader, [dict(frame, nav_lit=False)]).read().button)
        for point in [(727, 435), (1197, 434), (185, 434)]:
            with self.assertRaises(daily.Blocked):
                daily.Replay(self.reader, []).validate("dungeon_first", point)
        android = daily.Reader(daily.ROOT / "assets/resource/layouts/daily.json")
        self.assertIsNone(daily.Replay(android, [frame]).read().button)
        with self.assertRaises(daily.Blocked):
            daily.Replay(android, []).validate("dungeon_first", (285, 434))

    def test_only_a_matching_reread_can_confirm_a_weak_right_edge_label(self):
        labels = rewound()["ocr"]
        labels[9] = word(1197, 434, "关卡3", .875)
        words = [Word.from_ocr(*entry) for entry in labels]
        for text, score, expected in (("关卡3", .998, (285, 434)), ("关卡3", .91, None), ("关卡4", 1., None)):
            reread = Mock(return_value=[Word.from_ocr(*word(1197, 434, text, score))])
            page = self.reader.read(words, 1, 0, True, read_line=reread)
            self.assertEqual(page.button, expected)
            reread.assert_called_once_with(self.reader.regions["rewound_stage_3"])

    def test_only_matching_vial_icon_counts_can_be_ignored(self):
        goal = card(779, "在对战中胜利4次", "1/4", coins=150)
        for extra in (word(866, 346, "80"), word(866, 346, "50", .91), word(773, 346, "50"),
                      word(866, 298, "50"), word(866, 346, "消耗50")):
            frame = step("missions", extra=[*goal, extra])
            mission = daily.Replay(self.reader, [frame]).read().missions[1]
            self.assertFalse(daily.candidates(mission))

    def test_stuck_list_returns_home_without_retrying_the_same_drag_or_starting_a_match(self):
        done = [word(x, 325, "完成") for x in (470, 780, 1088)]
        run, io = self.play("dungeon_once,scan_missions", [
            *dungeon_route()[:3], scrolled(), scrolled("home", x=28),
            step("home", "missions"), step("missions", "home", done), step("home")
        ], code=3)
        self.assertEqual(io.actions, ["solo", "computer", "dungeon", "scroll_dungeon", "home", "missions", "home"])
        self.assertFalse(run.matches)
        self.assertIn("列表未继续", run.results["dungeon_once"].message)
        self.assertEqual(run.results["scan_missions"].state, "succeeded")

    def test_verification_prompt_after_a_drag_stops_before_the_next_input(self):
        prompt = step("home", extra=[word(640, 313, "账号验证")])
        run, io = self.play("dungeon_once", [*dungeon_route()[:3], scrolled(), prompt], code=3)
        self.assertEqual(io.actions, ["solo", "computer", "dungeon", "scroll_dungeon"])
        self.assertFalse(run.matches)

    def test_scroll_requires_progress_and_stops_at_the_drag_limit(self):
        previous = daily.Replay(self.reader, [scrolled()]).read()
        moved = daily.Replay(self.reader, [scrolled(x=150)]).read()
        self.assertTrue(moved_toward_start(previous, moved))
        self.assertFalse(moved_toward_start(moved, previous))
        self.assertFalse(moved_toward_start(previous, replace(previous, dungeon_row=previous.dungeon_row[:1])))
        run, io = self.play("dungeon_once", [
            *dungeon_route()[:3], *(scrolled(x=x) for x in range(24, 184, 20)), scrolled(None, x=184)
        ], code=3)
        self.assertEqual(io.actions.count("scroll_dungeon"), 8)
        self.assertFalse(run.matches)
        self.assertIn("已停止查找", run.reason)

    def test_dungeon_explanations_require_both_complete_pages_in_order_after_entry(self):
        header = [word(637, 70, "地城试炼")]
        welcome: dict = dict(expect="next_dungeon_intro", nav_lit=False, ocr=[
            *header, word(366, 498, "欢迎来到【地城试炼】"), word(443, 528, "在这里你可以与电脑进行特殊的挑战哦。"),
            word(412, 558, "不熟悉对战的玩家也请放心挑战。"), word(639, 634, "下一页")
        ])
        shop: dict = dict(expect="close_dungeon_intro", nav_lit=False, ocr=[
            *header, word(396, 498, "在【地城商店】中，可以使用"), word(434, 528, "完成关卡获得的地城银币来换取奖励。"),
            word(358, 558, "详情请确认“玩法”。"), word(638, 634, "好的")
        ])
        for page in (welcome, shop):
            for bad in (dict(page, ocr=page["ocr"][:-2] + page["ocr"][-1:]),
                        dict(page, ocr=page["ocr"] + [word(421, 634, "取消")]),
                        dict(page, ocr=page["ocr"] + [word(641, 332, "消耗钻石")]),
                        dict(page, nav_lit=True)):
                self.assertIsNone(daily.Replay(self.reader, [bad]).read().button)
        for steps in ([welcome], [*dungeon_route()[:3], shop], [*dungeon_route()[:3], welcome, welcome]):
            _, io = self.play("dungeon_once", steps, code=3)
            self.assertEqual(io.actions, [s["expect"] for s in steps[:-1]])
        route = dungeon_route(select_deck=True)
        route[3:3] = [welcome, shop]
        route.append(step("home", "return_dungeon", [word(310, 88, "胜利"), word(1150, 630, "返回乐园")]))
        _, io = self.play("dungeon_once", [*route, step("home")])
        self.assertEqual(io.actions, [s["expect"] for s in route])

    def test_only_stable_unobstructed_lists_allow_scrolling(self):
        frame = scrolled()
        labels = frame["ocr"]

        def read(data):
            return daily.Replay(self.reader, [data]).read()

        page = read(frame)
        self.assertEqual((page.page, page.status, page.button), ("dungeon", "scrolled", None))
        self.assertFalse(page.agrees_with(read(scrolled(x=45))))
        self.assertFalse(page.agrees_with(read(scrolled(stage=5))))
        first = dungeon_route()[3]
        moving = dict(first, ocr=first["ocr"][:-1] + [word(431, 434, "关卡1")])
        self.assertEqual(read(first).button, read(moving).button)
        self.assertFalse(read(first).agrees_with(read(moving)))
        for bad in (dict(frame, nav_lit=False), dict(frame, cues=[]),
                    dict(frame, ocr=labels[:-2]), dict(frame, ocr=labels[:1] + labels[2:]),
                    dict(frame, ocr=labels + [word(420, 434, "关卡7")]),
                    dict(frame, ocr=labels + [word(931, 532, "挑战")]),
                    dict(frame, ocr=labels + [word(1032, 438, "通关奖励")]),
                    dict(frame, ocr=labels + [word(640, 305, "确认购买")])):
            self.assertFalse(read(bad).dungeon_row)

    def test_live_drag_is_guarded_and_consumes_the_observation_once(self):
        plan = self.catalog.queue({"tasks": ["dungeon_once"]})
        backend = Mock()
        backend.is_stopping.return_value = False
        live = daily.LiveScreen(backend, self.reader)
        replay = daily.Replay(self.reader, [scrolled()])
        with (closing(daily.Journal(self.folder, plan, "test")) as journal,
              patch.object(live, "read", replay.read), patch.object(live, "wait")):
            nav = daily.Navigator(live, self.reader, journal, plan, lambda: False)
            page = nav.observe({"dungeon"})
            with self.assertRaises(daily.Blocked):
                nav.scroll_dungeon(replace(page, status="ready"))
            nav.scroll_dungeon(page)
            with self.assertRaises(daily.Blocked):
                nav.scroll_dungeon(page)
        backend.swipe.assert_called_once_with(210, 380, 1070, 380, 450)
        backend.tap.assert_not_called()
