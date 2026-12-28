"""Guard real mouse input to the selected Unity client, including nested daily actions."""
from __future__ import annotations

from collections.abc import Callable
import ctypes
from ctypes import wintypes
from math import ceil, dist

from routine.device import Blocked
from runtime import windows_hd as hd
from runtime.windows_launcher import check_stop, focus_window, pause, unobstructed
from runtime.windows_resolution import check_client_size


def restore_game(window: hd.GameWindow, stopped: Callable[[], bool]) -> None:
    """Restore a minimized, verified game before capturing or resizing it."""
    check_stop(stopped)
    user = ctypes.windll.user32
    hwnd = wintypes.HWND(window.hwnd)
    if not user.IsIconic(hwnd):
        return
    if hd.choose_window(window.hwnd, window.pid) != window or not hd.input_allowed(window):
        raise Blocked("未能核对最小化的高清版游戏窗口。")
    check_stop(stopped)
    user.ShowWindowAsync(hwnd, 9)  # SW_RESTORE
    for _ in range(30):
        pause(0.2, stopped)
        if not user.IsIconic(hwnd):
            hd.check_window(window)
            return
    raise Blocked("未能还原高清版游戏窗口。")


class GameMouse:
    def __init__(self, window: hd.GameWindow, controller, stopped: Callable[[], bool]):
        self.window = window
        self.stopped = stopped
        self.size = controller.resolution
        self.frame = controller.cached_image
        if self.frame is None or self.frame.shape[:2] != (720, 1280):
            raise Blocked("高清版前台鼠标需要 16:9 游戏画面。")

    def focus(self) -> None:
        """Only request activation at handoff, never steal focus back during a task."""
        check_stop(self.stopped)
        if hd.choose_window(self.window.hwnd, self.window.pid) != self.window or not hd.input_allowed(self.window):
            raise Blocked("无法确认高清版游戏窗口或操作权限。")
        user = ctypes.windll.user32
        for attempt in range(40):
            check_stop(self.stopped)
            hd.check_window(self.window)
            if hd.login_window(self.window):
                return  # The separate MPAY dialog must be handled first.
            if user.GetForegroundWindow() == self.window.hwnd:
                return
            if attempt == 0:
                user.SetForegroundWindow(wintypes.HWND(self.window.hwnd))
            elif attempt == 2:
                focus_window(self.window)
            pause(0.25, self.stopped)
        raise Blocked("高清版游戏未取得前台，未发送鼠标操作。")

    def check(self, *points: tuple[int, int]) -> None:
        check_stop(self.stopped)
        hd.check_window(self.window)
        user = ctypes.windll.user32
        hwnd = wintypes.HWND(self.window.hwnd)
        if (user.GetForegroundWindow() != self.window.hwnd or not user.IsWindowVisible(hwnd)
                or not user.IsWindowEnabled(hwnd) or hd.login_window(self.window)):
            raise Blocked("高清版游戏已失去前台或不可用，已停止鼠标操作。")
        if not points:
            return
        check_client_size(self.window, self.size)
        if len(points) == 2:
            # Check along the drag path as well as both endpoints.
            (x, y), (tx, ty) = points
            steps = max(1, ceil(dist(*points) / 16))
            points = tuple((round(x + (tx - x) * i / steps), round(y + (ty - y) * i / steps))
                           for i in range(steps + 1))
        if not all(unobstructed(self.window, self.frame, point) for point in points):
            raise Blocked("高清版游戏鼠标目标被遮挡或不在屏幕内，已停止操作。")
        check_stop(self.stopped)
