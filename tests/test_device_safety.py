from __future__ import annotations

from argparse import Namespace
from concurrent.futures import ThreadPoolExecutor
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
from routine.device import Blocked, device_lock  # noqa: E402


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
        with patch("run_android.connect_controller") as connect:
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
        with (patch.object(sys, "argv", ["runner", "--execute", "--serial", device.address]),
              patch("run_android.configure_utf8_stdio"), patch("run_android.Toolkit.init_option"),
              patch("run_android.choose_device", return_value=device), patch("run_android.connect_controller"),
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
        with device_lock(self.folder, device.address):
            pass

    def test_unknown_controller_does_not_silently_use_uuid(self):
        self.context.tasker.controller.info = {}
        with patch("actions.execute_solution.run_solution") as solve, self.assertLogs(level="ERROR"):
            self.assertFalse(instances()["ExecuteSolution"].run(self.context, self.argv))
            solve.assert_not_called()

    def test_invalid_single_request_never_discovers_or_submits(self):
        for flags in (["--task", "tutorial", "--solution", "puzzle_001"],
                      ["--solution", ""], ["--solution", "../unknown"],
                      ["--start-step", "999", "--reset-before-execute"], ["--start-step", "0"],
                      ["--start-step", "2", "--skip-completed"], ["--task", "dungeon", "--start-step", "2"],
                      ["--task", "daily", "--solution", "puzzle_001"], ["--batch", "puzzle_001", "--skip-completed"],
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
                            {"reset_before_execute": "false"}, {"skip_completed": 1}, {"batch": "x"}):
                self.argv.custom_action_param = json.dumps({"solution": "puzzle_001", **request})
                with self.subTest(request=request), self.assertLogs(level="ERROR"):
                    self.assertFalse(instances()["ExecuteSolution"].run(self.context, self.argv))
                    backend.assert_not_called()
