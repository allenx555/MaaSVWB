"""Connect to a running client or launch through the CN launcher (optionally via MuMu) or an international store."""
from __future__ import annotations

from collections.abc import Callable
from contextlib import nullcontext
import _ctypes
import ctypes
from ctypes import wintypes
from dataclasses import KW_ONLY, dataclass
from importlib import import_module
import os
from pathlib import Path
import sys
import time
from typing import Any

from maa.define import OCRResult
from maa.pipeline import JOCR, JRecognitionType

from routine import Platform
from routine.config import data_directory
from routine.device import Blocked, Cancelled, device_lock
from runtime import windows_hd as hd
from runtime.i18n import tr
from runtime.mumu import MuMuInstance, instance_lock, validate_target
from runtime.mumu_discovery import detect_hd_mumu
from runtime.session import create_tasker
from runtime.windows_epic import URI as EPIC_URI
from runtime.windows_steam import APP_ID

TITLE = "MuMu模拟器影之诗高清版启动器"
LAUNCHER = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / (
    "MuMuGamePartnership/Shadowverse/launcher.exe"
)
STORE_URIS = {Platform.STEAM: f"steam://rungameid/{APP_ID}", Platform.EPIC: EPIC_URI}
TITLE_ROUTES = ("launcher", "mumu", *(p.value for p in STORE_URIS))
ROUTES = ("running", *TITLE_ROUTES)
_COM_ERROR = getattr(_ctypes, "COMError", OSError)


class LauncherNotReady(RuntimeError):
    """Startup checks or updates are still covering the launcher button."""


@dataclass(frozen=True)
class Startup:
    route: str
    _: KW_ONLY
    foreground: bool = False
    invoke_only: bool = False
    mumu_cli: Path | None = None
    mumu_index: int | None = None

    @property
    def platform(self) -> Platform:
        return Platform(self.route) if self.route in STORE_URIS else Platform.WINDOWS

    def validate(self) -> None:
        if self.route not in ROUTES:
            raise ValueError("未知的高清版启动方式")
        if self.mumu_cli is not None or self.mumu_index is not None:
            if self.route != "mumu" or self.mumu_cli is None or self.mumu_index is None:
                raise ValueError("通过 MuMu 启动高清版时，请同时指定程序路径和实例编号，或留空自动检测。")
            validate_target(self.mumu_cli, self.mumu_index)
        if self.invoke_only and (self.route != "launcher" or self.foreground):
            raise ValueError("仅 Invoke 模式只支持已打开的官方启动器，不能使用前台鼠标。")
        if self.platform.international and self.foreground:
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


def window_at(window: hd.GameWindow, image, point: tuple[int, int]) -> int:
    user = ctypes.windll.user32
    screen = wintypes.POINT(*screen_point(window, image, point))
    return user.GetAncestor(user.WindowFromPoint(screen), 2)


def unobstructed(window: hd.GameWindow, image, point: tuple[int, int]) -> bool:
    return (ctypes.windll.user32.GetForegroundWindow() == window.hwnd
            and window_at(window, image, point) == window.hwnd)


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
            print(tr("runner.launcherForegroundButtonUnobstructed"), flush=True)
            return
        if attempt == 1 and user.GetForegroundWindow() != window.hwnd:
            if find_launcher() != window or hd.game_windows():
                raise Blocked("启动器状态已变化，未发送点击。")
            check_stop(stopped)
            if focus_window(window):
                print(tr("runner.requestedLauncherFocusViaUi"), flush=True)
        if attempt == 4:
            print(tr("runner.waitingVisibleLauncherButtonForeground"), flush=True)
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
        print(tr("runner.uiAutomationControlsInvokableStart", root.CurrentFrameworkId, items.Length, invokable, len(matches)), flush=True)
        if not matches:
            if artwork == {"image", "label"}:
                print(tr("runner.foundImgbtnmainLblbtntextNeitherSupports"), flush=True)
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
        print(tr("runner.launcherPidIntegrityLevelsRunner", window.pid, hd.integrity_level(os.getpid()), hd.integrity_level(window.pid)), flush=True)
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
        print(tr("runner.officialStartButtonDetectedNo"))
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
            print(tr("runner.noAutomationButtonAvailableUsing"))
    if hd.game_windows():
        return False
    hd.check_window(window)
    if find_launcher() != window or (foreground and not unobstructed(window, image, point)):
        raise Blocked("启动器状态已变化，未发送点击。")
    check_stop(stopped)
    if pattern is None:
        print(tr("runner.startButtonVerifiedRequestingLaunch", 'Seize' if foreground else 'SendMessage'), flush=True)
        if not controller.post_click(*point).wait().succeeded:
            raise Blocked("官方启动器点击未完成。")
    else:
        try:
            print(tr("runner.startButtonVerifiedRequestingLaunchDetail"), flush=True)
            pattern.Invoke()
        except (OSError, _COM_ERROR) as exc:
            raise Blocked("无法确认启动器调用的结果，不重复点击。") from exc
    return True


