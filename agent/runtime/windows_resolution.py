"""Resize only the selected HD game client, in physical pixels, under its device lock."""
from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import logging
import sys
import time

from routine.config import WINDOWS_RESOLUTIONS
from routine.device import Blocked, Cancelled
from runtime import windows_hd as hd
from runtime.session import matches_input_area

Size = tuple[int, int]
Stop = Callable[[], bool]
SUPPORTED = tuple((int(w), int(h)) for w, h in (size.split("x") for size in WINDOWS_RESOLUTIONS))

# SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_NOOWNERZORDER | SWP_ASYNCWINDOWPOS
_RESIZE_ONLY = 0x0002 | 0x0004 | 0x0010 | 0x0200 | 0x4000


def _check_stop(stopped: Stop) -> None:
    if stopped():
        raise Cancelled()


@contextmanager
def _physical_pixels() -> Iterator[ctypes.WinDLL]:
    if sys.platform != "win32":
        raise Blocked("调整游戏窗口需要 Windows。")
    try:
        user = ctypes.WinDLL("user32")
        # Do not change the DPI mode of MaaFramework or other threads. A DPI
        # context is pointer-sized, including the value returned for restoration.
        switch = user.SetThreadDpiAwarenessContext
        switch.argtypes = [wintypes.HANDLE]
        switch.restype = wintypes.HANDLE
        previous = switch(ctypes.c_void_p(-4))  # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
        if not previous:
            raise Blocked("无法确认游戏客户区的实际像素尺寸。")
        try:
            yield user
        finally:
            if not switch(previous):
                logging.warning("未能恢复原线程的 DPI 感知模式。")
    except (OSError, AttributeError, ctypes.ArgumentError) as exc:
        raise Blocked("无法读取或调整游戏窗口，请检查窗口状态和权限。") from exc


@dataclass(frozen=True)
class _Geometry:
    client: Size
    outer: Size
    dpi: int

    def target(self, size: Size) -> Size:
        # Include the actual non-client area, including invisible resize borders.
        return (size[0] + self.outer[0] - self.client[0],
                size[1] + self.outer[1] - self.client[1])


def _client_size(user: ctypes.WinDLL, window: hd.GameWindow) -> Size:
    client = wintypes.RECT()
    if not user.GetClientRect(wintypes.HWND(window.hwnd), ctypes.byref(client)):
        raise Blocked("无法读取游戏客户区尺寸。")
    return client.right - client.left, client.bottom - client.top


def check_client_size(window: hd.GameWindow, expected: Size) -> None:
    # Poll only the client rectangle, without enumerating windows on every tick.
    with _physical_pixels() as user:
        if _client_size(user, window) != expected:
            raise Blocked("游戏客户区尺寸已变化，请重新连接。")


def _measure(user: ctypes.WinDLL, window: hd.GameWindow, stopped: Stop) -> _Geometry:
    _check_stop(stopped)
    try:
        if hd.choose_window(window.hwnd, window.pid, platform=window.platform) != window or not hd.input_allowed(window):
            raise Blocked("无法确认游戏窗口身份或操作权限。")
        hd.check_window(window)
    except RuntimeError as exc:
        raise Blocked(str(exc)) from exc
    hwnd = wintypes.HWND(window.hwnd)
    if not user.IsWindowVisible(hwnd) or not user.IsWindowEnabled(hwnd):
        raise Blocked("游戏窗口不可见或暂时无法操作。")
    outer = wintypes.RECT()
    dpi = user.GetDpiForWindow(hwnd)
    if not dpi or not user.GetWindowRect(hwnd, ctypes.byref(outer)):
        raise Blocked("无法读取游戏窗口和客户区尺寸。")
    width, height = _client_size(user, window)
    full = outer.right - outer.left, outer.bottom - outer.top
    if not (0 < width <= full[0] and 0 < height <= full[1]):
        raise Blocked("游戏窗口尺寸异常，请等待游戏画面稳定。")
    _check_stop(stopped)
    return _Geometry((width, height), full, dpi)


def verify_input_area(window: hd.GameWindow, controller, stopped: Stop) -> Size:
    """The last recognition frame must still cover this exact physical client."""
    image = controller.cached_image
    size = controller.resolution
    if image is None or image.shape[:2] != (720, 1280) or not matches_input_area(image, size):
        raise Blocked("无法确认游戏输入区域，请检查游戏比例和黑边。")
    with _physical_pixels() as user:
        if _measure(user, window, stopped).client != size:
            raise Blocked("游戏客户区与截图尺寸不一致，未发送输入。")
    return size


