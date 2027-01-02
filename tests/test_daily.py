from __future__ import annotations

from contextlib import closing
from dataclasses import replace
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import numpy as np
from maa.define import OCRResult

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "agent"), str(ROOT / "tools")]

from battle_engine.objectives import BattleGoals
from daily.observation import Reader
from daily.planner import candidates, choose_refresh, forced_random
from daily.tasks import DailyTasks, HANDLERS, execute_daily
from routine.config import Catalog
from routine import Platform
from routine.device import Blocked, Transient, device_lock
from routine.journal import Journal
from routine.runner import RoutineRunner
from runtime.battle_runner import BattleOutcome
from runtime.game_display import locate_display
from runtime.navigation import LiveScreen, Navigator, Replay
from runtime.dungeon_selection import NIGHTMARE_OPTIONS
from runtime.solo import play_one
from solution_engine.models import SolutionError
import run_android

SAMPLE = ROOT / "tests" / "fixtures" / "daily_scan.json"


def word(x, y, text, score=1.0):
    return [[x-10, y-10, 20, 20], score, text]


def step(page, expect=None, extra=(), *, lit=True) -> dict:
    words = [word(640, 680, "主界面"), word(887, 680, "商店")]
    pages = {
        "home": [word(134, 72, "收藏等级"), word(170, 216, "对战通行证 第2赛季")],
        "missions": [word(120, 51, "任务"), word(550, 100, "常规"),
                     word(780, 530, "离下一个任务更新还有 3小时")],
        "shop": [word(88, 50, "商店"), word(445, 483, "购买卡包"), word(826, 480, "装饰商店")],
        "packs": [word(122, 50, "购买卡包"), word(1210, 111, "详情")],
        "login": [word(640, 110, "每日登录奖励")],
        "pack_result": [word(640, 125, "每日免费卡包"), word(640, 335, "开包结果"), word(630, 510, "关闭")],
        "notice": [word(630, 135, "游戏公告"), word(630, 534, "关闭")],
    }
    return dict(ocr=words + pages[page] + list(extra), nav_lit=lit, expect=expect)


def goal(x, title, status="领取", progress="2/2"):
    return [word(x, 180, title), word(x, 300, progress), word(x, 440, status)]


def card(x, title, progress, score=1.0, *, coins=70):
    return [word(x-82, 159, "进度 " + progress, score), word(x, 214, title),
            word(x, 259, "奖励"), word(x, 378, f"{coins}金币"), word(x, 403, "乙太50个"),
            word(x, 462, "挑战"), word(x, 531, "变更")]


def battle(cards, outcome="defeat"):
    return dict(step("missions", "play_dungeon", cards), mode="dungeon", outcome=outcome)


def lobby(expect):
    return step("home", expect, [word(99, 53, "影之诗乐园"), word(1009, 681, "乐园"),
                                 word(750, 91, "广场一览"), word(968, 92, "乐园任务"), word(639, 505, "广场")])


def plaza(expect):
    return step("home", expect, [word(1000, 93, "消息"), word(1129, 91, "乐园任务"),
                                 word(1200, 142, "对战入口")], lit=False)


def park_card(expect=None, state="完成", progress="1/1", active=False, extra=()):
    upper = [word(120, 52, "任务"), word(100, 135, "乐园任务"), word(1000, 201, "每日任务"),
             word(998, 243, "进度" + progress), word(987, 268, "进入乐园"), word(1149, 331, "宝箱钥匙1把")]
    if state:
        upper.append(word(1060, 362, state))
    # The lower card must never be eligible, even when it offers a key too.
    decoy = [word(1090, 429, "在乐园进行对战"), word(1123, 485, "宝箱钥匙1把"), word(1090, 521, "领取")]
    return dict(step("home", expect, upper + decoy + list(extra), lit=False), park_card_active=active)


def deck_grid(series: str, *tiles, action="select_deck", point=None):
    frame = step("home", action, [
        word(639, 70, "选择牌组地城试炼"), word(294, 184, "指定系列"), word(657, 185, "无限制"),
        word(638, 226, series), *tiles
    ], lit=False)
    if point:
        frame["point"] = point
    return frame


def deck_dialog(name, action="play_dungeon", *, extra=()):
    return step("home", action, [
        word(640, 66, "确认牌组"), word(632, 163, "使用以下牌组进行对战。"),
        word(531, 336, name), word(510, 629, "取消"), word(766, 629, "决定"), *extra
    ], lit=False)


def dungeon_route(*, select_deck: bool = False, deck_name: str = "梦魇(2)") -> list[dict]:
    solo = [word(270, 680, "单人模式")]
    stage = solo + [word(149, 50, "地城试炼"), word(526, 210, "第1层")]
    steps: list[dict] = [
        step("home", "solo"),
        step("home", "computer", solo + [word(96, 52, "单人模式"), word(250, 493, "电脑对战")]),
        step("home", "dungeon", solo + [word(149, 50, "电脑對战"), word(968, 469, "地城试炼")]),
        step("home", "dungeon_first", stage + [word(480, 434, "关卡1")]),
        step("home", "challenge_stage", stage + [word(153, 434, "关卡1"), word(1032, 438, "通关奖励"),
                                                  word(931, 532, "挑战")], lit=False),
    ]
    if select_deck:
        steps.append(deck_grid("无限制1", word(286, 337, "包含未持有的卡牌"), word(639, 356, "梦魔(2)", 0.90)))
    else:
        steps.append(dict(deck_dialog("上次牌组", "open_deck_list"), point=[502, 288]))
        steps.append(deck_grid("无限制1", word(274, 358, deck_name)))
    steps.append(deck_dialog(deck_name))
    return steps


class Simulation(Replay):
    """Synthetic receipts and single matches for queue tests only."""
    def supports(self, action: str) -> bool:
        return super().supports(action) or action in {"login", "free_pack", "close_pack_result"}

    def play_one(self, nav, mode, before_start, *, on_started, on_settled, goals):
        nav.check()
        step = self.steps[0]
        if nav.io is not self or mode != "dungeon" or step.get("expect") != "play_dungeon" or step.get("mode") != mode:
            raise AssertionError("模拟没有预期的地城入口")
        before_start()
        on_started()
        self.actions.append("play_dungeon")
        self.steps.pop(0)
        outcome = BattleOutcome(step.get("outcome", "unknown"))
        if outcome != BattleOutcome.UNKNOWN:
            on_settled(outcome)
        nav.check()
        return outcome


class DailyReplayCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.catalog = Catalog(ROOT, set(HANDLERS))
        self.reader = Reader(ROOT / "assets/resource/layouts/daily.json")
        self.events = []
        self.stop = False
        self.emit = patch("routine.runner.emit_event", side_effect=self.capture)
        self.emit.start()
        self.addCleanup(self.emit.stop)

    def capture(self, name, message, **data):
        self.events.append(dict(event=name, message=message, **data))

    def use_store(self, platform=Platform.STEAM):
        self.reader = Reader(ROOT / "assets/resource/layouts/daily.json", platform=platform)
        self.store_folder = platform.folder(self.folder)

    def simulate(self, selection, steps, **options):
        io = Simulation(self.reader, steps)
        with patch("daily.tasks.play_one", io.play_one):
            return self._run_queue(selection, io, **options)

    def play(self, selection, steps, **options):
        return self._run_queue(selection, Replay(self.reader, steps), **options)

    def _run_queue(self, selection, io, *, stop=None, code=0, **options):
        platform = self.reader.platform
        plan = self.catalog.queue({"tasks": selection.split(","), **options}, platform=platform)
        with closing(Journal(platform.folder(self.folder), plan, "test", platform=platform)) as journal:
            run = RoutineRunner(plan, journal, stop or (lambda: self.stop), replay=True)
            nav = Navigator(io, self.reader, journal, plan, run.stopped)
            ok = execute_daily(run, nav)
            actual = run.finish(ok)
            self.assertEqual(actual, code, self.events[-1])
            self.assertEqual(actual, run.finish(False))
            self.assertEqual(len(io.steps), 1)
            self.assertEqual(list(run.results), list(plan.tasks))
            return run, io


class AndroidDailyTests(DailyReplayCase):
    def test_login_receipt_covers_this_queue_only_then_the_shop_is_checked_again(self):
        receipt = [word(600, 210, "今日登录奖励已领取"), word(635, 300, "今日免费卡包已开启"),
                   word(640, 552, "关闭")]
        run, io = self.play("login_rewards,daily_free_pack", [
            step("login", "close_login", receipt, lit=False), step("home")])
        self.assertEqual(run.results["daily_free_pack"].reason, "already_opened")
        self.assertEqual(io.actions, ["close_login"])
        for offer, reason, code in (
                ([word(1130, 547, "今日免费次数已用完")], "pack_used", 0),
                ([word(721, 546, "用卡包券购买"), word(938, 546, "购买")], "paid_offer", 2)):
            run, io = self.play("daily_free_pack", [
                step("home", "shop", [word(1236, 5, "TD 000000000002", .904)]),
                step("shop", "packs"), step("packs", "home", offer), step("home")], code=code)
            self.assertEqual(run.results["daily_free_pack"].reason, reason)
            self.assertEqual(io.actions, ["shop", "packs", "home"])

    def test_fresh_queue_uses_visible_change_button_and_credits_only_its_own_victory(self):
        done = [word(779, 325, "完成"), word(1088, 325, "完成")]
        random = card(471, "在随机对战中胜利2次", "0/2")
        run, io = self.simulate("advance_solo_missions,dungeon_once", [
            step("missions", "change_random", random + done),
            step("home", "confirm_free_change", [word(650, 130, "变更任务"), word(760, 545, "免费变更")], lit=False),
            battle(card(471, "使用10次法术", "9/10") + done, "victory"),
            step("missions", "home", [word(471, 325, "完成")] + done), step("home")])
        self.assertEqual(io.actions, ["change_random", "confirm_free_change", "play_dungeon", "home"])
        self.assertEqual(run.results["dungeon_once"].reason, "dungeon_credited")
        no_change = [w for w in random if w[2] != "变更"]
        again, io = self.simulate("advance_solo_missions,dungeon_once", [
            battle(no_change + done, "victory"), step("home")])
        self.assertEqual(io.actions, ["play_dungeon"])
        self.assertEqual(again.results["dungeon_once"].reason, "dungeon_played")

    def test_unknown_page_cannot_authorize_input_or_item_recovery(self):
        run, io = self.play("daily_free_pack,scan_missions", [dict(ocr=[], nav_lit=False)], code=3)
        self.assertEqual(run.results["daily_free_pack"].state, "blocked")
        self.assertEqual(run.results["scan_missions"].state, "skipped")
        self.assertEqual(io.actions, [])

    def test_unattributed_card_receipt_cannot_confirm_the_free_pack(self):
        cards = [word(640, 70, "获得卡牌"), word(637, 635, "好的")]
        run, io = self.play("daily_free_pack", [step("home", extra=cards, lit=False)], code=3)
        self.assertIn("手动核对", run.reason)
        self.assertEqual(io.actions, [])

    def test_recoverable_item_failure_returns_home_and_continues_without_account(self):
        done = [word(x, 325, "完成") for x in (471, 779, 1088)]
        run, io = self.play("daily_free_pack,scan_missions", [
            step("home", "shop"), step("home", "missions"), step("missions", "home", done), step("home")
        ], code=3)
        self.assertEqual(run.results["daily_free_pack"].state, "blocked")
        self.assertEqual(run.results["scan_missions"].state, "succeeded")
        self.assertEqual(io.actions, ["shop", "missions", "home"])

    def test_page_change_during_dispatch_cancels_the_in_memory_reservation(self):
        platform = self.reader.platform
        plan = self.catalog.queue({"tasks": ["park_key"]}, platform=platform)
        with closing(Journal(platform.folder(self.folder), plan, "test", platform=platform)) as journal:
            io = Replay(self.reader, [park_card("park_key", "领取")])
            nav = Navigator(io, self.reader, journal, plan, lambda: False)
            screen = nav.observe()
            io.steps = [step("home")]
            with self.assertRaisesRegex(Blocked, "登记后画面"):
                nav.input(screen, "park_key", screen.button, "park_key")
            self.assertFalse(journal.action_started)
            self.assertEqual(journal.operations(), {})
            self.assertEqual(io.actions, [])


class HdDailyTests(AndroidDailyTests):
    def setUp(self):
        super().setUp()
        self.reader = Reader(ROOT / "assets/resource/layouts/daily.json", platform=Platform.WINDOWS)


class SteamDailyTests(AndroidDailyTests):
    def setUp(self):
        super().setUp()
        self.use_store()


class EpicDailyTests(AndroidDailyTests):
    def setUp(self):
        super().setUp()
        self.use_store(Platform.EPIC)


