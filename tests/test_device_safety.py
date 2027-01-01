from __future__ import annotations

from argparse import Namespace
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import run_android  # noqa: E402
import inspect_puzzle_catalog  # noqa: E402
from actions.registry import instances  # noqa: E402
from runtime.session import choose_device  # noqa: E402
from routine.config import Plan  # noqa: E402
from routine.device import Blocked, device_lock  # noqa: E402
from routine.journal import Journal  # noqa: E402
from routine.schedule import Trigger  # noqa: E402


class DeviceSafetyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / "MaaSVWB"
        self.enterContext(patch("os.environ", dict(os.environ, APPDATA=temp.name)))
        self.context = MagicMock()
        self.context.tasker.controller.info = {"type": "adb", "adb_serial": "127.0.0.1:5555"}
        self.context.tasker.controller.uuid = "not-the-adb-address"
        self.argv = MagicMock(node_name="test", custom_action_param='{"solution":"puzzle_001"}')

    @patch("runtime.session.Toolkit.find_adb_devices")
    def test_only_unambiguous_target_may_connect(self, find):
        a, b = [SimpleNamespace(name=i, address=i) for i in ("A", "B")]
        find.return_value = [b, a]
        messages = []
        with self.assertRaisesRegex(RuntimeError, "serial"):
            choose_device(None, None, messages.append)
        self.assertIn("A", "".join(messages))
        self.assertIs(choose_device(serial="A"), a)
        find.return_value = [b]
        self.assertIs(choose_device(), b)
        for serial in ("A", "", " "):
            with self.assertRaises(RuntimeError):
                choose_device(serial=serial)

    def test_agent_lock_across_processes_and_different_device(self):
        script = """from routine.device import device_lock
from routine.config import data_directory
with device_lock(data_directory(), 'localhost:5555'):
    print('locked', flush=True)
    input()
"""
        with subprocess.Popen([sys.executable, "-c", script], cwd=ROOT / "agent", text=True, env=os.environ.copy(),
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE) as child:
            assert child.stdout
            try:
                self.assertEqual(child.stdout.readline().strip(), "locked")
                actions = instances()
                with (patch("actions.execute_solution.run_solution") as solve,
                      patch("actions.execute_dungeon.run_dungeon") as dungeon,
                      patch("actions.execute_routine.run_callback") as routine):
                    for action, request in (("ExecuteSolution", {"solution": "puzzle_001"}),
                                            ("ExecuteDungeon", {}), ("ExecuteRoutine", {"tasks": ["park_key"]})):
                        self.argv.custom_action_param = json.dumps(request)
                        with self.assertLogs(level="ERROR"):
                            self.assertFalse(actions[action].run(self.context, self.argv))
                    for fn in (solve, dungeon, routine):
                        fn.assert_not_called()
                    self.context.tasker.controller.info["adb_serial"] = "other"
                    self.argv.custom_action_param = "{}"
                    self.assertTrue(actions["ExecuteDungeon"].run(self.context, self.argv))
                    dungeon.assert_called_once()
            finally:
                child.communicate("\n", timeout=10)

    def test_catalog_inspection_only_takes_a_lock_for_gestures(self):
        with (device_lock(self.folder, "serial"), patch("inspect_puzzle_catalog.Toolkit.init_option"),
              patch("inspect_puzzle_catalog.choose_device", return_value=SimpleNamespace(address="serial")),
              patch("inspect_puzzle_catalog.inspect_catalog", return_value=0) as inspect):
            for flags in (["--click", "1,2"], ["--reset-to-top"], ["--scroll-pages", "1"], ["--find-click", "a"]):
                with patch.object(sys, "argv", ["inspect", *flags]), self.assertRaises(Blocked):
                    inspect_puzzle_catalog.main()
            inspect.assert_not_called()
            with patch.object(sys, "argv", ["inspect"]):
                self.assertEqual(inspect_puzzle_catalog.main(), 0)
            inspect.assert_called_once()

    def test_host_lends_lock_only_for_lifetime_of_task(self):
        with patch("actions.execute_solution.run_solution") as solve:
            with device_lock(self.folder, "127.0.0.1:5555") as owner:
                action = instances(lease=owner)["ExecuteSolution"]
                self.assertTrue(action.run(self.context, self.argv))
                with owner.borrow(), self.assertLogs(level="ERROR"):
                    self.assertFalse(action.run(self.context, self.argv))
            with self.assertLogs(level="ERROR"):
                self.assertFalse(action.run(self.context, self.argv))
            solve.assert_called_once()

    def test_runner_rejects_missing_mismatched_or_expired_lease_before_connection(self):
        args = Namespace(execute=True, platform="android", task="puzzle")
        device = SimpleNamespace(name="fixture", address="B")
        with patch("run_android.connect_daily_controller") as connect:
            with device_lock(self.folder, "A") as lease:
                for owner in (None, lease):
                    with self.subTest(owner=owner), self.assertRaises(Blocked):
                        run_android.run_device(args, device, "puzzle_001", MagicMock(), None, lease=owner)
            device.address = "A"
            with self.assertRaises(Blocked):
                run_android.run_device(args, device, "puzzle_001", MagicMock(), None, lease=lease)
            connect.assert_not_called()

    def test_runner_keeps_one_lock_during_worker_callback(self):
        device = SimpleNamespace(name="fixture", address="127.0.0.1:5555")
        tasker = MagicMock()
        with (patch.object(sys, "argv", ["runner", "--execute", "--serial", device.address, "--puzzle-retries", "3"]),
              patch("run_android.configure_utf8_stdio"), patch("run_android.Toolkit.init_option"),
              patch("run_android.choose_device", return_value=device), patch("run_android.connect_daily_controller"),
              patch("run_android.save_screenshot", return_value=(1280, 720)),
              patch("run_android.create_tasker", return_value=tasker) as create,
              patch("run_android.emit_event"), patch("actions.execute_solution.run_solution") as solve,
              ThreadPoolExecutor(max_workers=1) as worker):
            def submit(entry, override):
                self.argv.custom_action_param = json.dumps(override[entry]["custom_action_param"])
                action = create.call_args.kwargs["extra_actions"]["ExecuteSolution"]
                with self.assertRaises(Blocked), device_lock(self.folder, device.address):
                    self.fail("runner released the lock before submission")
                self.assertTrue(worker.submit(action.run, self.context, self.argv).result(timeout=5))
                return MagicMock()

            tasker.post_task.side_effect = submit
            self.assertEqual(run_android.main(), 0)
            solve.assert_called_once()
            self.assertEqual(solve.call_args.kwargs["category"], "puzzle")
            self.assertEqual(solve.call_args.kwargs["puzzle_retries"], 3)
        with device_lock(self.folder, device.address):
            pass

    def test_unknown_controller_does_not_silently_use_uuid(self):
        self.context.tasker.controller.info = {}
        with patch("actions.execute_solution.run_solution") as solve, self.assertLogs(level="ERROR"):
            self.assertFalse(instances()["ExecuteSolution"].run(self.context, self.argv))
            solve.assert_not_called()

    def test_tutorial_batch_reports_the_preflight_failure_before_any_lesson(self):
        catalog = json.loads((ROOT / "assets/catalog/tutorial_catalog.json").read_text(encoding="utf-8"))
        lessons = [item["id"] for item in catalog["items"][:17]]
        args = ["runner", "--platform", "windows", "--execute", "--task", "tutorial", "--batch", ",".join(lessons)]
        window = run_android.GameWindow(123, 456)
        with (patch.object(sys, "argv", args), patch("run_android.configure_utf8_stdio"),
              patch("run_android.prepare_platform"), patch("run_android.foreground_lock"),
              patch("run_android.choose_window", return_value=window), patch("run_android.windows_hdr.require_sdr"),
              patch("run_android.input_allowed", return_value=False), patch("run_android.connect_windows"),
              patch("run_android.check_window"), patch("run_android.save_screenshot", return_value=(1280, 720)),
              patch("run_android.create_tasker") as create, patch("routine.runner.emit_event") as events):
            self.assertEqual(run_android.main(), 1)
            create.assert_not_called()
        final = events.call_args
        self.assertEqual(final.args[0], "run_finished")
        self.assertIn("执行失败 · 未执行 17", final.args[1])
        self.assertIn("无法确认游戏窗口输入权限", final.args[1])
        self.assertIn("无法确认游戏窗口输入权限", final.kwargs["reason"])
        result = self.folder / "windows" / "results" / (final.kwargs["run_id"] + ".json")
        saved = json.loads(result.read_text(encoding="utf-8"))
        self.assertEqual(saved["reason"], final.kwargs["reason"])
        self.assertEqual([item["state"] for item in saved["items"].values()], ["skipped"] * len(lessons))

    def test_hosted_callback_setup_error_survives_framework_failure(self):
        plan = Plan("queue", ("login_rewards",))
        with (closing(Journal(self.folder, plan, "mock")) as journal, device_lock(self.folder, "mock") as lease,
              patch("routine.runner.emit_event"), patch("actions.execute_routine.Reader", side_effect=ValueError("布局无效"))):
            run = run_android.RoutineRunner(plan, journal, lambda: False)
            action = instances(run, lease=lease)["ExecuteRoutine"]
            with self.assertLogs(level="ERROR"):
                self.assertFalse(action.run(self.context, self.argv))
            self.assertEqual(run.finish(False), 1)
            self.assertIn("布局无效", run.reason)
            self.assertEqual(run.results["login_rewards"].state, "skipped")

    def test_android_daily_keeps_startup_and_capture_details_without_command_arguments(self):
        device = SimpleNamespace(name="fixture", address="offline")
        args = ["runner", "--execute", "--task", "daily", "--daily-tasks", "login_rewards", "--auto-start"]
        timeout = subprocess.TimeoutExpired(["adb", "-s", "private-device"], 8)
        for startup, detail in ((timeout, "外部命令超时（8 秒）"), (None, "模拟器截图失败")):
            with (self.subTest(detail=detail), patch.object(sys, "argv", args), patch("run_android.configure_utf8_stdio"),
                  patch("run_android.prepare_platform"), patch("run_android.choose_device", return_value=device),
                  patch("run_android.ensure_game", return_value=False, side_effect=startup),
                  patch("run_android.connect_daily_controller"),
                  patch("run_android.save_screenshot", side_effect=RuntimeError("模拟器截图失败")),
                  patch("routine.runner.emit_event") as events):
                self.assertEqual(run_android.main(), 3)
                self.assertIn(detail, events.call_args.kwargs["reason"])
                self.assertNotIn("private-device", str(events.call_args_list))

    def test_manual_first_input_interrupts_only_the_same_devices_scheduled_retry(self):
        plan = Plan("queue", ("login_rewards", "park_key"))
        self.context.tasker.stopping = False
        controller = self.context.tasker.controller
        for kind in ("ExecuteSolution", "ExecuteDungeon"):
            with (self.subTest(kind=kind),
                  closing(Journal(self.folder, plan, "localhost:5555", Trigger(kind, "slot"))) as pending,
                  closing(Journal(self.folder, plan, "other", Trigger(kind, "other"))) as other):
                pending.reserve_trigger()
                other.reserve_trigger()
                pending.item("login_rewards", "succeeded", {})

                def manual(owner, *_args):
                    backend = owner.backend
                    pending.check_retry()
                    self.context.tasker.stopping = True
                    self.assertFalse(backend.tap(1, 1))
                    self.context.tasker.stopping = False
                    pending.check_retry()
                    self.assertTrue(backend.tap(1, 1))
                    return "completed"

                def input_started(*_args):
                    with self.assertRaisesRegex(Blocked, "接管"):
                        pending.check_retry()
                    other.check_retry()
                    return MagicMock(succeeded=True)

                controller.post_click.side_effect = input_started
                if kind == "ExecuteSolution":
                    with (device_lock(self.folder, "127.0.0.1:5555") as lease,
                          patch("runtime.runner.MaaBackend.capture_frame"),
                          patch("runtime.runner.MaaBackend.verify", return_value=True),
                          patch("runtime.runner.PuzzleNavigator.confirm_categories", return_value=True),
                          patch("runtime.runner._select_puzzle", side_effect=manual)):
                        self.argv.custom_action_param = '{"solution":"puzzle_001","skip_completed":true}'
                        self.assertTrue(instances(lease=lease)[kind].run(self.context, self.argv))
                else:
                    with (patch("runtime.dungeon_runner.DungeonRunner.run", autospec=True, side_effect=manual),
                          patch("runtime.dungeon_runner.emit_event")):
                        self.argv.custom_action_param = "{}"
                        self.assertTrue(instances()[kind].run(self.context, self.argv))
                controller.post_click.assert_called_once_with(1, 1)
                controller.post_click.reset_mock()
                states = dict(pending.db.execute("SELECT item_id,state FROM items WHERE run_id=?", (pending.run_id,)))
                self.assertEqual(states, {"login_rewards": "succeeded", "park_key": "interrupted"})

    def test_invalid_single_request_never_discovers_or_submits(self):
        for flags in (["--task", "tutorial", "--solution", "puzzle_001"],
                      ["--solution", ""], ["--solution", "../unknown"],
                      ["--start-step", "999", "--reset-before-execute"], ["--start-step", "0"],
                      ["--start-step", "2", "--skip-completed"], ["--task", "dungeon", "--start-step", "2"],
                      ["--task", "daily", "--solution", "puzzle_001"], ["--batch", "puzzle_001", "--skip-completed"],
                      ["--puzzle-list-order"], ["--task", "tutorial", "--batch", "a", "--puzzle-list-order"],
                      ["--skip-failed-puzzles"], ["--puzzle-retries", "-1"], ["--puzzle-retries", "4"],
                      ["--start-step", "2", "--puzzle-retries", "1"], ["--reset-before-execute", "--puzzle-retries", "1"],
                      ["--task", "tutorial", "--batch", "a", "--skip-failed-puzzles"],
                      ["--task", "tutorial", "--solution", "tutorial_basic_battle_basics_play_card", "--puzzle-retries", "1"],
                      ["--battle-count", "2"], ["--profile", "bad"], ["--deck-code", "abc"]):
            with (self.subTest(flags=flags), patch.object(sys, "argv", ["runner", "--execute", *flags]),
                  patch("sys.stderr"),
                  patch("run_android.configure_utf8_stdio"), patch("run_android.Toolkit.init_option"),
                  patch("run_android.choose_device") as discover, patch("run_android.run_device") as execute):
                with self.assertRaises((RuntimeError, ValueError, SystemExit)):
                    run_android.main()
                discover.assert_not_called()
                execute.assert_not_called()

    def test_agent_rejects_wrong_types_and_wrong_category_before_backend(self):
        with patch("runtime.runner.MaaBackend") as backend:
            for request in ({"category": "tutorial"}, {"start_step": True}, {"start_step": 1.1},
                            {"puzzle_retries": True}, {"puzzle_retries": 4}, {"puzzle_retries": "1"},
                            {"reset_before_execute": "false"}, {"skip_completed": 1}, {"batch": "x"}):
                self.argv.custom_action_param = json.dumps({"solution": "puzzle_001", **request})
                with self.subTest(request=request), self.assertLogs(level="ERROR"):
                    self.assertFalse(instances()["ExecuteSolution"].run(self.context, self.argv))
                    backend.assert_not_called()
