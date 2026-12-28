"""No live input or process launches. Replay only the relevant OCR observations."""
from __future__ import annotations

from contextlib import ExitStack, redirect_stderr, redirect_stdout
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, Mock, patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import run_android as runner  # noqa: E402
import start_windows_hd as hd_tool  # noqa: E402
from daily.observation import Word  # noqa: E402
from routine.device import Blocked, Cancelled, DeviceLease, InputBlocked  # noqa: E402
from routine.runner import Outcome  # noqa: E402
from runtime import windows_hd as hd, windows_launcher as launcher, windows_ready as ready  # noqa: E402
from runtime import windows_login  # noqa: E402
from runtime import windows_foreground as foreground  # noqa: E402
from runtime.backend import MaaBackend  # noqa: E402

GAME = hd.GameWindow(1234, 2345)
LAUNCHER = hd.GameWindow(2234, 3345)
RELAUNCHED = hd.GameWindow(3456, 4567)
TITLE = [Word("菜单", .99, (110, 38)), Word("用户中心", .99, (110, 99)),
         Word("平台选择", .99, (109, 157)), Word("点击开始游戏", .99, (639, 643))]
RESTART = [Word("游戏有更新请重启", .99, (637, 346)), Word("确认", .99, (639, 171)),
           Word("好的", .99, (637, 533))]


def running() -> bool:
    return False


