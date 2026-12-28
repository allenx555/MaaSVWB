"""Explicit Windows HD launch routes. Only the MuMu route may discover an instance."""
from __future__ import annotations

from collections.abc import Callable
import _ctypes
import ctypes
from ctypes import wintypes
from dataclasses import dataclass, replace
from importlib import import_module
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Any

from maa.define import OCRResult
from maa.pipeline import JOCR, JRecognitionType

from routine.device import Blocked, Cancelled
from runtime import windows_hd as hd
from runtime.mumu_discovery import HD_PACKAGE, detect_hd_mumu
from runtime.session import create_tasker
from runtime.windows_steam import APP_ID

TITLE = "MuMu模拟器影之诗高清版启动器"
LAUNCHER = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / (
    "MuMuGamePartnership/Shadowverse/launcher.exe"
)
TITLE_ROUTES = ("launcher", "mumu", "sevo", "steam")
STEAM_URI = f"steam://rungameid/{APP_ID}"
ROUTES = ("running", "entry", *TITLE_ROUTES)
_COM_ERROR = getattr(_ctypes, "COMError", OSError)


class LauncherNotReady(RuntimeError):
    """Startup checks or updates are still covering the launcher button."""


@dataclass(frozen=True)
class Startup:
    route: str
    entry: Path | None = None
    instance: int | None = None
    foreground: bool = False
    invoke_only: bool = False

    def validate(self) -> None:
        if self.route not in ROUTES:
            raise ValueError("未知的高清版启动方式")
        if self.invoke_only and (self.route != "launcher" or self.foreground):
            raise ValueError("仅 Invoke 模式只支持已打开的官方启动器，不能使用前台鼠标。")
        if self.route == "mumu":
            if (self.entry is None) != (self.instance is None):
                raise ValueError("MuMu 自动检测需同时省略 --windows-entry 和 --mumu-index，手动指定时请同时填写。")
            if self.instance is not None and not 0 <= self.instance <= 2147483647:
                raise ValueError("请指定有效的 MuMu 实例编号。")
        elif self.instance is not None:
            raise ValueError("只有 MuMu 方式可指定 --mumu-index")
        elif (self.route in ("entry", "sevo")) != (self.entry is not None):
            raise ValueError("请检查本机入口或 SEVO 的 --windows-entry 设置。")
        if self.entry and (not self.entry.is_absolute() or str(self.entry).startswith("\\\\")):
            raise ValueError("请指定本机启动入口的完整路径。")
        if self.route == "entry" and self.entry and (
                self.entry.suffix.lower() not in (".lnk", ".exe") or self.entry == LAUNCHER):
            raise ValueError("请选择本机快捷方式或程序。该网易启动器不支持直接运行。")
        if self.entry and self.route in ("mumu", "sevo"):
            executable = "mumu-cli.exe" if self.route == "mumu" else "sevo.exe"
            if self.entry.name.casefold() != executable:
                raise ValueError(f"请指定本机安装目录下的 {executable} 完整路径。")
        if self.route in ("sevo", "steam") and self.foreground:
            raise ValueError("独立启动不使用官方启动器的前台鼠标。")
        if self.route == "running" and self.foreground:
            raise ValueError("仅连接已运行游戏时不能操作启动器")


def check_stop(stopped: Callable[[], bool]) -> None:
    if stopped():
        raise Cancelled()


def pause(seconds: float, stopped: Callable[[], bool]) -> None:
    deadline = time.monotonic() + seconds
    while (remaining := deadline - time.monotonic()) > 0:
        check_stop(stopped)
        time.sleep(min(remaining, 0.2))
    check_stop(stopped)


def prepare_dpi() -> None:
    if sys.platform != "win32":
        raise RuntimeError("Windows 高清版连接仅适用于 Windows。")
    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))


