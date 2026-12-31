"""Epic must never inherit Steam identity, a CN login or another store's window."""
from __future__ import annotations

from contextlib import closing, redirect_stderr, redirect_stdout
import io
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import run_android as runner  # noqa: E402
from daily.tasks import HANDLERS  # noqa: E402
from routine import Platform, digest  # noqa: E402
from routine.config import Catalog, Plan  # noqa: E402
from routine.device import Blocked  # noqa: E402
from routine.journal import Journal  # noqa: E402
from runtime import windows_epic as epic, windows_hd as hd, windows_launcher as launcher  # noqa: E402


GAME = hd.GameWindow(11, 21, Platform.EPIC)


class EpicTests(unittest.TestCase):
    def test_distinguishes_same_unity_title_and_image_on_both_stores(self):
        windows = [SimpleNamespace(hwnd=i, window_name="ShadowverseWB", class_name="UnityWndClass")
                   for i in range(11, 16)]
        windows[3].class_name = "Other"
        windows[4].window_name = "ShadowverseWB Launcher"
        with TemporaryDirectory() as temp:
            folder = Path(temp) / "Custom Game Location"
            (folder / ".egstore").mkdir(parents=True)
            paths = {21: str(folder / "ShadowverseWB.exe"),
                     22: r"D:\steamapps\common\ShadowverseWB\ShadowverseWB.exe",
                     23: str(Path(temp) / "ShadowverseWB.exe")}
            with (patch.object(sys, "platform", "win32"),
                  patch.object(hd.Toolkit, "find_desktop_windows", return_value=windows),
                  patch.object(hd, "_owner", side_effect=lambda hwnd: hwnd + 10),
                  patch.object(hd, "process_path", side_effect=paths.__getitem__)):
                self.assertEqual(hd.game_windows(platform=Platform.EPIC), [GAME])
                self.assertEqual(hd.game_windows(platform=Platform.STEAM), [hd.GameWindow(12, 22, Platform.STEAM)])
                self.assertEqual(hd.game_windows(), [])
                self.assertIsNone(hd.login_window(GAME))
                self.assertRaises(RuntimeError, hd.choose_window, 12, 22, platform=Platform.EPIC)
                self.assertRaises(RuntimeError, hd.choose_window, 11, 99, platform=Platform.EPIC)

    def test_fixed_uri_only_once_and_no_relaunch_for_stale_selection(self):
        config = launcher.Startup("epic")
        with (patch.object(hd, "game_windows", side_effect=[[], [GAME], [GAME]]) as windows,
              patch.object(launcher.os, "startfile", create=True) as start,
              patch.object(launcher, "find_launcher") as netease,
              patch.object(launcher, "pause"), redirect_stdout(io.StringIO())):
            self.assertEqual(launcher.acquire(ROOT, config, None, None, lambda: False), (GAME, True))
            windows.side_effect = None
            windows.return_value = [GAME]
            self.assertEqual(launcher.after_update(ROOT, config, lambda: False), GAME)
            self.assertRaises(RuntimeError, launcher.acquire, ROOT, config, 11, 99, lambda: False)
            start.assert_called_once_with(
                "com.epicgames.launcher://apps/2b2b785298f64e27b58d0c39adf86f56:"
                "3369e04c5f3f455699761e57585c55f4:273e4c1bb4be4b41b11d23aa575c2167?action=launch")
            self.assertTrue(all(call.kwargs == {"platform": Platform.EPIC} for call in windows.call_args_list))
            netease.assert_not_called()

    def test_cli_rejects_mixed_platform_launch_and_cn_options(self):
        base = ["run", "--platform", "epic"]
        daily = [*base, "--task", "daily", "--execute", "--windows-start", "epic"]
        with patch.object(sys, "argv", [*base, "--task", "launch", "--execute"]):
            self.assertEqual(runner.parse_args().windows_start, "epic")
        with patch.object(sys, "argv", daily):
            self.assertEqual(runner.parse_args().platform, Platform.EPIC)
        for argv in ([*base, "--probe-launcher"], [*base, "--serial", "offline"],
                     [*daily[:-1], "steam"], [*daily[:-1], "launcher"], [*daily, "--launcher-foreground"],
                     [*daily, "--windows-login-platform", "ios"], [*daily, "--schedule", "one"],
                     [*daily, "--preset", "daily"], [*daily, "--detect-mumu"],
                     ["run", "--platform", "steam", *daily[3:]], ["run", "--platform", "windows", *daily[3:]]):
            with self.subTest(argv=argv), patch.object(sys, "argv", argv), redirect_stderr(io.StringIO()):
                self.assertRaises(SystemExit, runner.parse_args)

    def test_identity_requires_matching_store_and_unique_account_even_after_update(self):
        account = "ab12" * 8
        command = (f'game.exe -epicapp={epic.ARTIFACT} -EpicPortal -epicsandboxid={epic.NAMESPACE} '
                   f'-epicuserid="{account.upper()}" -epiclocale=zh-CN')
        expected = digest(f"epic/{account}")
        self.assertEqual(epic._identity(command), expected)
        for invalid in (command.replace(epic.ARTIFACT, "other"), command.replace(epic.NAMESPACE, "other"),
                        command.replace("-EpicPortal", ""), command.replace(account.upper(), "0" * 32),
                        command.replace(account.upper(), "bad"), command + f" -EpicUserId={account}",
                        command + " -EpicUserId=", command.replace('" -epiclocale', ' -epiclocale'),
                        command.replace('" -epiclocale', '"junk -epiclocale')):
            self.assertEqual(epic._identity(invalid), "")
        check = runner.store_session(Platform.EPIC)
        with patch.object(epic, "_active_account", side_effect=[expected, expected, "", "another"]) as read:
            self.assertEqual(check(21), expected)
            self.assertEqual(check(22), expected)
            read.assert_called_with(22)
            self.assertRaises(Blocked, check, 22)
            self.assertRaises(Blocked, check, 23)

    def test_global_region_uses_independent_queue_and_ledger(self):
        catalog = Catalog(ROOT, set(HANDLERS))
        self.assertEqual(catalog.manual_defaults("epic"), ["scan_missions"])
        plan = Plan("queue", ("scan_missions",))
        with (TemporaryDirectory() as temp,
              closing(Journal(Platform.EPIC.folder(Path(temp)), plan, GAME.address)) as record,
              closing(Journal(Platform.STEAM.folder(Path(temp)), plan, GAME.address)) as other):
            self.assertEqual(record.platform, Platform.EPIC)
            for item in (record, other):
                item.bind_active("same")
            self.assertEqual(record.scope, f"global/same/{record.day}")
            self.assertTrue((Path(temp) / "epic" / "accounts.sqlite3").exists())
            self.assertTrue((Path(temp) / "steam" / "accounts.sqlite3").exists())
