from __future__ import annotations

from contextlib import closing
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "agent"), str(ROOT / "tools")]

from routine.config import Plan
from routine.device import Blocked, Cancelled
from routine.runner import Outcome
from runtime import android_session
from runtime.daily_session import DailyGameSession
import run_android


class GameSessionTests(unittest.TestCase):
    def setUp(self):
        self.device = Mock(address="selected")
        self.run_info = Mock(state="succeeded", retryable=False, results={"login_rewards": Mock(state="succeeded")})
        self.run_info.stopped.return_value = False
        self.run_info.journal.pending_display.return_value = None
        self.api = self.enterContext(patch("runtime.daily_session.android_session"))
        self.api.apply_resolution.return_value = (1600, 900), object()

    def session(self, **options):
        self.run_info.plan = Plan("queue", ("login_rewards",), **options)
        return DailyGameSession(self.run_info, self.device, windows=False)

    def test_default_has_no_device_actions(self):
        with self.session() as session:
            session.complete(0, close=self.run_info.plan.close_game)
        self.assertEqual(self.api.mock_calls, [])

    def test_restore_only_our_change_before_close(self):
        for original in (None, object()):
            with self.subTest(original=original):
                self.api.reset_mock()
                effective = (1280, 720) if original is None else (1600, 900)
                self.api.apply_resolution.return_value = effective, original
                with self.session(auto_start=True, resolution="1600x900", close_game=True,
                                  restore_resolution=True) as session:
                    self.assertEqual(session.effective_size, effective)
                    session.complete(0, close=True)
                self.api.apply_resolution.assert_called_once_with(
                    self.device, (1600, 900), self.run_info.stopped, expected=self.api.capture_target.return_value)
                self.api.close_game.assert_called_once_with(
                    self.device, self.run_info.stopped, expected=self.api.capture_target.return_value)
                calls = [call[0] for call in self.api.method_calls if call[0] not in ("capture_target", "recovery_info")]
                expected = ["apply_resolution", "close_game"]
                if original is not None:
                    expected.insert(1, "restore_resolution")
                    self.assertEqual(self.api.restore_resolution.call_args.args[:3], (self.device, original, (1600, 900)))
                self.assertEqual(calls, expected)
                self.assertEqual(self.run_info.event.call_args.args[0], "game_closed")

    def test_interrupted_setup_rolls_back_without_closing(self):
        with self.assertRaises(Cancelled), self.session(auto_start=True, resolution="1600x900", close_game=True,
                                                       restore_resolution=True):
            self.run_info.stopped.return_value = True
            raise Cancelled()
        self.api.restore_resolution.assert_called_once()
        self.assertFalse(self.api.restore_resolution.call_args.args[3]())
        self.api.close_game.assert_not_called()

    def test_cancelled_result_also_rolls_back(self):
        with self.session(auto_start=True, resolution="1600x900", close_game=True, restore_resolution=True) as session:
            self.run_info.stopped.return_value = True
            session.complete(130, close=True)
        self.api.restore_resolution.assert_called_once()
        self.api.close_game.assert_not_called()

    def test_hd_restore_follows_preference_even_on_block_stop_or_retry(self):
        with patch("runtime.daily_session.windows_resolution") as display:
            display.apply_resolution.return_value = (1920, 1080), (1600, 900)
            for restore in (False, True):
                self.run_info.plan = Plan("queue", ("login_rewards",), resolution="1920x1080",
                                          restore_resolution=restore)
                for state, code in (("succeeded", 0), ("blocked", 3), ("cancelled", 130), ("retry", 1)):
                    with self.subTest(restore=restore, state=state):
                        self.run_info.state = state
                        self.run_info.retryable = state == "retry"
                        self.run_info.stopped.return_value = False
                        display.reset_mock()
                        with DailyGameSession(self.run_info, self.device, windows=True) as session:
                            self.run_info.stopped.return_value = state == "cancelled"
                            session.complete(code, close=False)
                        self.assertEqual(display.restore_resolution.call_count, int(restore))

    def test_unchecked_keeps_confirmed_size_on_exception(self):
        for error in (Blocked("等待登录超时"), Cancelled()):
            with self.subTest(error=error), self.assertRaises(type(error)), self.session(
                    auto_start=True, resolution="1600x900", close_game=True):
                raise error
        self.api.restore_resolution.assert_not_called()
        self.api.close_game.assert_not_called()

    def test_preserve_reused_windows_game(self):
        self.run_info.plan = Plan("queue", ("login_rewards",), close_game=True)
        with patch("runtime.daily_session.windows_ready.close_started_game") as close:
            with DailyGameSession(self.run_info, self.device, windows=True) as session:
                session.complete(0, close=False)
            close.assert_not_called()
        self.api.close_game.assert_not_called()

    def test_supported_hd_1440p_reaches_runner_without_restoring_to_the_fallback(self):
        def execute(_args, _device, _solution, _stop, run, *, lease, prepared, expected_size):
            run.record("login_rewards", Outcome("succeeded", "完成", "test"))
            run.state = "succeeded"
            return 0

        window = run_android.GameWindow(1234, 2345)
        plan = Plan("queue", ("login_rewards",), resolution="1920x1080", restore_resolution=True)
        args = Mock(platform="windows", windows_start="launcher", windows_restart=False, windows_close=False)
        with (tempfile.TemporaryDirectory() as root, redirect_stdout(StringIO()),
              patch.object(run_android, "windows_launcher") as launcher,
              patch.object(run_android, "windows_ready") as ready,
              patch.object(run_android, "bind_tasker"),
              patch.object(run_android, "windows_login"),
              patch.object(run_android, "restore_game"),
              patch.object(run_android, "input_allowed", return_value=True),
              patch.object(run_android, "run_device", side_effect=execute) as run_device,
              patch("runtime.daily_session.windows_resolution") as display):
            launcher.acquire.return_value = window, False
            display.apply_resolution.return_value = (2560, 1440), None
            ready.connect_for_start.return_value.resolution = (2560, 1440)
            ready.prepare_game.return_value = False
            result = run_android.run_windows_daily(args, plan, Path(root), threading.Event(), lambda: False)
            self.assertEqual(result, 0)
            self.assertEqual(display.apply_resolution.call_args.args[:2], (window, (1920, 1080)))
            self.assertEqual(run_device.call_args.kwargs["expected_size"], (2560, 1440))
            display.restore_resolution.assert_not_called()

    def test_update_wait_failure_restores_the_still_open_hd_window(self):
        self.device = run_android.GameWindow(1234, 2345)
        plan = Plan("queue", ("login_rewards",), resolution="1920x1080", restore_resolution=True)
        args = Mock(platform="windows", windows_start="launcher", windows_restart=True)
        with (tempfile.TemporaryDirectory() as root, redirect_stdout(StringIO()),
              patch.object(run_android, "windows_launcher") as launcher,
              patch.object(run_android, "windows_ready") as ready,
              patch.object(run_android, "bind_tasker"),
              patch.object(run_android, "windows_login"),
              patch.object(run_android, "restore_game"),
              patch.object(run_android, "input_allowed", return_value=True),
              patch("runtime.daily_session.windows_resolution") as display):
            launcher.acquire.return_value = self.device, True
            display.apply_resolution.return_value = (1920, 1080), (1600, 900)
            display.recovery_info.return_value = {"client": [1600, 900]}
            ready.connect_for_start.return_value.resolution = (1920, 1080)
            ready.prepare_game.return_value = True
            ready.wait_closed.return_value = False
            result = run_android.run_windows_daily(args, plan, Path(root), threading.Event(), lambda: False)
            self.assertEqual(result, 3)
            ready.wait_closed.assert_called_once()
            launcher.after_update.assert_not_called()
            display.restore_resolution.assert_called_once()
            self.assertEqual(display.restore_resolution.call_args.args[:3], (self.device, (1600, 900), (1920, 1080)))

    def test_windows_startup_exception_includes_its_reason(self):
        args = Mock(platform="windows", windows_start="launcher")
        plan = Plan("queue", ("login_rewards",))
        with (tempfile.TemporaryDirectory() as root, patch("run_android.foreground_lock"),
              patch("run_android.windows_launcher.acquire", side_effect=ValueError("启动配置无效")),
              patch("routine.runner.emit_event") as events):
            self.assertEqual(run_android.run_windows_daily(args, plan, Path(root), threading.Event(), lambda: False), 1)
        self.assertIn("启动配置无效", events.call_args.kwargs["reason"])

    def test_partial_success_never_closes(self):
        self.run_info.results.clear()
        with self.session(close_game=True) as session:
            session.complete(0, close=True)
        self.api.close_game.assert_not_called()

    def test_hd_restore_failure_preserves_the_original_error_and_the_restore_error(self):
        self.run_info.plan = Plan("queue", ("login_rewards",), resolution="1920x1080", restore_resolution=True)
        with patch("runtime.daily_session.windows_resolution") as display:
            display.apply_resolution.return_value = (1920, 1080), (1600, 900)
            display.restore_resolution.side_effect = Blocked("窗口暂时不可用")
            for error in (Blocked("等待网易登录超时"), RuntimeError("游戏窗口截图无效")):
                with self.subTest(error=error), self.assertRaisesRegex(Blocked, f"{error}.*未能恢复原分辨率.*窗口暂时不可用"):
                    with DailyGameSession(self.run_info, self.device, windows=True):
                        raise error
            with self.assertRaises(Cancelled), DailyGameSession(self.run_info, self.device, windows=True):
                raise Cancelled()
            self.assertIn("窗口暂时不可用", self.run_info.event.call_args.args[1])
            self.assertFalse(self.run_info.retryable)
            self.run_info.state, self.run_info.reason = "failed", "领取奖励失败"
            with self.assertRaisesRegex(Blocked, "领取奖励失败.*未能恢复原分辨率.*窗口暂时不可用"):
                with DailyGameSession(self.run_info, self.device, windows=True) as session:
                    session.complete(1, close=True)

    def test_unverified_exit_is_blocked(self):
        self.api.close_game.return_value = False
        with self.assertRaises(Blocked), self.session(close_game=True) as session:
            session.complete(0, close=True)
        self.api.close_game.assert_called_once()
        self.assertFalse(any(call.args[0] == "game_closed" for call in self.run_info.event.call_args_list))

    def test_hd_resolution_reaches_windows_daily_only(self):
        argv = ("runner --task daily --platform windows --execute --windows-start launcher "
                "--resolution 2560x1440 --restore-resolution")
        with (patch.object(sys, "argv", argv.split()), patch.object(run_android, "configure_utf8_stdio"),
              patch.object(run_android, "Toolkit"), patch.object(run_android.windows_launcher, "prepare_dpi"),
              patch.object(run_android, "run_windows_daily", return_value=0) as launch):
            self.assertEqual(run_android.main(), 0)
            self.assertEqual(launch.call_args.args[1].resolution, "2560x1440")
            self.assertTrue(launch.call_args.args[1].restore_resolution)
            self.assertFalse(launch.call_args.args[1].close_game)
        from daily.tasks import HANDLERS
        catalog = run_android.Catalog(ROOT, set(HANDLERS))
        scheduled = {"tasks": ["login_rewards"], "auto_start": True, "resolution": "1600x900"}
        self.assertFalse(catalog.queue(scheduled).restore_resolution)
        self.assertTrue(catalog.queue({**scheduled, "restore_resolution": True}).restore_resolution)
        with self.assertRaises(ValueError):
            catalog.queue(scheduled, platform="windows")
        with self.assertRaises(ValueError):
            catalog.queue({"tasks": ["login_rewards"], "restore_resolution": True})
        with self.assertRaises(ValueError):
            catalog.queue({"tasks": ["login_rewards"], "auto_start": True, "resolution": "2560x1440"})

    def test_cli_options(self):
        def parse(args):
            with patch.object(sys, "argv", ["runner", *args.split()]), redirect_stderr(StringIO()):
                return run_android.parse_args()

        daily = "--task daily --execute "
        self.assertTrue(parse(daily + "--auto-start --resolution 1600x900 --restore-resolution").restore_resolution)
        self.assertFalse(parse(daily + "--auto-start --resolution 1600x900").restore_resolution)
        for size in ("1280x720", "1600x900", "1920x1080"):
            args = parse(daily + f"--auto-start --resolution {size} --close-game --restore-resolution")
            self.assertEqual(args.resolution, size)
            self.assertTrue(args.close_game and args.restore_resolution)
        windows = daily + "--platform windows --windows-start launcher --windows-close "
        self.assertIsNone(parse(windows).resolution)
        for size in ("1280x720", "1920x1080", "2560x1440"):
            args = parse(windows + f"--resolution {size} --restore-resolution")
            self.assertEqual(args.resolution, size)
            self.assertTrue(args.restore_resolution)
        for invalid in ("--task daily --close-game", "--task dungeon --execute --close-game",
                        daily + "--resolution 1600x900", daily + "--auto-start --resolution 1024x768",
                        daily + "--auto-start --restore-resolution",
                        daily + "--close-game --restore-resolution", daily + "--schedule x --close-game",
                        daily + "--auto-start --resolution 2560x1440", windows + "--resolution 3840x2160",
                        windows + "--resolution 1600x900", windows + "--close-game"):
            with self.subTest(invalid=invalid), self.assertRaises(SystemExit):
                parse(invalid)