def find_launcher() -> hd.GameWindow | None:
    targets = []
    for item in hd.Toolkit.find_desktop_windows():
        if item.window_name != TITLE or not item.class_name.startswith("HwndWrapper[launcher;"):
            continue
        hwnd = item.hwnd if isinstance(item.hwnd, int) else item.hwnd.value
        if hwnd and (pid := hd._owner(hwnd)) and Path(hd.process_path(pid)) == LAUNCHER:
            targets.append(hd.GameWindow(hwnd, pid))
    if len(targets) > 1:
        raise Blocked("存在多个官方启动器，请只保留一个。")
    return targets[0] if targets else None


def open_entry(config: Startup) -> None:
    config.validate()
    if config.route == "steam":
        try:
            os.startfile(STEAM_URI)
        except OSError as exc:
            raise Blocked("无法启动 Steam，请确认已安装 Steam 并可正常启动游戏。") from exc
        print("已通过 Steam 请求启动国际服，正在等待游戏窗口。", flush=True)
        return
    path = config.entry
    if not path or not path.is_file():
        raise Blocked("未找到配置的本机启动入口，请检查完整路径。")
    try:
        if config.route == "entry":
            os.startfile(str(path))
        elif config.route == "sevo":
            # SEVO may exit before Unity appears. Only the game window confirms startup.
            os.startfile(str(path), arguments="--skip", cwd=str(path.parent))
            print("已请求 SEVO 独立启动，等待高清版游戏窗口。", flush=True)
        elif config.route == "mumu":
            result = subprocess.run(
                [str(path), "control", "-v", str(config.instance), "app", "launch", "-pkg", HD_PACKAGE],
                timeout=15, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW,
            )
            if result.returncode or json.loads(result.stdout).get("errcode") != 0:
                raise Blocked("MuMu 高清版入口启动失败。")
        else:
            raise Blocked("当前模式不允许启动外部程序。")
    except (OSError, ValueError, AttributeError, subprocess.TimeoutExpired) as exc:
        raise Blocked("本机入口启动失败或超时，请先检查该入口能否正常启动。") from exc


def start_button(tasker, image) -> tuple[int, int]:
    result = tasker.post_recognition(
        JRecognitionType.OCR, JOCR(expected=["^开始游戏$"]), image
    ).wait().get()
    matches = [
        hit.box for node in (result.nodes if result else []) if node.recognition
        for hit in node.recognition.filtered_results
        if isinstance(hit, OCRResult) and hit.text == "开始游戏" and hit.score >= 0.95
    ]
    if not matches:
        raise LauncherNotReady("未识别到“开始游戏”，请检查官方启动器。")
    if len(matches) != 1:
        raise RuntimeError("没有唯一、清晰的“开始游戏”按钮，未发送点击。")
    left, top, w, h = matches[0]
    x, y = left + w // 2, top + h // 2
    height, width = image.shape[:2]
    if not (0.65 * width < x < 0.94 * width and 0.65 * height < y < 0.95 * height):
        raise RuntimeError("启动器布局已变化，未发送点击。")
    return x, y


def screen_point(window: hd.GameWindow, image, point: tuple[int, int]) -> tuple[int, int]:
    user = ctypes.windll.user32
    hwnd = wintypes.HWND(window.hwnd)
    area = wintypes.RECT()
    if not user.GetClientRect(hwnd, ctypes.byref(area)):
        raise Blocked("无法确认窗口客户区。")
    height, width = image.shape[:2]
    if area.right <= 0 or area.bottom <= 0 or not (0 <= point[0] < width and 0 <= point[1] < height):
        raise Blocked("窗口客户区或按钮位置无效。")
    p = wintypes.POINT(round(point[0] * area.right / width), round(point[1] * area.bottom / height))
    if not user.ClientToScreen(hwnd, ctypes.byref(p)):
        raise Blocked("无法确认按钮屏幕位置。")
    return p.x, p.y


def unobstructed(window: hd.GameWindow, image, point: tuple[int, int]) -> bool:
    user = ctypes.windll.user32
    screen = wintypes.POINT(*screen_point(window, image, point))
    return (user.GetForegroundWindow() == window.hwnd
            and user.GetAncestor(user.WindowFromPoint(screen), 2) == window.hwnd)