def _open_from_mumu(config: Startup, stopped: Callable[[], bool]) -> None:
    target = ((config.mumu_cli, config.mumu_index)
              if config.mumu_cli is not None and config.mumu_index is not None else detect_hd_mumu())
    if target is None:
        raise Blocked("无法唯一匹配 MuMu 高清版实例，请指定 mumu-cli.exe 和实例编号，或先打开官方启动器。")
    cli, index = target
    folder = data_directory()  # Android jobs lock the instance in the shared root, not the Windows subfolder.
    with instance_lock(folder, index):
        instance = MuMuInstance(cli, index, stopped, lambda message: print(message, flush=True))
        info = instance.ensure_started(time.monotonic() + 120)
        # An Android task can also own just the device address, without auto-start enabled.
        port = info.get("adb_port")
        serial = f"127.0.0.1:{port}" if info.get("adb_host_ip") == "127.0.0.1" and port else None
        with device_lock(folder, serial) if serial else nullcontext():
            check_stop(stopped)
            if hd.game_windows() or find_launcher():
                return
            instance.launch_hd()
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                check_stop(stopped)
                if hd.game_windows() or find_launcher():
                    return
                pause(0.5, stopped)
            raise Blocked("等待高清版启动器超时，请检查所选 MuMu 实例是否已添加影之诗高清版。")


def acquire(root: Path, config: Startup, hwnd: int | None, pid: int | None,
            stopped: Callable[[], bool]) -> tuple[hd.GameWindow, bool]:
    """Prefer a live client. Never relaunch a stale explicit window selection."""
    config.validate()
    check_stop(stopped)
    platform = config.platform
    if platform.international:
        if hwnd is not None or hd.game_windows(platform=platform):
            return hd.choose_window(hwnd, pid, platform=platform), False
        check_stop(stopped)
        store = platform.value.title()
        try:
            os.startfile(STORE_URIS[platform])
        except OSError as exc:
            raise Blocked(tr("runner.storeStartError", store)) from exc
        print(tr("runner.storeLaunched", store), flush=True)
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            check_stop(stopped)
            if hd.game_windows(platform=platform):
                return hd.choose_window(platform=platform), True
            pause(0.5, stopped)
        raise Blocked(tr("runner.storeTimeout", platform.label, store))
    if hwnd is not None or config.route == "running" or hd.game_windows():
        return hd.choose_window(hwnd, pid), False
    if not find_launcher():
        if config.route != "mumu":
            raise Blocked("请先打开官方高清版启动器。")
        _open_from_mumu(config, stopped)
    deadline = time.monotonic() + 90
    requested = False
    while time.monotonic() < deadline:
        check_stop(stopped)
        if hd.game_windows():
            return hd.choose_window(), requested
        if not requested and (target := find_launcher()):
            # The launcher might still be checking for updates. Wait for the
            # first stable button before requesting the launch, at most once.
            pause(5, stopped)
            if hd.game_windows():
                return hd.choose_window(), False
            if find_launcher() == target:
                requested = start_once(root, target, click=True, foreground=config.foreground, stopped=stopped,
                                       invoke_only=config.invoke_only)
                if requested:
                    print(tr("runner.launchRequestedWaitingOfficialHd"), flush=True)
        pause(0.5, stopped)
    raise Blocked("等待高清版游戏窗口超时，请检查启动器是否要求更新、登录或人工操作。")


def after_update(root: Path, config: Startup, stopped: Callable[[], bool]) -> hd.GameWindow:
    """Wait for a returning client or an eligible launcher."""
    for _ in range(40):
        pause(0.5, stopped)
        if hd.game_windows(platform=config.platform) or (not config.platform.international and find_launcher()):
            break
    window, _ = acquire(root, config, None, None, stopped)
    return window
