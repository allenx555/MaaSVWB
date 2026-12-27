from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "agent"), str(ROOT / "tools")]

from daily.observation import Reader
from daily.tasks import HANDLERS, execute_daily
from routine.config import Catalog
from routine.journal import Blocked, Journal, device_lock, digest
from routine.runner import RoutineRunner
from runtime.game_display import locate_display
from runtime.navigation import LiveScreen, Navigator, Replay
import run_android

SAMPLE = ROOT / "tests" / "fixtures" / "daily_scan.json"


def word(x, y, text, score=1.0):
    return [[x-10, y-10, 20, 20], score, text]


def step(page, expect=None, extra=(), *, account="000000000001", lit=True):
    words = [word(80, 708, f"ID {account}"), word(640, 680, "主界面"), word(887, 680, "商店")]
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


class DailyTests(unittest.TestCase):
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

    def play(self, selection, steps, *, stop=None, code=0):
        plan = self.catalog.resolve("scan", selection)
        io = Replay(self.reader, steps)
        with closing(Journal(self.folder, plan, "test")) as journal:
            run = RoutineRunner(plan, journal, stop or (lambda: self.stop), replay=True)
            nav = Navigator(io, self.reader, journal, plan, run.stopped)
            ok = execute_daily(run, nav)
            actual = run.finish(ok)
            self.assertEqual(actual, code, self.events[-1])
            self.assertEqual(actual, run.finish(False))
            self.assertEqual(len(io.steps), 1)
            self.assertEqual(list(run.results), list(plan.tasks))
            return run, io

    def test_catalog_whitelist_version_dependencies_and_user_ids(self):
        self.assertEqual(self.catalog.resolve("scan", "claim_missions").tasks,
                         ("scan_missions", "claim_missions"))
        for invalid in ("", "tracker", "scan_missions,scan_missions", "claim_missions,scan_missions",
                        "daily_free_pack,login_rewards"):
            with self.assertRaises(ValueError):
                self.catalog.resolve("quick", invalid)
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

    def test_offline_command_never_touches_device_and_keeps_goal_and_claim_separate(self):
        with patch.object(sys, "argv", ["runner", "--task", "daily", "--plan-only", str(SAMPLE)]), \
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

    def test_unknown_dimmed_verification_and_account_changes_are_blocked(self):
        for bad in (step("home", lit=False), step("home", extra=[word(640, 313, "账号验证")]),
                    step("home", extra=[word(640, 221, "未知弹窗")]),
                    step("home", extra=[word(640, 413, "取消")]), step("home", account="")):
            _, io = self.play("scan_missions", [bad], code=3)
            self.assertEqual(io.actions, [])
        _, io = self.play("scan_missions", [
            step("home", "missions"), step("missions", account="000000000002")
        ], code=3)
        self.assertEqual(io.actions, ["missions"])

    def test_login_and_pack_evidence_and_same_day_deduplication(self):
        free = [word(1140, 547, "每日免费1包")]
        used = [word(1130, 547, "今日免费次数已用完")]
        _, io = self.play("login_rewards,daily_free_pack", [
            step("login", "login", [word(604, 305, "今日奖励"), word(640, 552, "领取")], lit=False),
            step("login", "close_login", [word(620, 306, "今日已领取"), word(640, 552, "关闭")], lit=False),
            step("home", "shop"), step("shop", "packs"), step("packs", "free_pack", free),
            step("pack_result", "close_pack_result", lit=False), step("packs", "home", used), step("home")
        ])
        self.assertEqual(io.actions.count("free_pack"), 1)
        _, again = self.play("login_rewards,daily_free_pack", [
            step("home", "shop"), step("shop", "packs"), step("packs", "home", free), step("home")
        ])
        self.assertEqual(again.actions, ["shop", "packs", "home"])

    def test_notice_login_receipt_and_pack_share_daily_eligibility(self):
        receipt = [word(600, 210, "今日登录奖励已领取"), word(635, 300, "今日免费卡包已开启"),
                   word(640, 552, "关闭")]
        run, io = self.play("login_rewards,daily_free_pack", [
            step("notice", "close_notice", lit=False),
            step("login", "close_login", receipt, lit=False),
            step("home", "shop"), step("shop", "packs"),
            step("packs", "home", [word(1140, 547, "今日免费1包")]), step("home")
        ])
        self.assertEqual(run.results["daily_free_pack"].reason, "already_opened")
        self.assertEqual(io.actions, ["close_notice", "close_login", "shop", "packs", "home"])

    def test_no_reward_click_with_moving_button_or_expired_frame(self):
        plan = self.catalog.resolve("quick")
        with closing(Journal(self.folder, plan, "one")) as journal:
            io = Replay(self.reader, [step("packs", extra=[word(1140, 547, "今日免费1包")])])
            nav = Navigator(io, self.reader, journal, plan, lambda: False)
            screen = nav.observe()
            io.steps = [step("packs", extra=[word(1100, 547, "今日免费1包")])]
            self.assertFalse(io.read().agrees_with(screen))
            with patch("runtime.navigation.time.monotonic", return_value=screen.captured + 5), self.assertRaises(Blocked):
                nav.input(screen, "free_pack", screen.button, "free_pack")
            self.assertEqual(io.actions, [])
            self.assertEqual(journal.operations(), {})

    def test_pending_operation_prevents_other_reward(self):
        with closing(Journal(self.folder, self.catalog.resolve("quick"), "one")) as journal:
            journal.bind(digest("account"))
            journal.reserve("login", 2)
            with self.assertRaises(Blocked):
                journal.reserve("free_pack", 3)
            self.assertEqual(journal.operations(), {"login": "pending"})

    def test_pending_survives_disconnect_recheck_does_not_redraw(self):
        free = [word(1140, 547, "每日免费1包")]
        self.play("daily_free_pack", [
            step("packs", "free_pack", free), step("home", lit=False)
        ], code=3)
        _, io = self.play("daily_free_pack", [step("packs", extra=free)], code=3)
        self.assertEqual(io.actions, [])
        self.play("daily_free_pack", [
            step("packs", "home", [word(1130, 547, "今日已免费开启")]), step("home")
        ])
        with closing(sqlite3.connect(self.folder / "daily.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT name,state FROM operations").fetchall(), [("free_pack", "confirmed")])

    def test_mission_verification_uses_condition_not_slot_and_ignores_pvp(self):
        other = goal(780, "进行阶位对战", "", "1/2")
        done = [word(1088, 325, "已领取")]
        run, io = self.play("claim_missions", [
            step("missions", "mission", goal(470, "使用卡牌") + other + done),
            step("missions", "home", goal(470, "进行阶位对战", "", "1/2")
                 + goal(780, "使用卡牌", "已领取") + done), step("home")
        ])
        self.assertEqual(io.actions, ["mission", "home"])
        self.assertEqual(run.missions["manual"], 1)
        self.assertEqual(run.missions["goals"][0]["mode"], "pvp")
        _, again = self.play("claim_missions", [
            step("missions", extra=goal(470, "使用卡牌") + other + done)
        ], code=3)
        self.assertEqual(again.actions, [])

    def test_duplicate_and_missing_goals_do_not_trigger_rewards(self):
        run, io = self.play("claim_missions", [
            step("missions", "home", goal(470, "使用卡牌") + goal(780, "使用卡牌")), step("home")
        ], code=2)
        self.assertEqual(io.actions, ["home"])
        self.assertEqual(run.missions["unknown"], 1)

    def test_stop_before_next_item_prevents_all_followup_inputs(self):
        def stopped():
            return any(e["event"] == "item_finished" for e in self.events)
        run, io = self.play("scan_missions,daily_free_pack", [
            step("home", "missions"), step("missions", extra=[word(x, 325, "完成") for x in [470, 780, 1088]])
        ], stop=stopped, code=130)
        self.assertEqual(io.actions, ["missions"])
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

    def test_lock_interruption_account_and_day_guards(self):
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
            fresh.bind(digest("account"))
            with patch("routine.journal.game_day", return_value="2099-01-01"), self.assertRaises(Blocked):
                fresh.reserve("login", 1)
            with self.assertRaises(Blocked):
                fresh.bind(digest("another"))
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

    def test_host_keeps_partial_when_framework_signals_failure(self):
        with closing(Journal(self.folder, self.catalog.resolve("scan"), "test")) as journal:
            run = RoutineRunner(self.catalog.resolve("scan"), journal, lambda: False)
            run.state = "partial"
            self.assertEqual(run.finish(False), 2)
