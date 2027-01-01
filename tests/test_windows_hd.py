from __future__ import annotations

import ctypes
from contextlib import ExitStack, redirect_stderr
import io
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import run_android as runner  # noqa: E402
from maa.define import OCRResult, Rect  # noqa: E402
from daily.observation import Word  # noqa: E402
from routine.device import Blocked, Cancelled  # noqa: E402
from runtime import windows_hd as hd, windows_launcher as launcher, windows_ready as ready  # noqa: E402


WINDOW = hd.GameWindow(100, 456)


class WindowsHdTests(unittest.TestCase):
    def test_login_requires_visible_dialog_owned_by_the_selected_unity_window(self):
        with (patch.object(sys, "platform", "win32"), patch.object(ctypes, "windll", create=True) as dll,
              patch.object(hd, "_owner", side_effect=lambda hwnd: 999 if hwnd == 202 else WINDOW.pid)):
            user = dll.user32
            user.FindWindowExW.side_effect = [201, 202, 203, None, 203, 204, None, 204, 205]
            user.IsWindowVisible.side_effect = lambda hwnd: hwnd.value != 201
            user.GetWindow.side_effect = lambda hwnd, flag: 101 if hwnd.value == 203 else WINDOW.hwnd
            self.assertIsNone(hd.login_window(WINDOW))
            self.assertEqual(hd.login_window(WINDOW), hd.GameWindow(204, WINDOW.pid))
            with self.assertRaisesRegex(RuntimeError, "多个网易登录窗口"):
                hd.login_window(WINDOW)
            for call in user.FindWindowExW.call_args_list:
                self.assertEqual(call.args[2:], ("MPAY_LOGIN", None))
            self.assertEqual(user.GetWindow.call_args.args[1], 4)

    def test_probe_never_reports_the_title_behind_a_login_window(self):
        with (patch.object(runner, "login_window", return_value=hd.GameWindow(200, WINDOW.pid)),
              patch.object(runner, "create_tasker") as create):
            self.assertEqual(runner.probe_windows_ocr(Mock(), WINDOW), (0, ready.NETEASE_LOGIN))
            create.assert_not_called()

    def test_probe_masks_hd_corner_for_ocr_only(self):
        image = np.full((720, 1280, 3), 255, dtype=np.uint8)
        with (patch.object(runner, "login_window", return_value=None),
              patch.object(runner, "create_tasker"), patch.object(ready, "words_on_screen", return_value=[]) as ocr):
            self.assertEqual(runner.probe_windows_ocr(Mock(cached_image=image), WINDOW)[0], 0)
        ocr.assert_called_once()
        self.assertFalse(ocr.call_args.args[1][:10, 1192:].any())
        self.assertTrue((image == 255).all())

    def test_probe_rechecks_solo_menu_labels_on_the_cached_frame(self):
        image = np.zeros((720, 1280, 3), dtype=np.uint8)
        image[665:690, 240:300] = 255
        controller = Mock(cached_image=image)
        words = [Word("单人模式", 1, (94, 51)), Word("单人模式", 1, (269, 680)), Word("主界面", 1, (639, 681)),
                 Word("店", 1, (893, 681)), Word("电脑对战", .918, (251, 492))]
        lines = {(851, 665, 70, 30): [Word("商店", 1, (886, 680))],
                 (110, 476, 275, 32): [Word("电脑对战", .999, (247, 492))]}

        def recognize(tasker, frame, line=None):
            self.assertIs(frame, image)
            return lines[line] if line else words

        with (patch.object(runner, "login_window", return_value=None), patch.object(runner, "create_tasker"),
              patch.object(ready, "words_on_screen", side_effect=recognize)):
            self.assertEqual(runner.probe_windows_ocr(controller, WINDOW), (len(words), ready.READY))
        controller.post_screencap.assert_not_called()
        controller.post_click.assert_not_called()

    def test_login_prevents_automatic_close(self):
        with (patch.object(hd, "game_windows", return_value=[WINDOW]),
              patch.object(hd, "input_allowed", return_value=True),
              patch.object(hd, "login_window", return_value=hd.GameWindow(200, WINDOW.pid)),
              patch.object(ctypes, "windll", create=True) as dll):
            with self.assertRaisesRegex(Blocked, "网易登录"):
                ready.close_started_game(WINDOW, lambda: False)
            dll.user32.PostMessageW.assert_not_called()

    def test_integrity_check_fails_closed_without_elevation(self):
        for source, target, allowed in ((8192, 12288, False), (None, 8192, False), (12288, None, False),
                                        (8192, 8192, True), (12288, 8192, True), (12288, 12288, True)):
            with self.subTest(source=source, target=target), \
                    patch.object(hd, "integrity_level", side_effect=[source, target]):
                self.assertEqual(hd.input_allowed(WINDOW), allowed)

    def test_filter_by_title_class_and_executable(self):
        def item(hwnd, name=hd.GAME_TITLE, cls=hd.GAME_CLASS):
            return SimpleNamespace(hwnd=hwnd, window_name=name, class_name=cls)

        windows = [item(100), item(ctypes.c_void_p(110)), item(120), item(130, "MuMu安卓设备"),
                   item(140, launcher.TITLE), item(150, cls="OtherClass")]
        with patch.object(sys, "platform", "win32"), patch.object(hd.Toolkit, "find_desktop_windows", return_value=windows), \
                patch.object(hd, "_owner", return_value=456), patch.object(hd, "process_path",
                    side_effect=[hd.GAME_TITLE + ".exe", hd.GAME_TITLE + ".o", "MuMuNxDevice.exe"]):
            self.assertEqual(hd.game_windows(), [WINDOW, hd.GameWindow(110, 456)])

    def test_require_explicit_selection_and_recheck_process(self):
        with patch.object(hd, "game_windows", return_value=[WINDOW, hd.GameWindow(200, 678)]):
            self.assertRaises(RuntimeError, hd.choose_window)
            self.assertRaises(RuntimeError, hd.choose_window, WINDOW.hwnd, 999)
            self.assertRaises(RuntimeError, hd.choose_window, 300)
            self.assertEqual(hd.choose_window(WINDOW.hwnd, WINDOW.pid), WINDOW)

    def test_only_background_capture_with_nonblank_frame(self):
        blank = np.zeros((40, 80, 3), dtype=np.uint8)
        frame = blank.copy()
        frame[20:] = 160
        self.assertFalse(hd.valid_frame(None))
        self.assertFalse(hd.valid_frame(blank))
        with patch.object(hd, "check_window"), patch.object(hd.time, "sleep"), \
                patch.object(hd, "Win32Controller") as factory:
            ctrl = factory.return_value
            ctrl.post_screencap.return_value.wait.return_value.get.side_effect = [blank, blank, blank, frame]
            self.assertIs(hd.connect_windows(WINDOW), ctrl)
            self.assertEqual([c.args for c in factory.call_args_list], [
                (WINDOW.hwnd, mode, hd.Input.PostMessage, hd.Input.PostMessage)
                for mode in (hd.Capture.FramePool, hd.Capture.PrintWindow)
            ])

    def test_cli_rejects_cross_platform_flags(self):
        for args in (["--serial", "123", "--platform", "windows"], ["--adb", "a", "--platform", "windows"],
                     ["--hwnd", "100"], ["--list-windows"], ["--platform", "windows", "--window-pid", "9"]):
            with self.subTest(args=args), patch.object(sys, "argv", ["run", *args]), redirect_stderr(io.StringIO()):
                self.assertRaises(SystemExit, runner.parse_args)

    def test_pc_probe_blocks_before_capture_when_input_permissions_are_insufficient_or_unknown(self):
        for platform in (runner.Platform.WINDOWS, runner.Platform.STEAM, runner.Platform.EPIC):
            for source, target, reason in ((8192, 12288, "输入权限不足"), (None, 8192, "无法确认输入权限"),
                                           (12288, None, "无法确认输入权限")):
                window = hd.GameWindow(WINDOW.hwnd, WINDOW.pid, platform)
                with (self.subTest(platform=platform, source=source, target=target),
                      patch.object(sys, "argv", ["run", "--platform", platform.value]),
                      patch.object(runner, "configure_utf8_stdio"), patch.object(runner, "prepare_platform"),
                      patch.object(runner, "choose_window", return_value=window),
                      patch.object(hd, "integrity_level", side_effect=[source, target]),
                      patch.object(runner, "connect_windows") as connect, patch.object(runner, "restore_game") as restore,
                      patch.object(runner, "emit_event") as emit):
                    self.assertEqual(runner.main(), 3)
                    connect.assert_not_called()
                    restore.assert_not_called()
                    self.assertEqual(emit.call_args.args[0], "window_probe")
                    self.assertEqual(emit.call_args.kwargs["state"], "blocked")
                    self.assertIn("请以管理员身份重启助手", emit.call_args.args[1])
                    self.assertIn(reason, emit.call_args.args[1])

    def test_windows_paths_never_discover_or_connect_android(self):
        with ExitStack() as stack:
            def stub(name, **kw):
                return stack.enter_context(patch.object(runner, name, **kw))
            forbidden = [stub(name, side_effect=AssertionError("ADB must not run"))
                         for name in ("choose_device", "connect_daily_controller")]
            folder = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            stack.enter_context(patch.object(hd.Toolkit, "init_option"))
            stub("configure_utf8_stdio")
            stub("data_directory", return_value=folder)
            stub("game_windows", return_value=[WINDOW])
            pick = stub("choose_window", return_value=WINDOW)
            connect = stub("connect_windows")
            stub("check_window")
            level = stack.enter_context(patch.object(hd, "integrity_level", return_value=8192))
            screenshot = stub("save_screenshot", return_value=(1280, 720))
            probe = stub("probe_windows_ocr", return_value=(3, ready.TITLE))
            create = stub("create_tasker")
            emit = stub("emit_event")

            def run(*args):
                with patch.object(sys, "argv", ["run", "--platform", "windows", *args]):
                    return runner.main()

            self.assertEqual(run("--list-windows"), 0)
            connect.assert_not_called()
            self.assertEqual(emit.call_args.args[0], "game_window")
            self.assertEqual(run("--task", "daily", "--hwnd", "0x64", "--window-pid", "456"), 0)
            pick.assert_called_once_with(100, 456, platform=runner.Platform.WINDOWS)
            probe.assert_called_once_with(connect.return_value, WINDOW)
            connect.assert_called_once_with(WINDOW, mouse=hd.Input.PostMessage)
            self.assertIn("1280×720 · OCR 3 处文字", emit.call_args.args[1])
            level.return_value = None
            self.assertRaisesRegex(RuntimeError, "权限", run, "--execute")
            screenshot.return_value = (1000, 720)
            self.assertRaisesRegex(RuntimeError, "16:9", run, "--execute")
            self.assertTrue((folder / "windows").is_dir())
            create.assert_not_called()
            pick.side_effect = RuntimeError("没有窗口")
            self.assertRaisesRegex(RuntimeError, "没有窗口", run)
            for adb in forbidden:
                adb.assert_not_called()

    def test_closed_window_stops_task(self):
        stopped = threading.Event()
        with patch.object(hd, "_owner", return_value=777), patch.object(runner, "request_task_stop") as stop:
            self.assertRaises(Blocked, runner.wait_task_interruptibly,
                              Mock(), SimpleNamespace(done=False), 0.01, stopped, WINDOW)
            self.assertFalse(stopped.is_set())
            stop.assert_called_once()

    def test_launcher_requires_unique_confident_button_in_expected_area(self):
        tasker = Mock()
        result = tasker.post_recognition.return_value.wait.return_value.get.return_value
        image = np.zeros((720, 1280, 3), dtype=np.uint8)
        button = OCRResult(Rect(1020, 592, 110, 32), 0.99, "开始游戏")
        def detect(*hits):
            result.nodes = [SimpleNamespace(recognition=SimpleNamespace(filtered_results=hits))]
            return launcher.start_button(tasker, image)
        self.assertEqual(detect(button), (1075, 608))
        self.assertRaises(RuntimeError, detect)
        self.assertRaises(RuntimeError, detect, button, button)
        self.assertRaises(RuntimeError, detect, OCRResult(button.box, 0.75, button.text))
        self.assertRaises(RuntimeError, detect, OCRResult(button.box, 1, "登录"))
        self.assertRaises(RuntimeError, detect, OCRResult(Rect(50, 30, 110, 32), 1, button.text))

    def test_launcher_probe_and_insufficient_permissions_never_click(self):
        with patch.object(hd, "connect_windows") as connect, \
                patch.object(launcher, "create_tasker"), patch.object(launcher, "start_button", return_value=(1075, 608)), \
                patch.object(hd, "input_allowed", return_value=False):
            launcher.start_once(Path(), WINDOW, click=False, foreground=False, stopped=lambda: False)
            self.assertRaises(Blocked, launcher.start_once, Path(), WINDOW,
                              click=True, foreground=False, stopped=lambda: False)
            connect.return_value.post_click.assert_not_called()
