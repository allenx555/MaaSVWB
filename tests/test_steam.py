"""Steam is a separate foreground client, with no NetEase or Android fallback."""
from __future__ import annotations

from contextlib import closing, redirect_stderr, redirect_stdout
import io
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import run_android as runner  # noqa: E402
from daily.observation import Reader, Word  # noqa: E402
from daily.session import ACCOUNT_LINK, BLOCKED, LOGIN, TITLE, Scene, boot_scene  # noqa: E402
from routine import Platform, digest  # noqa: E402
from routine.config import Plan  # noqa: E402
from routine.device import Blocked, DeviceLease  # noqa: E402
from routine.journal import Journal  # noqa: E402
from runtime import windows_hd as hd, windows_launcher as launcher, windows_steam as steam  # noqa: E402
from runtime import windows_ready  # noqa: E402
from runtime.backend import MaaBackend  # noqa: E402
from runtime.navigation import LiveScreen  # noqa: E402

GAME = hd.GameWindow(11, 21, Platform.STEAM)
EXE = r"D:\Games\steamapps\common\ShadowverseWB\ShadowverseWB.exe"
WORDS = [Word("菜单", .99, (110, 38)), Word("关联数据", .99, (280, 39)),
         Word("点击开始游戏", .99, (641, 647)), Word("点击显示ID", .99, (1205, 660))]
LINK_WORDS = [
    *WORDS,
    Word("推荐进行账号关联", .999, (639, 148)),
    Word("关联账号后，", .996, (631, 303)),
    Word("可以通过登录已关联的账号", .998, (640, 332)),
    Word("恢复《影之诗：超凡世界》的游戏数据，", .999, (630, 360)),
    Word("以继续游戏。", .999, (632, 388)),
    Word("稍后设置", .999, (509, 556)),
    Word("进行账号关联", .999, (767, 557)),
]