def focus_window(window: hd.GameWindow) -> bool:
    """Ask UI Automation to focus the verified top-level window, never a button."""
    try:
        com = import_module("comtypes.client")
        uia: Any = com.GetModule("UIAutomationCore.dll")
        client: Any = com.CreateObject(uia.CUIAutomation, interface=uia.IUIAutomation)
        element = client.ElementFromHandle(window.hwnd)
        if (element.CurrentProcessId != window.pid or element.CurrentNativeWindowHandle != window.hwnd
                or element.CurrentIsOffscreen or not element.CurrentIsEnabled):
            return False
        element.SetFocus()
        # SetFocus can return successfully even when the window stays covered.
        return True
    except (ImportError, OSError, AttributeError, ValueError, _COM_ERROR):
        return False


def wait_for_foreground(window: hd.GameWindow, image, point: tuple[int, int], stopped: Callable[[], bool]) -> None:
    check_stop(stopped)
    if find_launcher() != window:
        raise Blocked("启动器已变化，未请求前台。")
    user = ctypes.windll.user32
    if user.GetForegroundWindow() != window.hwnd:
        user.SetForegroundWindow(wintypes.HWND(window.hwnd))
    for attempt in range(80):
        pause(0.25, stopped)
        hd.check_window(window)
        if unobstructed(window, image, point):
            print("已确认启动器位于前台，按钮未被遮挡。", flush=True)
            return
        if attempt == 1 and user.GetForegroundWindow() != window.hwnd:
            if find_launcher() != window or hd.game_windows():
                raise Blocked("启动器状态已变化，未发送点击。")
            check_stop(stopped)
            if focus_window(window):
                print("已通过 UI Automation 请求启动器焦点，正在核对窗口。", flush=True)
        if attempt == 4:
            print("等待官方启动器处于前台且按钮未被遮挡。", flush=True)
    raise Blocked("启动器未取得前台或按钮被遮挡，未发送点击。")


def invoke_pattern(window: hd.GameWindow, x: int, y: int) -> Any:
    """Resolve a single Invoke provider at the twice-verified OCR location."""
    try:
        # Do not load COM on Android, on the game-only route or for probes.
        com = import_module("comtypes.client")
        uia: Any = com.GetModule("UIAutomationCore.dll")
        client: Any = com.CreateObject(uia.CUIAutomation, interface=uia.IUIAutomation)
        root = client.ElementFromHandle(window.hwnd)
        if root.CurrentProcessId != window.pid or root.CurrentNativeWindowHandle != window.hwnd:
            raise Blocked("自动化窗口身份已变化，未发送启动请求。")
        area = root.CurrentBoundingRectangle
        if not (area.left <= x < area.right and area.top <= y < area.bottom):
            raise Blocked("自动化窗口与启动器画面位置不一致。")
        items = root.FindAll(uia.TreeScope_Descendants, client.CreateTrueCondition())
        matches = []
        invokable = 0
        artwork = set()
        for index in range(items.Length):
            item = items.GetElement(index)
            can_invoke = bool(item.GetCurrentPropertyValue(uia.UIA_IsInvokePatternAvailablePropertyId))
            automation_id = item.CurrentAutomationId
            if not can_invoke and automation_id not in ("imgBtnMain", "lblBtnText"):
                continue
            bounds = item.CurrentBoundingRectangle
            inside = bounds.left <= x < bounds.right and bounds.top <= y < bounds.bottom
            name = "".join((item.CurrentName or "").split())
            if not can_invoke:
                # The observed WPF launcher draws a label over a bitmap.
                # Exposing a UIA element does not mean it implements Invoke.
                if inside and item.CurrentProcessId == window.pid:
                    if automation_id == "imgBtnMain" and item.CurrentClassName == "Image":
                        artwork.add("image")
                    if automation_id == "lblBtnText" and name == "开始游戏":
                        artwork.add("label")
                continue
            invokable += 1
            if not inside:
                if name == "开始游戏":
                    raise Blocked("开始游戏控件与 OCR 位置不一致，未发送启动请求。")
                continue
            if not (item.CurrentProcessId == window.pid and name == "开始游戏"
                    and item.CurrentIsEnabled and not item.CurrentIsOffscreen):
                raise Blocked("按钮位置上的可调用控件不符合启动条件，未发送请求。")
            matches.append(item)
        print(f"UI Automation · {root.CurrentFrameworkId} · 控件 {items.Length} · 可 Invoke {invokable}"
              f" · 匹配开始游戏 {len(matches)}", flush=True)
        if not matches:
            if artwork == {"image", "label"}:
                print("已定位 imgBtnMain 图片与 lblBtnText 开始游戏文字，两者均不支持 Invoke。", flush=True)
            return None
        if len(matches) == 1:
            return matches[0].GetCurrentPattern(uia.UIA_InvokePatternId).QueryInterface(uia.IUIAutomationInvokePattern)
    except ImportError:
        return None
    except (OSError, AttributeError, ValueError, _COM_ERROR) as exc:
        raise Blocked("无法读取官方启动器的自动化按钮，请检查窗口状态和进程权限。") from exc
    raise Blocked("启动器控件与画面不一致，未发送点击。")


