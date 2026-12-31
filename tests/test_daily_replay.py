from __future__ import annotations

from contextlib import closing
import json
import sys
from unittest.mock import Mock, patch

from test_daily import DailyReplayCase, SAMPLE, card, dungeon_route, step, word
from test_steam import LINK_WORDS
from daily.session import LOGIN
from daily.tasks import execute_daily
from routine import Platform
from routine.journal import Journal
from routine.runner import RoutineRunner
from runtime.navigation import LiveScreen, Navigator, Replay
from runtime.solo import available_modes
import run_android


class ReplayTests(DailyReplayCase):
    def test_cli_replay_uses_hd_badge_or_steam_session_without_device_access(self):
        args = ["runner", "--task", "daily", "--daily-tasks", "scan_missions", "--plan-only"]
        for platform in ("windows", "steam", "epic"):
            sample = json.loads(SAMPLE.read_text(encoding="utf-8"))
            for scene in sample["steps"]:
                scene["ocr"].pop(0)  # No Android account badge on PC.
                if platform == "windows":
                    scene["ocr"].append(word(1236, 4, "ID 000000000001"))
            if platform == "steam":
                sample["steps"].insert(0, dict(nav_lit=False, expect="defer_account_link", point=[509, 556],
                                               ocr=[word(*w.center, w.text, w.score) for w in LINK_WORDS]))
            path = self.folder / f"{platform}.json"
            path.write_text(json.dumps(sample), encoding="utf-8")
            with (self.subTest(platform=platform), patch("run_android.configure_utf8_stdio"),
                  patch("run_android.store_session", side_effect=AssertionError("live login")),
                  patch("run_android.data_directory", side_effect=AssertionError("production data")),
                  patch.object(sys, "argv", [*args, str(path), "--platform", platform])):
                self.assertEqual(run_android.main(), 0)
                self.assertEqual(self.events[-1]["state"], "succeeded")

    def test_epic_account_link_requires_manual_input_in_daily_replay(self):
        path = self.folder / "epic-link.json"
        prompt = dict(nav_lit=False, ocr=[word(*w.center, w.text, w.score) for w in LINK_WORDS])
        path.write_text(json.dumps({"steps": [prompt]}), encoding="utf-8")
        plan = self.catalog.queue({"tasks": ["scan_missions"]})
        with patch.object(Replay, "tap", side_effect=AssertionError("Epic input")):
            self.assertEqual(run_android.replay_daily(plan, path, Platform.EPIC), 3)
        self.assertIn(LOGIN, self.events[-1]["reason"])

    def test_legacy_modes_are_readable_but_never_started(self):
        for mode, label in (("practice", "练习"), ("quest", "单人任务")):
            plan = self.catalog.parse({"id": "old", "tasks": ["advance_solo_missions"], "allowed_modes": [mode]})
            self.assertEqual(plan.allowed_modes, (mode,))
            missions = card(471, f"进行1次{label}", "0/1") + [word(779, 325, "完成"), word(1088, 325, "完成")]
            io = Replay(self.reader, [step("missions", "home", missions), step("home")])
            self.assertEqual(io.read().missions[0].mode, mode)
            with self.subTest(mode=mode), closing(Journal(self.folder, plan, "offline")) as journal:
                run = RoutineRunner(plan, journal, lambda: False, replay=True)
                nav = Navigator(io, self.reader, journal, plan, run.stopped)
                self.assertEqual(run.finish(execute_daily(run, nav)), 2)
                self.assertEqual(run.results["advance_solo_missions"].reason, "no_verified_mode")
                self.assertEqual(io.actions, ["home"])
                self.assertFalse(journal.pending_match())

    def test_cli_default_queue_and_validation_agree_with_execution(self):
        args = ["runner", "--task", "daily"]
        with (patch("run_android.configure_utf8_stdio"), patch("run_android.Toolkit.init_option"),
              patch("run_android.data_directory", return_value=self.folder),
              patch("run_android.choose_device", return_value=Mock(address="test")) as choose,
              patch("run_android.run_device", return_value=1) as live,
              patch("run_android.replay_daily", return_value=0) as replay):
            with patch.object(sys, "argv", [*args, "--plan-only", "fixture.json"]):
                self.assertEqual(run_android.main(), 0)
            choose.assert_not_called()
            with patch.object(sys, "argv", [*args, "--execute"]):
                run_android.main()
            self.assertEqual(replay.call_args.args[0], live.call_args.args[4].plan)
            self.assertEqual(replay.call_args.args[0].tasks, self.catalog.defaults)
            for mode in (["--execute"], ["--plan-only", "fixture.json"]):
                with (patch.object(sys, "argv", [*args, *mode, "--solution", "puzzle_001"]),
                      patch("sys.stderr"), self.assertRaises(SystemExit)):
                    run_android.main()
            replay.assert_called_once()
            choose.assert_called_once()

    def test_windows_manual_scope_matches_replay_without_changing_explicit_choices(self):
        args = ["runner", "--platform", "windows", "--task", "daily"]
        for selection, expected in (
                ([], self.catalog.queue({"tasks": ["login_rewards", "free_pass"]})),
                (["--daily-tasks", "daily_free_pack,dungeon_once"],
                 self.catalog.queue({"tasks": ["daily_free_pack", "dungeon_once"]})),
                (["--preset", "solo"], self.catalog.resolve("solo"))):
            with (self.subTest(selection=selection), patch("run_android.configure_utf8_stdio"),
                  patch("run_android.Toolkit.init_option"), patch("run_android.windows_launcher.prepare_dpi"),
                  patch("run_android.data_directory", return_value=self.folder),
                  patch("run_android.run_windows_daily", return_value=0) as live,
                  patch("run_android.replay_daily", return_value=0) as replay):
                with patch.object(sys, "argv", [*args, *selection, "--execute", "--windows-start", "running"]):
                    self.assertEqual(run_android.main(), 0)
                with patch.object(sys, "argv", [*args, *selection, "--plan-only", "fixture.json"]):
                    self.assertEqual(run_android.main(), 0)
                self.assertEqual(live.call_args.args[1], expected)
                self.assertEqual(replay.call_args.args[0], expected)

    def test_login_claim_and_modes_agree_with_live_policy(self):
        plan = self.catalog.queue({"tasks": ["login_rewards"]})
        steps = [
            step("login", "login", [word(604, 305, "今日奖励"), word(640, 552, "领取")], lit=False),
            step("login", "close_login", [word(620, 306, "今日已领取"), word(640, 552, "关闭")], lit=False),
            step("home"),
        ]
        statuses = []
        for live in (False, True):
            replay = Replay(self.reader, steps)
            backend = Mock()
            backend.is_stopping.return_value = False
            io = replay
            if live:
                io = LiveScreen(backend, self.reader)
                io.read = replay.read
                io.wait = replay.wait
            with closing(Journal(self.folder / str(live), plan, "offline")) as journal:
                run = RoutineRunner(plan, journal, lambda: False, replay=True)
                nav = Navigator(io, self.reader, journal, plan, run.stopped)
                code = run.finish(execute_daily(run, nav))
                statuses.append((code, run.reason, available_modes(nav), journal.operations(),
                                 backend.tap.call_count if live else len(replay.actions)))
        self.assertEqual(*statuses)
        self.assertEqual(statuses[0], (3, "检测到登录奖励提示，请手动处理后再运行", {"dungeon"}, {}, 0))
        path = self.folder / "steps.json"
        path.write_text(json.dumps({"steps": steps, "simulate": True}), encoding="utf8")
        self.assertEqual(run_android.replay_daily(plan, path), 3)
        self.assertIn("手动处理", self.events[-1]["reason"])

    def test_shortcut_does_not_prove_dungeon_entry_or_settlement(self):
        plan = self.catalog.queue({"tasks": ["dungeon_once"]})
        path = self.folder / "dungeon.json"
        steps = [dict(step("home", "play_dungeon"), mode="dungeon", outcome="victory"), step("home")]
        path.write_text(json.dumps({"steps": steps}), encoding="utf8")
        self.assertEqual(run_android.replay_daily(plan, path), 3)
        self.assertFalse(self.events[-1]["matches"])

    def test_verified_dungeon_requires_observed_settlement_and_return(self):
        plan = self.catalog.queue({"tasks": ["dungeon_once"], "max_matches": 1})
        for complete in (False, True):
            steps = dungeon_route()
            steps[-1]["outcome"] = "victory"
            if complete:
                steps.append(step("home", "return_dungeon", [word(310, 88, "失败"), word(1150, 630, "返回乐园")]))
            steps.append(step("home"))
            path = self.folder / "dungeon.json"
            path.write_text(json.dumps({"steps": steps}), encoding="utf8")
            with self.subTest(complete=complete):
                self.assertEqual(run_android.replay_daily(plan, path), 2 if complete else 3)
                self.assertEqual(self.events[-1]["matches"][0]["outcome"], "defeat" if complete else "unknown")

    def test_dungeon_reenters_after_defeat_and_stops_at_first_verified_victory(self):
        steps = []
        for label in ("失败", "胜利"):
            steps.extend(dungeon_route())
            steps.append(step("home", "return_dungeon", [word(310, 88, label), word(1150, 630, "返回乐园")]))
        run, io = self.play("dungeon_once", [*steps, step("home")])
        self.assertEqual([match["outcome"] for match in run.matches], ["defeat", "victory"])
        self.assertEqual(io.actions.count("return_dungeon"), 2)
        self.assertEqual(run.results["dungeon_once"].reason, "dungeon_played")

    def test_ambiguous_result_keeps_the_match_pending_across_restarts(self):
        plan = self.catalog.queue({"tasks": ["dungeon_once"]})
        buttons = [word(1100, 400, "再战"), word(1150, 630, "返回乐园")]
        lost = word(530, 120, "失敗")
        won = word(780, 260, "勝利")
        for i, labels in enumerate((
            [word(640, 120, "网络连接失败")],
            [word(640, 120, "连接失败"), word(640, 320, "网络连接失败请重试"), word(640, 520, "重试")],
            [*buttons, won, word(640, 320, "網絡連接失敗")],
            [*buttons, lost, word(1120, 320, "連線失敗")],
            [*buttons, word(600, 320, "通信中断")],
            [*buttons, won, word(620, 320, "伺服器無回應")],
            [*buttons, lost, word(600, 320, "发生错误")],
            [*buttons, lost, won], [lost], [won],
        )):
            with self.subTest(labels=labels):
                for first in (True, False):
                    steps = dungeon_route() + [dict(ocr=labels, nav_lit=False)] if first else [step("home")]
                    io = Replay(self.reader, steps)
                    with closing(Journal(self.folder / str(i), plan, "offline")) as journal:
                        run = RoutineRunner(plan, journal, lambda: False, replay=True)
                        nav = Navigator(io, self.reader, journal, plan, run.stopped)
                        self.assertEqual(run.finish(execute_daily(run, nav)), 3)
                        self.assertEqual(run.results["dungeon_once"].reason, "blocked")
                        self.assertFalse(journal.dungeon_completed())
                        self.assertIsNotNone(journal.pending_match())
                        if first:
                            self.assertEqual(run.matches[0]["outcome"], "unknown")
                            self.assertEqual(io.actions[-1], "play_dungeon")
                        else:
                            self.assertFalse(io.actions)

    def test_confirmed_result_is_saved_even_if_return_navigation_fails(self):
        plan = self.catalog.queue({"tasks": ["dungeon_once"]})
        for i, (label, outcome) in enumerate((("胜利", "victory"), ("獲得銀幣＋12", "victory"),
                                               ("失敗", "defeat"), ("获得银币 +0", "settled"))):
            labels = [word(800, 180, label), word(1100, 400, "再戰"), word(1150, 630, "返回樂園")]
            with self.subTest(label=label), closing(Journal(self.folder / str(i), plan, "offline")) as journal:
                io = Replay(self.reader, dungeon_route() + [dict(ocr=labels, nav_lit=False)])
                run = RoutineRunner(plan, journal, lambda: False, replay=True)
                nav = Navigator(io, self.reader, journal, plan, run.stopped)
                self.assertEqual(run.finish(execute_daily(run, nav)), 3)
                self.assertEqual(run.matches[0]["outcome"], outcome)
                self.assertEqual(journal.dungeon_completed(), outcome == "victory")
                self.assertIsNone(journal.pending_match())

    def test_changing_deck_at_the_last_match_guard_cancels_the_reservation(self):
        plan = self.catalog.queue({"tasks": ["dungeon_once"]})
        io = Replay(self.reader, dungeon_route(deck_name="巫师(2)"))
        with closing(Journal(self.folder, plan, "test")) as journal:
            reserve = journal.begin_match

            def change_deck(*args):
                attempt = reserve(*args)
                io.steps[0] = dungeon_route(deck_name="巫师(3)")[-1]
                return attempt

            run = RoutineRunner(plan, journal, lambda: False, replay=True)
            nav = Navigator(io, self.reader, journal, plan, run.stopped)
            with patch.object(journal, "begin_match", side_effect=change_deck) as start:
                self.assertEqual(run.finish(execute_daily(run, nav)), 3)
            start.assert_called_once()
            self.assertNotIn("play_dungeon", io.actions)
            self.assertFalse(journal.pending_match())
            self.assertFalse(run.matches)

    def test_stopping_during_last_match_guard_does_not_leave_a_phantom_match(self):
        plan = self.catalog.queue({"tasks": ["dungeon_once"]})
        io = Replay(self.reader, dungeon_route())
        with closing(Journal(self.folder, plan, "test")) as journal:
            stopped = False
            reserve = journal.begin_match

            def interrupt(*args):
                nonlocal stopped
                attempt = reserve(*args)
                stopped = True
                return attempt

            run = RoutineRunner(plan, journal, lambda: stopped, replay=True)
            nav = Navigator(io, self.reader, journal, plan, run.stopped)
            with patch.object(journal, "begin_match", side_effect=interrupt):
                self.assertEqual(run.finish(execute_daily(run, nav)), 130)
            self.assertNotIn("play_dungeon", io.actions)
            self.assertFalse(run.matches)
            self.assertFalse(journal.pending_match())
            self.assertFalse(journal.action_started)
