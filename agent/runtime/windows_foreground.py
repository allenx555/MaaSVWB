"""Guard real mouse input to the selected Unity client, including nested daily actions."""
from __future__ import annotations

from collections.abc import Callable
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
from math import ceil, dist
from pathlib import Path
from threading import Lock
import time

import numpy as np

from routine.device import Blocked
from runtime import windows_hd as hd
from runtime import windows_hdr
from runtime.session import matches_input_area
from runtime.windows_launcher import check_stop, focus_window, pause, unobstructed, window_at
from runtime.windows_resolution import check_client_size

# SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE | SWP_NOOWNERZORDER
_Z_ORDER_ONLY = 0x0001 | 0x0002 | 0x0010 | 0x0200


@contextmanager
def foreground_lock():
    """One mouse per Windows session. Take before startup/device/account locks."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.ReleaseMutex.argtypes = kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    # Initial ownership is atomic only for a newly created mutex. An elevated
    # owner's ACL can also deny opening the object. Never fall back to a local lock.
    ctypes.set_last_error(0)
    handle = kernel.CreateMutexW(None, True, r"Local\MaaSVWB.ForegroundInput")
    error = ctypes.get_last_error()
    if not handle:
        raise Blocked(f"无法独占前台鼠标，其他权限级别的助手可能正在运行（Windows {error}）。")
    try:
        if error:
            raise Blocked("前台鼠标已由其他高清版或 Steam 任务占用，请等待该任务结束。")
        try:
            yield
        finally:
            kernel.ReleaseMutex(handle)
    finally:
        kernel.CloseHandle(handle)


def restore_game(window: hd.GameWindow, stopped: Callable[[], bool]) -> None:
    """Restore a minimized, verified game before capturing or resizing it."""
    check_stop(stopped)
    user = ctypes.windll.user32
    hwnd = wintypes.HWND(window.hwnd)
    if not user.IsIconic(hwnd):
        return
    if hd.choose_window(window.hwnd, window.pid, steam=window.steam) != window or not hd.input_allowed(window):
        raise Blocked("未能核对最小化的游戏窗口。")
    check_stop(stopped)
    user.ShowWindowAsync(hwnd, 9)  # SW_RESTORE
    for _ in range(30):
        pause(0.2, stopped)
        if not user.IsIconic(hwnd):
            hd.check_window(window)
            return
    raise Blocked("未能还原游戏窗口。")


def _raise_window(hwnd: wintypes.HWND) -> None:
    """Briefly raise a normal window, preserving a user's existing topmost setting."""
    user = ctypes.windll.user32
    if user.GetWindowLongW(hwnd, -20) & 0x0008:  # GWL_EXSTYLE, WS_EX_TOPMOST
        user.SetWindowPos(hwnd, None, 0, 0, 0, 0, _Z_ORDER_ONLY)
        return
    try:
        user.SetWindowPos(hwnd, wintypes.HWND(-1), 0, 0, 0, 0, _Z_ORDER_ONLY)
    finally:
        # Ctrl+C may arrive before the first call has even returned to Python.
        if not user.SetWindowPos(hwnd, wintypes.HWND(-2), 0, 0, 0, 0, _Z_ORDER_ONLY):
            raise Blocked("无法取消高清版游戏临时置顶，已停止操作。")


def _same_target(before: np.ndarray, after: np.ndarray, points: tuple[tuple[int, int], ...]) -> bool:
    """Allow small animations, but reject a page change or a changed button/card."""
    def changed(a: np.ndarray, b: np.ndarray) -> bool:
        return not a.size or float(np.mean(np.abs(a.astype(np.int16) - b))) > 18

    if changed(before[::4, ::4, :3], after[::4, ::4, :3]):
        return False
    for x, y in points:
        area = np.s_[max(0, y - 24):y + 24, max(0, x - 24):x + 24, :3]
        if changed(before[area], after[area]):
            return False
    return True