def start_once(root: Path, window: hd.GameWindow, *, click: bool, foreground: bool,
               stopped: Callable[[], bool], invoke_only: bool = False) -> bool:
    """A successful dispatch still needs a new Unity window as confirmation."""
    check_stop(stopped)
    if foreground and invoke_only:
        raise Blocked("仅 Invoke 模式禁止前台鼠标。")
    if click and not hd.input_allowed(window):
        raise Blocked("启动器权限高于 Runner 或无法确认权限，未发送点击。")
    if click:
        print(f"启动器 PID {window.pid} · 完整性级别 Runner {hd.integrity_level(os.getpid())}，"
              f"目标 {hd.integrity_level(window.pid)}", flush=True)
    controller = hd.connect_windows(window, mouse=hd.Input.Seize if click and foreground else hd.Input.SendMessage,
                                    print_first=click)
    tasker = create_tasker(root, controller, extra_actions={})
    deadline = time.monotonic() + 45
    image = controller.cached_image
    while True:
        try:
            point = start_button(tasker, image)
            break
        except LauncherNotReady:
            if not click or time.monotonic() >= deadline:
                raise
            pause(1, stopped)
            # A self-update may replace the launcher while its button is
            # unavailable. Only rebind before any input has been sent.
            if hd.game_windows() or find_launcher() != window:
                return False
            hd.check_window(window)
            image = controller.post_screencap().wait().get()
    if not click:
        print("已识别官方启动器的“开始游戏”按钮，仅检查，不点击。")
        return False
    check_stop(stopped)
    hd.check_window(window)
    if foreground:
        wait_for_foreground(window, image, point, stopped)
    image = controller.post_screencap().wait().get()
    if not hd.valid_frame(image) or start_button(tasker, image) != point:
        raise Blocked("启动器按钮发生变化，未发送点击。")
    pattern = None
    if not foreground:
        # Only fall back before dispatch. An Invoke failure is ambiguous and
        # must never cause a second click.
        pattern = invoke_pattern(window, *screen_point(window, image, point))
        if pattern is None:
            if invoke_only:
                raise Blocked("未取得开始游戏的 Invoke 接口，未发送窗口消息或鼠标输入。")
            print("未取得启动器自动化按钮，将使用已核对位置的窗口消息。")
    if hd.game_windows():
        return False
    hd.check_window(window)
    if find_launcher() != window or (foreground and not unobstructed(window, image, point)):
        raise Blocked("启动器状态已变化，未发送点击。")
    check_stop(stopped)
    if pattern is None:
        print(f"已复核开始游戏按钮，正在使用 {'Seize' if foreground else 'SendMessage'} 请求启动。", flush=True)
        if not controller.post_click(*point).wait().succeeded:
            raise Blocked("官方启动器点击未完成。")
    else:
        try:
            print("已复核开始游戏按钮，正在使用 UI Automation 请求启动。", flush=True)
            pattern.Invoke()
        except (OSError, _COM_ERROR) as exc:
            raise Blocked("无法确认启动器调用的结果，不重复点击。") from exc
    return True