class WindowsStartupTests(unittest.TestCase):
    def test_game_mouse_is_independent_of_login_and_launcher(self):
        with (patch.object(hd, "check_window"), patch.object(hd, "connect_windows") as connect,
              patch.object(ready, "restore_game") as restore):
            ready.connect_for_start(GAME, running, for_input=True)
            connect.assert_called_once_with(GAME, mouse=hd.Input.Seize)
            connect.reset_mock()
            ready.connect_for_start(GAME, running)
            connect.assert_called_once_with(GAME, mouse=hd.Input.PostMessage)
            restore.assert_called_once_with(GAME, running)

    def test_restore_only_the_selected_game_once_before_input(self):
        with (patch.object(hd.ctypes, "windll", create=True) as win, patch.object(foreground, "pause"),
              patch.object(hd, "input_allowed", return_value=True), patch.object(hd, "check_window") as check,
              patch.object(hd, "choose_window", return_value=RELAUNCHED) as choose):
            win.user32.IsIconic.return_value = True
            with self.assertRaises(Blocked):
                foreground.restore_game(GAME, running)
            win.user32.ShowWindowAsync.assert_not_called()
            choose.return_value = GAME
            win.user32.IsIconic.side_effect = [True, True, False]
            foreground.restore_game(GAME, running)
            win.user32.ShowWindowAsync.assert_called_once()
            check.assert_called_once_with(GAME)

    def test_game_mouse_checks_focus_before_startup_and_every_nested_input(self):
        controller = Mock(cached_image=np.zeros((720, 1280, 3)), resolution=(1920, 1080))
        context = Mock()
        context.tasker.controller = controller
        context.tasker.stopping = False
        mouse = foreground.GameMouse(GAME, controller, running)
        lease = DeviceLease(GAME.address)
        lease.pointer_guard = mouse.check
        with (patch.object(hd.ctypes, "windll", create=True) as win,
              patch.object(hd, "check_window"), patch.object(hd, "login_window", return_value=None),
              patch.object(hd, "choose_window", return_value=GAME), patch.object(hd, "input_allowed", return_value=True),
              patch.object(foreground, "check_client_size"), patch.object(foreground, "pause"),
              patch.object(foreground, "focus_window") as focus,
              patch.object(foreground, "unobstructed", return_value=False) as visible,
              patch.object(ready, "scene_reader", return_value=Mock(return_value=ready.boot_scene(TITLE))),
              patch.object(ready, "verify_input_area"), patch.object(ready, "pause")):
            win.user32.IsIconic.return_value = False
            win.user32.GetWindowLongW.return_value = 0
            win.user32.GetForegroundWindow.return_value = LAUNCHER.hwnd
            with self.assertRaisesRegex(Blocked, "未取得前台"):
                mouse.focus()
            focus.assert_called_once_with(GAME)
            win.user32.GetForegroundWindow.return_value = GAME.hwnd
            with self.assertRaisesRegex(Blocked, "遮挡"):
                ready.prepare_game(Path(), GAME, controller, running, Mock(), False, mouse=mouse)
            controller.post_click.assert_not_called()
            with lease.borrow():
                backend = MaaBackend(context, Mock())
                visible.side_effect = lambda window, image, point: point != (32, 0)
                with self.assertRaisesRegex(InputBlocked, "遮挡"):
                    backend.swipe(0, 0, 64, 0, 100)
                controller.post_swipe.assert_not_called()
                self.assertTrue(backend.tap(50, 50))
                win.user32.GetForegroundWindow.return_value = LAUNCHER.hwnd
                focus.reset_mock()
                with self.assertRaisesRegex(InputBlocked, "未取得前台"):
                    backend.tap(100, 200)
                controller.post_click.assert_called_once_with(50, 50)
                focus.assert_called_once_with(GAME)
            # An unrelated callback must not inherit the previous window's guard.
            self.assertTrue(backend.tap(100, 200))

    def test_platform_dialog_overrides_title_and_selects_only_the_requested_region(self):
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        panel = [Word("平台选择", .99, (639, 151)), Word("官网安卓区", .99, (444, 357)),
                 Word("官网iOS区", .99, (827, 357)), Word("本次登录:安卓平台", .97, (638, 417))]
        android = ready.Scene(ready.PLATFORM, (444, 357), page="官网安卓区")
        ios = ready.Scene(ready.PLATFORM, (827, 357), page="官网iOS区")
        for current, expected in (("安卓", android), ("iOS", ios)):
            words = TITLE + panel[:-1] + [Word(f"本次登录：{current}平台", .98, (640, 417))]
            self.assertEqual(ready.classify(words, frame, Mock()), expected)
            self.assertEqual(ready.classify(words, frame, Mock(), "android"), android)
            self.assertEqual(ready.classify(words, frame, Mock(), "ios"), ios)
        for altered in (panel[:-1], panel[1:], panel + [panel[1]], panel + [Word("购买", 1, (620, 391))],
                        panel[:-1] + [Word("本次登录:安卓平台", .8, (638, 417))],
                        panel[:-1] + [Word("本次登录:安卓平台", .99, (300, 417))]):
            self.assertIsNone(ready.classify(TITLE + altered, frame, Mock(), "android").button)
        home = ready.Scene(ready.READY, page="home")
        with patch.object(ready, "pause"):
            tap = Mock()
            self.assertFalse(ready.wait_for_daily(Mock(side_effect=[android, ios, ios, home, home]),
                                                  tap, running, Mock(), False))
            tap.assert_called_once_with(ios.button)
            tap.reset_mock()
            with self.assertRaisesRegex(Blocked, "不重复点击"):
                ready.wait_for_daily(Mock(return_value=android), tap, running, Mock(), False)
            tap.assert_called_once_with(android.button)

    def test_login_takes_priority_over_unity_even_if_it_appears_during_ocr(self):
        controller = Mock()
        image = np.zeros((720, 1280, 3), dtype=np.uint8)
        image[360:] = 255
        controller.post_screencap.return_value.wait.return_value.get.return_value = image
        dialog = hd.GameWindow(4567, GAME.pid)
        with (patch.object(hd, "check_window"), patch.object(ready, "create_tasker"),
              patch.object(hd, "login_window", side_effect=[dialog, None, dialog]),
              patch.object(ready, "words_on_screen", return_value=TITLE) as ocr):
            observe = ready.scene_reader(runner.PROJECT_ROOT, GAME, controller)
            self.assertEqual(observe(), ready.Scene(ready.NETEASE_LOGIN))
            controller.post_screencap.assert_not_called()
            self.assertEqual(observe(), ready.Scene(ready.NETEASE_LOGIN))
            ocr.assert_called_once()

    def test_login_interrupts_frame_pair_and_never_repeats_the_title_click(self):
        title = ready.boot_scene(TITLE)
        login = ready.Scene(ready.NETEASE_LOGIN)
        home = ready.Scene(ready.READY, page="home")
        for first, frames in (
            (4, [title, login, title, title, home, home]),
            (2, [title, title, login, title, title, home, home]),
        ):
            observe, enter = Mock(side_effect=frames), Mock()
            clicks = []
            with self.subTest(first=first), patch.object(ready, "pause"):
                self.assertFalse(ready.wait_for_daily(observe, lambda pt: clicks.append((observe.call_count, pt)),
                                                      running, Mock(), False, enter))
                self.assertEqual(clicks, [(first, (639, 643))])
                self.assertEqual(observe.call_count, len(frames))
                enter.assert_called_once_with()

    def test_late_login_prevents_click_after_geometry_check(self):
        controller = Mock()
        with (patch.object(ready, "scene_reader", return_value=Mock(return_value=ready.boot_scene(TITLE))),
              patch.object(ready, "verify_input_area"), patch.object(ready, "pause"),
              patch.object(hd, "login_window", return_value=hd.GameWindow(4567, GAME.pid))):
            with self.assertRaisesRegex(Blocked, "网易登录"):
                ready.prepare_game(Path(), GAME, controller, running, Mock(), False, mouse=Mock())
        controller.post_click.assert_not_called()

    def test_only_the_verified_popup_receives_one_dispatch_per_run(self):
        dialog = hd.GameWindow(4567, GAME.pid)
        for phase in ("ok", "changed", "moved", "account", "cancel", "failed", "timeout"):
            with self.subTest(phase=phase), ExitStack() as stack:
                def stub(module, name, **kw):
                    return stack.enter_context(patch.object(module, name, **kw))

                stub(hd, "check_window")
                stub(hd, "input_allowed", return_value=True)
                stub(hd.ctypes, "windll", create=True).user32.IsWindowEnabled.return_value = True
                popup = stub(hd, "login_window", return_value=dialog)
                stub(windows_login, "pause")
                stub(windows_login, "create_tasker")
                stub(windows_login, "check_client_size")
                connect = stub(hd, "connect_windows")
                controller = connect.return_value
                image = np.zeros((800, 720, 3), dtype=np.uint8)
                controller.cached_image = image
                second = image.copy()
                if phase == "account":
                    second[365, 233] = 255
                controller.post_screencap.return_value.wait.return_value.get.return_value = second
                controller.post_click.return_value.wait.return_value.succeeded = phase != "failed"
                stub(windows_login, "entry_point",
                     side_effect=[(360, 538), (380 if phase == "moved" else 358, 538)])
                stopped = Mock(return_value=False)
                session = windows_login.SavedLogin(Path(), stopped, Mock())
                if phase == "changed":
                    popup.side_effect = [dialog, dialog, dialog, hd.GameWindow(9876, GAME.pid)]
                elif phase == "cancel":
                    stopped.side_effect = [False, True]
                elif phase == "timeout":
                    stub(windows_login.time, "monotonic", side_effect=[0, 1, 2, 23])
                elif phase == "ok":
                    popup.side_effect = [dialog, dialog, dialog, dialog, None]
                if phase == "ok":
                    session.enter(GAME)
                else:
                    self.assertRaises(Cancelled if phase == "cancel" else Blocked, session.enter, GAME)
                connect.assert_called_once_with(dialog, mouse=hd.Input.SendMessage)
                if phase in ("ok", "failed", "timeout"):
                    popup.side_effect = None
                    with self.assertRaisesRegex(Blocked, "不重复点击"):
                        session.enter(GAME)
                    controller.post_click.assert_called_once_with(358, 538)
                else:
                    controller.post_click.assert_not_called()

    @patch("runtime.windows_ready.pause")
    def test_receipts_reach_daily_recovery_without_a_startup_click(self, _pause):
        image = np.zeros((720, 1280, 3), dtype=np.uint8)
        reader = ready.Reader(Path(__file__).resolve().parents[1] / "assets/resource/layouts/daily.json")
        for page, words in (
            ("park_receipt", [Word("获得奖励", 1, (640, 120)), Word("宝箱钥匙1把", 1, (640, 307)),
                              Word("好的", 1, (640, 556))]),
            ("login_pack_result", [Word("获得卡牌", 1, (640, 70)), Word("好的", 1, (637, 635))]),
            ("reward_receipt", [Word("领取成功", 1, (640, 120)), Word("来自礼物箱", 1, (640, 307)),
                                Word("关闭", 1, (640, 556))]),
        ):
            with self.subTest(page=page):
                scene = ready.classify(words, image, reader)
                self.assertEqual((scene.name, scene.page), (ready.READY, page))
                tap = Mock()
                self.assertFalse(ready.wait_for_daily(Mock(side_effect=[scene, scene]), tap, running, Mock(), False))
                tap.assert_not_called()
                self.assertEqual(ready.classify(words[:-1], image, reader).name, ready.UNKNOWN)

    def test_launch_requires_explicit_windows_and_rejects_daily_or_incomplete_mumu_options(self):
        launch = ["--platform", "windows", "--task", "launch", "--execute"]
        for args in (launch[:-1], launch[2:], [*launch, "--windows-restart"], [*launch, "--windows-close"],
                     [*launch, "--windows-start", "launcher", "--windows-login-platform", "ios"],
                     [*launch, "--serial", "other-session"], [*launch, "--daily-tasks", "scan_missions"],
                     [*launch, "--windows-start", "entry", "--windows-entry", "game.lnk"],
                     [*launch, "--windows-start", "mumu", "--mumu-index", "0"],
                     [*launch, "--windows-start", "mumu", "--windows-entry", str(Path.cwd() / "mumu-cli.exe")],
                     [*launch, "--windows-start", "mumu", "--windows-entry", "mumu-cli.exe", "--mumu-index", "0"]):
            with self.subTest(args=args), patch.object(sys, "argv", ["run", *args]), redirect_stderr(io.StringIO()):
                self.assertRaises(SystemExit, runner.parse_args)

    def test_title_routes_only_use_the_selected_entry_and_instance(self):
        cli = Path.cwd() / "MuMu Player" / "mumu-cli.exe"
        with patch.object(runner, "launch_windows_game", return_value=0) as start, \
                patch.object(runner, "configure_utf8_stdio"):
            for flags, config in (
                ([], launcher.Startup("launcher")),
                (["--windows-start", "launcher"], launcher.Startup("launcher")),
                (["--windows-start", "mumu"], launcher.Startup("mumu")),
                (["--windows-start", "mumu", "--windows-entry", str(cli), "--mumu-index", "4",
                  "--launcher-foreground"], launcher.Startup("mumu", cli, 4, foreground=True)),
            ):
                argv = ["run", "--platform", "windows", "--task", "launch", "--execute", *flags]
                with self.subTest(flags=flags), patch.object(sys, "argv", argv):
                    self.assertEqual(runner.main(), 0)
                    start.assert_called_once_with(config, None)
                    start.reset_mock()

    def test_sevo_cli_is_opt_in_and_separate_from_official_launcher_options(self):
        sevo = Path.cwd() / "sevo.exe"
        choices = ["--windows-start", "sevo", "--windows-entry", str(sevo)]
        launch = ["--platform", "windows", "--task", "launch", "--execute"]
        daily = ["--platform", "windows", "--task", "daily", "--execute"]
        for args in (launch, daily):
            with patch.object(sys, "argv", ["run", *args, *choices]):
                self.assertEqual(runner.parse_args().windows_start, "sevo")
        for args in (launch[:-1] + choices, launch[2:] + choices, daily + choices[:2],
                     launch + choices[:-1] + ["launcher.exe"], daily + choices + ["--launcher-foreground"],
                     launch + choices + ["--mumu-index", "0"], launch + choices + ["--windows-restart"],
                     launch + choices + ["--windows-close"], ["--platform", "windows", "--list-windows", *choices]):
            with self.subTest(args=args), patch.object(sys, "argv", ["run", *args]), redirect_stderr(io.StringIO()):
                self.assertRaises(SystemExit, runner.parse_args)
        with patch.object(runner, "launch_windows_game", return_value=0) as start, \
                patch.object(runner, "configure_utf8_stdio"), redirect_stderr(io.StringIO()):
            with patch.object(sys, "argv", ["run", *launch, *choices]):
                self.assertEqual(runner.main(), 0)
                start.assert_called_once_with(launcher.Startup("sevo", sevo), None)
            start.reset_mock()
            for flags in ([], ["--start-game", "--invoke-only"], ["--start-game", "--launcher-foreground"]):
                with patch.object(sys, "argv", ["tool", *flags, "--sevo", str(sevo)]):
                    self.assertRaises(SystemExit, hd_tool.main)
            start.assert_not_called()
            with patch.object(sys, "argv", ["tool", "--start-game", "--sevo", str(sevo)]):
                self.assertEqual(hd_tool.main(), 0)
                start.assert_called_once_with(launcher.Startup("sevo", sevo))

    def test_sevo_waits_for_unity_without_touching_the_official_launcher_or_mumu(self):
        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            path = Path(temp) / "独立 启动器" / "Sevo.exe"
            path.parent.mkdir()
            path.touch()
            config = launcher.Startup("sevo", path)
            start = stack.enter_context(patch.object(launcher.os, "startfile", create=True))
            cli = stack.enter_context(patch.object(launcher.subprocess, "run"))
            find = stack.enter_context(patch.object(launcher, "find_launcher", return_value=LAUNCHER))
            click = stack.enter_context(patch.object(launcher, "start_once"))
            stack.enter_context(patch.object(launcher, "pause"))
            stack.enter_context(redirect_stdout(io.StringIO()))
            games = stack.enter_context(patch.object(hd, "game_windows", side_effect=[[], [], [GAME], [GAME]]))
            self.assertEqual(launcher.acquire(Path(), config, None, None, running), (GAME, True))
            start.assert_called_once_with(str(path), arguments="--skip", cwd=str(path.parent))
            games.side_effect = None
            games.return_value = [GAME]
            self.assertEqual(launcher.acquire(Path(), config, None, None, running), (GAME, False))
            self.assertRaises(RuntimeError, launcher.acquire, Path(), config, GAME.hwnd, 99, running)
            games.side_effect = [[], [RELAUNCHED], [RELAUNCHED], [RELAUNCHED]]
            self.assertEqual(launcher.after_update(Path(), config, running), RELAUNCHED)
            self.assertEqual(start.call_count, 1)
            find.assert_not_called()
            click.assert_not_called()
            cli.assert_not_called()

    def test_sevo_errors_and_timeout_do_not_trigger_fallback_or_a_second_start(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(launcher.os, "startfile", create=True) as start, \
                patch.object(hd, "game_windows", return_value=[]), patch.object(launcher, "pause"), \
                patch.object(launcher, "find_launcher") as find, redirect_stdout(io.StringIO()):
            path = Path(temp) / "sevo.exe"
            config = launcher.Startup("sevo", path)
            self.assertRaises(Blocked, launcher.open_entry, config)
            self.assertRaises(ValueError, launcher.open_entry, launcher.Startup("sevo", Path("sevo.exe")))
            self.assertRaises(ValueError, launcher.open_entry, launcher.Startup("sevo", path.with_suffix(".lnk")))
            path.touch()
            self.assertRaises(Cancelled, launcher.acquire, Path(), config, None, None, lambda: True)
            start.assert_not_called()
            with patch.object(launcher.time, "monotonic", side_effect=[0, 1, 91]):
                with self.assertRaisesRegex(Blocked, "SEVO"):
                    launcher.acquire(Path(), config, None, None, running)
            start.assert_called_once()
            start.side_effect = OSError()
            self.assertRaises(Blocked, launcher.acquire, Path(), config, None, None, running)
            self.assertEqual(start.call_count, 2)
            find.assert_not_called()

    def test_launch_stops_at_two_title_frames_or_manual_prompt_without_game_input(self):
        with ExitStack() as stack:
            directory = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            stack.enter_context(redirect_stdout(io.StringIO()))
            stack.enter_context(patch.object(sys, "argv", ["run", "--platform", "windows",
                                "--task", "launch", "--execute", "--launcher-foreground"]))

            def stub(module, name, **kwargs):
                return stack.enter_context(patch.object(module, name, **kwargs))

            stub(runner, "configure_utf8_stdio")
            stub(runner, "data_directory", return_value=directory)
            stub(hd.Toolkit, "init_option")
            stub(launcher, "prepare_dpi")
            stub(ready, "pause")
            stub(runner, "check_window")
            acquire = stub(launcher, "acquire", return_value=(GAME, True))
            connect = stub(ready, "connect_for_start")
            read = stub(ready, "scene_reader").return_value
            dispatch = stub(runner, "run_device")
            adb = stub(runner, "choose_device")
            emit = stub(runner, "emit_event")
            title = ready.boot_scene(TITLE)
            read.side_effect = [title, ready.Scene(ready.UNKNOWN), title, title]
            self.assertEqual(runner.main(), 0)
            self.assertEqual(acquire.call_args.args[1], launcher.Startup("launcher", foreground=True))
            self.assertEqual(read.call_count, 4)
            self.assertEqual(emit.call_args.kwargs["scene"], ready.TITLE)
            for scene in (ready.LOGIN, ready.NETEASE_LOGIN, ready.RESTART, ready.DOWNLOAD, ready.BLOCKED, ready.READY):
                read.side_effect = [ready.Scene(scene), ready.Scene(scene)]
                self.assertEqual(runner.main(), 3)
                self.assertEqual(emit.call_args.kwargs["scene"], scene)
            dispatch.assert_not_called()
            connect.return_value.post_click.assert_not_called()
            adb.assert_not_called()

    def test_launcher_only_probe_has_no_launch_or_click_side_effect(self):
        with patch.object(sys, "argv", ["run", "--platform", "windows", "--probe-launcher"]), \
                patch.object(runner, "configure_utf8_stdio"), patch.object(hd.Toolkit, "init_option"), \
                patch.object(launcher, "find_launcher", return_value=LAUNCHER), \
                patch.object(launcher, "start_once") as check, patch.object(hd, "integrity_level", side_effect=[8192, 12288]), \
                patch.object(launcher, "open_entry") as start, patch.object(runner, "choose_device") as adb, \
                patch.object(runner, "emit_event") as emit:
            self.assertEqual(runner.main(), 0)
            self.assertFalse(check.call_args.kwargs["click"])
            self.assertFalse(check.call_args.kwargs["foreground"])
            self.assertIn("仅可读取", emit.call_args.args[1])
            self.assertIn("Runner 8192，目标 12288", emit.call_args.args[1])
            start.assert_not_called()
            adb.assert_not_called()

    def test_automatic_launch_is_not_a_probe_or_android_option(self):
        base = ["--platform", "windows", "--task", "daily", "--execute"]
        for args in (["--windows-start", "launcher"], ["--platform", "windows", "--windows-start", "running"],
                     [*base, "--windows-login-platform", "ios"],
                     ["--windows-entry", "game.lnk"], [*base, "--windows-start", "entry"],
                     [*base, "--windows-start", "mumu", "--windows-entry", "mumu-cli.exe"],
                     [*base, "--windows-start", "launcher", "--mumu-index", "0"],
                     [*base, "--windows-start", "running", "--windows-restart"],
                     [*base, "--windows-close"], [*base, "--windows-start", "entry", "--self-check"],
                     ["--probe-launcher"], ["--platform", "windows", "--probe-launcher", "--execute"]):
            with self.subTest(args=args), patch.object(sys, "argv", ["run", *args]), redirect_stderr(io.StringIO()):
                self.assertRaises(SystemExit, runner.parse_args)

    def test_live_and_stale_selections_never_start_any_entry(self):
        config = launcher.Startup("mumu", Path.cwd() / "mumu-cli.exe", 8)
        with patch.object(hd, "game_windows", return_value=[GAME]), patch.object(launcher, "find_launcher") as find, \
                patch.object(launcher, "open_entry") as open_entry:
            self.assertEqual(launcher.acquire(Path(), config, None, None, running), (GAME, False))
            self.assertRaises(RuntimeError, launcher.acquire, Path(), config, GAME.hwnd, 99, running)
            find.assert_not_called()
            open_entry.assert_not_called()

    def test_existing_launcher_does_not_launch_mumu(self):
        with patch.object(hd, "game_windows", side_effect=[[], [], [], [GAME], [GAME]]), \
                patch.object(launcher, "find_launcher", return_value=LAUNCHER), \
                patch.object(launcher, "start_once", return_value=True) as request, \
                patch.object(launcher, "pause"), patch.object(launcher, "open_entry") as entry:
            config = launcher.Startup("mumu", Path.cwd() / "mumu-cli.exe", 2)
            self.assertEqual(launcher.acquire(Path(), config, None, None, running), (GAME, True))
            request.assert_called_once()
            entry.assert_not_called()

    def test_hd_mumu_discovery_runs_only_if_both_game_and_launcher_are_absent(self):
        with (patch.object(hd, "game_windows", return_value=[GAME]) as games,
              patch.object(launcher, "find_launcher", return_value=LAUNCHER),
              patch.object(launcher, "pause"), patch.object(launcher, "detect_hd_mumu") as detect,
              patch.object(launcher, "start_once", return_value=True) as click,
              patch.object(launcher, "open_entry") as dispatch):
            config = launcher.Startup("mumu", foreground=True)
            self.assertEqual(launcher.acquire(Path(), config, None, None, running), (GAME, False))
            games.side_effect = [[], [], [], [GAME], [GAME]]
            self.assertEqual(launcher.acquire(Path(), config, None, None, running), (GAME, True))
            self.assertTrue(click.call_args.kwargs["foreground"])
            detect.assert_not_called()
            dispatch.assert_not_called()

    def test_hd_mumu_automatic_cold_start_reaches_the_hd_package_once_without_adb(self):
        with (tempfile.TemporaryDirectory() as tmp, patch.object(launcher, "find_launcher", return_value=None),
              patch.object(launcher, "pause"), patch.object(launcher.subprocess, "CREATE_NO_WINDOW", 0, create=True),
              patch.object(launcher.subprocess, "run", return_value=Mock(returncode=0, stdout=b'{"errcode":0}')) as call,
              patch.object(hd, "game_windows", side_effect=lambda: [GAME] if call.called else []),
              patch.object(runner, "choose_device") as adb, redirect_stdout(io.StringIO())):
            root = Path(tmp) / "MuMu 模拟器"
            cli = root / "nx_main/mumu-cli.exe"
            cli.parent.mkdir(parents=True)
            cli.touch()
            vm = root / "vms/MuMuPlayer-12.0-5/configs/vm_config.json"
            vm.parent.mkdir(parents=True)
            vm.write_text('{"vm":{"cpu":4}}', encoding="utf-8")
            with patch("runtime.mumu_discovery._registered_roots", return_value={root}):
                result = launcher.acquire(Path(), launcher.Startup("mumu"), None, None, running)
            self.assertEqual(result, (GAME, True))
            call.assert_called_once()
            self.assertEqual(call.call_args.args[0], [str(cli), "control", "-v", "5", "app", "launch",
                                                     "-pkg", "com.netease.yzs.hd"])
            adb.assert_not_called()

    def test_hd_mumu_no_match_stop_or_new_window_during_discovery_never_dispatch(self):
        config = launcher.Startup("mumu")
        with (patch.object(hd, "game_windows", return_value=[]) as games,
              patch.object(launcher, "find_launcher", return_value=None) as find,
              patch.object(launcher, "detect_hd_mumu", return_value=None) as detect,
              patch.object(launcher, "open_entry") as dispatch, patch.object(launcher, "pause"),
              patch.object(launcher, "start_once", return_value=True) as click):
            with self.assertRaisesRegex(Blocked, "MuMu"):
                launcher.acquire(Path(), config, None, None, running)
            detect.return_value = (Path.cwd() / "mumu-cli.exe", 4)
            self.assertRaises(Cancelled, launcher.acquire, Path(), config, None, None, Mock(side_effect=[False, True]))
            games.side_effect = [[], [GAME], [GAME]]
            self.assertEqual(launcher.acquire(Path(), config, None, None, running), (GAME, False))
            games.side_effect = [[], [], [], [], [GAME], [GAME]]
            find.side_effect = [None, LAUNCHER, LAUNCHER, LAUNCHER]
            self.assertEqual(launcher.acquire(Path(), config, None, None, running), (GAME, True))
            click.assert_called_once()
            dispatch.assert_not_called()

    def test_no_launcher_means_no_implicit_fallback(self):
        with patch.object(hd, "game_windows", return_value=[]), patch.object(launcher, "find_launcher", return_value=None), \
                patch.object(launcher, "open_entry") as entry:
            self.assertRaises(Blocked, launcher.acquire, Path(), launcher.Startup("launcher"), None, None, running)
            self.assertRaises(RuntimeError, launcher.acquire, Path(), launcher.Startup("running"), None, None, running)
            entry.assert_not_called()

    def test_launcher_update_rebinds_before_dispatch_only(self):
        replacement = hd.GameWindow(2121, 3434)
        with ExitStack() as stack:
            def stub(module, name, **kw):
                return stack.enter_context(patch.object(module, name, **kw))

            games = stub(hd, "game_windows", return_value=[])
            find = stub(launcher, "find_launcher", return_value=LAUNCHER)
            old, new = MagicMock(), MagicMock()
            connect = stub(hd, "connect_windows", side_effect=[old, new])
            stub(hd, "input_allowed", return_value=True)
            stub(hd, "valid_frame", return_value=True)
            stub(hd, "check_window")
            stub(launcher, "create_tasker")
            stub(launcher, "screen_point", return_value=(1402, 793))
            stub(launcher, "invoke_pattern", return_value=None)
            stub(launcher, "start_button", side_effect=[launcher.LauncherNotReady(), (1074, 608), (1074, 608)])
            entry = stub(launcher, "open_entry")

            def wait(seconds, stopped):
                if seconds == 1:
                    find.return_value = replacement
                if new.post_click.called:
                    games.return_value = [GAME]

            stub(launcher, "pause", side_effect=wait)
            config = launcher.Startup("launcher")
            self.assertEqual(launcher.acquire(Path(), config, None, None, running), (GAME, True))
            self.assertEqual([c.args[0] for c in connect.call_args_list], [LAUNCHER, replacement])
            old.post_click.assert_not_called()
            new.post_click.assert_called_once_with(1074, 608)
            entry.assert_not_called()

    def test_after_update_can_reuse_new_client_but_never_switches_mumu(self):
        config = launcher.Startup("mumu", Path.cwd() / "mumu-cli.exe", 2)
        with patch.object(hd, "game_windows", return_value=[]) as windows, \
                patch.object(launcher, "find_launcher", return_value=None), \
                patch.object(launcher, "pause"), patch.object(launcher, "open_entry") as entry:
            self.assertRaises(Blocked, launcher.after_update, Path(), config, running)
            windows.return_value = [RELAUNCHED]
            self.assertEqual(launcher.after_update(Path(), config, running), RELAUNCHED)
            entry.assert_not_called()

    def test_stop_requested_before_launch_or_after_recognition_prevents_input(self):
        with patch.object(launcher, "open_entry") as entry:
            self.assertRaises(Cancelled, launcher.acquire, Path(), launcher.Startup("launcher"), None, None, lambda: True)
            entry.assert_not_called()
        stopped = Mock(side_effect=[False, False, False, True])
        tap = Mock()
        with patch.object(ready, "pause"):
            self.assertRaises(Cancelled, ready.wait_for_daily, Mock(return_value=ready.boot_scene(TITLE)),
                              tap, stopped, Mock(), True)
        tap.assert_not_called()

    def test_custom_shortcut_and_explicit_mumu_routes_are_separate(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(launcher.os, "startfile", create=True) as start, \
                patch.object(launcher.subprocess, "CREATE_NO_WINDOW", 0, create=True), \
                patch.object(launcher.subprocess, "run") as call:
            shortcut = Path(temp) / "Windows HD.lnk"
            shortcut.touch()
            launcher.open_entry(launcher.Startup("entry", shortcut))
            start.assert_called_once_with(str(shortcut))
            call.assert_not_called()
            cli = Path(temp) / "mumu-cli.exe"
            cli.touch()
            call.return_value = Mock(returncode=0, stdout=b'{"errcode":0}')
            launcher.open_entry(launcher.Startup("mumu", cli, 7))
            self.assertEqual(call.call_args.args[0], [str(cli), "control", "-v", "7", "app", "launch",
                                                     "-pkg", "com.netease.yzs.hd"])
            call.return_value.stdout = b'{"errcode":1}'
            self.assertRaises(Blocked, launcher.open_entry, launcher.Startup("mumu", cli, 7))
            self.assertRaises(ValueError, launcher.open_entry, launcher.Startup("mumu", shortcut, 0))

    def test_launcher_race_and_ambiguous_result_never_double_click(self):
        with ExitStack() as stack:
            controller = stack.enter_context(patch.object(hd, "connect_windows")).return_value
            for name, value in (("input_allowed", True), ("check_window", None), ("game_windows", []),
                                ("valid_frame", True)):
                stack.enter_context(patch.object(hd, name, return_value=value))
            for name, value in (("create_tasker", None), ("start_button", (1074, 608)),
                                ("screen_point", (1402, 793)), ("find_launcher", LAUNCHER)):
                stack.enter_context(patch.object(launcher, name, return_value=value))
            pattern = stack.enter_context(patch.object(launcher, "invoke_pattern"))
            pattern.return_value.Invoke.side_effect = OSError()
            self.assertRaises(Blocked, launcher.start_once, Path(), LAUNCHER, click=True,
                              foreground=False, stopped=running)
            pattern.return_value.Invoke.assert_called_once()
            controller.post_click.assert_not_called()
            pattern.return_value = None
            self.assertRaises(Blocked, launcher.start_once, Path(), LAUNCHER, click=True,
                              foreground=False, stopped=running, invoke_only=True)
            controller.post_click.assert_not_called()
            self.assertTrue(launcher.start_once(Path(), LAUNCHER, click=True, foreground=False, stopped=running))
            controller.post_click.assert_called_once_with(1074, 608)
            with patch.object(hd, "game_windows", return_value=[GAME]):
                self.assertFalse(launcher.start_once(Path(), LAUNCHER, click=True, foreground=False, stopped=running))
            controller.post_click.assert_called_once()

    def test_launcher_automation_requires_unique_button_in_same_process_over_ocr_box(self):
        com = MagicMock()
        com.GetModule.return_value.UIA_ButtonControlTypeId = 50000
        button = MagicMock(CurrentIsEnabled=True, CurrentIsOffscreen=False, CurrentProcessId=LAUNCHER.pid,
                           CurrentName="开 始 游 戏", CurrentControlType=50000)
        button.GetCurrentPropertyValue.return_value = True
        button.CurrentBoundingRectangle = Mock(left=300, top=150, right=500, bottom=230)
        root = com.CreateObject.return_value.ElementFromHandle.return_value
        root.CurrentProcessId = LAUNCHER.pid
        root.CurrentNativeWindowHandle = LAUNCHER.hwnd
        root.CurrentBoundingRectangle = Mock(left=0, top=0, right=1100, bottom=700)
        items = root.FindAll.return_value
        items.Length = 1
        items.GetElement.return_value = button
        with patch.object(launcher, "import_module", return_value=com):
            pattern = launcher.invoke_pattern(LAUNCHER, 425, 179)
            self.assertIs(pattern, button.GetCurrentPattern.return_value.QueryInterface.return_value)
            pattern.Invoke.assert_not_called()
            self.assertRaises(Blocked, launcher.invoke_pattern, LAUNCHER, 45, 193)
            button.CurrentName = ""
            self.assertRaises(Blocked, launcher.invoke_pattern, LAUNCHER, 425, 179)
            button.CurrentName = "退出"
            self.assertRaises(Blocked, launcher.invoke_pattern, LAUNCHER, 425, 179)
            button.CurrentName = "开始游戏"
            button.CurrentIsOffscreen = True
            self.assertRaises(Blocked, launcher.invoke_pattern, LAUNCHER, 425, 179)
            button.CurrentIsOffscreen = False
            button.GetCurrentPropertyValue.return_value = False
            self.assertIsNone(launcher.invoke_pattern(LAUNCHER, 425, 179))
            button.GetCurrentPropertyValue.return_value = True
            button.CurrentProcessId += 1
            self.assertRaises(Blocked, launcher.invoke_pattern, LAUNCHER, 425, 179)
            items.Length = 2
            self.assertRaises(Blocked, launcher.invoke_pattern, LAUNCHER, 425, 179)
            items.Length = 0
            self.assertIsNone(launcher.invoke_pattern(LAUNCHER, 425, 179))

    def test_observed_wpf_launcher_exposes_artwork_without_invoke(self):
        com = MagicMock()
        root = com.CreateObject.return_value.ElementFromHandle.return_value
        root.CurrentProcessId, root.CurrentNativeWindowHandle = LAUNCHER.pid, LAUNCHER.hwnd
        root.CurrentBoundingRectangle = Mock(left=1085, top=574, right=2756, bottom=1515)
        image = MagicMock(CurrentProcessId=LAUNCHER.pid, CurrentAutomationId="imgBtnMain",
                          CurrentName="", CurrentClassName="Image")
        label = MagicMock(CurrentProcessId=LAUNCHER.pid, CurrentAutomationId="lblBtnText",
                          CurrentName="开始游戏", CurrentClassName="TextBlock")
        image.CurrentBoundingRectangle = Mock(left=2369, top=1329, right=2614, bottom=1418)
        label.CurrentBoundingRectangle = Mock(left=2425, top=1354, right=2557, bottom=1393)
        image.GetCurrentPropertyValue.return_value = label.GetCurrentPropertyValue.return_value = False
        items = root.FindAll.return_value
        items.Length = 2
        items.GetElement.side_effect = [image, label]
        with patch.object(launcher, "import_module", return_value=com), redirect_stdout(io.StringIO()) as log:
            self.assertIsNone(launcher.invoke_pattern(LAUNCHER, 2488, 1369))
            self.assertIn("均不支持 Invoke", log.getvalue())
            image.GetCurrentPattern.assert_not_called()
            label.GetCurrentPattern.assert_not_called()

    def test_window_focus_never_invokes_a_control_or_targets_a_replaced_window(self):
        com = MagicMock()
        root = com.CreateObject.return_value.ElementFromHandle.return_value
        root.CurrentIsOffscreen, root.CurrentIsEnabled = False, True
        root.CurrentProcessId, root.CurrentNativeWindowHandle = LAUNCHER.pid, LAUNCHER.hwnd
        with patch.object(launcher, "import_module", return_value=com):
            self.assertTrue(launcher.focus_window(LAUNCHER))
            root.CurrentProcessId = GAME.pid
            self.assertFalse(launcher.focus_window(LAUNCHER))
            root.CurrentProcessId = LAUNCHER.pid
            root.CurrentNativeWindowHandle = GAME.hwnd
            self.assertFalse(launcher.focus_window(LAUNCHER))
            root.SetFocus.assert_called_once()
            root.GetCurrentPattern.assert_not_called()

    def test_foreground_requires_verified_hit_even_after_successful_uia_call(self):
        with ExitStack() as stack:
            def stub(module, name, **kwargs):
                return stack.enter_context(patch.object(module, name, **kwargs))

            stub(launcher.ctypes, "windll", create=True).user32.GetForegroundWindow.return_value = 0
            stub(launcher, "pause")
            stub(launcher, "find_launcher", return_value=LAUNCHER)
            stub(hd, "game_windows", return_value=[])
            stub(hd, "check_window")
            focus = stub(launcher, "focus_window", return_value=True)
            visible = stub(launcher, "unobstructed", return_value=False)
            self.assertRaises(Blocked, launcher.wait_for_foreground, LAUNCHER, Mock(), (10, 20), running)
            focus.assert_called_once_with(LAUNCHER)
            visible.side_effect = [False, False, True]
            launcher.wait_for_foreground(LAUNCHER, Mock(), (10, 20), running)
            self.assertEqual(focus.call_count, 2)

    def test_recorded_title_and_restart_require_matching_controls(self):
        self.assertEqual(ready.boot_scene(TITLE), ready.Scene(ready.TITLE, (639, 643)))
        self.assertEqual(ready.boot_scene(RESTART), ready.Scene(ready.RESTART, (637, 533)))
        for words in (TITLE[:-1], TITLE + [TITLE[-1]], TITLE + [Word("购买", 1, (640, 355))],
                      RESTART[:-1], RESTART + [RESTART[-1]], RESTART + [Word("取消", 1, (580, 525))],
                      RESTART[:-1] + [Word("好的", 1, (500, 105))]):
            self.assertIsNone(getattr(ready.boot_scene(words), "button", None))
        self.assertEqual(ready.boot_scene(TITLE + [Word("扫码登录", 1, (600, 300))]), ready.Scene(ready.LOGIN))

    def test_wait_replays_title_download_optimisation_restart_and_handoff(self):
        title, restart = ready.boot_scene(TITLE), ready.boot_scene(RESTART)
        frames = [title, ready.Scene(ready.UNKNOWN), title, title,
                  ready.boot_scene([Word("正在下载运行游戏所需的数据", 1, (380, 580))]),
                  ready.boot_scene([Word("正在根据您的设备优化游戏", 1, (320, 580))]),
                  restart, restart]
        with patch.object(ready, "pause"):
            tap = Mock()
            self.assertTrue(ready.wait_for_daily(Mock(side_effect=frames), tap, running, Mock(), True))
            self.assertEqual([c.args[0] for c in tap.call_args_list], [(639, 643), (637, 533)])
            home = ready.Scene(ready.READY, page="home", account="same")
            self.assertFalse(ready.wait_for_daily(Mock(side_effect=[home, home]), tap, running, Mock(), False))
            self.assertEqual(tap.call_count, 2)

    def test_restart_disabled_login_permission_and_cancellation(self):
        with patch.object(ready, "pause"):
            for scene in (ready.boot_scene(RESTART), ready.Scene(ready.LOGIN), ready.Scene(ready.BLOCKED)):
                tap = Mock()
                self.assertRaises(Blocked, ready.wait_for_daily, Mock(return_value=scene), tap, running, Mock(), False)
                tap.assert_not_called()
            self.assertRaises(Cancelled, ready.wait_for_daily, Mock(), tap, lambda: True, Mock(), True)
            self.assertRaises(Blocked, ready.wait_for_daily, Mock(return_value=ready.boot_scene(TITLE)),
                              tap, running, Mock(), False)
            tap.assert_called_once_with((639, 643))

    def test_cli_handoff_and_optional_close_only_after_success_on_new_game(self):
        for started, success, restarts in ((True, True, 1), (False, True, 0), (True, False, 0)):
            with self.subTest(started=started, success=success), ExitStack() as stack:
                directory = Path(stack.enter_context(tempfile.TemporaryDirectory()))
                stack.enter_context(redirect_stdout(io.StringIO()))
                stack.enter_context(patch.object(sys, "argv", ["run", "--platform", "windows", "--task", "daily",
                    "--execute", "--daily-tasks", "scan_missions", "--windows-start", "launcher", "--windows-restart",
                    "--windows-close", "--windows-login-platform", "android"]))
                def stub(module, name, **kw):
                    return stack.enter_context(patch.object(module, name, **kw))
                stub(hd.Toolkit, "init_option")
                stub(runner, "configure_utf8_stdio")
                stub(runner, "data_directory", return_value=directory)
                stub(launcher, "prepare_dpi")
                stub(launcher, "pause")
                stub(launcher, "acquire", return_value=(GAME, started))
                stub(launcher, "after_update", return_value=RELAUNCHED)
                stub(runner, "input_allowed", return_value=True)
                stub(hd, "login_window", return_value=None)
                connect = stub(ready, "connect_for_start", return_value=MagicMock())
                mouse = stub(runner, "GameMouse")
                stub(runner, "restore_game")
                prepare = stub(ready, "prepare_game", side_effect=[True] * restarts + [False])
                stub(ready, "wait_closed", return_value=True)
                close = stub(ready, "close_started_game", return_value=True)
                adb = stub(runner, "choose_device", side_effect=AssertionError("ADB was called"))
                def task(args, window, solution_id, event, run, **kwargs):
                    self.assertEqual(window, RELAUNCHED if restarts else GAME)
                    self.assertTrue(kwargs["lease"].matches(window.address))
                    self.assertIs(kwargs["lease"].pointer_guard, mouse.return_value.check)
                    run.state = "succeeded" if success else "partial"
                    run.record("scan_missions", Outcome(run.state, "offline", "fixture"))
                    return 0
                stub(runner, "run_device", side_effect=task)
                self.assertEqual(runner.main(), 0 if success else 2)
                self.assertEqual(prepare.call_count, restarts + 1)
                self.assertTrue(all(call.kwargs["for_input"] for call in connect.call_args_list))
                self.assertTrue(all(call.kwargs["login_platform"] == "android" for call in prepare.call_args_list))
                self.assertEqual(mouse.call_count, restarts + 1)
                if restarts:
                    self.assertFalse(prepare.call_args.args[-1])
                self.assertEqual(close.call_count, int(started and success))
                adb.assert_not_called()

    def test_daily_blocks_before_resize_submission_or_during_an_active_task(self):
        dialog = hd.GameWindow(4567, GAME.pid)
        for phase in ("resize", "manual", "submission", "running"):
            with self.subTest(phase=phase), ExitStack() as stack:
                directory = Path(stack.enter_context(tempfile.TemporaryDirectory()))
                output = stack.enter_context(redirect_stdout(io.StringIO()))
                args = ["run", "--platform", "windows", "--task", "daily", "--execute"]
                if phase == "resize":
                    args.extend(["--windows-start", "running", "--resolution", "1920x1080"])
                stack.enter_context(patch.object(sys, "argv", args))
                def stub(module, name, **kw):
                    return stack.enter_context(patch.object(module, name, **kw))
                stub(runner, "configure_utf8_stdio")
                stub(runner, "data_directory", return_value=directory)
                stub(hd.Toolkit, "init_option")
                stub(launcher, "prepare_dpi")
                stub(launcher, "acquire", return_value=(GAME, False))
                stub(runner, "choose_window", return_value=GAME)
                stub(runner, "input_allowed", return_value=True)
                stub(runner, "check_window")
                stub(hd, "check_window")
                stub(runner, "check_client_size")
                stub(runner, "verify_input_area", return_value=(1920, 1080))
                stub(runner, "save_screenshot", return_value=(1280, 720))
                stub(runner, "restore_game")
                stub(runner, "GameMouse")
                connect = stub(runner, "connect_windows")
                session = stub(runner, "DailyGameSession")
                tasker = stub(runner, "create_tasker").return_value
                tasker.post_task.return_value.done = False
                stop = stub(runner, "request_task_stop", return_value=True)
                if phase == "resize":
                    stub(hd, "login_window", return_value=dialog)
                    stub(hd, "input_allowed", return_value=False)
                else:
                    before = {"manual": 0, "submission": 1, "running": 2}[phase]
                    stub(hd, "login_window", side_effect=[None] * before + [dialog])
                self.assertEqual(runner.main(), 3)
                self.assertIn("网易登录", output.getvalue())
                session.assert_not_called()
                self.assertEqual(tasker.post_task.call_count, int(phase == "running"))
                if phase in ("submission", "running"):
                    connect.assert_called_once_with(GAME, mouse=hd.Input.Seize)
                if phase == "running":
                    stop.assert_called_once()

    def test_probe_works_on_optimisation_and_wrong_resolution(self):
        image = np.zeros((720, 1280, 3), dtype=np.uint8)
        reader = Mock()
        self.assertEqual(ready.classify(TITLE, image, reader).name, ready.TITLE)
        self.assertEqual(ready.classify(TITLE, image[:, :1100], reader).name, ready.UNKNOWN)
        reader.read.assert_not_called()