class DailyTests(DailyReplayCase):
    def test_mission_confidence_jitter_only_allowed_when_returning_home(self):
        plan = self.catalog.queue({"tasks": ["scan_missions"], "recovery_attempts": 0})
        rows = card(471, "使用20次随从", "0/20") + card(1088, "进化或超进化10次", "7/10", .94)
        clean = rows + card(779, "使用10次法术", "1/10", .954)
        noisy = rows + [word(779, 462, ".挑战", .86) if w[2] == "挑战" else w
                        for w in card(779, "使用10次法术", "1/10", .944)]
        with closing(Journal(self.folder, plan, "one")) as journal:
            io = Replay(self.reader, [step("missions", "home", clean), step("home")])
            nav = Navigator(io, self.reader, journal, plan, lambda: False)
            first = io.read()
            second = replace(Replay(self.reader, [step("missions", "home", noisy)]).read(), frame=2)
            self.assertEqual(second.missions[1].label, "使用10次法术")
            self.assertLess(second.missions[1].confidence, .95)
            self.assertFalse(first.agrees_with(second))
            changed = replace(second, missions=(replace(second.missions[0], current=1), *second.missions[1:]))
            self.assertFalse(first.agrees_with(changed, leaving_missions=True))
            home = Replay(self.reader, [step("home")]).read()
            with patch.object(io, "read", side_effect=[first, second, replace(home, frame=3), replace(home, frame=4)]):
                self.assertEqual(nav.goto("home").page, "home")
            self.assertEqual(io.actions, ["home"])

            # Going to Solo also takes the fixed Home tab first. Reading the
            # missions themselves must still require matching confidence.
            to_solo = dungeon_route()[:2]
            route = Replay(self.reader, [step("missions", "home", clean), *to_solo])
            nav = Navigator(route, self.reader, journal, plan, lambda: False)
            for target, other in (("missions", second), ("solo", changed)):
                with (patch.object(route, "read", side_effect=[first, other]),
                      self.assertRaisesRegex(Blocked, "未能连续确认")):
                    nav.goto(target)
                self.assertEqual(route.actions, [])
            solo = Replay(self.reader, [to_solo[1]]).read()
            frames = [first, second, replace(home, frame=3), replace(home, frame=4),
                      replace(solo, frame=5), replace(solo, frame=6)]
            with patch.object(route, "read", side_effect=frames):
                self.assertEqual(nav.goto("solo").status, "computer")
            self.assertEqual(route.actions, ["home", "solo"])

    def test_pc_layout_excludes_android_account_regions_and_requires_pc_stage_regions(self):
        with tempfile.TemporaryDirectory() as directory:
            layout = Path(directory) / "daily.json"
            source = ROOT / "assets/resource/layouts"
            layout.write_bytes((source / layout.name).read_bytes())
            pc = json.loads((source / "daily_pc.json").read_text(encoding="utf-8"))
            pc_layout = layout.with_name("daily_pc.json")
            pc_layout.write_text(json.dumps(pc), encoding="utf-8")
            self.assertEqual(Reader(layout).ocr_mask, (0, 697, 155, 23))
            for platform in (Platform.WINDOWS, Platform.STEAM, Platform.EPIC):
                with self.subTest(platform=platform):
                    reader = Reader(layout, platform=platform)
                    self.assertNotIn("account", reader.regions)
                    self.assertNotIn("account_badge", reader.regions)
                    self.assertEqual(reader.ocr_mask, (1192, 0, 88, 10) if platform == Platform.WINDOWS else None)
            pc["regions"].pop("floor")
            pc_layout.write_text(json.dumps(pc), encoding="utf-8")
            for platform in (Platform.WINDOWS, Platform.STEAM, Platform.EPIC):
                with self.subTest(platform=platform), self.assertRaisesRegex(SolutionError, "floor"):
                    Reader(layout, platform=platform)

    def test_cn_daily_and_solo_only_mask_the_ocr_copy_and_ignore_id_labels(self):
        rows = step("home", extra=[
            word(270, 680, "单人模式"), word(70, 707, "ID 000000000001"), word(1236, 5, "TD 000000000002", .904),
        ])["ocr"]
        image = np.full((720, 1280, 3), 255, dtype=np.uint8)
        for platform in (Platform.ANDROID, Platform.WINDOWS):
            reader = Reader(ROOT / "assets/resource/layouts/daily.json", platform=platform)
            expected = image.copy()
            if platform == Platform.ANDROID:
                expected[697:, :155] = 0
            else:
                expected[:10, 1192:] = 0
            for mode in ("daily", "puzzle", "tutorial", "dungeon"):
                with self.subTest(platform=platform, mode=mode):
                    backend = MagicMock()
                    backend.capture_frame.return_value = image
                    backend.recognize.return_value = MagicMock(all_results=[OCRResult(*w) for w in rows])
                    live = LiveScreen(backend, reader)
                    screen = live.read() if mode == "daily" else live.read_solo_menu(image, mode)
                    self.assertEqual(screen and screen.page, "home")
                    backend.recognize.assert_called_once()
                    np.testing.assert_array_equal(backend.recognize.call_args.kwargs["frame"], expected)
                    self.assertTrue((image == 255).all())
                    backend.tap.assert_not_called()

    def test_catalog_order_options_and_legacy_user_ids(self):
        self.assertEqual(self.catalog.defaults,
                         ("login_rewards", "daily_free_pack", "park_key", "free_pass", "advance_solo_missions"))
        self.assertEqual(self.catalog.resolve("queue").refresh_strategy, "random_only")
        self.assertEqual(self.catalog.resolve("queue").run_minutes, 10)
        self.assertEqual(self.catalog.resolve("queue", "dungeon_once").run_minutes, 10)
        automatic = self.catalog.resolve("queue", "dungeon_once")
        self.assertEqual((automatic.deck_format, automatic.deck_name), ("unlimited", ""))
        self.assertEqual(self.catalog.resolve("queue", "free_pass").run_minutes, 5)
        self.assertEqual(self.catalog.queue({"tasks": ["dungeon_once"], "run_minutes": 30}).run_minutes, 30)
        self.assertEqual(self.catalog.resolve("queue", "daily_free_pack,login_rewards").tasks,
                         ("daily_free_pack", "login_rewards"))
        self.assertFalse(self.catalog.resolve("quick").open_login_pack)
        for invalid in ("", "tracker", "scan_missions,scan_missions", "claim_missions",
                        "advance_solo_missions,scan_missions", "park_key,park_key"):
            with self.assertRaises(ValueError):
                self.catalog.resolve("queue", invalid)
        for options in ({"refresh_strategy": "random"}, {"max_matches": True}, {"max_matches": 11},
                        {"deck_format": "basic"}, {"deck_name": None}, {"deck_name": "a\nb"}, {"deck_name": "a"*33},
                        {"run_minutes": 31}, {"open_login_pack": True}, {"allowed_modes": ["practice"]}):
            with self.assertRaises(ValueError):
                self.catalog.queue({"tasks": ["advance_solo_missions"], **options})
        for invalid_config in ({"run_minutes": 0}, {"recovery_attempts": True}, {"finish": "battle"},
                               {"paid": True}, {"tasks": ["claim_missions"]}):
            with self.assertRaises(ValueError):
                self.catalog.parse({"id": "x", "tasks": ["scan_missions"], **invalid_config})
        with self.assertRaises(ValueError):
            self.catalog.resolve("../quick")
        user_id = "user_" + "a"*32
        folder = self.folder / "routines"
        folder.mkdir()
        file = folder / f"{user_id}.json"
        with patch("routine.config.data_directory", return_value=self.folder):
            for version in [1, 99]:
                file.write_text(json.dumps(dict(schema_version=version, id=user_id, tasks=["scan_missions"])))
                if version == 1:
                    self.assertEqual(self.catalog.resolve(user_id).id, user_id)
                else:
                    with self.assertRaises(ValueError):
                        self.catalog.resolve(user_id)

    def test_retired_items_are_removed_without_substituting_new_defaults(self):
        retired = ["park_scan", "bingo_reminder", "event_reminder"]
        self.assertFalse(set(retired) & self.catalog.tasks.keys())
        self.assertEqual(self.catalog.queue({"tasks": ["gift_box", *retired, "login_rewards"]}).tasks,
                         ("gift_box", "login_rewards"))
        with self.assertRaises(ValueError):
            self.catalog.queue({"tasks": retired})
        interface = json.loads((ROOT / "assets/interface.json").read_text(encoding="utf-8"))
        tasks = {task["name"]: task for task in interface["task"]}
        self.assertFalse({f"daily_{key}" for key in retired} & tasks.keys())
        label = tasks["daily_free_pass"]["label"]
        self.assertEqual(label, "$catalog.free_pass.label")
        for locale, expected in (("zh_cn", "通行证奖励"), ("en_us", "Pass rewards")):
            path = ROOT / "assets" / interface["languages"][locale]
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))[label[1:]], expected)
        self.assertTrue(tasks["daily_free_pass"]["default_check"])

    def test_offline_command_never_touches_device_and_keeps_goal_and_claim_separate(self):
        with patch.object(sys, "argv", ["runner", "--task", "daily", "--preset", "scan", "--plan-only", str(SAMPLE)]), \
                patch("run_android.configure_utf8_stdio"), patch("run_android.Toolkit") as toolkit, \
                patch("run_android.choose_device") as discover:
            self.assertEqual(run_android.main(), 0)
        toolkit.init_option.assert_not_called()
        discover.assert_not_called()
        self.assertEqual([e["seq"] for e in self.events], list(range(1, 6)))
        self.assertEqual(len({e["run_id"] for e in self.events}), 1)
        self.assertEqual(self.events[-1]["mission_summary"]["complete"], 3)
        self.assertNotIn("000000000001", json.dumps(self.events))
        self.assertFalse(any(g["state"] == "claimed" for g in self.events[-1]["mission_summary"]["goals"]))

    def test_paid_offer_never_clicked_even_with_free_text(self):
        for label in ("50", "使用卡包券", "消耗", "购买", "1天1次", "付费", "限购1包", "500", "消费"):
            offers = [word(1140, 545, "每日免费1包"), word(1200, 578, label, 0.43)]
            run, io = self.play("daily_free_pack", [
                step("home", "shop"), step("shop", "packs"), step("packs", "home", offers), step("home")
            ], code=2)
            self.assertEqual(io.actions, ["shop", "packs", "home"])
            self.assertEqual(run.results["daily_free_pack"].reason, "paid_offer")

    def test_unknown_dimmed_and_verification_screens_are_blocked(self):
        for bad in (step("home", lit=False), step("home", extra=[word(640, 313, "账号验证")]),
                    step("home", extra=[word(640, 221, "未知弹窗")]),
                    step("home", extra=[word(640, 413, "取消")]), step("home", extra=[word(640, 320, "切换账号")])):
            _, io = self.play("scan_missions", [bad], code=3)
            self.assertEqual(io.actions, [])
        _, io = self.play("scan_missions", [
            step("home", "missions"), step("missions", extra=[word(640, 320, "验证码")])
        ], code=3)
        self.assertEqual(io.actions, ["missions"])

    def test_daily_can_start_on_a_puzzle_list_but_must_confirm_home(self):
        labels = [word(149, 50, "盘面解谜"), word(270, 681, "单人模式"),
                  word(638, 681, "主界面"), word(1010, 681, "乐园")]
        entry = dict(nav_lit=True, active_tab="nav_solo", expect="home", point=[640, 681], ocr=labels)
        done = [word(x, 325, "完成") for x in (470, 780, 1088)]
        with patch("runtime.navigation.emit_event") as event:
            _, io = self.play("scan_missions", [
                entry, step("home", "missions"), step("missions", extra=done)
            ], finish="stay")
            self.assertEqual(io.actions, ["home", "missions"])
            event.assert_called_once_with("navigation", "盘面解密 → 游戏主页")
            for after in (entry, step("missions", extra=done), step("home", lit=False)):
                _, io = self.play("scan_missions", [entry, after], code=3)
                self.assertEqual(io.actions, ["home"])
            run, io = self.play("scan_missions,daily_free_pack", [entry, step("shop")], code=3)
            self.assertEqual(io.actions, ["home"])
            self.assertEqual(run.results["daily_free_pack"].state, "skipped")
            for bad in (dict(entry, nav_lit=False), dict(entry, ocr=labels[1:]),
                        dict(entry, active_tab="nav_shop")):
                _, io = self.play("scan_missions", [bad], code=3)
                self.assertEqual(io.actions, [])

    def test_login_and_pack_are_rechecked_on_the_next_run(self):
        self.use_store()
        free = [word(1140, 547, "每日免费1包")]
        used = [word(1130, 547, "今日免费次数已用完")]
        _, io = self.simulate("login_rewards,daily_free_pack", [
            step("login", "login", [word(604, 305, "今日奖励"), word(640, 552, "领取")], lit=False),
            step("login", "close_login", [word(620, 306, "今日已领取"), word(640, 552, "关闭")], lit=False),
            step("home", "shop"), step("shop", "packs"), step("packs", "free_pack", free),
            step("pack_result", "close_pack_result", lit=False), step("packs", "home", used), step("home")
        ])
        self.assertEqual(io.actions.count("free_pack"), 1)
        run, again = self.play("login_rewards,daily_free_pack", [
            step("home", "shop"), step("shop", "packs"), step("packs", "home", used), step("home")
        ], code=2)
        self.assertEqual(run.results["login_rewards"].reason, "login_unknown")
        self.assertEqual(run.results["daily_free_pack"].reason, "pack_used")
        self.assertEqual(again.actions, ["shop", "packs", "home"])

    def test_notice_login_receipt_and_pack_share_daily_eligibility(self):
        receipt = [word(600, 210, "今日登录奖励已领取"), word(635, 300, "今日免费卡包已开启"),
                   word(640, 552, "关闭")]
        run, io = self.play("login_rewards,daily_free_pack", [
            step("notice", "close_notice", lit=False),
            step("login", "close_login", receipt, lit=False),
            step("home")
        ])
        self.assertEqual(run.results["daily_free_pack"].reason, "already_opened")
        self.assertEqual(io.actions, ["close_notice", "close_login"])

    def test_expired_frame_rejected_before_reserving_park_key(self):
        plan = self.catalog.queue({"tasks": ["park_key"]})
        with closing(Journal(self.folder, plan, "one")) as journal:
            io = Replay(self.reader, [park_card("park_key", "领取")])
            nav = Navigator(io, self.reader, journal, plan, lambda: False)
            screen = nav.observe()
            self.assertEqual(screen.button, (1060, 362))
            with (patch("runtime.navigation.time.monotonic", return_value=screen.captured + 5),
                  patch.object(journal, "reserve", wraps=journal.reserve) as reserve,
                  patch.object(io, "tap", wraps=io.tap) as tap,
                  self.assertRaisesRegex(Blocked, "缺少有效的新画面")):
                nav.input(screen, "park_key", screen.button, "park_key")
            reserve.assert_not_called()
            tap.assert_not_called()
            self.assertEqual(journal.operations(), {})
            self.assertFalse(journal.action_started)

    def test_park_key_button_moved_at_recheck_cancels_reservation(self):
        plan = self.catalog.queue({"tasks": ["park_key"]})
        with closing(Journal(self.folder, plan, "one")) as journal:
            io = Replay(self.reader, [park_card("park_key", "领取")])
            nav = Navigator(io, self.reader, journal, plan, lambda: False)
            screen = nav.observe()
            io.steps = [park_card("park_key", state="", extra=[word(1100, 362, "领取")])]
            moved = io.read()
            self.assertEqual((screen.button, moved.button), ((1060, 362), (1100, 362)))
            self.assertEqual(screen.signature(), moved.signature())
            with (patch.object(io, "tap", wraps=io.tap) as tap,
                  self.assertRaisesRegex(Blocked, "登记后画面或按钮已变化")):
                nav.input(screen, "park_key", screen.button, "park_key")
            tap.assert_not_called()
            self.assertEqual(journal.operations(), {})
            self.assertFalse(journal.action_started)

    def test_pending_operation_prevents_other_reward(self):
        with closing(Journal(self.folder, self.catalog.resolve("quick"), "one")) as journal:
            journal.reserve("login", 2)
            with self.assertRaises(Blocked):
                journal.reserve("free_pack", 3)
            self.assertEqual(journal.operations(), {"login": "pending"})

    def test_fresh_run_checks_free_pack_again_after_disconnect(self):
        self.use_store()
        free = [word(1140, 547, "每日免费1包")]
        self.simulate("daily_free_pack", [
            step("packs", "free_pack", free), step("home", lit=False)
        ], code=3)
        _, io = self.simulate("daily_free_pack", [
            step("packs", "free_pack", free), step("pack_result", "close_pack_result", lit=False),
            step("packs", "home", [word(1130, 547, "今日已免费开启")]), step("home")
        ])
        self.assertEqual(io.actions.count("free_pack"), 1)
        _, io = self.play("daily_free_pack", [
            step("packs", "home", [word(1130, 547, "今日已免费开启")]), step("home")
        ])
        self.assertEqual(io.actions, ["home"])

    def test_combined_missions_read_targets_without_claim_or_extra_review(self):
        other = goal(780, "进行阶位对战", "", "1/2")
        done = [word(1088, 325, "已领取")]
        run, io = self.play("advance_solo_missions", [
            step("home", "missions"), step("missions", "home", goal(470, "使用卡牌") + other + done), step("home")
        ])
        self.assertEqual(io.actions, ["missions", "home"])
        self.assertEqual(run.missions["manual"], 1)
        self.assertEqual(run.missions["goals"][1]["mode"], "pvp")
        self.assertEqual(run.missions["goals"][0]["state"], "claimable")
        self.assertEqual(sum(e["event"] == "missions_observed" for e in self.events), 1)

    def test_duplicate_and_missing_goals_do_not_trigger_rewards(self):
        run, io = self.play("advance_solo_missions", [
            step("missions", "home", goal(470, "使用卡牌") + goal(780, "使用卡牌")), step("home")
        ], code=2)
        self.assertEqual(io.actions, ["home"])
        self.assertEqual(run.missions["unknown"], 1)

    def test_ranked_and_low_coin_policies_choose_different_cards(self):
        for mode in ("随机对战", "阶位对战"):
            with self.subTest(mode=mode):
                ranked = card(471, f"在{mode}中胜利1次", "0/1", coins=100) + [word(445, 346, "100")]
                cards = ranked + card(779, "使用10次法术", "2/10") + card(1087, "抽取30张卡牌", "0/30")
                missions = Replay(self.reader, [step("missions", extra=cards)]).read().missions
                self.assertEqual(missions[0].label, f"在{mode}中胜利1次")
                self.assertFalse(candidates(missions[0]))
                self.assertEqual(choose_refresh(missions, "random_only"), missions[0])
                self.assertEqual(choose_refresh(missions, "low_coins"), missions[1])

    def test_low_coin_refresh_requires_a_verified_70_coin_reward_on_the_target(self):
        def pick(items):
            screen = Replay(self.reader, [step("missions", extra=items)]).read()
            return choose_refresh(screen.missions, "low_coins")

        high = card(471, "进化或超进化10次", "0/10", coins=100)
        high[2] = word(471, 259, "奖励一", 0.92)
        high.append(word(440, 346, "×100"))
        others = card(779, "在阶位对战中胜利2次", "0/2", coins=200) + card(1087, "在对战中胜利4次", "0/4", coins=150)
        self.assertIsNone(pick(high + others))
        observed = Replay(self.reader, [step("missions", extra=high + others)]).read().missions
        self.assertEqual((observed[0].label, observed[0].coins), ("进化或超进化10次", 100))

        low = card(471, "使用20次随从", "0/20")
        no_amount = low[:3] + low[4:]
        for item in (no_amount, no_amount + [word(471, 378, "70金币", 0.94)],
                     low + [word(471, 372, "100金币", 0.9)], low + [word(471, 346, "×100")],
                     low + [word(471, 510, "消耗钻石")], low[:-1], card(471, "使用20次随从", "20/20"),
                     card(471, "在阶位对战或练习中胜利1次", "0/1")):
            with self.subTest(item=item):
                self.assertIsNone(pick(item + others))
        # The other card's missing reward cannot change the verified tier.
        choice = pick(no_amount + card(779, "进化或超进化6次", "0/6") + [word(1087, 325, "完成")])
        self.assertEqual(choice and choice.change, (779, 531))

    def test_low_coin_refresh_rechecks_target_and_skips_a_missing_change_button(self):
        self.use_store()
        ranked = card(471, "在阶位对战中胜利1次", "0/1", coins=100)
        other = ranked + [word(1087, 325, "完成")]
        before = other + card(779, "使用10次法术", "1/10")
        after = other + card(779, "使用15次法术", "0/15", coins=100)
        done = other + [word(779, 325, "完成")]
        _, io = self.simulate("advance_solo_missions", [
            dict(step("missions", "change_random", before), point=[779, 531]), battle(after),
            step("missions", "home", done), step("home")
        ], refresh_strategy="low_coins")
        self.assertEqual(io.actions, ["change_random", "play_dungeon", "home"])
        done = [w for w in done if w[2] != "变更"]
        _, again = self.play("advance_solo_missions", [step("missions", "home", done), step("home")])
        self.assertEqual(again.actions, ["home"])

    def test_legacy_refresh_options_prioritize_random_and_only_fallback_on_unstarted_goals(self):
        def pick(cards, strategy):
            page = Replay(self.reader, [step("missions", extra=cards)]).read()
            return choose_refresh(page.missions, strategy)

        done = [word(1088, 325, "完成")]
        win = card(779, "在对战中胜利2次", "0/2")
        cast = card(471, "使用10次法术", "0/10")
        random = card(1087, "进行1次随机对战", "0/1")
        self.assertIsNone(pick(cast + win + done, "random_only"))
        self.assertIsNone(pick(cast + win + random, "never"))
        for strategy in ("random_only", "random_then_win", "random_then_low"):
            choice = pick(cast + win + random, strategy)
            self.assertEqual(choice and choice.change, (1087, 531))
        for strategy, x in (("random_then_win", 779), ("random_then_low", 471)):
            choice = pick(cast + win + done, strategy)
            self.assertEqual(choice and choice.change, (x, 531))
        started = cast + card(779, "在对战中胜利2次", "1/2") + done
        self.assertIsNone(pick(started, "random_then_win"))
        self.assertIsNone(pick(card(471, "使用10次法术", "1/10") + started[len(cast):], "random_then_low"))
        _, io = self.play("advance_solo_missions", [
            dict(step("missions", "change_random", win + [word(471, 325, "完成")] + done), point=[779, 531]),
            step("missions", "home", [word(471, 325, "完成"), word(779, 325, "完成")] + random), step("home")
        ], refresh_strategy="random_then_win")
        self.assertEqual(io.actions, ["change_random", "home"])

    def test_daily_dungeon_requires_victory_even_when_defeat_completes_a_mission(self):
        self.use_store()
        done = [word(779, 325, "完成"), word(1088, 325, "完成")]
        run, io = self.simulate("advance_solo_missions,dungeon_once", [
            battle(card(471, "使用10次法术", "9/10") + done, "defeat"),
            battle([word(471, 325, "完成")] + done, "victory"), step("home")
        ])
        self.assertEqual(io.actions, ["play_dungeon", "play_dungeon"])
        self.assertEqual(run.results["advance_solo_missions"].state, "succeeded")
        self.assertEqual(run.results["dungeon_once"].reason, "dungeon_played")
        _, again = self.simulate("dungeon_once", [battle(done, "victory"), step("home")])
        self.assertEqual(again.actions, ["play_dungeon"])

    def test_daily_dungeon_retries_defeat_within_shared_limits_and_stops_on_ambiguous_result(self):
        done = [word(x, 325, "完成") for x in (471, 779, 1088)]
        run, io = self.simulate("dungeon_once", [
            battle(done, "defeat"), battle(done, "defeat"), step("home")
        ], max_matches=2, code=2)
        self.assertEqual(io.actions, ["play_dungeon"] * 2)
        self.assertEqual(run.results["dungeon_once"].reason, "match_limit")
        with patch.object(Navigator, "remaining_seconds", 0):
            run, io = self.simulate("dungeon_once", [battle(done, "defeat"), step("home")], code=2)
        self.assertEqual(io.actions, ["play_dungeon"])
        self.assertEqual(run.results["dungeon_once"].reason, "match_time_limit")
        run, io = self.simulate("dungeon_once", [battle(done, "settled"), step("home")], code=2)
        self.assertEqual(io.actions, ["play_dungeon"])
        self.assertEqual(run.results["dungeon_once"].reason, "dungeon_unconfirmed")

    def test_daily_dungeon_respects_match_limit_already_used_by_missions(self):
        done = [word(779, 325, "完成"), word(1088, 325, "完成")]
        run, io = self.simulate("advance_solo_missions,dungeon_once", [
            battle(card(471, "使用10次法术", "9/10") + done, "defeat"),
            step("missions", "home", [word(471, 325, "完成")] + done), step("home")
        ], max_matches=1, code=2)
        self.assertEqual(run.results["dungeon_once"].reason, "match_limit")
        self.assertEqual(io.actions, ["play_dungeon", "home"])

    def test_later_mission_victory_satisfies_earlier_unconfirmed_dungeon(self):
        done = [word(779, 325, "完成"), word(1088, 325, "完成")]
        run, io = self.simulate("dungeon_once,advance_solo_missions", [
            battle(done, "settled"), battle(card(471, "使用10次法术", "9/10") + done, "victory"),
            step("missions", "home", [word(471, 325, "完成")] + done), step("home")
        ])
        self.assertEqual(run.results["dungeon_once"].reason, "dungeon_credited")
        self.assertEqual(io.actions.count("play_dungeon"), 2)

    def test_optional_dungeon_plays_once_when_no_goal_requires_a_battle(self):
        done = [word(x, 325, "完成") for x in (471, 779, 1088)]
        run, io = self.simulate("advance_solo_missions,dungeon_once", [
            battle(done, "victory"), step("home")
        ])
        self.assertEqual(io.actions, ["play_dungeon"])
        self.assertEqual(run.results["dungeon_once"].reason, "dungeon_played")
        with patch("routine.journal.game_day", return_value="2099-01-01"):
            _, again = self.simulate("dungeon_once", [battle(done, "unknown"), step("home")], code=3)
            self.assertEqual(again.actions, ["play_dungeon"])
            _, blocked = self.play("dungeon_once", [step("home")], code=3)
            self.assertEqual(blocked.actions, [])

    def test_first_park_visit_ends_all_park_items_without_saving_or_navigating(self):
        intro = dict(ocr=[word(639, 56, "影之诗乐园"), word(480, 548, "在【广场】中可以操作虚拟形象"),
                          word(639, 659, "下一页")], nav_lit=False)
        run, io = self.play("park_key,park_guild_emote,park_spectate",
                            [step("home", "park_lobby"), intro], code=2)
        self.assertEqual(io.actions, ["park_lobby"])
        self.assertEqual({item.reason for item in run.results.values()}, {"park_setup_required"})
        self.assertEqual({item.state for item in run.results.values()}, {"partial"})
        # A different run can enter after manual setup. No daily key was reserved.
        run, io = self.play("park_key", [
            step("home", "park_lobby"), lobby("park_tasks"), park_card("leave_park_tasks", "完成"),
            lobby("home"), step("home")
        ])
        self.assertEqual(run.results["park_key"].reason, "park_already_done")

    def test_park_setup_pages_never_provide_an_action(self):
        header = [word(1024, 92, "消息"), word(1129, 91, "乐园任务"), word(1194, 169, "对战入口")]
        editor = [word(154, 31, "编辑虚拟形象"), word(84, 217, "体型"),
                  word(72, 285, "肤色"), word(1130, 651, "决定")]
        cases = [
            ("park_setup", [word(639, 56, "影之诗乐园"), word(513, 548, "提升公会等级后，可解锁户外运动区域。"),
                            word(638, 658, "好的")]),
            ("park_setup", [word(638, 56, "创建虚拟形象"), word(484, 517, "在影之诗乐园中创建您的分身吧!"),
                            word(638, 658, "好的")]),
            ("park_setup", editor),
            ("park_setup", header + [word(606, 657, "可以打开乐园卡牌对战画面。")]),
            ("blocked", header + [word(396, 46, "打开乐园宝箱"), word(567, 620, "消费")]),
            ("blocked", editor + [word(633, 329, "确定要继续吗?"), word(762, 594, "好的")]),
            ("unknown", editor[1:]),
        ]
        for expected, words in cases:
            with self.subTest(words=words):
                page = Replay(self.reader, [dict(ocr=words, nav_lit=False)]).read()
                self.assertEqual(page.page, expected)
                self.assertIsNone(page.button)

    def test_manual_key_is_rechecked_each_run_without_claiming_it_again(self):
        for _ in range(2):
            run, io = self.play("park_key", [
                step("home", "park_lobby"), lobby("park_tasks"), park_card("leave_park_tasks", "✓完成"),
                lobby("home"), step("home")
            ])
            self.assertEqual(io.actions, ["park_lobby", "park_tasks", "leave_park_tasks", "home"])
            self.assertEqual(run.results["park_key"].reason, "park_already_done")

    def test_full_queue_rechecks_completed_rewards_and_repeats_selected_dungeon(self):
        self.use_store()
        done = [word(779, 325, "完成"), word(1088, 325, "完成")]
        finished = [word(471, 325, "完成")] + done
        selected = ",".join([*self.catalog.defaults, "dungeon_once"])
        pass_check = [step("home", "open_free_pass"), step("home", "leave_rewards", [
            word(161, 50, "对战通行证"), word(432, 130, "第19赛季"), word(700, 250, "暂无可领取的免费奖励")])]
        run, io = self.simulate(selected, [
            step("login", "visit_pack", [word(631, 220, "获取今天的免费卡包吧！"), word(640, 548, "立刻前往")], lit=False),
            step("packs", "login_pack_offer", [word(655, 543, "登录奖励"), word(655, 572, "免费购买")]),
            step("packs", "open_login_pack", [word(638, 148, "购买卡包"), word(633, 255, "可以免费购买1包星光冰雪节卡包。"),
                                               word(640, 557, "免费购买")], lit=False),
            step("home", "close_login_pack", [word(640, 70, "获得卡牌"), word(637, 635, "好的")], lit=False),
            step("packs", "home", [word(721, 546, "用卡包券购买"), word(938, 546, "购买")]),
            step("home", "park_lobby"), lobby("park_tasks"), park_card("park_key", "领取"),
            park_card("leave_park_tasks"), lobby("home"), *pass_check, step("home", "missions"),
            battle(card(471, "使用10次法术", "9/10") + done, "victory"),
            step("missions", "home", finished), step("home")
        ])
        self.assertEqual(run.results["dungeon_once"].reason, "dungeon_credited")
        for action in ("open_login_pack", "park_key", "play_dungeon"):
            self.assertEqual(io.actions.count(action), 1)
        _, again = self.simulate(selected, [
            step("home", "shop"), step("shop", "packs"),
            step("packs", "home", [word(1130, 547, "今日已免费开启")]),
            step("home", "park_lobby"), lobby("park_tasks"), park_card("leave_park_tasks"),
            lobby("home"), *pass_check, step("home", "missions"), battle(finished, "victory"), step("home"),
        ], code=2)
        self.assertEqual(again.actions.count("play_dungeon"), 1)
        self.assertIn("packs", again.actions)
        self.assertIn("park_tasks", again.actions)
        self.assertNotIn("open_login_pack", again.actions)
        self.assertNotIn("park_key", again.actions)

    def test_park_visit_claim_only_top_card_receipt_and_safe_exit(self):
        menu = [word(908, 663, "主界面菜单"), word(1050, 672, "其他菜单"), word(1207, 672, "返回主界面")]
        confirm = [word(640, 140, "返回主界面"), word(640, 281, "要退出影之诗乐园并返回主界面吗？"),
                   word(530, 595, "取消"), word(762, 595, "返回主界面")]
        receipt = [word(640, 120, "获得奖励"), word(640, 307, "宝箱钥匙1把"), word(640, 556, "好的")]
        run, io = self.play("park_key", [
            step("home", "park_lobby"), lobby("park_tasks"), park_card("leave_park_tasks", "前往", "0/1"),
            dict(lobby("enter_plaza"), point=[639, 503]), dict(plaza("park_tasks"), point=[1129, 91]),
            dict(park_card("park_key", "领取"), point=[1060, 362]),
            step("home", "close_key_receipt", receipt, lit=False), park_card("leave_park_tasks"),
            plaza("park_menu"), step("home", "exit_park", menu, lit=False),
            step("home", "confirm_home", confirm, lit=False), step("home")
        ])
        self.assertEqual(io.actions.count("park_key"), 1)
        self.assertEqual(run.results["park_key"].reason, "park_claimed")

    def test_active_park_card_can_be_clicked_once_but_pending_is_not_retried(self):
        active = park_card("park_key", "", active=True)
        _, io = self.play("park_key", [dict(active, point=[1081, 290]), active], code=3)
        self.assertEqual(io.actions, ["park_key"])
        _, again = self.play("park_key", [park_card(state="领取")], code=3)
        self.assertEqual(again.actions, [])
        run, _ = self.play("park_key", [park_card("leave_park_tasks"), lobby("home"), step("home")])
        self.assertEqual(run.results["park_key"].reason, "park_already_done")

    def test_key_and_missions_reorder_and_finish_without_duplicate_dungeon(self):
        done = [word(779, 325, "完成"), word(1088, 325, "完成")]
        steps = [dict(step("home", "play_dungeon"), mode="dungeon", outcome="defeat"),
                 step("home", "park_lobby"), lobby("park_tasks"), park_card("leave_park_tasks"),
                 lobby("home"), step("home", "missions"),
                 step("missions", "home", card(471, "使用10次法术", "1/10") + done), step("home")]
        run, io = self.simulate("dungeon_once,park_key,advance_solo_missions", steps, max_matches=1, code=2)
        self.assertEqual(run.results["advance_solo_missions"].reason, "match_limit")
        self.assertEqual(io.actions.count("play_dungeon"), 1)
        self.assertEqual(io.actions.count("park_key"), 0)

    def test_live_adapter_credits_settlement_before_return_but_only_in_this_run(self):
        self.use_store()
        plan = self.catalog.queue({"tasks": ["dungeon_once"]})
        for returned in (False, True):
            nav = MagicMock()
            nav.io = LiveScreen(MagicMock(), self.reader)
            home = Replay(self.reader, [step("home")]).read()
            deck = Replay(self.reader, dungeon_route()[-1:]).read()
            nav.input.side_effect = lambda *args, before_start: before_start()
            nav.observe.side_effect = [home, Blocked("未确认返回页面")]
            with (self.subTest(returned=returned), closing(Journal(self.store_folder, plan, "test")) as journal,
                  patch("runtime.solo.prepare_dungeon", return_value=(deck, "unlimited")), patch("runtime.dungeon_selection.emit_event"),
                  patch("runtime.solo.MaaBackend") as backend, patch("runtime.solo.BattleRunner") as battle):
                battle.return_value.run.return_value = BattleOutcome.VICTORY
                backend.return_value.tap_recognition.return_value = returned
                run = RoutineRunner(plan, journal, lambda: False, replay=True)
                with self.assertRaisesRegex(Blocked, "返回"):
                    DailyTasks(run, nav).dungeon_once()
                self.assertEqual(run.matches[0]["outcome"], "victory")
                self.assertIsNone(journal.pending_match())
                self.assertTrue(journal.dungeon_completed())
            with closing(Journal(self.store_folder, plan, "new-device")) as journal:
                self.assertFalse(journal.dungeon_completed())
                journal.begin_match("dungeon", {})

    def test_mission_victory_counts_even_when_post_match_scan_is_interrupted(self):
        self.use_store()
        before = card(471, "使用10次法术", "1/10") + [word(779, 325, "完成"), word(1088, 325, "完成")]
        interrupted, _ = self.simulate("advance_solo_missions,dungeon_once",
                                        [battle(before, "victory"), step("home", lit=False)], code=3)
        self.assertEqual(interrupted.results["dungeon_once"].reason, "dungeon_credited")
        self.assertEqual(interrupted.results["advance_solo_missions"].state, "blocked")
        run, io = self.simulate("dungeon_once", [battle(before, "victory"), step("home")])
        self.assertEqual(run.results["dungeon_once"].reason, "dungeon_played")
        self.assertEqual(io.actions, ["play_dungeon"])

    def test_park_key_never_guesses_from_dim_missing_or_unsafe_cards(self):
        for state, extra in [("", []), ("领取", [word(1040, 300, "消耗")]),
                             ("领取", [word(1043, 294, "进行对战")]),
                             ("领取", [word(1084, 341, "领取")]), ("前往", [])]:
            run, io = self.play("park_key", [
                park_card("leave_park_tasks", state, extra=extra), lobby("home"), step("home")
            ], code=2)
            self.assertNotIn("park_key", io.actions)
            self.assertEqual(run.results["park_key"].reason, "park_unconfirmed")

    def test_dungeon_page_timeout_continues_from_verified_home_without_losing_failure(self):
        route = dungeon_route()[:3]
        done = [word(x, 325, "完成") for x in (470, 780, 1088)]
        for needs_home in (False, True):
            with self.subTest(needs_home=needs_home):
                # Opening the dungeon either returned home or left the computer menu visible.
                recovery = [dict(route[-1], expect="home")] if needs_home else []
                run, io = self.play("dungeon_once,scan_missions", [
                    *route, *recovery, step("home", "missions"), step("missions", "home", done), step("home")
                ], code=3)
                failed = run.results["dungeon_once"]
                self.assertEqual(failed.state, "blocked")
                self.assertIn("未能连续确认目标页面", failed.message)
                self.assertIn(failed.message, run.reason)
                self.assertIn("已核实 1，受阻 1", self.events[-1]["message"])
                self.assertEqual(run.results["scan_missions"].state, "succeeded")
                self.assertEqual(io.actions, ["solo", "computer", "dungeon"]
                                 + (["home"] if needs_home else []) + ["missions", "home"])

    def test_dungeon_step_failure_continues_after_return_without_reporting_success(self):
        done = [word(x, 325, "完成") for x in (470, 780, 1088)]
        with patch("daily.tasks.play_one", side_effect=SolutionError("地城准备失败")) as play:
            run, io = self.play("dungeon_once,scan_missions", [
                step("shop", "home"), step("home", "missions"), step("missions", "home", done), step("home")
            ], code=1)
        play.assert_called_once()
        self.assertEqual(run.results["dungeon_once"].state, "failed")
        self.assertEqual(run.reason, "地城准备失败")
        self.assertIn("已核实 1，失败 1 · 地城准备失败", self.events[-1]["message"])
        self.assertEqual(run.results["scan_missions"].state, "succeeded")
        self.assertEqual(io.actions, ["home", "missions", "home"])

    def test_hd_dungeon_timeout_keeps_the_failed_step_when_home_is_unknown(self):
        self.use_store(Platform.WINDOWS)
        route = dungeon_route()
        for count, action, target in (
            (2, "电脑对战", "电脑对战"),
            (3, "地城试炼", "关卡列表"),
            (4, "关卡 1", "挑战"),
            (5, "挑战", "选择牌组或确认牌组"),
            (6, "牌组封面", "选择牌组"),
            (7, "选择牌组", "确认牌组"),
        ):
            with self.subTest(after=action):
                run, io = self.play("dungeon_once,scan_missions", [
                    *route[:count], dict(ocr=[], nav_lit=False)
                ], code=3)
                original = run.results["dungeon_once"]
                self.assertEqual(original.reason, "item_blocked")
                self.assertIn(action, original.message)
                self.assertIn(target, original.message)
                self.assertNotIn("返回主页失败", original.message)
                self.assertTrue(run.reason.startswith(original.message), run.reason)
                self.assertIn("返回主页失败", run.reason)
                self.assertIn("未能连续确认当前页面", run.reason)
                final = self.events[-1]
                self.assertEqual(final["items"]["dungeon_once"]["message"], original.message)
                self.assertEqual(final["reason"], run.reason)
                self.assertIn(run.reason, final["message"])
                self.assertEqual(run.results["scan_missions"].state, "skipped")
                self.assertFalse(run.retryable)
                self.assertEqual(io.actions, [s["expect"] for s in route[:count]])

    def test_dungeon_failure_preserves_both_errors_after_home_tap(self):
        with patch("daily.tasks.play_one", side_effect=SolutionError("地城准备失败")):
            run, io = self.play("dungeon_once,scan_missions", [
                step("shop", "home"), step("shop")
            ], code=3)
        self.assertEqual(io.actions, ["home"])
        self.assertEqual(run.results["dungeon_once"].state, "failed")
        self.assertEqual(run.results["dungeon_once"].message, "地城准备失败")
        self.assertTrue(run.reason.startswith("地城准备失败"), run.reason)
        self.assertIn("返回主页失败", run.reason)
        self.assertIn("游戏主页", run.reason)
        self.assertIn("商店", run.reason)
        self.assertEqual(run.results["scan_missions"].state, "skipped")

    def test_missing_challenge_button_does_not_report_a_tap(self):
        route = dungeon_route()[:5]
        route[-1]["ocr"] = [w for w in route[-1]["ocr"] if w[2] != "挑战"]
        run, io = self.play("dungeon_once,scan_missions", route, code=3)
        self.assertEqual(io.actions, ["solo", "computer", "dungeon", "dungeon_first"])
        self.assertIn("「挑战」按钮，未点击", run.results["dungeon_once"].message)
        self.assertNotIn("点击「挑战」后", run.reason)
        self.assertIn("返回主页失败", run.reason)
        self.assertIn("地城挑战详情", run.reason)

    def test_dungeon_format_timeout_names_both_formats_without_the_deck_name(self):
        grid = deck_grid("指定系列1", word(274, 358, "私人牌组"), action="switch_deck_format")
        run, io = self.play("dungeon_once", [*dungeon_route()[:5], grid, grid], code=3)
        self.assertEqual(io.actions[-1], "switch_deck_format")
        self.assertIn("无限制牌组列表", run.reason)
        self.assertIn("阶位牌组列表", run.reason)
        self.assertNotIn("私人牌组", run.reason)
        self.assertNotIn("返回主页失败", run.reason)

    def test_cancelling_during_recovery_keeps_the_item_without_reporting_a_home_error(self):
        run, io = self.play("dungeon_once,scan_missions", [*dungeon_route()[:3], step("shop", "home")],
                            stop=lambda: any(e["event"] == "window_state" for e in self.events), code=130)
        self.assertEqual(io.actions, ["solo", "computer", "dungeon"])
        self.assertEqual(run.state, "cancelled")
        self.assertIn("关卡列表", run.results["dungeon_once"].message)
        self.assertNotIn("返回主页失败", self.events[-1]["message"])

    def test_final_home_failure_does_not_hide_a_previously_recovered_task(self):
        done = [word(x, 325, "完成") for x in (470, 780, 1088)]
        run, io = self.play("dungeon_once,scan_missions", [
            *dungeon_route()[:3], step("home", "missions"), step("missions", "home", done),
            dict(ocr=[], nav_lit=False)
        ], code=3)
        self.assertEqual(io.actions, ["solo", "computer", "dungeon", "missions", "home"])
        self.assertEqual(run.results["scan_missions"].state, "succeeded")
        self.assertTrue(run.reason.startswith(run.results["dungeon_once"].message), run.reason)
        self.assertIn("返回主页失败", run.reason)
        self.assertIn("游戏主页", run.reason)

    def test_disconnect_after_failed_item_does_not_retry_the_queue(self):
        with (patch("daily.tasks.play_one", side_effect=SolutionError("地城准备失败")) as play,
              patch.object(DailyTasks, "_observe_missions", side_effect=Transient("截图中断"))):
            run, io = self.play("dungeon_once,scan_missions,daily_free_pack", [step("home")], code=3)
        play.assert_called_once()
        self.assertFalse(run.retryable)
        self.assertEqual(run.reason, "截图中断")
        self.assertEqual(run.results["dungeon_once"].state, "failed")
        self.assertEqual(run.results["scan_missions"].state, "blocked")
        self.assertEqual(run.results["daily_free_pack"].state, "skipped")
        self.assertEqual(io.actions, [])

    def test_battle_step_failure_cannot_continue_with_a_pending_match_or_stop(self):
        def fail(nav, mode, before_start, **kwargs):
            before_start()
            self.stop = stopping
            raise SolutionError("战斗中断")

        for stopping, code in ((False, 1), (True, 130)):
            with self.subTest(stopping=stopping), patch("daily.tasks.play_one", fail):
                run, io = self.play("dungeon_once,scan_missions", [step("home", "missions")], code=code)
                self.assertEqual(run.results["dungeon_once"].state, "cancelled" if stopping else "failed")
                self.assertEqual(run.results["scan_missions"].state, "skipped")
                self.assertEqual(io.actions, [])

    def test_dungeon_failure_cannot_continue_from_unknown_page_or_login_prompt(self):
        for page in (step("home", lit=False), step("home", extra=[word(640, 320, "其他设备登录")])):
            with self.subTest(lit=page["nav_lit"]):
                run, io = self.play("dungeon_once,scan_missions", [*dungeon_route()[:3], page], code=3)
                self.assertEqual(io.actions, ["solo", "computer", "dungeon"])
                self.assertEqual(run.results["scan_missions"].state, "skipped")

    def test_pending_pack_prevents_recovery_even_with_a_known_route_home(self):
        run, io = self.simulate("daily_free_pack,scan_missions", [
            step("packs", "free_pack", [word(1140, 547, "每日免费1包")]), step("shop", "home")
        ], code=3)
        self.assertEqual(io.actions, ["free_pack"])
        self.assertEqual(run.results["scan_missions"].state, "skipped")

    def test_stop_before_next_item_prevents_all_followup_inputs(self):
        def stopped():
            return any(e["event"] == "item_finished" for e in self.events)
        done = [word(x, 325, "完成") for x in (470, 780, 1088)]
        for first, steps, actions in (
                ("scan_missions", [step("home", "missions"), step("missions", extra=done)], ["missions"]),
                ("dungeon_once", [*dungeon_route()[:3], step("home", "shop")], ["solo", "computer", "dungeon"])):
            with self.subTest(first=first):
                self.events.clear()
                run, io = self.play(f"{first},daily_free_pack", steps, stop=stopped, code=130)
                self.assertEqual(io.actions, actions)
                self.assertEqual(run.results["daily_free_pack"].state, "skipped")
                self.assertEqual(sum(e["event"] == "run_finished" for e in self.events), 1)

    def test_live_uncalibrated_actions_cannot_click_or_reserve(self):
        plan = self.catalog.resolve("quick")
        backend = MagicMock()
        io = LiveScreen(backend, self.reader)
        backend.is_stopping.return_value = False
        replay = Replay(self.reader, [step("packs", extra=[word(1130, 547, "每日免费1包")])])
        with closing(Journal(self.folder, plan, "test")) as journal, \
                patch.object(io, "read", side_effect=replay.read), patch.object(io, "wait"):
            nav = Navigator(io, self.reader, journal, plan, lambda: False)
            screen = nav.observe()
            with self.assertRaises(Blocked):
                nav.input(screen, "free_pack", screen.button, "free_pack")
            self.assertEqual(journal.operations(), {})
            backend.tap.assert_not_called()

    def test_lock_interruption_run_scope_and_day_guards(self):
        plan = self.catalog.resolve("scan")
        with device_lock(self.folder, "one"):
            with self.assertRaises(Blocked), device_lock(self.folder, "one"):
                self.fail()
            with device_lock(self.folder, "two"):
                pass
        with closing(Journal(self.folder, plan, "one")) as interrupted:
            prior = interrupted.run_id
        with closing(Journal(self.folder, plan, "one")) as fresh:
            fresh.recover_interrupted()
            self.assertEqual(fresh.db.execute("SELECT state FROM runs WHERE id=?", (prior,)).fetchone(),
                             ("interrupted",))
            with patch("routine.journal.game_day", return_value="2099-01-01"), self.assertRaises(Blocked):
                fresh.reserve("login", 1)
            self.assertEqual(fresh.operations(), {})

    def test_scoped_display_rejects_other_apps_and_ambiguous_selection(self):
        activities = ("Display #0 (activities\n topResumedActivity=ActivityRecord{other/Activity}\n"
                      "Display #18 (activities\n topResumedActivity=ActivityRecord{u0 com.netease.yzs/Main}")
        displays = 'mOverrideDisplayInfo=DisplayInfo{displayId 18", uniqueId "local:1234"}'
        self.assertEqual(locate_display(activities, displays), (18, "1234"))
        self.assertIsNone(locate_display("Display #0 (activities", ""))
        for invalid in [activities.replace("com.netease.yzs", "other"),
                        activities.replace("other", "com.netease.yzs")]:
            with self.assertRaises(Blocked):
                locate_display(invalid, displays)

    def test_daily_host_one_submission_and_no_execute_screenshot_only(self):
        for execute in (False, True):
            args = ["runner", "--task", "daily", "--preset", "quick"] + (["--execute"] if execute else [])
            with patch.object(sys, "argv", args), patch("run_android.configure_utf8_stdio"), \
                    patch("run_android.data_directory", return_value=self.folder), \
                    patch("run_android.Toolkit.init_option"), patch("run_android.choose_device"), \
                    patch("run_android.connect_daily_controller") as connect, \
                    patch("run_android.save_screenshot", return_value=(1280, 720)), \
                    patch("run_android.create_tasker") as create:
                # Successful Maa job without a business callback cannot report success.
                self.assertEqual(run_android.main(), 1 if execute else 0)
                connect.assert_called_once()
                self.assertEqual(create.call_count, int(execute))
                self.assertEqual(create.return_value.post_task.call_count, int(execute))

    def test_mission_families_and_change_exclusions(self):
        for title in ("使用20次随从", "使用30次随从", "使用10次法术", "使用15次法术", "抽取30张卡牌",
                      "进化或超进化6次", "进化或超进化10次", "在对战中胜利2次", "对战累计胜利4次"):
            with self.subTest(title=title):
                io = Replay(self.reader, [step("missions", extra=card(471, title, "0/10"))])
                mission = io.read().missions[0]
                self.assertEqual(candidates(mission), ("dungeon",))
                self.assertFalse(forced_random(mission))
        for title in ("进行1次自由对战", "随机对战或练习中胜利1次", "除随机对战以外进行对战",
                      "进行随机对战（消耗钻石）", "购买1个卡包", "随机对战或地城试炼胜利1次"):
            with self.subTest(title=title):
                io = Replay(self.reader, [step("missions", extra=card(471, title, "0/1"))])
                mission = io.read().missions[0]
                self.assertFalse(candidates(mission))
                self.assertFalse(forced_random(mission))

    def test_partial_ocr_never_discards_change_conditions_or_costs(self):
        for extra in (word(471, 229, "或通关地城试炼", 0.82), word(471, 251, "或通关地城试炼"),
                      word(471, 510, "消耗钻石", 0.8), word(471, 385, "支付100金币")):
            with self.subTest(extra=extra):
                cards = card(471, "进行1次随机对战", "0/1") + [extra, word(779, 315, "完成"), word(1088, 315, "完成")]
                screen = Replay(self.reader, [step("missions", extra=cards)]).read()
                self.assertFalse(forced_random(screen.missions[0]))
                self.assertIsNone(choose_refresh(screen.missions, "random_only"))

    def test_real_card_layout_no_random_rechecks_even_without_a_win_and_stops_on_zero(self):
        def observed(a, b):
            return (card(471, "使用20次随从", f"{a}/20", 0.95)
                    + card(779, "使用10次法术", "0/10", 0.95)
                    + card(1087, "进化或超进化10次", f"{b}/10", 0.89))
        before, after = observed(0, 0), observed(2, 1)
        run, io = self.simulate("advance_solo_missions", [
            battle(before, "settled"), battle(after, "victory"), step("missions", "home", after), step("home")
        ], code=2)
        self.assertEqual(io.actions, ["play_dungeon", "play_dungeon", "home"])
        self.assertEqual([len(m["progressed"]) for m in run.matches], [2, 0])
        self.assertEqual(run.matches[0]["focus"], {"followers": 20, "spells": 10, "evolutions": 10})
        self.assertEqual(run.matches[1]["focus"], {"followers": 18, "spells": 10, "evolutions": 9})
        self.assertEqual([d["after"] for d in run.matches[0]["progress"]], [2, 0, 1])
        self.assertEqual([d["before"] for d in run.matches[1]["progress"]], [2, 0, 1])
        self.assertGreaterEqual(run.matches[0]["duration_seconds"], 0)
        self.assertEqual(run.results["advance_solo_missions"].reason, "no_progress")

    def test_only_random_is_changed_once_in_one_run_even_if_reordered(self):
        self.use_store()
        done = [word(1088, 325, "完成")]
        first = card(471, "在随机对战中胜利2次", "0/2") + card(779, "使用10次法术", "9/10") + done
        new = card(779, "进行1次随机对战", "0/1")
        second = card(471, "使用10次法术", "9/10") + new + done
        final = card(471, "使用10次法术", "10/10") + new + done
        run, io = self.simulate("advance_solo_missions", [
            dict(step("missions", "change_random", first), point=[471, 531]), battle(second),
            step("missions", "home", final), step("home")
        ])
        self.assertEqual(io.actions, ["change_random", "play_dungeon", "home"])
        self.assertEqual(run.matches[0]["outcome"], "defeat")
        self.assertEqual(len(run.matches[0]["progressed"]), 1)
        final = [w for w in final if w[2] != "变更"]
        _, again = self.play("advance_solo_missions", [step("missions", "home", final), step("home")])
        self.assertEqual(again.actions, ["home"])

    def test_completion_erasing_the_title_still_allows_remaining_tasks(self):
        done = [word(1088, 325, "完成")]
        first = card(471, "使用20次随从", "19/20") + card(779, "使用10次法术", "9/10") + done
        second = card(471, "使用10次法术", "9/10") + [word(779, 325, "完成")] + done
        final = [word(471, 325, "完成"), word(779, 325, "完成")] + done
        run, io = self.simulate("advance_solo_missions", [
            battle(first), battle(second), step("missions", "home", final), step("home")
        ])
        self.assertEqual(io.actions, ["play_dungeon", "play_dungeon", "home"])
        self.assertEqual(run.missions["complete"], 3)
        self.assertEqual(run.matches[0]["progress"][0]["after"], 20)
        self.assertEqual(run.matches[1]["focus"], {"spells": 1})

    def test_free_change_to_nonrandom_routes_to_dungeon(self):
        done = [word(471, 325, "完成"), word(1087, 325, "完成")]
        screen = done + card(779, "在随机对战中胜利1次", "0/1")
        _, io = self.simulate("advance_solo_missions", [
            step("missions", "change_random", screen),
            step("home", "confirm_free_change", [word(650, 130, "变更任务"), word(760, 545, "免费变更")], lit=False),
            battle(done + card(779, "抽取30张卡牌", "0/30")),
            step("missions", "home", done + card(779, "抽取30张卡牌", "30/30")), step("home")
        ])
        self.assertEqual(io.actions, ["change_random", "confirm_free_change", "play_dungeon", "home"])

    def test_paid_change_or_unresolved_match_is_never_retried(self):
        for danger in ("扣除100卢比", "支付金币", "收取费用", "变更券", "兑换", "免费变更"):
            dialog = step("home", extra=[word(650, 130, "变更任务"), word(760, 545, "免费变更"),
                                         word(553, 545, danger)], lit=False)
            self.assertEqual(Replay(self.reader, [dialog]).read().page, "blocked")
        screen = [word(471, 325, "完成"), word(779, 325, "完成")] + card(1087, "进行随机对战", "0/1")
        _, io = self.play("advance_solo_missions", [
            step("missions", "change_random", screen),
            step("home", extra=[word(650, 130, "变更任务"), word(620, 330, "消耗钻石"),
                                word(760, 545, "免费变更")], lit=False)
        ], code=3)
        self.assertEqual(io.actions, ["change_random"])
        _, io = self.play("advance_solo_missions", [step("missions", extra=screen)], code=3)
        self.assertEqual(io.actions, [])

    def test_match_limit_and_interruption_only_affect_the_current_run(self):
        self.use_store()
        def observed(i):
            return card(471, "使用10次法术", f"{i}/10") + [word(779, 325, "完成"), word(1087, 325, "完成")]
        run, io = self.simulate("advance_solo_missions", [
            *(battle(observed(i)) for i in range(3)), step("missions", "home", observed(3)), step("home")
        ], code=2)
        self.assertEqual(run.results["advance_solo_missions"].reason, "match_limit")
        self.assertEqual(io.actions.count("play_dungeon"), 3)
        self.simulate("advance_solo_missions", [
            battle(observed(3), "unknown"), step("missions", extra=observed(3))
        ], code=3)
        _, io = self.simulate("advance_solo_missions", [
            battle(observed(3)), step("missions", "home", observed(10)), step("home")])
        self.assertEqual(io.actions, ["play_dungeon", "home"])

    def test_unchanged_refresh_is_not_reported_as_success_and_can_continue_solo(self):
        self.use_store()
        other = card(471, "进行1次随机对战", "0/1") + [word(1088, 325, "完成")]
        old = other + card(779, "使用法术10次", "9/10")
        done = other + [word(779, 325, "完成")]
        run, io = self.simulate("advance_solo_missions", [
            step("missions", "change_random", old), battle(old), step("missions", "home", done), step("home")
        ], code=2)
        self.assertEqual(io.actions, ["change_random", "play_dungeon", "home"])
        self.assertEqual(run.results["advance_solo_missions"].reason, "refresh_unconfirmed")
        no_change = [w for w in done if w[2] != "变更"]
        _, again = self.play("advance_solo_missions", [step("missions", "home", no_change), step("home")])
        self.assertEqual(again.actions, ["home"])

    def test_refresh_after_interruption_relies_on_current_change_button(self):
        self.use_store(Platform.EPIC)
        old = card(471, "进行1次随机对战", "0/1") + card(779, "进行阶位对战", "0/1") + [word(1088, 325, "完成")]
        _, io = self.play("advance_solo_missions", [
            step("missions", "change_random", old), step("home", lit=False)
        ], code=3)
        self.assertEqual(io.actions, ["change_random"])
        no_change = [w for w in old if w[2] != "变更"]
        _, io = self.play("advance_solo_missions", [step("missions", "home", no_change), step("home")])
        self.assertEqual(io.actions, ["home"])
        _, io = self.play("advance_solo_missions", [
            step("missions", "change_random", old), step("home", lit=False)
        ], code=3)
        self.assertEqual(io.actions, ["change_random"])

    def test_remaining_budget_stops_before_next_match(self):
        done = [word(779, 325, "完成"), word(1087, 325, "完成")]
        with patch.object(Navigator, "remaining_seconds", 0):
            run, io = self.simulate("advance_solo_missions", [
                battle(card(471, "使用10次法术", "0/10") + done),
                step("missions", "home", card(471, "使用10次法术", "2/10") + done), step("home")
            ], code=2)
        self.assertEqual(run.results["advance_solo_missions"].reason, "match_time_limit")
        self.assertEqual(io.actions, ["play_dungeon", "home"])

    def test_new_run_will_not_close_a_previous_key_receipt(self):
        self.use_store()
        receipt = [word(640, 120, "获得奖励"), word(640, 307, "宝箱钥匙1把"), word(640, 556, "好的")]
        _, io = self.play("park_key", [park_card("park_key", "领取"), step("home", lit=False)], code=3)
        self.assertEqual(io.actions, ["park_key"])
        _, io = self.play("park_key", [step("home", extra=receipt, lit=False)], code=3)
        self.assertEqual(io.actions, [])

    def test_full_screen_park_key_receipt_requires_park_source_and_pending_claim(self):
        labels = [word(120, 32, "任务"), word(102, 137, "乐园任务"), word(450, 140, "宾果任务"),
                  word(640, 82, "领取结果"), word(640, 145, "已领取以下奖励。"),
                  word(605, 675, "60"), word(640, 468, "宝箱钥匙"), word(640, 651, "点击")]
        receipt = dict(ocr=labels, nav_lit=False,
                       expect="close_key_receipt", point=(640, 651))
        self.assertEqual(Replay(self.reader, [receipt]).read().page, "park_receipt")
        for sample in (labels[2:], labels[:-2] + [labels[-1]], labels[:-1], labels + [labels[-1]],
                       labels[:4] + labels[5:], labels[:3] + labels[4:],
                       labels[:-2] + [word(1110, 300, "宝箱钥匙"), labels[-1]],
                       labels + [word(610, 430, "开启宝箱")], labels + [word(680, 510, "消耗")]):
            with self.subTest(sample=sample):
                self.assertIsNone(Replay(self.reader, [dict(receipt, ocr=sample)]).read().button)
        self.use_store()
        _, io = self.play("park_key", [receipt], code=3)
        self.assertEqual(io.actions, [])
        _, io = self.play("park_key", [park_card("park_key", "领取"), step("home", lit=False)], code=3)
        self.assertEqual(io.actions, ["park_key"])
        _, io = self.play("park_key", [park_card("park_key", "领取"), receipt, park_card("leave_park_tasks"),
                                       lobby("home"), step("home")])
        self.assertEqual(io.actions, ["park_key", "close_key_receipt", "leave_park_tasks", "home"])

    def test_login_only_checks_the_link_without_opening_or_recording_a_pack(self):
        self.use_store()
        link = step("login", "visit_pack", [word(631, 220, "获取今天的免费卡包吧！"),
                                             word(640, 548, "立刻前往")], lit=False)
        offer = step("packs", "home", [word(655, 543, "登录奖励"), word(655, 572, "免费购买")])
        run, io = self.play("login_rewards", [link, offer, step("home")])
        self.assertEqual(io.actions, ["visit_pack", "home"])
        self.assertEqual(run.results["login_rewards"].reason, "login_pack_link")
        direct, io = self.play("login_rewards", [offer, step("home")])
        self.assertEqual(direct.results["login_rewards"].reason, "login_pack_link")
        self.assertEqual(io.actions, ["home"])
        again, io = self.play("login_rewards", [step("home")], code=2)
        self.assertEqual(again.results["login_rewards"].reason, "login_unknown")
        self.assertEqual(io.actions, [])

    def test_used_free_pack_does_not_prove_a_login_reward(self):
        run, io = self.play("login_rewards,daily_free_pack", [
            step("home", "shop"), step("shop", "packs"),
            step("packs", "home", [word(1130, 547, "今日免费次数已用完")]), step("home")
        ], code=2)
        self.assertEqual(io.actions, ["shop", "packs", "home"])
        self.assertEqual(run.results["login_rewards"].reason, "login_unknown")
        self.assertEqual(run.results["daily_free_pack"].reason, "pack_used")

    def test_login_from_home_needs_a_verified_pack_before_updating_both_results(self):
        self.use_store()
        selection = "login_rewards,daily_free_pack"
        start = [step("home", "shop"), step("shop", "packs")]
        end = [step("packs", "home", [word(721, 546, "用卡包券购买"), word(938, 546, "购买")]), step("home")]
        run, io = self.play(selection, [*start, *end], code=2)
        self.assertEqual(io.actions, ["shop", "packs", "home"])
        self.assertEqual(run.results["login_rewards"].reason, "login_unknown")
        self.assertEqual(run.results["daily_free_pack"].reason, "paid_offer")

        run, io = self.play(selection, [
            *start,
            step("packs", "login_pack_offer", [word(655, 543, "登录奖励"), word(655, 572, "免费购买")]),
            step("packs", "open_login_pack", [word(638, 148, "购买卡包"), word(633, 255, "可以免费购买1包星光冰雪节卡包。"),
                                               word(640, 557, "免费购买")], lit=False),
            step("home", "close_login_pack", [word(640, 70, "获得卡牌"), word(637, 635, "好的")], lit=False),
            *end,
        ])
        self.assertEqual(io.actions.count("open_login_pack"), 1)
        self.assertEqual(run.results["login_rewards"].reason, "login_pack_verified")
        self.assertEqual(self.events[-1]["items"]["login_rewards"]["state"], "succeeded")
        again, io = self.play(selection, [
            step("home", "shop"), step("shop", "packs"),
            step("packs", "home", [word(1130, 547, "今日已免费开启")]), step("home"),
        ], code=2)
        self.assertEqual(again.results["login_rewards"].reason, "login_unknown")
        self.assertEqual(again.results["daily_free_pack"].reason, "pack_used")
        self.assertNotIn("open_login_pack", io.actions)

    def test_login_pack_never_uses_ambiguous_controls(self):
        link = [word(631, 220, "获取今天的免费卡包吧！"), word(640, 548, "立刻前往")]
        offer = [word(655, 543, "登录奖励"), word(655, 572, "免费购买")]
        confirm = [word(638, 148, "购买卡包"), word(633, 255, "可以免费购买1包星光冰雪节卡包。"),
                   word(640, 557, "免费购买")]
        cards = [word(640, 70, "获得卡牌"), word(637, 635, "好的")]
        for frame in (step("login", extra=link + [word(480, 548, "取消")], lit=False),
                      step("packs", extra=offer + [word(640, 300, "支付金币")]),
                      step("packs", extra=[offer[0], word(985, 572, "免费购买")]),
                      step("packs", extra=confirm + [word(480, 557, "取消")], lit=False),
                      step("packs", extra=[*confirm[:-1], word(835, 557, "免费购买")], lit=False),
                      step("packs", extra=[word(1140, 547, "每日免费1包"), word(640, 315, "支付金币")]),
                      step("home", extra=cards + [word(475, 550, "确认")], lit=False),
                      step("home", extra=cards + [word(475, 635, "取消")], lit=False),
                      step("home", extra=cards[:-1], lit=False)):
            with self.subTest(frame=frame):
                observed = Replay(self.reader, [frame]).read()
                self.assertIsNone(observed.button)
                self.assertNotIn(observed.page, {"login", "login_pack_confirm", "login_pack_result"})

    def test_partial_login_pack_offer_does_not_confirm_a_purchase(self):
        self.use_store()
        for extra in ([word(655, 572, "免费购买")], [word(655, 572, "购买")],
                      [word(938, 546, "购买", 0.8)], [word(938, 546, "购买"), word(655, 572, "免费", 0.6)],
                      [word(655, 572, "免费购买"), word(938, 546, "今日免费已用")]):
            page = Replay(self.reader, [step("packs", extra=extra)]).read()
            self.assertNotIn(page.status, {"used", "regular_purchase"})
        run, io = self.play("daily_free_pack", [
            step("packs", "login_pack_offer", [word(655, 543, "登录奖励"), word(655, 572, "免费购买")]),
            step("packs", "open_login_pack", [word(638, 148, "购买卡包"), word(633, 255, "可以免费购买1包星光冰雪节卡包。"),
                                               word(640, 557, "免费购买")], lit=False),
            step("home", "close_login_pack", [word(640, 70, "获得卡牌"), word(637, 635, "好的")], lit=False),
            step("packs", extra=[word(655, 572, "免费购买")])
        ], code=3)
        self.assertEqual(io.actions.count("open_login_pack"), 1)
        self.assertEqual(run.state, "blocked")

    def test_login_pack_fade_and_three_purchase_options_after_receipt(self):
        fade = step("home", extra=[word(640, 70, "获得卡牌"), word(637, 635, "好的"),
                                   word(753, 548, "卡包券购买"), word(995, 575, "500")], lit=False)
        scene = Replay(self.reader, [fade]).read()
        self.assertEqual((scene.page, scene.button), ("unknown", None))
        options = [word(721, 546, "用卡包券购买"), word(938, 546, "购买"), word(1156, 546, "1天1次"),
                   word(654, 576, "消费"), word(871, 576, "消费"), word(994, 576, "500"),
                   word(1100, 576, "限购1包"), word(1219, 576, "50"), word(783, 575, "图", 0.35)]

        def read(labels):
            return Replay(self.reader, [step("packs", extra=labels)]).read()

        page = read(options)
        self.assertEqual((page.page, page.status, page.button), ("packs", "regular_purchase", None))
        transition = Replay(self.reader, [step("packs", extra=options, lit=False)]).read()
        self.assertEqual((transition.page, transition.button), ("unknown", None))
        for extra in ("确认购买", "消费", "支付", "取消"):
            dialog = step("packs", extra=[*options, word(640, 300, extra)], lit=False)
            self.assertEqual(Replay(self.reader, [dialog]).read().page, "blocked")
        for sample in (options[1:], options[2:], options[:1] + options[2:], options + [options[0]],
                       options[:2] + options[3:], options + [word(781, 576, "免", 0.25)],
                       options + [word(652, 568, "免费购买", 0.25)], options + [word(675, 543, "登录奖励")],
                       [word(721, 546, "用卡包券购买", 0.8), *options[1:]],
                       [word(920, 546, "用卡包券购买"), *options[1:]]):
            self.assertNotIn(read(sample).status, {"used", "regular_purchase"})

    def test_new_run_leaves_interrupted_login_pack_receipt_untouched(self):
        self.use_store()
        offer = [word(655, 543, "登录奖励"), word(655, 572, "免费购买")]
        confirm = [word(638, 148, "购买卡包"), word(633, 255, "可以免费购买1包星光冰雪节卡包。"),
                   word(640, 557, "免费购买")]
        _, io = self.play("daily_free_pack", [
            step("packs", "login_pack_offer", offer), step("packs", "open_login_pack", confirm, lit=False),
            step("home", lit=False)
        ], code=3)
        self.assertEqual(io.actions, ["login_pack_offer", "open_login_pack"])
        _, again = self.play("login_rewards,daily_free_pack", [
            step("home", extra=[word(640, 70, "获得卡牌"), word(637, 635, "好的")], lit=False)
        ], code=3)
        self.assertEqual(again.actions, [])

    def test_new_run_does_not_skip_an_interrupted_pack_animation(self):
        self.use_store()
        prompt = dict(nav_lit=False, ocr=[word(639, 652, "点击")],
                      expect="skip_pack_animation")
        animation = dict(prompt, cues=["pack_skip"])
        _, io = self.play("daily_free_pack", [animation], code=3)
        self.assertEqual(io.actions, [])
        offer = [word(655, 543, "登录奖励"), word(655, 572, "免费购买")]
        confirm = [word(638, 148, "购买卡包"), word(633, 255, "可以免费购买1包星光冰雪节卡包。"),
                   word(640, 557, "免费购买")]
        _, io = self.play("daily_free_pack", [
            step("packs", "login_pack_offer", offer), step("packs", "open_login_pack", confirm, lit=False),
            step("home", lit=False)
        ], code=3)
        self.assertEqual(io.actions, ["login_pack_offer", "open_login_pack"])
        _, io = self.play("daily_free_pack", [prompt], code=3)
        self.assertEqual(io.actions, [])
        _, io = self.play("login_rewards,daily_free_pack", [animation], code=3)
        self.assertEqual(io.actions, [])

    def test_waits_for_lobby_loading_without_tapping(self):
        plan = self.catalog.queue({"tasks": ["park_key"]})
        io = Replay(self.reader, [lobby("park_tasks")])
        page = io.read()
        frames = [replace(page, frame=i, status="loading" if i < 7 else "ready") for i in range(1, 9)]
        with closing(Journal(self.folder, plan, "test")) as journal, patch.object(io, "read", side_effect=frames):
            nav = Navigator(io, self.reader, journal, plan, lambda: False)
            self.assertEqual(nav.observe({"park_lobby"}, extra_reads=8).frame, 8)
            self.assertEqual(io.actions, [])

    def test_login_pack_requires_both_free_labels_and_result_then_never_repeats(self):
        plan = self.catalog.resolve("solo")
        offer = [word(655, 543, "登录奖励"), word(655, 572, "免费购买")]
        confirm = [word(638, 148, "购买卡包"), word(633, 255, "可以免费购买1包星光冰雪节卡包。"),
                   word(640, 557, "免费购买")]
        steps = [
            step("login", "visit_pack", [word(631, 220, "获取今天的免费卡包吧！"), word(640, 548, "立刻前往")], lit=False),
            step("packs", "login_pack_offer", offer),
            step("packs", "open_login_pack", confirm, lit=False),
            dict(nav_lit=False, ocr=[word(639, 652, "点击")], expect="skip_pack_animation"),
            step("home", "close_login_pack", [word(640, 70, "获得卡牌"), word(637, 635, "好的")], lit=False),
            step("packs", extra=[word(721, 546, "用卡包券购买"), word(938, 546, "购买")])
        ]
        io = Replay(self.reader, steps)
        with closing(Journal(self.folder, plan, "test")) as journal:
            run = RoutineRunner(plan, journal, lambda: False, replay=True)
            tasks = DailyTasks(run, Navigator(io, self.reader, journal, plan, run.stopped))
            self.assertEqual(tasks.login_rewards().reason, "login_pack_link")
            self.assertEqual(tasks.daily_free_pack().reason, "login_pack_verified")
            self.assertEqual(tasks.daily_free_pack().reason, "already_opened")
            self.assertEqual(io.actions.count("open_login_pack"), 1)
        for added in ("消耗钻石", "用卡包券购买", "支付金币"):
            bad = step("packs", extra=confirm + [word(640, 300, added)], lit=False)
            self.assertNotEqual(Replay(self.reader, [bad]).read().page, "login_pack_confirm")

    def test_solo_requires_a_unique_confirmed_computer_button_on_the_same_frame(self):
        anchors = [word(640, 680, "主界面"), word(887, 680, "商店"),
                   word(270, 680, "单人模式"), word(95, 52, "单人模式")]
        button = word(251, 490, "电脑對战", 0.86)
        verified = word(247, 490, "电脑对战", 0.99)

        def observe(labels, reread, *, lit=True, hit=True):
            backend = MagicMock()
            image = np.zeros((720, 1280, 3), dtype=np.uint8)
            if lit:
                x, y, w, h = self.reader.regions["nav_solo"]
                image[y:y+h, x:x+w] = 255
            backend.capture_frame.return_value = image
            backend.recognize.side_effect = [MagicMock(hit=matched, all_results=[OCRResult(*r) for r in rows])
                                             for rows, matched in ((labels, True), (reread, hit and bool(reread)))]
            result = LiveScreen(backend, self.reader).read()
            backend.capture_frame.assert_called_once()
            self.assertTrue(all(c.kwargs["frame"] is image for c in backend.recognize.call_args_list))
            backend.tap.assert_not_called()
            return result

        labels = anchors + [button]
        page = observe(labels, [verified])
        self.assertEqual((page.page, page.status, page.button), ("solo", "computer", (251, 490)))
        self.assertIsNone(observe(labels, [verified], hit=False).button)
        for retry in ([], [verified, verified], [word(247, 490, "电脑对战", 0.94)], [word(247, 490, "随机对战")]):
            self.assertIsNone(observe(labels, retry).button)
        for unsafe in (anchors, labels + [button], labels[1:], anchors[:-1] + [button],
                       anchors + [word(251, 490, "电脑对战", 0.83)], anchors + [word(195, 490, "电脑对战", 0.87)],
                       labels + [word(640, 305, "阶位对战")], labels + [word(640, 305, "匹配")],
                       labels + [word(640, 305, "消耗钥匙")], labels + [word(646, 310, "确认购买")]):
            self.assertIsNone(observe(unsafe, [verified]).button)
        self.assertIsNone(observe(labels, [verified], lit=False).button)

    def test_dungeon_route_only_uses_computer_then_one_confirmed_stage(self):
        blocked = dungeon_route()[:5]
        blocked[-1]["ocr"].append(word(635, 380, "消耗钥匙"))
        run, io = self.play("dungeon_once", blocked, code=3)
        self.assertNotIn("challenge_stage", io.actions)
        self.assertFalse(run.matches)

        steps = dungeon_route(select_deck=True)
        steps.append(step("home", "return_dungeon", [word(310, 88, "胜利"), word(1150, 630, "返回乐园")]))
        run, io = self.play("dungeon_once", [*steps, step("home")])
        self.assertEqual(io.actions, [s["expect"] for s in steps])
        self.assertEqual([m["outcome"] for m in run.matches], ["victory"])

    def test_steam_dungeon_rereads_the_missing_wizard_name_on_the_same_frame(self):
        reader = Reader(ROOT / "assets/resource/layouts/daily.json", platform=Platform.STEAM)
        image = np.zeros((720, 1280, 3), dtype=np.uint8)
        labels = [word(639, 70, "选择牌组 地城试炼"), word(367, 134, "我的牌组"),
                  word(910, 134, "预组牌组"), word(294, 184, "指定系列"), word(657, 185, "无限制"),
                  word(1020, 187, "基础系列"), word(638, 226, "指定系列1"), word(639, 319, "新牌组")]
        backend = MagicMock()
        backend.capture_frame.return_value = image

        def recognize(node, override=None, *, frame):
            self.assertIs(frame, image)
            if override:
                self.assertEqual(override[node], {"roi": [228, 347, 92, 22], "only_rec": True})
            rows = [word(274, 358, "巫師(2)", .994)] if override else labels
            return MagicMock(hit=True, all_results=[OCRResult(*row) for row in rows])

        backend.recognize.side_effect = recognize
        page = LiveScreen(backend, reader).read()
        self.assertEqual((page.page, page.status), ("deck_choice", "ranked"))
        self.assertEqual(page.options, (("巫师(2)", (274, 358)),))
        self.assertEqual(dict(page.deck_tabs)["unlimited"], (657, 185))
        backend.capture_frame.assert_called_once()
        backend.tap.assert_not_called()

    def test_dungeon_confirmation_requires_one_reliable_deck_name_and_decide_button(self):
        frame = dungeon_route(deck_name="")[-1]
        labels = [word(531, 336, "巫師(2)", .99)]
        for hits, extra, expected in (
            (labels, [], (766, 629)), ([], [], None), (labels * 2, [], None),
            ([word(531, 336, "巫师", .7)], [], None), ([word(531, 336, "新牌组")], [], None),
            ([word(531, 336, "所需水晶：100")], [], None), ([word(531, 336, "阶位赛")], [], None),
            ([word(531, 336, "支付100金币")], [], None),
            (labels, [word(752, 628, "决定")], None), (labels, [word(630, 430, "消耗钻石")], None),
        ):
            with self.subTest(hits=hits, extra=extra):
                backend = MagicMock()
                backend.capture_frame.return_value = np.zeros((720, 1280, 3), dtype=np.uint8)
                backend.recognize.side_effect = [
                    MagicMock(all_results=[OCRResult(*r) for r in rows]) for rows in (frame["ocr"] + extra, hits)
                ]
                page = LiveScreen(backend, self.reader).read()
                self.assertEqual(page.button, expected)
                if expected:
                    self.assertEqual(page.deck_name, "巫师(2)")
                    self.assertEqual(backend.recognize.call_args.args[1]["识别_日常页面"],
                                     {"roi": [486, 327, 92, 22], "only_rec": True})

    def test_dungeon_skips_the_red_warning_even_when_ocr_misses_the_warning_text(self):
        image = np.zeros((720, 1280, 3), dtype=np.uint8)
        image[332:344, 207:220] = (107, 88, 212)
        image[334:342, 213:215] = 220
        labels = [word(639, 70, "选择牌组地城试炼"), word(638, 226, "无限制1"), word(274, 358, "快梦"),
                  word(640, 358, "龙族"), word(1004, 319, "新牌组")]
        backend = MagicMock()
        backend.capture_frame.return_value = image
        backend.recognize.return_value.all_results = [OCRResult(*r) for r in labels]
        reader = Reader(ROOT / "assets/resource/layouts/daily.json", platform=Platform.STEAM)
        live = LiveScreen(backend, reader)
        self.assertEqual(live.read().options, (("龙族", (640, 358)),))
        image[334:342, 213:215] = 0
        self.assertEqual(live.read().options[0], ("快梦", (274, 358)))

    def test_daily_dungeon_binds_the_confirmed_deck_to_the_real_battle_policy(self):
        goals = BattleGoals(followers=2)
        for index, (series, chosen, confirmed, expected) in enumerate((
            ("无限制1", "巫師(2)", "巫师（2）", "default_midrange"),
            ("无限制1", "梦魔(2)", "梦魇(2)", "default_midrange"),
            ("无限制1", "快夢", "快梦", "aggro_nightmare"),
            ("无限制1", "快 梦", "快 梦", "default_midrange"),
            ("无限制1", "快梦(2)", "快梦(2)", "default_midrange"),
            ("指定系列1", "快梦", "快梦", "default_midrange"),
        )):
            plan = self.catalog.resolve("solo")
            if series == "指定系列1":
                plan = replace(plan, deck_format="ranked", deck_name=confirmed)
            steps = dungeon_route(deck_name=confirmed)
            steps[-2] = deck_grid(series, word(274, 358, chosen), word(639, 319, "新牌组"), point=[274, 358])
            io = Replay(self.reader, steps)
            backend = MagicMock()
            backend.is_stopping.return_value = False
            live = LiveScreen(backend, self.reader)
            with (self.subTest(confirmed=confirmed), closing(Journal(self.folder / str(index), plan, "test")) as journal,
                  patch.object(live, "read", io.read), patch.object(live, "tap", io.tap),
                  patch.object(live, "wait", io.wait), patch("runtime.dungeon_selection.emit_event"),
                  patch("runtime.battle_runner.DeckTrackingSession.publish"),
                  patch("runtime.solo.BattleRunner.run", autospec=True, return_value=BattleOutcome.UNKNOWN) as battle):
                nav = Navigator(live, self.reader, journal, plan, lambda: False)
                reserve = MagicMock(side_effect=lambda: journal.begin_match("dungeon", {}))
                started, settled = MagicMock(), MagicMock()
                play_one(nav, "dungeon", reserve, on_started=started, on_settled=settled, goals=goals)
                reserve.assert_called_once()
                started.assert_called_once()
                settled.assert_not_called()
                self.assertEqual(io.actions, [s["expect"] for s in steps])
                runner = battle.call_args.args[0]
                self.assertEqual(runner.policy.profile.id, expected)
                self.assertEqual(runner._goals, goals)
                self.assertFalse(runner.policy.options.trust_profile_deck)
                if expected == "default_midrange":
                    self.assertTrue(runner.policy.strategy.live_cost)
                    self.assertFalse(runner.policy.options.extra_cards)
                else:
                    self.assertEqual(runner.policy.options, NIGHTMARE_OPTIONS)

    def test_dungeon_grid_only_lists_available_tiles_in_display_order(self):
        def read(*tiles, cues=(), lit=False):
            frame = dict(deck_grid("无限制1", *tiles), nav_lit=lit, cues=cues)
            return Replay(self.reader, [frame]).read()

        wizard = word(274, 358, "巫师(2)")
        other = word(640, 358, "主教")
        nightmare = word(1006, 494, "梦魇")
        self.assertEqual([s for s, _ in read(other, wizard, nightmare).options], ["巫师(2)", "主教", "梦魇"])
        self.assertEqual(read(other, wizard, nightmare, word(1006, 474, "包含未持有的卡牌")).options,
                         read(wizard, other).options)
        self.assertEqual(read(other, wizard, nightmare, cues=["deck_warning_6"]).options, read(wizard, other).options)
        self.assertEqual(read(word(274, 630, "土法测试")).options, (("土法测试", (274, 630)),))
        for tiles in ([word(274, 319, "新牌组")], [wizard, word(274, 338, "卡牌不足")],
                      [wizard, word(274, 357, "精灵")], [word(274, 358, "巫师", .7)],
                      [wizard, word(640, 350, "消耗钻石")], [wizard, word(640, 450, "取消")]):
            with self.subTest(tiles=tiles):
                self.assertFalse(read(*tiles).options)
        self.assertFalse(read(wizard, lit=True).options)

    def test_dungeon_only_treats_verified_deck_labels_as_names(self):
        for name in ("水晶教", "阶位法", "水晶教(2)"):
            with self.subTest(name=name):
                grid = deck_grid("指定系列1", word(274, 358, "巫师(2)"), word(640, 494, name))
                self.assertEqual(Replay(self.reader, [grid]).read().options,
                                 (("巫师(2)", (274, 358)), (name, (640, 494))))
                dialog = Replay(self.reader, [deck_dialog(name)]).read()
                self.assertEqual((dialog.deck_name, dialog.button), (name, (766, 629)))

        for warning in ("消耗水晶", "支 付水晶", "水晶不足", "水晶×100", "阶位对战", "匹配",
                        "水晶：100", "所需水晶：100", "将扣减水晶", "阶位赛", "水晶教：100", "进入阶位法"):
            with self.subTest(warning=warning):
                grid = deck_grid("无限制1", word(274, 358, "快梦"), word(640, 358, warning))
                self.assertFalse(Replay(self.reader, [grid]).read().options)
                edge = deck_grid("无限制1", word(1006, 630, warning))
                self.assertFalse(Replay(self.reader, [edge]).read().options)
                self.assertIsNone(Replay(self.reader, [deck_dialog(warning)]).read().button)
        for warning in (word(640, 430, "水晶"), word(640, 430, "阶位"), word(610, 450, "消耗钻石"),
                        word(640, 358, "水晶教", .70)):
            for frame in (deck_grid("无限制1", word(274, 358, "阶位法"), warning),
                          deck_dialog("水晶教", extra=[warning])):
                with self.subTest(warning=warning, page=frame["expect"]):
                    page = Replay(self.reader, [frame]).read()
                    self.assertNotIn(page.page, {"deck_choice", "deck_confirm"})

    def test_dungeon_deck_priority_through_steam_cli_and_verified_switches(self):
        wizard = word(274, 358, "巫师(2)")
        fast = word(640, 358, "快梦")
        ranked = deck_grid("指定系列1", wizard, fast, action="switch_deck_format", point=[657, 185])
        unlimited = deck_grid("无限制1", wizard, fast, action="switch_deck_format", point=[294, 184])
        path = self.folder / "deck.json"
        for args, grids, selected in (
            ([], [ranked, deck_grid("无限制1", wizard, fast, point=[640, 358])], "快梦"),
            (["--deck-format", "unlimited", "--deck-name=快梦"],
             [ranked, deck_grid("无限制1", wizard, fast, point=[640, 358])], "快梦"),
            (["--deck-format", "unlimited", "--deck-name=快梦"],
             [ranked, deck_grid("无限制1", word(274, 319, "新牌组"), action="switch_deck_format", point=[294, 184]),
              deck_grid("指定系列1", wizard, point=[274, 358])], "巫师(2)"),
            (["--deck-format", "unlimited", "--deck-name=巫师（2）"],
             [deck_grid("无限制1", wizard, fast, point=[274, 358])], "巫师(2)"),
            (["--deck-format", "ranked", "--deck-name=--A 法"],
             [unlimited, deck_grid("指定系列1", wizard, word(640, 358, "--A法"), point=[640, 358])], "--A法"),
            (["--deck-format", "ranked", "--deck-name=阶位法"],
             [deck_grid("指定系列1", word(274, 358, "水晶教"), word(640, 358, "阶位法"), point=[640, 358])], "阶位法"),
            (["--deck-format", "ranked", "--deck-name=A 法"],
             [deck_grid("指定系列1", word(274, 358, "A法"), word(640, 358, "A 法"), point=[640, 358])], "A 法"),
            (["--deck-format", "ranked", "--deck-name=巫师"],
             [ranked, deck_grid("无限制1", word(274, 358, "巫师"), fast, point=[640, 358])], "快梦"),
            (["--deck-format", "ranked", "--deck-name=   "],
             [ranked, deck_grid("无限制1", wizard, fast, word(640, 338, "包含未持有的卡牌"), point=[274, 358])], "巫师(2)"),
            ([], [ranked, deck_grid("无限制1", word(274, 319, "新牌组"), action="switch_deck_format", point=[294, 184]),
                  deck_grid("指定系列1", word(640, 358, "主教"), point=[640, 358])], "主教"),
        ):
            steps = [*dungeon_route()[:5], *grids, deck_dialog(selected),
                     step("home", "return_dungeon", [word(310, 88, "胜利"), word(1150, 630, "返回乐园")]), step("home")]
            path.write_text(json.dumps({"steps": steps}), encoding="utf8")
            command = ["runner", "--platform", "steam", "--task", "daily", "--daily-tasks", "dungeon_once",
                       "--plan-only", str(path), *args]
            with self.subTest(args=args, selected=selected), patch.object(sys, "argv", command), \
                    patch("run_android.configure_utf8_stdio"):
                self.assertEqual(run_android.main(), 0, self.events[-1])

    def test_dungeon_never_guesses_format_or_reuses_a_stale_tile(self):
        fast = word(274, 358, "快梦")
        switch = deck_grid("指定系列1", fast, action="switch_deck_format", point=[657, 185])
        for grids in ([deck_grid("", fast)], [deck_grid("指定系列1", fast, word(640, 226, "无限制1"))],
                      [deck_grid("指定系列1", fast, word(655, 182, "无限制"))], [switch, switch]):
            with self.subTest(grids=grids):
                run, io = self.play("dungeon_once", [*dungeon_route()[:5], *grids], code=3)
                self.assertFalse(run.matches)
                self.assertNotIn("select_deck", io.actions)
                self.assertEqual(io.actions.count("switch_deck_format"), len(grids) - 1)

    def test_dungeon_never_starts_with_missing_or_changed_deck(self):
        for name in ("巫师(2)", "梦魇(3)", "新牌组", ""):
            with self.subTest(name=name):
                steps = dungeon_route(select_deck=True, deck_name=name)
                run, io = self.play("dungeon_once", steps, code=3)
                self.assertIn("牌组", run.reason)
                self.assertEqual(io.actions[-1], "select_deck")
                self.assertFalse(run.matches)
        empty = word(274, 319, "新牌组")
        run, io = self.play("dungeon_once", [*dungeon_route()[:5],
                            deck_grid("无限制1", empty, action="switch_deck_format", point=[294, 184]),
                            deck_grid("指定系列1", empty)], code=3)
        self.assertIn("可用牌组", run.reason)
        self.assertEqual(io.actions[-1], "switch_deck_format")
        self.assertFalse(run.matches)

    def test_shifted_android_list_requires_three_labels_and_the_lock_on_stage_two(self):
        anchors = [word(149, 50, "地城试炼"), word(269, 678, "单人模式"), word(526, 210, "第1层")]
        row = [word(153, 434, "关卡1"), word(595, 434, "关卡2"), word(1061, 434, "关卡3"),
               word(774, 392, "完成上一关卡后解锁")]

        def read(labels, lit=True):
            return Replay(self.reader, [step("home", extra=anchors + labels, lit=lit)]).read()

        self.assertEqual(read(row).button, (153, 434))
        Replay(self.reader, []).validate("dungeon_first", (153, 434))
        with self.assertRaises(Blocked):
            Replay(self.reader, []).validate("dungeon_first", (595, 434))
        self.assertIsNone(read(row, lit=False).button)
        for bad in (row[:-1], row[1:], row + [row[0]], row + [word(674, 300, "消耗钥匙")],
                    row + [word(410, 405, "通关奖励")], [word(153, 434, "关卡1", .91), *row[1:]]):
            self.assertIsNone(read(bad).button)

    def test_hd_cleared_stage_at_left_never_clicks_the_center_stage_two(self):
        reader = Reader(ROOT / "assets/resource/layouts/daily.json", platform=Platform.WINDOWS)
        anchors = [word(149, 50, "地城试炼"), word(269, 678, "单人模式"), word(418, 209, "第1层")]
        row = [word(45, 292, "完成"), word(45, 435, "关卡1", .971),
               word(480, 434, "关卡2"), word(956, 434, "关卡3")]

        def observe(labels, *, lit=True, layout=reader):
            return Replay(layout, [step("home", extra=anchors + labels, lit=lit)]).read()

        first = observe(row)
        self.assertEqual((first.page, first.status, first.button), ("dungeon", "ready", (45, 435)))
        Replay(reader, []).validate("dungeon_first", (45, 435))
        with self.assertRaises(Blocked):
            Replay(reader, []).validate("dungeon_first", (480, 434))
        with self.assertRaises(Blocked):
            Replay(self.reader, []).validate("dungeon_first", (45, 435))
        for bad in (row[:-1], row[1:], row + [row[1]], row + [word(640, 288, "消耗钥匙")],
                    row + [word(600, 345, "未解锁")], [row[0], word(45, 435, "关卡1", .89), *row[2:]]):
            self.assertIsNone(observe(bad).button)
        self.assertIsNone(observe(row, lit=False).button)
        self.assertIsNone(observe(row, layout=self.reader).button)

    def test_hd_daily_rereads_computer_label_without_a_badge(self):
        reader = Reader(ROOT / "assets/resource/layouts/daily.json", platform=Platform.WINDOWS)
        backend = MagicMock()
        backend.capture_frame.return_value = np.full((720, 1280, 3), 255, dtype=np.uint8)
        backend.recognize.side_effect = [
            MagicMock(hit=True, all_results=[OCRResult(*r) for r in items]) for items in (
                [word(95, 52, "单人模式"), word(270, 680, "单人模式"), word(639, 680, "主界面"),
                 word(886, 680, "商店"), word(251, 495, "电脑對战", .87)],
                [word(247, 495, "电脑对战")])]
        screen = LiveScreen(backend, reader).read()
        self.assertEqual((screen.page, screen.button), ("solo", (251, 495)))
        self.assertEqual(backend.recognize.call_count, 2)
        backend.capture_frame.assert_called_once()

    def test_host_keeps_partial_when_framework_signals_failure(self):
        with closing(Journal(self.folder, self.catalog.resolve("scan"), "test")) as journal:
            run = RoutineRunner(self.catalog.resolve("scan"), journal, lambda: False)
            run.state = "partial"
            self.assertEqual(run.finish(False), 2)