def acquire(root: Path, config: Startup, hwnd: int | None, pid: int | None,
            stopped: Callable[[], bool]) -> tuple[hd.GameWindow, bool]:
    """Prefer a live client. Never relaunch a stale explicit window selection."""
    config.validate()
    check_stop(stopped)
    if config.route == "steam":
        if hwnd is not None or hd.game_windows(steam=True):
            return hd.choose_window(hwnd, pid, steam=True), False
        check_stop(stopped)
        open_entry(config)
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            check_stop(stopped)
            if hd.game_windows(steam=True):
                return hd.choose_window(steam=True), True
            pause(0.5, stopped)
        raise Blocked("等待国际服-Steam 窗口超时，请检查 Steam 登录、安装和更新状态。")
    if hwnd is not None or config.route == "running" or hd.game_windows():
        return hd.choose_window(hwnd, pid), False
    # An open official launcher must never intercept an explicit SEVO request.
    sevo = config.route == "sevo"
    existing_launcher = None if sevo else find_launcher()
    if not existing_launcher and config.route == "mumu" and config.entry is None:
        match = detect_hd_mumu()
        check_stop(stopped)
        # A game or launcher may have appeared while reading the instance files.
        if hd.game_windows():
            return hd.choose_window(), False
        existing_launcher = find_launcher()
        if not existing_launcher:
            if match is None:
                raise Blocked("无法唯一匹配 MuMu 高清版实例。请先打开官方启动器，或在启动设置中手动指定 MuMu。")
            cli, index = match
            config = replace(config, entry=cli, instance=index)
            print(f"自动检测到 MuMu 实例 {index}，正在请求启动高清版。", flush=True)
    if not existing_launcher:
        if config.route == "launcher":
            raise Blocked("请先打开官方高清版启动器，或选择有效的本机入口。")
        check_stop(stopped)
        open_entry(config)
    deadline = time.monotonic() + 90
    requested = False
    while time.monotonic() < deadline:
        check_stop(stopped)
        if hd.game_windows():
            return hd.choose_window(), requested or existing_launcher is None
        if not sevo and not requested and (target := find_launcher()):
            # The launcher might still be checking for updates. Wait for the
            # first stable button before requesting the launch, at most once.
            pause(5, stopped)
            if hd.game_windows():
                return hd.choose_window(), False
            if find_launcher() == target:
                requested = start_once(root, target, click=True, foreground=config.foreground, stopped=stopped,
                                       invoke_only=config.invoke_only)
                if requested:
                    print("已发送启动请求，等待官方高清版游戏窗口。", flush=True)
        pause(0.5, stopped)
    if sevo:
        raise Blocked("未等到高清版游戏窗口。请检查 SEVO 的安装和更新状态，退出已打开的 SEVO 后重试。")
    raise Blocked("等待高清版游戏窗口超时，请检查启动器是否要求更新、登录或人工操作。")


def after_update(root: Path, config: Startup, stopped: Callable[[], bool]) -> hd.GameWindow:
    """Wait for a returning client or an eligible launcher. Never switch MuMu again."""
    for _ in range(40):
        pause(0.5, stopped)
        if hd.game_windows(steam=config.route == "steam") or (config.route not in ("sevo", "steam") and find_launcher()):
            break
    if config.route == "mumu":
        config = Startup("launcher", foreground=config.foreground)
    window, _ = acquire(root, config, None, None, stopped)
    return window
