from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
from dataclasses import asdict
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "agent"), str(ROOT / "tools")]

from routine import Platform
from routine.device import Blocked, Cancelled, Transient, device_lock
from routine.runner import Outcome
from routine.schedule import Schedule, Trigger
from runtime.mumu import AndroidEmulator, MuMuSession
from runtime import windows_hd as hd, windows_launcher as launcher
import run_android
from maa.define import OCRResult, Rect


class MuMuStartupTests(unittest.TestCase):
    """Only simulated command responses. Both 'executables' are empty temporary files."""

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        main = self.folder / "nx_main"
        main.mkdir()
        self.adb = main / "adb.exe"
        self.cli = main / "mumu-cli.exe"
        self.adb.touch()
        self.cli.touch()
        self.serial = "127.0.0.1:16416"
        self.options = AndroidEmulator(str(self.cli), 3, close=True)
        self.off = dict(index="3", is_process_started=False, is_android_started=False, created_timestamp=2521)
        self.on = dict(self.off, is_process_started=True, is_android_started=True,
                       adb_host_ip="127.0.0.1", adb_port=16416, pid=44, headless_pid=77)
        self.info = self.off
        self.disconnected = False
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
        if args == (str(self.cli), "control", "-v", "3", "app", "launch", "-pkg", "com.netease.yzs.hd"):
            self.assertTrue(self.info["is_android_started"])
            return b'{"errcode":0}'
        if args == (str(self.cli), "control", "-v", "3", "shutdown"):
            self.info = self.off
            return b'{"errcode":0}'
        if args == (str(self.adb), "connect", self.serial):
            return b"failed to connect" if self.info == self.off or self.disconnected else b"connected"
        if args == (str(self.adb), "-s", self.serial, "get-state"):
            if self.info == self.off or self.disconnected:
                raise subprocess.CalledProcessError(1, args)
            return b"device\n"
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
        detect = [*self.daily, "--auto-start", "--serial", self.serial, "--detect-mumu"]
        self.assertEqual(parse(*detect).emulator, AndroidEmulator("", -1, auto_detect=True))
        self.assertEqual(parse(*valid).emulator, self.options)
        self.assertIsNone(parse(*self.daily, "--auto-start").emulator)
        for options in ([*self.daily, "--close-emulator"], [*self.daily, *self.launch, "--close-emulator"],
                        [*valid, "--platform", "windows"], [*valid, "--emulator-timeout", "0"],
                        [*valid, "--detect-mumu"], [*detect, "--android-mumu-index", "0"],
                        [*self.daily, "--detect-mumu"], [*self.daily, "--auto-start", "--detect-mumu"],
                        [*self.daily, *self.launch[:-2]], [*self.daily, *self.launch[1:]],
                        [*self.daily, "--auto-start", *self.launch[3:]], [*self.daily, "--finish", "battle"],
                        [*self.daily, "--recovery-attempts", "6"], [*self.launch, "--execute", "--task", "dungeon"],
                        ["--task", "daily", "--schedule", "test", "--execute", *self.launch]):
            with self.subTest(options=options), self.assertRaises(SystemExit):
                parse(*options)
        for changes in ({"index": False}, {"index": -1}, {"close": 1}, {"unknown": 1}, {"timeout_seconds": 301},
                        {"auto_detect": True}, {"auto_detect": 1},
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

    def test_offline_adb_during_boot_only_waits_then_reuses_instance(self):
        self.info = dict(self.on, is_android_started=False)
        self.disconnected = True

        def finish_boot(seconds):
            self.advance(seconds)
            self.info = self.on
            self.disconnected = self.now < 2

        with patch("runtime.mumu.time.sleep", side_effect=finish_boot):
            self.session.acquire(detected=True)
        self.session.close_after_game()
        self.assertEqual(self.now, 2)
        self.assertFalse(self.controls)

    def test_no_launch_on_occupied_address_wrong_port_or_cancel(self):
        with patch.object(self.session, "_connect", return_value=True):
            self.assertRaises(Blocked, self.session.acquire, detected=True)
        for info in (dict(self.off, adb_port=16384), dict(self.off, adb_host_ip="192.0.2.1", adb_port=16416)):
            self.info = info
            with patch.object(self.session, "_connect", return_value=False):
                self.assertRaises(Blocked, self.session.acquire, detected=True)
        self.info = self.off
        with patch.object(self.session, "status", side_effect=lambda message: setattr(self, "stop", "正在启动" in message)):
            self.assertRaises(Cancelled, self.session.acquire, detected=True)
        self.assertFalse(self.controls)

    def test_mismatch_cannot_reach_adb(self):
        for changes in ({"index": "4"}, {"errcode": 1}, {"adb_port": 16384}, {"adb_host_ip": "192.0.2.1"},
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

    def prepare_hd(self):
        self.enterContext(redirect_stdout(StringIO()))
        self.enterContext(patch.object(launcher, "data_directory", return_value=self.folder))
        self.enterContext(patch.object(launcher, "time")).monotonic.side_effect = lambda: self.now
        self.enterContext(patch.object(launcher, "pause", side_effect=lambda seconds, _: self.advance(seconds)))
        self.detect = self.enterContext(patch.object(launcher, "detect_hd_mumu", return_value=(self.cli, 3)))
        self.windows = self.enterContext(patch.object(hd, "game_windows", return_value=[]))
        self.find = self.enterContext(patch.object(launcher, "find_launcher", return_value=None))
        self.launcher = hd.GameWindow(101, 201)
        self.game = hd.GameWindow(102, 202)
        self.hd_config = launcher.Startup("mumu", foreground=True)

    def show_hd_after_click(self, click: Mock):
        def game_windows(*, platform=Platform.WINDOWS):
            self.assertIs(platform, Platform.WINDOWS)
            return [self.game] if click.called else []

        self.windows.side_effect = game_windows

    def acquire_hd(self):
        return launcher.acquire(self.folder, self.hd_config, None, None, lambda: self.stop)

    def test_hd_cold_boot_waits_for_vm_then_launches_hd_and_clicks_verified_button_once(self):
        self.prepare_hd()
        self.adb.unlink()
        self.on = dict(self.off, is_process_started=True, pid=44)
        def finish_boot(seconds):
            self.advance(seconds)
            self.info = dict(self.on, is_android_started=True)
        self.enterContext(patch("runtime.mumu.time.sleep", side_effect=finish_boot))
        self.find.side_effect = lambda: self.launcher if "com.netease.yzs.hd" in self.controls else None
        self.enterContext(patch.object(hd, "input_allowed", return_value=True))
        self.enterContext(patch.object(hd, "integrity_level", return_value=8192))
        self.enterContext(patch.object(hd, "check_window"))
        focus = self.enterContext(patch.object(launcher, "wait_for_foreground"))
        self.enterContext(patch.object(launcher, "unobstructed", return_value=True))
        connect = self.enterContext(patch.object(hd, "connect_windows"))
        controller = connect.return_value
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        frame[:240] = 255
        controller.cached_image = frame
        controller.post_screencap.return_value.wait.return_value.get.return_value = frame
        tasker = self.enterContext(patch.object(launcher, "create_tasker")).return_value
        hit = OCRResult(Rect(1020, 592, 110, 32), .99, "开始游戏")
        tasker.post_recognition.return_value.wait.return_value.get.return_value.nodes = [
            Mock(recognition=Mock(filtered_results=[hit]))]
        self.show_hd_after_click(controller.post_click)
        self.assertEqual(self.acquire_hd(), (self.game, True))
        self.detect.assert_called_once_with()
        self.assertTrue(all(args[0] == str(self.cli) for args in self.commands))
        self.assertEqual(self.controls, ["launch", "com.netease.yzs.hd"])
        connect.assert_called_once_with(self.launcher, mouse=hd.Input.Seize, print_first=True)
        self.assertEqual(tasker.post_recognition.call_count, 2)
        focus.assert_called_once()
        controller.post_click.assert_called_once_with(1075, 608)

    def test_hd_reuses_verified_windows_before_any_emulator_command(self):
        self.prepare_hd()
        self.windows.return_value = [self.game]
        self.assertEqual(self.acquire_hd(), (self.game, False))
        self.windows.return_value = []
        self.assertRaises(RuntimeError, launcher.acquire, self.folder, self.hd_config, 102, 202, lambda: False)
        self.find.return_value = self.launcher
        with patch.object(launcher, "start_once", return_value=True) as click:
            self.show_hd_after_click(click)
            self.assertEqual(self.acquire_hd(), (self.game, True))
            click.assert_called_once()
        self.detect.assert_not_called()
        self.assertFalse(self.commands)

    def test_hd_manual_running_vm_does_not_reboot_or_repeat_unconfirmed_requests(self):
        self.prepare_hd()
        self.hd_config = launcher.Startup("mumu", mumu_cli=self.cli, mumu_index=3)
        self.info = self.on
        with self.assertRaisesRegex(Blocked, "等待高清版启动器超时"):
            self.acquire_hd()
        self.assertEqual(self.controls, ["com.netease.yzs.hd"])
        self.detect.assert_not_called()
        self.commands.clear()
        self.find.side_effect = lambda: self.launcher if self.commands else None
        with patch.object(launcher, "start_once", return_value=True) as click:
            with self.assertRaisesRegex(Blocked, "等待高清版游戏窗口超时"):
                self.acquire_hd()
            click.assert_called_once()
        self.assertFalse(self.controls)

    def test_hd_respects_android_locks_and_ambiguous_discovery(self):
        self.prepare_hd()
        self.detect.return_value = None
        self.assertRaises(Blocked, self.acquire_hd)
        self.detect.return_value = (self.cli, 3)
        with device_lock(self.folder, "mumu:android:3"):
            self.assertRaises(Transient, self.acquire_hd)
        self.assertFalse(self.commands)
        self.info = self.on
        with device_lock(self.folder, self.serial):
            self.assertRaises(Transient, self.acquire_hd)
        self.assertFalse(self.controls)

    def test_hd_rechecks_vm_before_app_launch_and_never_retries_an_ambiguous_result(self):
        self.prepare_hd()
        self.info = self.on
        with patch("runtime.mumu.subprocess.check_output") as command:
            ready = json.dumps(self.on).encode()
            command.side_effect = [ready, ready, json.dumps(dict(self.on, pid=999)).encode()]
            with self.assertRaisesRegex(Blocked, "实例或进程已变化"):
                self.acquire_hd()
            self.assertTrue(all(call.args[0][1] == "info" for call in command.call_args_list))
            for response in (b'{"errcode":5}', b'{"index":"4","errcode":0}', b""):
                command.reset_mock()
                command.side_effect = [ready, ready, ready, response]
                self.assertRaises(Blocked, self.acquire_hd)
                self.assertEqual(command.call_count, 4)
                self.assertEqual(command.call_args.args[0][-4:], ("app", "launch", "-pkg", "com.netease.yzs.hd"))

    def test_hd_waits_for_boot_and_blocks_on_timeout_cancellation_or_instance_change(self):
        self.prepare_hd()
        self.info = dict(self.on, is_android_started=False)
        self.assertRaises(Transient, self.acquire_hd)
        self.assertEqual(self.now, 120)
        for cancel in (True, False):
            self.info = dict(self.on, is_android_started=False)
            self.stop = False
            def change(_):
                self.stop = cancel
                self.info = dict(self.on, created_timestamp=2522)
            with patch("runtime.mumu.time.sleep", side_effect=change):
                self.assertRaises(Cancelled if cancel else Blocked, self.acquire_hd)
        self.assertFalse(self.controls)

    def run_daily(self, *, state="succeeded", scheduled=False, closed=True, code=0, detect=False):
        def execute(_args, _device, _solution, _stop, run, *, lease, expected_size):
            self.assertTrue(lease.matches(self.serial))
            self.assertEqual(expected_size, (1600, 900) if scheduled else None)
            self.assertEqual((run.plan.recovery_attempts, run.plan.finish), (0, "stay"))
            run.record("login_rewards", Outcome(state, "领取", "test"))
            run.state = state
            return code

        if scheduled:
            options = AndroidEmulator("", -1, close=True, auto_detect=True) if detect else self.options
            queue = dict(tasks=["login_rewards"], auto_start=True, close_game=True, emulator=asdict(options),
                         recovery_attempts=0, finish="stay", resolution="1280x720", restore_resolution=True)
            schedule = Schedule("schedule_" + "b" * 32, "queue", self.serial, 2, 0, [1], queue=queue,
                                adb=str(self.adb) if detect else "")
            folder = self.folder / "schedules"
            folder.mkdir(exist_ok=True)
            (folder / f"{schedule.id}.json").write_text(json.dumps(dict(asdict(schedule), schema_version=1)))
            self.enterContext(patch.object(Schedule, "trigger", return_value=Trigger(schedule.id, "now")))
            args = ["--execute", "--task", "daily", "--schedule", schedule.id]
        else:
            launch = ["--auto-start", "--serial", self.serial, "--adb", str(self.adb), "--detect-mumu"] if detect else self.launch
            args = [*self.daily, *launch, "--close-game", "--close-emulator",
                    "--recovery-attempts", "0", "--finish", "stay"]
        with (patch.object(sys, "argv", ["runner", *args]), patch("run_android.configure_utf8_stdio"),
              patch("run_android.data_directory", return_value=self.folder), patch("run_android.Toolkit.init_option"),
              patch("run_android.ensure_game"), patch("run_android.run_device", side_effect=execute),
              patch("run_android.choose_device", return_value=Mock(address=self.serial)) as choose,
              patch("routine.runner.emit_event") as events, patch("runtime.daily_session.android_session") as session):
            session.close_game.return_value = closed
            session.apply_resolution.return_value = (1600, 900), None
            before = len(self.commands)
            result = run_android.main()
            session.restore_resolution.assert_not_called()
            self.assertNotIn(self.cli.name, str(events.call_args_list))
            if len(self.commands) > before or detect and result == 0:
                choose.assert_called_once_with(self.adb, self.serial)
            else:
                choose.assert_not_called()
            return result

    def test_launch_and_close_only_after_confirmed_game_exit(self):
        self.assertEqual(self.run_daily(), 0)
        self.assertEqual(self.controls, ["launch", "shutdown"])

    def configure_vm(self, index=3):
        config = self.folder / "vms" / f"MuMuPlayer-12.0-{index}" / "configs" / "vm_config.json"
        config.parent.mkdir(parents=True)
        config.write_text(json.dumps({"vm": {"nat": {"port_forward": {"adb": {"host_port": "16416"}}}}}))

    def test_auto_detect_connects_before_launch_and_waits_for_boot(self):
        self.configure_vm()
        self.assertEqual(self.run_daily(detect=True), 0)
        self.assertEqual(self.commands[:3], [[str(self.adb), "connect", self.serial],
                                             [str(self.adb), "-s", self.serial, "get-state"],
                                             [str(self.cli), "info", "-v", "3"]])
        self.assertEqual(self.controls, ["launch", "shutdown"])
        self.assertIn([str(self.adb), "-s", self.serial, "shell", "getprop", "sys.boot_completed"], self.commands)

    def test_auto_detect_reuses_an_online_instance_and_honors_device_locks(self):
        self.configure_vm()
        self.info = self.on
        for lock in (self.serial, "mumu:android:3"):
            with device_lock(self.folder, lock):
                self.assertEqual(self.run_daily(detect=True), 3)
                self.assertFalse(self.commands)
        self.assertEqual(self.run_daily(detect=True), 0)
        self.assertEqual(self.commands[0], [str(self.adb), "connect", self.serial])
        self.assertFalse(self.controls)

    def test_ambiguous_vm_uses_normal_selected_device_path_without_launch(self):
        self.configure_vm()
        self.configure_vm(2)
        self.assertEqual(self.run_daily(detect=True), 0)
        self.assertFalse(self.commands)

    def test_scheduled_detection_when_explicitly_selected(self):
        self.configure_vm()
        self.assertEqual(self.run_daily(scheduled=True, detect=True), 0)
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
