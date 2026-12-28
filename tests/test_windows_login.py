"""Replay synthetic NetEase dialogs without a Windows desktop or saved account."""
from __future__ import annotations

from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np
from maa.define import OCRResult, Rect

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
from routine.device import Blocked  # noqa: E402
from runtime import windows_hd as hd, windows_login as login, windows_ready as ready  # noqa: E402

BRAND = OCRResult(Rect(300, 98, 244, 72), .985, "网易游戏")
ENTER = OCRResult(Rect(296, 522, 128, 32), .99, "进入游戏")
SWITCH = OCRResult(Rect(256, 726, 208, 24), .99, "使用其他账号登录")
CLOSE = OCRResult(Rect(662, 28, 28, 28), .45, "×")


def dialog() -> np.ndarray:
    image = np.full((800, 720, 3), 248, dtype=np.uint8)
    image[296:436, 60:660] = 226
    image[298:434, 62:658] = 255
    y, x = np.ogrid[:800, :720]
    image[(x - 120) ** 2 + (y - 367) ** 2 < 20 ** 2] = (20, 20, 220)
    # Stand-in strokes carry no identifier.
    image[356:378, 162:402:10] = 50
    image[360:375:7, 162:402] = 50
    for i in range(8):
        image[363 + i, 600 + i:616 - i] = 105
    image[496:580, 60:660] = (56, 63, 61)
    image[522:554, 296:424:8] = 255
    return image


def result(*hits: OCRResult) -> SimpleNamespace:
    return SimpleNamespace(nodes=[SimpleNamespace(recognition=SimpleNamespace(all_results=hits))])


def recognizer(*hits: OCRResult) -> Mock:
    tasker = Mock()
    tasker.post_recognition.return_value.wait.return_value.get.return_value = result(*hits)
    return tasker


