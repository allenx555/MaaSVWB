"""Auto HDR checks must apply only to the selected game's actual monitor."""
from __future__ import annotations

from argparse import Namespace
from contextlib import closing, redirect_stdout
import ctypes as ct
import io
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import run_android as runner  # noqa: E402
from routine.device import Blocked, Cancelled, DeviceLease  # noqa: E402
from runtime import windows_hd as hd, windows_hdr as hdr  # noqa: E402


STEAM = hd.GameWindow(72, 73, runner.Platform.STEAM)
EPIC = hd.GameWindow(74, 75, runner.Platform.EPIC)
EXE = r"D:\SteamLibrary\steamapps\common\ShadowverseWB\ShadowverseWB.exe"


class HdrTests(unittest.TestCase):
    def test_application_preference_overrides_global_even_with_other_flags(self):
        for value, default, expected in (
            ("2096", 1, False), ("48", 1, False), ("2097", 1, True), ("2097", 0, False),
            ("6193", 0, True), ("4147", 0, True), ("bad", 1, True), ("", 0, False),
            ("4294967296", 1, True), ("0", 1, False)
        ):
            with self.subTest(flags=value, default=default):
                settings = f"AppStatus=1; AutoHDREnable={value};GpuPreference=2;"
                self.assertIs(hdr.preference(settings, f"autohdrenable={default};")[0], expected)
        self.assertFalse(hdr.preference("", "OtherAutoHDREnable=1;")[0])
        self.assertTrue(hdr.preference("", "AutoHDREnable=1;")[0])

    def test_only_window_monitor_and_active_hdr_mode_count(self):
        # Two active outputs. The first is always HDR. The game is on the second.
        user = Mock()
        user.MonitorFromWindow.return_value = 123

        def info(_monitor, target):
            target._obj.name = "DISPLAY2"
            return True

        def sizes(flags, count, modes):
            count._obj.value, modes._obj.value = 2, 4
            return 0

        def query(flags, count, paths, modes, buffer, topology):
            for i in range(2):
                paths[i].source.id = i + 1
                paths[i].target.id = i + 11
            return 0

        def read(address):
            target = address._obj
            if target.header.type == 1:
                target.name = f"DISPLAY{target.header.endpoint.id}"
                return 0
            self.assertEqual(target.header.endpoint.id, 12)
            if target.header.type == 15:
                if mode is None:
                    return 87
                target.mode = mode
            else:
                self.assertEqual(target.header.type, 9)
                target.flags = flags
            return 0

        user.GetMonitorInfoW.side_effect = info
        user.GetDisplayConfigBufferSizes.side_effect = sizes
        user.QueryDisplayConfig.side_effect = query
        user.DisplayConfigGetDeviceInfo.side_effect = read
        with patch.object(ct, "windll", new=SimpleNamespace(user32=user), create=True):
            for mode, flags, expected in ((0, 0, False), (1, 0, False), (2, 0, True),
                                          (None, 2, True), (None, 6, False), (None, 0, False)):
                self.assertIs(hdr.display_hdr(STEAM.hwnd), expected)
            user.MonitorFromWindow.return_value = None
            self.assertIsNone(hdr.display_hdr(STEAM.hwnd))

    def test_disabled_unavailable_or_sdr_does_not_block(self):
        for monitor, auto, state in ((True, False, "auto_off"), (False, True, "display_off"),
                                     (None, True, "unknown")):
            with (self.subTest(monitor=monitor, auto=auto), patch.object(sys, "platform", "win32"),
                  patch.object(hd, "process_path", return_value=EXE),
                  patch.object(hdr, "_preferences", return_value=(auto, "跟随系统")),
                  patch.object(hdr, "display_hdr", return_value=monitor) as display,
                  patch.object(hdr, "emit_event") as event):
                hdr.require_sdr(STEAM, report=True)
                display.assert_called_once_with(STEAM.hwnd)
                self.assertEqual(event.call_args.kwargs["state"], state)
        with (patch.object(sys, "platform", "win32"), patch.object(hd, "process_path", side_effect=OSError),
              patch.object(hdr, "emit_event") as event):
            hdr.require_sdr(STEAM, report=True)
            self.assertEqual(event.call_args.kwargs["state"], "unknown")

    def test_hdr_stops_before_any_connection_or_mouse_input_on_pc_clients(self):
        hd_client = hd.GameWindow(101, 102)
        for window, execute, task in ((EPIC, True, "puzzle"), (STEAM, True, "puzzle"), (hd_client, True, "puzzle"),
                                      (STEAM, True, "tutorial"), (hd_client, True, "tutorial"),
                                      (STEAM, False, "puzzle")):
            args = Namespace(platform=window.platform.value, execute=execute, task=task)
            solution = "tutorial_spec_latest_sephie" if task == "tutorial" else "puzzle_047"
            log = io.StringIO()
            with (patch.object(sys, "platform", "win32"), patch.object(hd, "process_path", return_value=EXE),
                  patch.object(hd, "integrity_level", return_value=8192),
                  patch.object(hdr, "_preferences", return_value=(True, "跟随系统")) as preference,
                  patch.object(hdr, "display_hdr", return_value=True), patch.object(runner, "connect_windows") as connect,
                  patch.object(runner, "restore_game") as restore, patch.object(runner, "create_tasker") as submit,
                  redirect_stdout(log), self.assertRaisesRegex(Blocked, "自动 HDR")):
                runner.run_device(args, window, solution, threading.Event(), None, lease=DeviceLease(window.address))
            preference.assert_called_once_with(EXE)
            connect.assert_not_called()
            restore.assert_not_called()
            submit.assert_not_called()
            self.assertIn('"state": "enabled"', log.getvalue())
            self.assertIn("[警告]", log.getvalue())
            self.assertIn("重启游戏", log.getvalue())
            self.assertIn("已停止任务", log.getvalue())
            self.assertNotIn("SteamLibrary", log.getvalue())

    def test_title_and_automatic_daily_block_before_login_or_resolution_changes(self):
        for game in (STEAM, EPIC, hd.GameWindow(88, 99)):
            for task in ("launch", "daily"):
                platform = game.platform.value
                route = platform if game.platform.international else "launcher"
                flags = ["run", "--platform", platform, "--task", task, "--windows-start", route, "--execute"]
                if task == "daily":
                    flags.extend(["--daily-tasks", "scan_missions", "--resolution", "1920x1080"])
                output = io.StringIO()
                with (self.subTest(platform=platform, task=task), TemporaryDirectory() as tmp,
                      patch.object(sys, "argv", flags), patch.object(runner, "configure_utf8_stdio"),
                      patch.object(runner, "data_directory", return_value=Path(tmp)),
                      patch.object(runner.Toolkit, "init_option"),
                      patch.object(runner.windows_launcher, "prepare_dpi"),
                      patch.object(runner.windows_launcher, "acquire", return_value=(game, False)),
                      patch.object(hdr, "warning", return_value="检测到自动 HDR 已开启") as guard,
                      patch.object(runner.windows_login.SavedLogin, "enter") as login,
                      patch.object(runner.SteamSession, "check") as steam_check,
                      patch.object(runner, "require_epic_game") as epic_check,
                      patch.object(runner, "DailyGameSession") as resize,
                      patch.object(runner.windows_ready, "connect_for_start") as connect,
                      redirect_stdout(output)):
                    self.assertNotEqual(runner.main(), 0)
                    guard.assert_called_once_with(game, report=True)
                    for operation in (login, steam_check, epic_check, resize, connect):
                        operation.assert_not_called()
                    self.assertIn("[警告] 检测到自动 HDR 已开启", output.getvalue())
                    if task == "daily":
                        result, = (Path(tmp) / platform / "results").glob("*.json")
                        summary = json.loads(result.read_text(encoding="utf-8"))
                        self.assertEqual(summary["state"], "blocked")
                        self.assertIn("自动 HDR", str(summary))

    def test_hdr_enabled_during_task_revokes_input_and_stops_maa(self):
        stopped = threading.Event()
        lease = DeviceLease(STEAM.address)
        plan = runner.Plan("queue", ("scan_missions",))
        with (TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()),
              closing(runner.Journal(Path(tmp) / "steam", plan, STEAM.address)) as journal):
            run = runner.RoutineRunner(plan, journal, stopped.is_set)
            with (patch.object(runner.time, "monotonic", side_effect=[0, 4]),
                  patch.object(runner, "check_window"), patch.object(hdr, "warning", return_value="自动 HDR"),
                  patch.object(runner, "request_task_stop", return_value=True) as stop,
                  self.assertRaisesRegex(Blocked, "自动 HDR") as blocked):
                runner.wait_task_interruptibly(Mock(), SimpleNamespace(done=False), 0, stopped, STEAM, lease)
            stop.assert_called_once()
            self.assertTrue(lease.revoked)
            self.assertRaises(Cancelled, lease.checkpoint)
            self.assertFalse(stopped.is_set())
            run.state, run.reason = "blocked", str(blocked.exception)
            self.assertNotEqual(run.finish(False), 130)
            self.assertEqual((run.state, run.reason), ("blocked", "自动 HDR"))
