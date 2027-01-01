"""Enter the selected saved account from the Windows HD client's MPAY dialog."""
from __future__ import annotations

from collections.abc import Callable
import ctypes
from ctypes import wintypes
from math import dist
from pathlib import Path
import time

import numpy as np

from daily.screen import Point
from routine.device import Blocked
from runtime import windows_hd as hd
from runtime.i18n import tr
from runtime.session import create_tasker
from runtime.windows_launcher import check_stop, pause
from runtime.windows_ready import words_on_screen
from runtime.windows_resolution import check_client_size


# FramePool scales the 540 x 600 client to a short side of 720.
ACCOUNT_ROW = slice(260, 470)


def entry_point(tasker, image: np.ndarray) -> Point:
    """Recognise only the saved-account form. Keep the account out of OCR and its logs."""
    if image is None or image.shape != (800, 720, 3):
        raise Blocked("网易登录窗口布局不匹配。")
    gray = image[:, :, :3].mean(axis=2)
    # Require a populated selection with a dropdown and the enabled dark button.
    if (np.count_nonzero(gray[335:400, 155:560] < 160) < 100
            or not 20 <= np.count_nonzero(gray[340:400, 578:630] < 160) <= 200
            or np.mean(gray[508:566, 100:220] < 110) < 0.95
            or np.mean(gray[508:566, 490:590] < 110) < 0.95
            or np.count_nonzero(gray[520:556, 270:450] > 210) < 100):
        raise Blocked("未确认网易已选账号和可用的「进入游戏」按钮。")

    masked = image.copy()
    masked[ACCOUNT_ROW] = 255
    words = [word for word in words_on_screen(tasker, masked)
             if not (len(word.text) <= 1 and word.center[0] >= 640 and word.center[1] < 80)]  # close icon
    expected = {"网易游戏": (422, 134), "进入游戏": (360, 538), "使用其他账号登录": (360, 738)}
    if (len(words) != len(expected) or {word.text for word in words} != expected.keys()
            or any(not 0.95 <= word.score <= 1 or dist(word.center, expected[word.text]) > 24 for word in words)):
        raise Blocked("网易登录界面与已保存账号入口不符，未点击。")
    return next(word.center for word in words if word.text == "进入游戏")


def _verify(game: hd.GameWindow, dialog: hd.GameWindow) -> None:
    hd.check_window(game)
    hd.check_window(dialog)
    if hd.login_window(game) != dialog or not hd.input_allowed(dialog):
        raise Blocked("网易登录窗口已变化或输入权限不足。")
    if not ctypes.windll.user32.IsWindowEnabled(wintypes.HWND(dialog.hwnd)):
        raise Blocked("网易登录窗口当前无法操作。")


class SavedLogin:
    """One dispatch per daily run, including the pre-resize check and any update restart."""

    def __init__(self, root: Path, stopped: Callable[[], bool], status: Callable[[str], None]):
        self.root = root
        self.stopped = stopped
        self.status = status
        self.sent = False

    def enter(self, game: hd.GameWindow) -> None:
        check_stop(self.stopped)
        dialog = hd.login_window(game)
        if not dialog:
            return
        if self.sent:
            raise Blocked("网易登录窗口再次出现，本轮不重复点击。")
        self.status(tr("runner.loginButton"))
        _verify(game, dialog)
        controller = hd.connect_windows(dialog, mouse=hd.Input.SendMessage)
        tasker = create_tasker(self.root, controller, extra_actions={})
        first = controller.cached_image
        point = entry_point(tasker, first)
        account_row = first[ACCOUNT_ROW].copy()
        size = controller.resolution
        pause(0.25, self.stopped)
        _verify(game, dialog)
        captured = time.monotonic()
        frame = controller.post_screencap().wait()
        if not frame.succeeded:
            raise Blocked("网易登录窗口复核截图失败。")
        image = frame.get()
        target = entry_point(tasker, image)
        if (controller.resolution != size or dist(target, point) > 4
                or not np.array_equal(account_row, image[ACCOUNT_ROW])):
            raise Blocked("网易登录账号栏或按钮已变化，未点击。")
        check_client_size(dialog, size)
        _verify(game, dialog)
        if time.monotonic() - captured > 4:
            raise Blocked("网易登录窗口截图已过期，未点击。")
        check_stop(self.stopped)
        self.sent = True
        if not controller.post_click(*target).wait().succeeded:
            raise Blocked("未能确认「进入游戏」点击结果，本轮不重复点击。")
        self.status(tr("runner.loginWait"))
        deadline = time.monotonic() + 20
        while True:
            check_stop(self.stopped)
            hd.check_window(game)
            current = hd.login_window(game)
            if not current:
                return
            if current != dialog or time.monotonic() >= deadline:
                raise Blocked("网易登录窗口已更换或未关闭，本轮不重复点击。")
            pause(0.3, self.stopped)
