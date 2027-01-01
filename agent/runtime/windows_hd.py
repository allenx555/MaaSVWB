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
                raise RuntimeError("所选游戏有多个网易登录窗口，无法确定目标。")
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
        return " · 无法确认输入权限，若已是管理员，请刷新窗口后重试。"
    if source < target:
        return f" · 输入权限不足（完整性级别 Runner {source}，目标 {target}）"
    return ""


def input_allowed(window: GameWindow) -> bool:
    return not input_restriction(window)


def game_windows(*, platform: Platform = Platform.WINDOWS) -> list[GameWindow]:
    if sys.platform != "win32":
        raise RuntimeError("连接此客户端需要 Windows。")
    if not platform.pc:
        raise ValueError("仅 Windows 客户端支持选择游戏窗口。")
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
            raise RuntimeError(f"所选{name}窗口已关闭或发生变化，请刷新窗口后重试。")
    if not candidates:
        raise RuntimeError(f"未找到影之诗{name}游戏窗口。请打开游戏本体（仅启动器不够），再刷新窗口。")
    if len(candidates) != 1:
        raise RuntimeError(f"检测到多个{name}窗口，请选择窗口或指定 --hwnd：" +
                           "、".join(w.name for w in candidates))
    return candidates[0]


def check_window(window: GameWindow) -> None:
    if _owner(window.hwnd) != window.pid:
        raise RuntimeError("游戏窗口已关闭或发生变化，请重新连接。")
    if ctypes.windll.user32.IsIconic(wintypes.HWND(window.hwnd)):
        raise RuntimeError("游戏窗口已最小化，请还原窗口后重试。")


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
                raise RuntimeError("无法设置截图短边")
            if not controller.post_connection().wait().succeeded:
                raise RuntimeError("连接失败")
            for attempt in range(3):
                if attempt:
                    time.sleep(0.2)
                capture = controller.post_screencap().wait()
                if capture.succeeded and valid_frame(capture.get()):
                    print(f"游戏窗口截图：{method.name}，鼠标配置：{mouse.name}")
                    return controller
            raise RuntimeError("没有有效画面或截图为纯色")
        except RuntimeError as error:
            errors.append(f"{method.name}: {error}")
    raise RuntimeError("游戏窗口截图失败，请检查窗口状态和权限。" + "；".join(errors))