class GameMouse:
    def __init__(self, window: hd.GameWindow, controller, stopped: Callable[[], bool]):
        self.window = window
        self.stopped = stopped
        self.controller = controller
        self.steam_account: Callable[[], str] | None = None
        self._lock = Lock()
        self._needs_review = False
        self.size = controller.resolution
        self.frame = controller.cached_image
        if self.frame is None or self.frame.shape[:2] != (720, 1280):
            raise Blocked("前台鼠标需要 16:9 游戏画面。")

    def _verify_target(self) -> None:
        check_stop(self.stopped)
        if (hd.choose_window(self.window.hwnd, self.window.pid, steam=self.window.steam) != self.window
                or not hd.input_allowed(self.window)):
            raise Blocked("无法确认游戏窗口或操作权限。")
        check_stop(self.stopped)

    def focus(self) -> None:
        self._verify_target()
        user = ctypes.windll.user32
        hwnd = wintypes.HWND(self.window.hwnd)
        if not self.window.steam and user.IsIconic(hwnd) and not hd.login_window(self.window):
            restore_game(self.window, self.stopped)
        for attempt in range(40):
            check_stop(self.stopped)
            if hd.login_window(self.window):
                return  # The separate MPAY dialog must be handled first.
            hd.check_window(self.window)
            if not user.IsWindowVisible(hwnd) or not user.IsWindowEnabled(hwnd):
                raise Blocked("游戏窗口不可见或暂时无法操作。")
            if user.GetForegroundWindow() == self.window.hwnd:
                return
            if attempt == 0 or (attempt == 20 and not self.window.steam):
                if not self.window.steam:
                    if attempt:
                        self._verify_target()
                    user.SetWindowPos(hwnd, None, 0, 0, 0, 0, _Z_ORDER_ONLY)
                    check_stop(self.stopped)
                user.SetForegroundWindow(hwnd)
            elif attempt == 1 and not self.window.steam:
                _raise_window(hwnd)
                check_stop(self.stopped)
                user.SetForegroundWindow(hwnd)
            elif attempt == 2:
                focus_window(self.window)
            pause(0.25, self.stopped)
        raise Blocked("游戏未取得前台，未发送鼠标操作。")

    def recover(self) -> bool:
        """At startup the caller can discard the old OCR pair and read the scene again."""
        check_stop(self.stopped)
        user = ctypes.windll.user32
        if self.window.steam or (user.GetForegroundWindow() == self.window.hwnd
                                 and not user.IsIconic(wintypes.HWND(self.window.hwnd))):
            return False
        if hd.login_window(self.window):
            return False
        print("高清版游戏已失去前台，正在还原并激活所选窗口。", flush=True)
        self.focus()
        self._needs_review = True
        return True

    def _check_active(self) -> None:
        check_stop(self.stopped)
        hd.check_window(self.window)
        user = ctypes.windll.user32
        hwnd = wintypes.HWND(self.window.hwnd)
        if (user.GetForegroundWindow() != self.window.hwnd or not user.IsWindowVisible(hwnd)
                or not user.IsWindowEnabled(hwnd) or hd.login_window(self.window)):
            raise Blocked("游戏已失去前台或不可用，已停止鼠标操作。")

    def _blocked_point(self, points: tuple[tuple[int, int], ...]) -> tuple[int, int] | None:
        if len(points) == 2:
            # Check along the drag path as well as both endpoints.
            (x, y), (tx, ty) = points
            steps = max(1, ceil(dist(*points) / 16))
            points = tuple((round(x + (tx - x) * i / steps), round(y + (ty - y) * i / steps))
                           for i in range(steps + 1))
        return next((p for p in points if not unobstructed(self.window, self.frame, p)), None)

    def _obstruction(self, point: tuple[int, int]) -> Blocked:
        # Diagnostics cannot authorize a click. Never include arbitrary process names, paths or window titles.
        generic = Blocked("游戏鼠标目标被遮挡或不在屏幕内，已停止操作。请移开悬浮窗并确保游戏完整可见。")
        try:
            hwnd = window_at(self.window, self.frame, point)
            if not hwnd or hwnd == self.window.hwnd:
                return generic
            name = Path(hd.process_path(hd._owner(hwnd))).name.casefold()
        except (Blocked, OSError):
            return generic
        label = {"explorer.exe": "Windows 任务栏或资源管理器", "maasvwb.exe": "助手窗口",
                 "gameoverlayui.exe": "Steam 叠加层", "qqmusic.exe": "QQ 音乐",
                 "cloudmusic.exe": "网易云音乐"}.get(name)
        if label:
            return Blocked(f"游戏鼠标目标被{label}遮挡，已停止操作。请移开窗口或关闭叠加层。")
        return generic

    def _review(self, points: tuple[tuple[int, int], ...]) -> None:
        # Only the action thread may replace Maa's shared recognition frame.
        before = self.controller.cached_image
        check_stop(self.stopped)
        capture = self.controller.post_screencap().wait()
        after = capture.get() if capture.succeeded else None
        if (before is None or after is None or not hd.valid_frame(before) or not hd.valid_frame(after)
                or before.shape[:2] != (720, 1280) or after.shape[:2] != (720, 1280)
                or self.controller.resolution != self.size or not matches_input_area(before, self.size)
                or not matches_input_area(after, self.size)):
            raise Blocked("高清版恢复前台后无法确认有效画面，未发送鼠标操作。")
        if not _same_target(before, after, points):
            raise Blocked("高清版恢复前台后画面或操作目标已变化，未发送鼠标操作。")
        self._check_active()
        check_client_size(self.window, self.size)
        windows_hdr.require_sdr(self.window)

    def check(self, *points: tuple[int, int]) -> None:
        # The Runner polls while a custom action can be about to tap or drag.
        started = time.monotonic()
        with self._lock:
            self.recover()
            self._check_active()
            if not points:
                return
            if self.steam_account:
                self.steam_account()
            windows_hdr.require_sdr(self.window)
            check_client_size(self.window, self.size)
            blocked = self._blocked_point(points)
            if blocked is not None and not self.window.steam:
                self._verify_target()
                self._check_active()
                _raise_window(wintypes.HWND(self.window.hwnd))
                pause(0.1, self.stopped)
                self._check_active()
                blocked = self._blocked_point(points)
                self._needs_review = blocked is None
            if blocked is not None:
                raise self._obstruction(blocked)
            if self._needs_review:
                self._review(points)
                if (blocked := self._blocked_point(points)) is not None:
                    raise self._obstruction(blocked)
                if time.monotonic() - started > 4:
                    raise Blocked("恢复前台用时过长，操作画面已过期。")
                self._needs_review = False
            check_stop(self.stopped)
