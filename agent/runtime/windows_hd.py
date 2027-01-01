"""Attach to a selected Shadowverse Windows client. Never start or focus it."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import os
from pathlib import Path, PureWindowsPath
import sys
import time

import numpy as np
from maa.controller import Win32Controller
from maa.define import MaaWin32InputMethodEnum as Input, MaaWin32ScreencapMethodEnum as Capture
from maa.toolkit import Toolkit

from routine import Platform
from runtime.i18n import tr


GAME_TITLE = "MuMu模拟器x影之诗高清版"
GLOBAL_TITLE = "ShadowverseWB"
GAME_CLASS = "UnityWndClass"
GW_OWNER = 4


@dataclass(frozen=True)
class GameWindow:
    hwnd: int
    pid: int
    platform: Platform = Platform.WINDOWS

    @property
    def address(self) -> str:
        return f"win32:{self.pid}:{self.hwnd}"

    @property
    def name(self) -> str:
        title = self.platform.label if self.platform.international else GAME_TITLE
        return f"{title} (PID {self.pid}, HWND {self.hwnd:#x})"


def _owner(hwnd: int) -> int:
    pid = wintypes.DWORD()
    ctypes.windll.user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
    return pid.value


def login_window(window: GameWindow) -> GameWindow | None:
    """The NetEase account dialog is a separate owned window, absent from Unity frames."""
    if window.platform.international or sys.platform != "win32":
        return None
    user = ctypes.windll.user32
    user.FindWindowExW.restype = wintypes.HWND
    user.GetWindow.restype = wintypes.HWND
    after = wintypes.HWND()
    dialog = None
    while hwnd := user.FindWindowExW(None, after, "MPAY_LOGIN", None):
        after = wintypes.HWND(hwnd)
        if (user.IsWindowVisible(after) and _owner(hwnd) == window.pid
                and user.GetWindow(after, GW_OWNER) == window.hwnd):
            if dialog:
                raise RuntimeError(tr("runner.multipleLogins"))
            dialog = GameWindow(hwnd, window.pid)
    return dialog


def process_path(pid: int) -> str:
    kernel = ctypes.windll.kernel32
    kernel.OpenProcess.restype = wintypes.HANDLE
    handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        buffer = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(buffer))
        if not kernel.QueryFullProcessImageNameW(wintypes.HANDLE(handle), 0, buffer, ctypes.byref(size)):
            return ""
        return buffer.value
    finally:
        kernel.CloseHandle(wintypes.HANDLE(handle))


def integrity_level(pid: int) -> int | None:
    """Read the integrity RID for a local process, without changing permissions."""
    if sys.platform != "win32":
        return None
    kernel = ctypes.windll.kernel32
    security = ctypes.windll.advapi32
    kernel.OpenProcess.restype = wintypes.HANDLE
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        return None
    token = wintypes.HANDLE()
    try:
        if not security.OpenProcessToken(wintypes.HANDLE(handle), 8, ctypes.byref(token)):  # TOKEN_QUERY
            return None
        size = wintypes.DWORD()
        security.GetTokenInformation(token, 25, None, 0, ctypes.byref(size))  # TokenIntegrityLevel
        if not size.value:
            return None
        label = ctypes.create_string_buffer(size.value)
        if not security.GetTokenInformation(token, 25, label, size, ctypes.byref(size)):
            return None
        sid = ctypes.c_void_p.from_buffer(label)
        security.GetSidSubAuthority.restype = ctypes.POINTER(wintypes.DWORD)
        return security.GetSidSubAuthority(sid, 0)[0]
    finally:
        if token:
            kernel.CloseHandle(token)
        kernel.CloseHandle(wintypes.HANDLE(handle))


def input_restriction(window: GameWindow) -> str:
    """Report the integrity mismatch without requesting different privileges."""
    source, target = integrity_level(os.getpid()), integrity_level(window.pid)
    if source is None or target is None:
        return tr("runner.readOnlyUnknown")
    if source < target:
        return tr("runner.readOnlyAccess", source, target)
    return ""


def input_allowed(window: GameWindow) -> bool:
    # Permission checks must never depend on whether a localized warning is empty.
    source, target = integrity_level(os.getpid()), integrity_level(window.pid)
    return source is not None and target is not None and source >= target


def game_windows(*, platform: Platform = Platform.WINDOWS) -> list[GameWindow]:
    if sys.platform != "win32":
        raise RuntimeError(tr("runner.windowsOnly"))
    if not platform.pc:
        raise ValueError(tr("runner.windowsOnlySelection"))
    title = GLOBAL_TITLE if platform.international else GAME_TITLE
    # The NetEase launcher can rename its running Unity image to .o.
    images = {title.casefold() + ext for ext in ((".exe",) if platform.international else (".exe", ".o"))}
    matches: list[GameWindow] = []
    for window in Toolkit.find_desktop_windows():
        if window.class_name != GAME_CLASS or window.window_name != title:
            continue
        hwnd = window.hwnd if isinstance(window.hwnd, int) else window.hwnd.value
        if not hwnd:
            continue
        pid = _owner(hwnd)
        if not pid:
            continue
        path = process_path(pid)
        exe = PureWindowsPath(path)
        if exe.name.casefold() not in images:
            continue
        if platform.international:
            # Both stores use the same Unity class, title and executable name.
            steam = exe.match("steamapps/common/ShadowverseWB/ShadowverseWB.exe")
            if platform == Platform.STEAM and not steam:
                continue
            if platform == Platform.EPIC and (steam or not (Path(path).parent / ".egstore").is_dir()):
                continue
        matches.append(GameWindow(hwnd, pid, platform))
    return matches


def choose_window(hwnd: int | None = None, pid: int | None = None, *, platform: Platform = Platform.WINDOWS) -> GameWindow:
    candidates = game_windows(platform=platform)
    name = platform.label
    if hwnd is not None:
        candidates = [w for w in candidates if w.hwnd == hwnd and (pid is None or w.pid == pid)]
        if not candidates:
            raise RuntimeError(tr("runner.windowChanged", name))
    if not candidates:
        raise RuntimeError(tr("runner.windowMissing", name))
    if len(candidates) != 1:
        raise RuntimeError(tr("runner.windowMultiple", name, tr("runner.windowDivider").join(w.name for w in candidates)))
    return candidates[0]


def check_window(window: GameWindow) -> None:
    if _owner(window.hwnd) != window.pid:
        raise RuntimeError(tr("runner.windowDisconnected"))
    if ctypes.windll.user32.IsIconic(wintypes.HWND(window.hwnd)):
        raise RuntimeError(tr("runner.windowMinimized"))


def valid_frame(image: np.ndarray | None) -> bool:
    if image is None or image.ndim != 3 or image.shape[2] < 3 or min(image.shape[:2]) < 2:
        return False
    # A successful PrintWindow call can still yield a flat black Unity surface.
    return float(image[::4, ::4, :3].std(axis=(0, 1)).max()) > 2.0


def connect_windows(window: GameWindow, *, mouse: Input = Input.PostMessage,
                    print_first: bool = False) -> Win32Controller:
    errors = []
    methods = (Capture.PrintWindow, Capture.FramePool) if print_first else (Capture.FramePool, Capture.PrintWindow)
    for method in methods:
        check_window(window)
        try:
            controller = Win32Controller(window.hwnd, method, mouse, Input.PostMessage)
            if not controller.set_screenshot_target_short_side(720):
                raise RuntimeError(tr("runner.shortSide"))
            if not controller.post_connection().wait().succeeded:
                raise RuntimeError(tr("runner.noConnection"))
            for attempt in range(3):
                if attempt:
                    time.sleep(0.2)
                capture = controller.post_screencap().wait()
                if capture.succeeded and valid_frame(capture.get()):
                    print(tr("runner.captureMouse", method.name, mouse.name))
                    return controller
            raise RuntimeError(tr("runner.invalidFrame"))
        except RuntimeError as error:
            errors.append(f"{method.name}: {error}")
    raise RuntimeError(tr("runner.windowCaptureFailed", tr("runner.errorDivider").join(errors)))
