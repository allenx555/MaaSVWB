from __future__ import annotations

from contextlib import closing
import json
import sys
from unittest.mock import Mock, patch

from test_daily import DailyReplayCase, card, dungeon_route, step, word
from daily.tasks import execute_daily
from routine.journal import Journal
from routine.runner import RoutineRunner
from runtime.navigation import LiveScreen, Navigator, Replay
from runtime.solo import available_modes
import run_android


class ReplayTests(DailyReplayCase):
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
        plan = self.catalog.queue({"tasks": ["dungeon_once"]})
        for complete in (False, True):
            steps = dungeon_route()
            steps[-1]["outcome"] = "victory"
            if complete:
                steps.append(step("home", "return_dungeon", [word(310, 88, "失败"), word(1150, 630, "返回乐园")]))
            steps.append(step("home"))
            path = self.folder / "dungeon.json"
            path.write_text(json.dumps({"steps": steps}), encoding="utf8")
            with self.subTest(complete=complete):
                self.assertEqual(run_android.replay_daily(plan, path), 0 if complete else 3)
                self.assertEqual(self.events[-1]["matches"][0]["outcome"], "defeat" if complete else "unknown")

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