class SteamTests(unittest.TestCase):
    def test_choice_matches_title_class_process_and_library(self):
        def window(hwnd, title=hd.GLOBAL_TITLE, cls=hd.GAME_CLASS):
            return SimpleNamespace(class_name=cls, window_name=title, hwnd=hwnd)

        visible = [window(11), window(12, hd.GAME_TITLE), window(13), window(14, cls="Other"),
                   window(15), window(16, "ShadowverseWB Launcher")]
        paths = {21: EXE, 22: hd.GAME_TITLE + ".o", 23: r"D:\Other\ShadowverseWB.exe", 25: EXE + ".cmd"}
        with (patch.object(sys, "platform", "win32"),
              patch.object(hd.Toolkit, "find_desktop_windows", return_value=visible),
              patch.object(hd, "_owner", side_effect=lambda hwnd: hwnd + 10),
              patch.object(hd, "process_path", side_effect=paths.__getitem__)):
            self.assertEqual(hd.game_windows(platform=Platform.STEAM), [GAME])
            self.assertEqual(hd.game_windows(), [hd.GameWindow(12, 22)])
            self.assertIsNone(hd.login_window(GAME))
            self.assertRaises(RuntimeError, hd.choose_window, 12, 22, platform=Platform.STEAM)
            self.assertRaises(RuntimeError, hd.choose_window, 11, 21)

    def test_only_launch_fixed_app_when_missing_never_fall_back_or_replace_explicit_window(self):
        with (patch.object(hd, "game_windows", side_effect=[[], [GAME], [GAME]]) as windows,
              patch.object(launcher.os, "startfile", create=True) as start,
              patch.object(launcher, "find_launcher") as netease, redirect_stdout(io.StringIO())):
            def acquire(hwnd=None, pid=None):
                return launcher.acquire(ROOT, launcher.Startup("steam"), hwnd, pid, lambda: False)

            self.assertEqual(acquire(), (GAME, True))
            windows.side_effect = None
            windows.return_value = [GAME]
            self.assertEqual(acquire(), (GAME, False))
            self.assertRaises(RuntimeError, acquire, 11, 999)
            self.assertTrue(all(call.kwargs == {"platform": Platform.STEAM} for call in windows.call_args_list))
            start.assert_called_once_with("steam://rungameid/2584990")
            netease.assert_not_called()

    def test_cli_rejects_foreign_login_startup_devices_and_schedules(self):
        base = ["run", "--platform", "steam"]
        daily = [*base, "--task", "daily", "--execute", "--windows-start", "steam"]
        for argv in ([*base, "--probe-launcher"], [*base, "--serial", "emulator-5554"],
                     [*base, "--task", "launch", "--execute", "--windows-start", "launcher"],
                     [*daily, "--windows-login-platform", "ios"], [*daily, "--launcher-foreground"],
                     [*daily, "--detect-mumu"], [*daily, "--preset", "daily"], [*daily, "--schedule", "daily"],
                     ["run", "--platform", "windows", "--task", "launch", "--execute", "--windows-start", "steam"]):
            with self.subTest(argv=argv), patch.object(sys, "argv", argv), redirect_stderr(io.StringIO()):
                self.assertRaises(SystemExit, runner.parse_args)

    def test_simplified_title_requires_menu_link_prompt_and_client_cue(self):
        title = Scene(TITLE, (641, 647))
        self.assertEqual(boot_scene(WORDS, platform=Platform.STEAM), title)
        self.assertIsNone(boot_scene(WORDS))
        self.assertEqual(boot_scene(WORDS[:-1] + [Word("CRIWARE", .99, (55, 650))], platform=Platform.STEAM), title)
        self.assertIsNone(boot_scene(WORDS[:-1], platform=Platform.STEAM))
        self.assertIsNone(boot_scene(WORDS[:2] + [Word("Tap to Start", .99, (641, 647)), WORDS[-1]], platform=Platform.STEAM))
        for label, expected in (("推荐进行账号关联", LOGIN), ("稍后设置", LOGIN), ("购买", BLOCKED),
                                ("领取", BLOCKED), ("平台选择", BLOCKED)):
            scene = boot_scene(WORDS + [Word(label, .99, (640, 150))], platform=Platform.STEAM)
            self.assertEqual(scene, Scene(expected))
        self.assertEqual(boot_scene(LINK_WORDS, platform=Platform.STEAM),
                         Scene(ACCOUNT_LINK, (509, 556), page="稍后设置"))
        self.assertEqual(boot_scene([w for w in LINK_WORDS if w.text != "稍后设置"], platform=Platform.STEAM), Scene(LOGIN))
        ambiguous = [*LINK_WORDS, Word("稍后设置", .999, (520, 556))]
        self.assertEqual(boot_scene(ambiguous, platform=Platform.STEAM), Scene(LOGIN))

    def test_reader_exposes_only_the_safe_defer_action_for_complete_link_prompt(self):
        reader = Reader(ROOT / "assets/resource/layouts/daily.json", platform=Platform.STEAM)
        screen = reader.read(LINK_WORDS, 1, 0, False)
        self.assertEqual((screen.page, screen.status, screen.button),
                         ("account_link", "defer", (509, 556)))
        self.assertIn("defer_account_link", LiveScreen.VERIFIED_ACTIONS)
        self.assertEqual(reader.read(WORDS + [Word("稍后设置", .99, (509, 556))], 1, 0, False).page,
                         "blocked")

    def test_only_steam_can_defer_and_conflicting_prompts_never_authorize_input(self):
        image = np.zeros((720, 1280, 3), dtype=np.uint8)
        for platform in (Platform.EPIC, Platform.STEAM):
            reader = Reader(ROOT / "assets/resource/layouts/daily.json", platform=platform)
            self.assertEqual(windows_ready.classify(WORDS, image, reader), Scene(TITLE, (641, 647)))
            for label in ("", "安全验证", "账号切换", "支付", "用户协议", "同意", "数据继承"):
                with self.subTest(platform=platform, label=label):
                    words = LINK_WORDS + ([Word(label, .99, (640, 245))] if label else [])
                    page = reader.read(words, 1, 0, False)
                    scene = windows_ready.classify(words, image, reader)
                    if platform == Platform.STEAM and not label:
                        self.assertEqual(scene, Scene(ACCOUNT_LINK, (509, 556), page="稍后设置"))
                        continue
                    self.assertEqual((page.page, page.button), ("blocked", None))
                    self.assertIn(scene.name, {LOGIN, BLOCKED})
                    click = Mock()
                    self.assertRaises(Blocked, windows_ready.wait_for_daily, lambda: scene,
                                      click, lambda: False, Mock(), False)
                    click.assert_not_called()

    def test_hover_is_scoped_to_an_active_steam_input_lease_and_respects_stop(self):
        context, layout = Mock(), Mock()
        context.tasker.stopping = False
        layout.fixed_point.return_value = (640, 405)
        controller = context.tasker.controller
        backend = MaaBackend(context, layout)
        lease = DeviceLease(GAME.address)
        guard = Mock()
        lease.pointer_guard = guard
        with lease.borrow():
            self.assertTrue(backend.open_card_details(730, 431))
            guard.assert_called_once_with((730, 405))
            controller.post_click.assert_not_called()
            context.tasker.stopping = True
            self.assertFalse(backend.open_card_details(400, 431))
        controller.post_touch_move.assert_called_once_with(730, 405)
        context.tasker.stopping = False
        self.assertTrue(backend.open_card_details(730, 431))
        controller.post_click.assert_called_once_with(730, 431)

    def test_daily_requires_active_steam_process_and_running_game(self):
        registry = Mock(REG_DWORD=4)
        registry.OpenKey.return_value = MagicMock()
        data = {"pid": 100, "ActiveUser": 123, "Running": 1, "RunningAppID": steam.APP_ID}
        registry.QueryValueEx.side_effect = lambda key, name: (data[name], 4)
        with (patch.dict(sys.modules, {"winreg": registry}),
              patch.object(hd, "process_path", return_value=r"C:\Steam\steam.exe") as path):
            self.assertEqual(steam.SteamSession().check(), digest("steam/123"))
            for key in data:
                with self.subTest(key=key), patch.dict(data, {key: 0}):
                    self.assertRaises(Blocked, steam.SteamSession().check)
            path.return_value = r"C:\Other.exe"
            self.assertRaises(Blocked, steam.SteamSession().check)

    def test_daily_blocks_after_client_restart_or_account_switch(self):
        for new in ((30, "one"), (20, "two")):
            session = steam.SteamSession()
            with patch.object(steam, "_active_session", side_effect=[(20, "one"), new]):
                self.assertEqual(session.check(), "one")
                self.assertRaises(Blocked, session.check)

    def test_frame_requires_session_and_never_uses_a_netease_badge(self):
        backend = Mock()
        backend.capture_frame.return_value = np.zeros((720, 1280, 3), dtype=np.uint8)
        backend.recognize.return_value = None
        reader = Reader(ROOT / "assets/resource/layouts/daily.json", platform=Platform.STEAM)
        with patch.object(LiveScreen, "_windows_account") as badge:
            self.assertRaises(Blocked, LiveScreen(backend, reader).read)
            screen = LiveScreen(backend, reader, client_account=lambda: "active").read()
            self.assertEqual(screen.account, "active")
            badge.assert_not_called()

    def test_daily_account_locks_and_records_are_separate_even_with_the_same_digest(self):
        plan = Plan("queue", ("scan_missions",))
        with (TemporaryDirectory() as tmp,
              closing(Journal(Path(tmp) / "steam", plan, GAME.address)) as international,
              closing(Journal(Path(tmp) / "windows", plan, "win32:12:22")) as netease):
            for journal in (international, netease):
                journal.bind_active("one")
            self.assertEqual(international.scope, "global/one/" + international.day)
            self.assertEqual(netease.scope, "cn/one/" + netease.day)