def _request(user: ctypes.WinDLL, window: hd.GameWindow, before: _Geometry, size: Size, stopped: Stop) -> None:
    hwnd = wintypes.HWND(window.hwnd)
    if _measure(user, window, stopped) != before:
        raise Blocked("游戏窗口尺寸或缩放比例已变化，未调整窗口。")
    style = user.GetWindowLongW(hwnd, -16)  # GWL_STYLE
    # Exclude child windows, maximized windows and unframed fullscreen surfaces.
    if user.IsZoomed(hwnd) or style & 0x40000000 or not (style & 0x00C40000):  # WS_CHILD, WS_CAPTION | WS_THICKFRAME
        raise Blocked("请将游戏切换为普通窗口模式后再调整分辨率。")
    width, height = before.target(size)
    _check_stop(stopped)
    if not user.SetWindowPos(hwnd, None, 0, 0, width, height, _RESIZE_ONLY):
        raise Blocked("游戏窗口未接受尺寸调整请求。")


def _confirm(user: ctypes.WinDLL, window: hd.GameWindow, size: Size, stopped: Stop) -> None:
    # SetWindowPos may only have queued the request. Unity can also reset the
    # size while processing it. Require consecutive matching measurements.
    deadline = time.monotonic() + 2
    last = None
    while True:
        current = _measure(user, window, stopped)
        if current.client == size and current == last:
            return
        if time.monotonic() >= deadline:
            raise Blocked(f"游戏客户区未稳定在 {size[0]}×{size[1]}，实际为 {current.client[0]}×{current.client[1]}。")
        last = current
        time.sleep(0.1)


def _rollback(user: ctypes.WinDLL, window: hd.GameWindow, before: _Geometry, requested: Size) -> None:
    # A stop can arrive between dispatch and the game's first size change.
    # Only undo our own request, never an unrelated resize made in the meantime.
    def cleanup() -> bool:
        return False

    for _ in range(6):
        current = _measure(user, window, cleanup)
        if current.client != before.client:
            if current.client != requested:
                raise Blocked("游戏窗口已另行调整，跳过回滚。")
            _request(user, window, current, before.client, cleanup)
            _confirm(user, window, before.client, cleanup)
            return
        time.sleep(0.1)


def apply_resolution(window: hd.GameWindow, size: Size, stopped: Stop) -> tuple[Size, Size | None]:
    """Return the effective size and, only for a confirmed change, the original size."""
    _check_stop(stopped)
    if size not in SUPPORTED or any(type(n) is not int for n in size):
        raise Blocked("Windows 客户端仅支持 1280×720、1920×1080 或 2560×1440。")
    with _physical_pixels() as user:
        before = _measure(user, window, stopped)
        if before.client in SUPPORTED:
            _confirm(user, window, before.client, stopped)
            return before.client, None
        _request(user, window, before, size, stopped)
        try:
            _confirm(user, window, size, stopped)
        except (Exception, KeyboardInterrupt):
            try:
                _rollback(user, window, before, size)
            except Exception as exc:
                logging.warning("未能确认游戏原始窗口尺寸已恢复：%s", exc)
            raise
        return size, before.client


def _process_start(window: hd.GameWindow) -> int:
    kernel = ctypes.windll.kernel32
    kernel.OpenProcess.restype = wintypes.HANDLE
    handle = kernel.OpenProcess(0x1000, False, window.pid)
    if not handle:
        return 0
    try:
        times = [wintypes.FILETIME() for _ in range(4)]
        if not kernel.GetProcessTimes(wintypes.HANDLE(handle), *(ctypes.byref(t) for t in times)):
            return 0
        return (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
    finally:
        kernel.CloseHandle(wintypes.HANDLE(handle))


def recovery_info(window: hd.GameWindow, original: Size) -> dict:
    return dict(window=window.address, started=_process_start(window), client=original)


def recover_resolution(window: hd.GameWindow, data: dict, requested: Size) -> None:
    if (not data.get("started") or data["window"] != window.address
            or data["started"] != _process_start(window) or requested not in SUPPORTED):
        raise Blocked("无法确认上次调整的游戏窗口实例")
    original = tuple(data["client"])
    restore_resolution(window, original, requested, lambda: False)


def restore_resolution(window: hd.GameWindow, original: Size | None, requested: Size, stopped: Stop) -> None:
    """Leave subsequent manual changes alone, including changes to window mode."""
    if original is None or original == requested:
        return
    _check_stop(stopped)
    if requested not in SUPPORTED or len(original) != 2 or any(type(n) is not int or not 0 < n < 65536 for n in original):
        raise Blocked("游戏窗口恢复参数无效。")
    with _physical_pixels() as user:
        current = _measure(user, window, stopped)
        if current.client == original:
            return  # A previous restore completed before the journal could be cleared.
        if current.client != requested:
            raise Blocked("游戏客户区已另行调整，未覆盖当前尺寸。")
        _request(user, window, current, original, stopped)
        _confirm(user, window, original, stopped)