class AndroidSessionTests(unittest.TestCase):
    def setUp(self):
        self.device = Mock(adb_path="adb", address="selected")
        self.stopped = Mock(return_value=False)
        self.override = ""
        self.rotation = 0
        self.physical = "1536x864"
        self.identity = "1234"
        self.user = "10"
        self.writes = []
        self.boot = "12345678-abcd-1234-abcd-123456789abc"
        self.enterContext(patch("runtime.game_display.subprocess.check_output", side_effect=self.adb))
        self.enterContext(patch("runtime.android_session.time.sleep"))

    def adb(self, cmd, **kwargs):
        self.assertEqual(cmd[:4], ["adb", "-s", "selected", "shell"])
        args = cmd[4:]
        if args == ["cat", "/proc/sys/kernel/random/boot_id"]:
            return self.boot.encode()
        if args == ["dumpsys", "display"]:
            axes = (self.override or self.physical).split("x")
            size = " x ".join(reversed(axes) if self.rotation % 2 else axes)
            return (f'mOverrideDisplayInfo=DisplayInfo{{displayId 18, uniqueId "local:{self.identity}", '
                    f'real {size}, rotation {self.rotation}}}').encode()
        if args == ["dumpsys", "activity", "activities"]:
            return ("Display #0 (activities\n topResumedActivity=ActivityRecord{u0 other.app/Main}\n"
                    f"Display #18 (activities\n topResumedActivity=ActivityRecord{{u{self.user} com.netease.yzs/Main}}").encode()
        if args == ["wm", "help"]:
            if self.rotation:
                raise subprocess.CalledProcessError(255, cmd, output=b"size [reset|WxH|WdpxHdp] [-d DISPLAY_ID]")
            return b"size [reset|WxH] [-d DISPLAY_ID]"
        if args == ["wm", "size", "-d", "18"]:
            return (f"Physical size: {self.physical}" + (f"\nOverride size: {self.override}" if self.override else "")).encode()
        if args[:2] == ["wm", "size"] and args[3:] == ["-d", "18"]:
            self.writes.append(args[2])
            self.override = "" if args[2] == "reset" else args[2]
            return b""
        if args == ["am", "force-stop", "--user", "10", "com.netease.yzs"]:
            self.writes.append("stop")
            return b""
        if args == ["dumpsys", "package", "com.netease.yzs"]:
            return b"Package [com.netease.yzs]\n User 10: installed=true stopped=true"
        self.fail(f"Unexpected ADB command {cmd}")

    def test_interrupted_resize_is_reconciled_only_with_unchanged_display_and_permission(self):
        for change in ("none", "user", "device", "disabled", "already-restored"):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as root, redirect_stdout(StringIO()):
                self.override = ""
                self.writes.clear()
                plan = Plan("queue", ("scan_missions",), auto_start=True, resolution="1600x900", restore_resolution=True)
                def session(journal):
                    run = run_android.RoutineRunner(journal.plan, journal, self.stopped)
                    return DailyGameSession(run, self.device, windows=False)
                with closing(run_android.Journal(Path(root), plan, self.device.address)) as first:
                    session(first).__enter__()  # Simulate process loss without __exit__.
                    self.assertIsNotNone(first.pending_display(self.device.address))
                if change == "user":
                    self.override = "1920x1080"
                elif change == "device":
                    self.boot = "abcdefab-abcd-1234-abcd-123456789abc"
                elif change == "disabled":
                    plan = Plan("queue", plan.tasks)
                elif change == "already-restored":
                    self.override = ""
                with closing(run_android.Journal(Path(root), plan, self.device.address)) as next_run:
                    next_run.recover_interrupted()
                    if change in ("none", "already-restored"):
                        session(next_run)._recover_interrupted()
                    else:
                        with self.assertRaisesRegex(Blocked, "手动核对"):
                            with session(next_run):
                                self.fail("unverified display")
                    self.assertIsNone(next_run.pending_display(self.device.address))
                    self.assertEqual(self.writes, ["1600x900", "reset"] if change == "none" else ["1600x900"])

    def test_supported_android_sizes_are_preserved_without_wm_writes(self):
        for width, height in ((1280, 720), (1600, 900), (1920, 1080)):
            with self.subTest(width=width):
                self.override = f"{width}x{height}"
                fallback = (1280, 720) if width != 1280 else (1920, 1080)
                result = android_session.apply_resolution(self.device, fallback, self.stopped)
                self.assertEqual(result, ((width, height), None))
                self.assertEqual(self.writes, [])

    def test_restore_physical_or_previous_override(self):
        for physical, previous, size, write in (("1536x864", "", (1600, 900), "1600x900"),
                                                ("1280x720", "1536x864", (1280, 720), "reset"),
                                                ("1280x720", "2560x1440", (1920, 1080), "1920x1080")):
            with self.subTest(previous=previous, size=size):
                self.physical = physical
                self.override = previous
                self.writes.clear()
                effective, before = android_session.apply_resolution(self.device, size, self.stopped)
                self.assertEqual(effective, size)
                self.assertEqual(android_session.apply_resolution(self.device, size, self.stopped), (size, None))
                android_session.restore_resolution(self.device, before, size, self.stopped)
                self.assertEqual(self.writes, [write, previous or "reset"])
        with self.assertRaises(Blocked):
            android_session.apply_resolution(self.device, (2560, 1440), self.stopped)

    def test_mumu_rotated_display_uses_natural_axes_only_for_wm(self):
        self.physical = "864x1536"
        for self.rotation, previous in ((1, ""), (3, "1440x2560")):
            self.override = previous
            self.writes.clear()
            effective, before = android_session.apply_resolution(self.device, (1920, 1080), self.stopped)
            self.assertEqual(effective, (1920, 1080))
            self.assertEqual(android_session.apply_resolution(self.device, (1280, 720), self.stopped), (effective, None))
            android_session.restore_resolution(self.device, before, (1920, 1080), self.stopped)
            self.assertEqual(self.writes, ["1080x1920", previous or "reset"])

    def test_stop_after_resize_rolls_back(self):
        with self.assertRaises(Cancelled):
            android_session.apply_resolution(self.device, (1600, 900), lambda: bool(self.override))
        self.assertEqual(self.writes, ["1600x900", "reset"])

    def test_do_not_overwrite_newer_resolution(self):
        _, before = android_session.apply_resolution(self.device, (1600, 900), self.stopped)
        self.override = "1920x1080"
        with self.assertRaises(Blocked):
            android_session.restore_resolution(self.device, before, (1600, 900), self.stopped)
        self.assertEqual(self.writes, ["1600x900"])

    def test_close_only_original_user_and_display(self):
        expected = android_session.capture_target(self.device, self.stopped)
        for self.identity, self.user in (("9999", "10"), ("1234", "11")):
            with self.assertRaises(Blocked):
                android_session.apply_resolution(self.device, (1600, 900), self.stopped, expected=expected)
            with self.assertRaises(Blocked):
                android_session.close_game(self.device, self.stopped, expected=expected)
        self.assertEqual(self.writes, [])
        self.identity, self.user = "1234", "10"
        self.assertTrue(android_session.close_game(self.device, self.stopped, expected=expected))
        self.assertEqual(self.writes, ["stop"])