class WindowsLoginTests(unittest.TestCase):
    def test_popup_appearing_during_title_geometry_check_receives_the_only_click(self):
        game, popup = hd.GameWindow(100, 456), hd.GameWindow(200, 456)
        unity = Mock()
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        frame[360:] = 255
        unity.post_screencap.return_value.wait.return_value.get.return_value = frame
        panel = Mock(cached_image=dialog(), resolution=(540, 600))
        panel.post_screencap.return_value.wait.return_value.get.return_value = dialog()
        panel.post_click.return_value.wait.return_value.succeeded = True

        def hit(x, y, label):
            return OCRResult(Rect(x - 10, y - 10, 20, 20), .99, label)

        title = result(hit(110, 38, "菜单"), hit(110, 99, "用户中心"),
                       hit(109, 157, "平台选择"), hit(639, 643, "点击开始游戏"))
        home = result(hit(640, 680, "主界面"), hit(887, 680, "商店"),
                      hit(134, 72, "收藏等级"), hit(170, 216, "对战通行证"))
        game_ocr, panel_ocr = Mock(), recognizer(BRAND, ENTER, SWITCH)
        game_ocr.post_recognition.return_value.wait.return_value.get.side_effect = [title, title, home, home]
        stopped, status = Mock(return_value=False), Mock()
        session = login.SavedLogin(ROOT, stopped, status)
        geometry = Mock()

        def visible_dialog(window):
            self.assertEqual(window, game)
            return popup if geometry.called and not panel.post_click.called else None

        with (patch.object(ready, "verify_input_area", geometry),
              patch.object(ready.windows_hdr, "require_sdr"),
              patch.object(hd, "login_window", side_effect=visible_dialog),
              patch.object(hd, "check_window"), patch.object(hd, "input_allowed", return_value=True),
              patch.object(hd.ctypes, "windll", create=True) as dll,
              patch.object(hd, "connect_windows", return_value=panel) as connect,
              patch.object(ready, "create_tasker", return_value=game_ocr),
              patch.object(login, "create_tasker", return_value=panel_ocr),
              patch.object(login, "check_client_size"), patch.object(login, "pause"), patch.object(ready, "pause")):
            dll.user32.IsWindowEnabled.return_value = True
            self.assertFalse(ready.prepare_game(ROOT, game, unity, stopped, status, False,
                                                on_login=lambda: session.enter(game), mouse=Mock()))
        geometry.assert_called_once_with(game, unity, stopped)
        connect.assert_called_once_with(popup, mouse=hd.Input.SendMessage)
        self.assertEqual(panel_ocr.post_recognition.call_count, 2)
        panel.post_click.assert_called_once_with(360, 538)
        unity.post_click.assert_not_called()
        self.assertEqual(game_ocr.post_recognition.call_count, 4)
        status.assert_called_with(ready.READY)

    def test_only_enter_is_selected_and_the_account_row_is_not_read(self):
        image = dialog()
        for extra in ((), (CLOSE,)):
            with self.subTest(extra=extra):
                tasker = recognizer(BRAND, ENTER, SWITCH, *extra)
                self.assertEqual(login.entry_point(tasker, image), (360, 538))
                tasker.post_recognition.assert_called_once()
                submitted = tasker.post_recognition.call_args.args[2]
                self.assertEqual(np.ptp(submitted[356:378, 162:402, 0]), 0)
                self.assertGreater(np.ptp(image[356:378, 162:402, 0]), 0)

    def test_click_target_tracks_the_ocr_center(self):
        shifted = OCRResult(Rect(300, 520, 128, 32), .98, "进 入 游 戏")
        self.assertEqual(login.entry_point(recognizer(BRAND, shifted, SWITCH), dialog()), (364, 536))

    def test_wrong_or_absent_brand_is_not_a_saved_netease_session(self):
        for hits in ((ENTER, SWITCH), (OCRResult(BRAND.box, .99, "其他游戏"), ENTER, SWITCH)):
            with self.subTest(hits=hits), self.assertRaises(Blocked):
                login.entry_point(recognizer(*hits), dialog())

    def test_both_labels_must_be_unique_clear_and_in_position(self):
        for hits in (
            (), (ENTER,), (SWITCH,), (ENTER, ENTER, SWITCH), (ENTER, SWITCH, SWITCH),
            (OCRResult(ENTER.box, .72, ENTER.text), SWITCH),
            (ENTER, OCRResult(SWITCH.box, .72, SWITCH.text)),
            (OCRResult(SWITCH.box, .99, ENTER.text), OCRResult(ENTER.box, .99, SWITCH.text)),
            (OCRResult(Rect(15, 522, 128, 32), .99, ENTER.text), SWITCH),
            (OCRResult(ENTER.box, .99, "确认进入游戏"), SWITCH),
        ):
            with self.subTest(hits=hits), self.assertRaises(Blocked):
                login.entry_point(recognizer(BRAND, *hits), dialog())

    def test_verification_or_consent_text_blocks_the_saved_account_action(self):
        for text in ("验证码", "输入密码", "用户协议", "实名认证", "扫码登录"):
            with self.subTest(text=text), self.assertRaises(Blocked):
                extra = OCRResult(Rect(300, 625, 120, 22), .99, text)
                login.entry_point(recognizer(BRAND, ENTER, SWITCH, extra), dialog())

    def test_labels_alone_are_insufficient(self):
        empty = dialog()
        empty[330:403, 155:580] = 255
        no_dropdown = dialog()
        no_dropdown[330:403, 578:630] = 255
        disabled = dialog()
        disabled[496:580, 60:660] = 206
        blank_button = dialog()
        blank_button[496:580, 60:660] = (56, 63, 61)
        for name, frame in (("empty account", empty), ("no dropdown", no_dropdown), ("disabled button", disabled),
                            ("blank button", blank_button),
                            ("landscape", np.zeros((720, 1280, 3), dtype=np.uint8))):
            with self.subTest(name=name), self.assertRaises(Blocked):
                login.entry_point(recognizer(BRAND, ENTER, SWITCH), frame)
