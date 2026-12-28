from __future__ import annotations

from contextlib import redirect_stderr
from dataclasses import asdict
from io import StringIO
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "agent"), str(ROOT / "tools")]

from routine.device import Blocked, Cancelled, Transient, device_lock
from routine.runner import Outcome
from routine.schedule import Schedule, Trigger
from runtime.mumu import AndroidEmulator, MuMuSession
import run_android


class MuMuStartupTests(unittest.TestCase):
    """Only simulated command responses. Both 'executables' are empty temporary files."""

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.adb = self.folder / "adb.exe"
        self.cli = self.folder / "mumu-cli.exe"
        self.adb.touch()
        self.cli.touch()
        self.serial = "127.0.0.1:16416"
        self.options = AndroidEmulator(str(self.cli), 3, close=True)
        self.off = dict(index="3", is_process_started=False, is_android_started=False, created_timestamp=2521)
        self.on = dict(self.off, is_process_started=True, is_android_started=True,
                       adb_host_ip="127.0.0.1", adb_port=16416, pid=44, headless_pid=77)
        self.info = self.off
        self.commands = []
        self.now = 0
        self.booted = True
        self.stop = False
        self.enterContext(patch("runtime.mumu.subprocess.check_output", side_effect=self.command))
        clock = self.enterContext(patch("runtime.mumu.time"))
        clock.monotonic.side_effect = lambda: self.now
        clock.sleep.side_effect = self.advance
        self.session = MuMuSession(self.options, self.serial, None, lambda: self.stop, lambda _: None)
        self.daily = ["--execute", "--task", "daily", "--daily-tasks", "login_rewards"]
        self.launch = ["--auto-start", "--serial", self.serial, "--android-mumu-cli", str(self.cli),
                       "--android-mumu-index", "3"]

    def advance(self, seconds):
        self.now += seconds

    def command(self, args, **kwargs):
        self.commands.append(list(args))
        self.assertGreater(kwargs["timeout"], 0)
        if args == (str(self.cli), "info", "-v", "3"):
            return json.dumps(self.info).encode()
        if args == (str(self.cli), "control", "-v", "3", "launch"):
            self.info = self.on
            return b'{"errcode":0}'
        if args == (str(self.cli), "control", "-v", "3", "shutdown"):
            self.info = self.off
            return b'{"errcode":0}'
        if args == (str(self.adb), "connect", self.serial):
            return b"connected"
        if args == (str(self.adb), "-s", self.serial, "shell", "getprop", "sys.boot_completed"):
            return b"1\n" if self.booted else b""
        self.fail(f"Unexpected command {args}")

    @property
    def controls(self):
        return [args[-1] for args in self.commands if args[1] == "control"]

    def test_android_only_requires_explicit_instance_device_and_permissions(self):
        def parse(*options):
            with patch.object(sys, "argv", ["runner", *options]), redirect_stderr(StringIO()):
                return run_android.parse_args()

        valid = [*self.daily, *self.launch, "--close-game", "--close-emulator"]
        self.assertEqual(parse(*valid).emulator, self.options)
        self.assertIsNone(parse(*self.daily, "--auto-start").emulator)
        for options in ([*self.daily, "--close-emulator"], [*self.daily, *self.launch, "--close-emulator"],
                        [*valid, "--platform", "windows"], [*valid, "--emulator-timeout", "0"],
                        [*self.daily, *self.launch[:-2]], [*self.daily, *self.launch[1:]],
                        [*self.daily, "--auto-start", *self.launch[3:]], [*self.daily, "--finish", "battle"],
                        [*self.daily, "--recovery-attempts", "6"], [*self.launch, "--execute", "--task", "dungeon"],
                        ["--task", "daily", "--schedule", "test", "--execute", *self.launch]):
            with self.subTest(options=options), self.assertRaises(SystemExit):
                parse(*options)
        for changes in ({"index": False}, {"index": -1}, {"close": 1}, {"unknown": 1}, {"timeout_seconds": 301},
                        {"cli": "mumu-cli.exe"}, {"cli": str(self.adb)}, {"cli": r"\\server\share\mumu-cli.exe"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                AndroidEmulator.parse({**asdict(self.options), **changes}, self.serial,
                                      auto_start=True, close_game=True)
        self.assertFalse(self.commands)

    def test_existing_instance_is_reused_and_never_closed(self):
        self.info = {"3": self.on}
        self.session.acquire()
        self.session.verify()
        self.session.close_after_game()
        self.assertFalse(self.controls)

    def test_mismatch_cannot_reach_adb(self):
        for changes in ({"index": "4"}, {"adb_port": 16384}, {"adb_host_ip": "192.0.2.1"},
                        {"launch_err_code": 1}, {"is_process_started": 0}, {"is_process_started": False}):
            self.info = dict(self.on, **changes)
            with self.subTest(changes=changes), self.assertRaises(Blocked):
                self.session.acquire()
        self.assertTrue(all(args[1] == "info" for args in self.commands))

    def test_restart_port_change_and_stop_prevent_shutdown(self):
        self.session.acquire()
        for changes in ({"pid": 45}, {"headless_pid": 75}, {"adb_port": 16384}, {"created_timestamp": 2511}):
            self.info = dict(self.on, **changes)
            with self.subTest(changes=changes), self.assertRaises(Blocked):
                self.session.close_after_game()
        self.info = self.on
        self.stop = True
        self.assertRaises(Cancelled, self.session.close_after_game)
        self.assertEqual(self.controls, ["launch"])

    def test_timeout_and_cancellation_never_guess_another_device(self):
        self.booted = False
        self.assertRaises(Transient, self.session.acquire)
        self.assertEqual(self.now, 120)
        self.stop = True
        self.assertRaises(Cancelled, self.session.acquire)
        self.assertEqual(self.controls, ["launch"])

    def run_daily(self, *, state="succeeded", scheduled=False, closed=True, code=0):
        def execute(_args, _device, _solution, _stop, run, *, lease):
            self.assertTrue(lease.matches(self.serial))
            self.assertEqual((run.plan.recovery_attempts, run.plan.finish), (0, "stay"))
            run.record("login_rewards", Outcome(state, "领取", "test"))
            run.state = state
            return code

        if scheduled:
            queue = dict(tasks=["login_rewards"], auto_start=True, close_game=True, emulator=asdict(self.options),
                         recovery_attempts=0, finish="stay")
            schedule = Schedule("schedule_" + "b" * 32, "queue", self.serial, 2, 0, [1], queue=queue)
            folder = self.folder / "schedules"
            folder.mkdir(exist_ok=True)
            (folder / f"{schedule.id}.json").write_text(json.dumps(dict(asdict(schedule), schema_version=1)))
            self.enterContext(patch.object(Schedule, "trigger", return_value=Trigger(schedule.id, "now")))
            args = ["--execute", "--task", "daily", "--schedule", schedule.id]
        else:
            args = [*self.daily, *self.launch, "--close-game", "--close-emulator",
                    "--recovery-attempts", "0", "--finish", "stay"]
        with (patch.object(sys, "argv", ["runner", *args]), patch("run_android.configure_utf8_stdio"),
              patch("run_android.data_directory", return_value=self.folder), patch("run_android.Toolkit.init_option"),
              patch("run_android.ensure_game"), patch("run_android.run_device", side_effect=execute),
              patch("run_android.choose_device", return_value=Mock(address=self.serial)) as choose,
              patch("routine.runner.emit_event") as events, patch("runtime.daily_session.android_session") as session):
            session.close_game.return_value = closed
            before = len(self.commands)
            result = run_android.main()
            self.assertNotIn(self.cli.name, str(events.call_args_list))
            if len(self.commands) > before:
                choose.assert_called_once_with(self.adb, self.serial)
            else:
                choose.assert_not_called()
            return result

    def test_launch_and_close_only_after_confirmed_game_exit(self):
        self.assertEqual(self.run_daily(), 0)
        self.assertEqual(self.controls, ["launch", "shutdown"])

    def test_scheduled_snapshot_and_duplicate_slot(self):
        self.assertEqual(self.run_daily(scheduled=True), 0)
        self.assertEqual(self.run_daily(scheduled=True), 3)
        self.assertEqual(self.controls, ["launch", "shutdown"])

    def test_busy_serial_and_busy_instance_block_before_any_command(self):
        for lock in (self.serial, "mumu:android:3"):
            with device_lock(self.folder, lock):
                self.assertEqual(self.run_daily(), 3)
                self.assertFalse(self.commands)

    def test_partial_unconfirmed_and_cancelled_runs_preserve_vm(self):
        for state, closed, code, expected in (("partial", True, 0, 2), ("succeeded", False, 0, 3),
                                              ("succeeded", True, 130, 130)):
            with self.subTest(state=state, closed=closed, code=code):
                self.info = self.off
                self.commands.clear()
                self.assertEqual(self.run_daily(state=state, closed=closed, code=code), expected)
                self.assertEqual(self.controls, ["launch"])
