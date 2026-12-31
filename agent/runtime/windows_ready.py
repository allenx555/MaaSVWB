"""Recognise the Windows boot screens before handing control to the daily pipeline."""
from __future__ import annotations

from collections.abc import Callable
import ctypes
from ctypes import wintypes
from math import dist
from pathlib import Path
import time

from maa.define import OCRResult
from maa.pipeline import JOCR, JRecognitionType
from maa.tasker import Tasker
import numpy as np

from daily.menu import home_link
from daily.observation import LineReader, Point, Reader, Word
from daily.visual import visual_cues
from daily.session import (
    ACCOUNT_LINK, BLOCKED, DOWNLOAD, LOGIN, OPTIMIZE, READY, RECONNECT, RESTART, TITLE, UNKNOWN, Scene, boot_scene,
)
from routine.device import Blocked, DeviceLease
from runtime import windows_hd as hd
from runtime import windows_hdr
from runtime.paths import find_resource_root
from runtime.session import create_tasker
from runtime.windows_foreground import GameMouse, restore_game
from runtime.windows_launcher import check_stop, pause
from runtime.windows_resolution import verify_input_area
from solution_engine.layout import Rect


NETEASE_LOGIN = "网易登录窗口"
PLATFORM = "平台选择"
READY_TIMEOUT = 120


def check_no_login(window: hd.GameWindow) -> None:
    if hd.login_window(window):
        raise Blocked("检测到网易登录窗口，已停止当前操作。")


def words_on_screen(tasker, image: np.ndarray, line: Rect | None = None) -> list[Word]:
    options = JOCR(expected=[".+"], order_by="Vertical")
    if line:
        options.roi = line
        options.only_rec = True
    result = tasker.post_recognition(JRecognitionType.OCR, options, image).wait().get()
    if not result:
        raise RuntimeError("游戏窗口 OCR 未返回结果")
    return [Word.from_ocr(hit.box, hit.score, hit.text)
            for node in result.nodes if node.recognition
            for hit in node.recognition.all_results if isinstance(hit, OCRResult)]


def platform_scene(words: list[Word], login_platform: str = "current") -> Scene | None:
    """Match the complete HD platform dialog, including the current server."""
    panel = [w for w in words if 250 <= w.center[0] <= 1010 and 100 <= w.center[1] <= 560]
    if not any(w.text == PLATFORM or w.text.startswith(("本次登录", "官网安卓", "官网iOS")) for w in panel):
        return None
    # The title menu and the start prompt remain visible behind the dialog.
    expected = {PLATFORM: (639, 151), "官网安卓区": (444, 357), "官网iOS区": (827, 357)}
    current = {"本次登录:安卓平台": "官网安卓区", "本次登录:iOS平台": "官网iOS区"}
    # OCR sometimes reads the pointer in the blank area below the login line
    # as a single faint glyph. Never filter the controls or an extra prompt.
    if len(panel) == len(expected) + 2:  # Current platform and one extra result.
        panel = [w for w in panel if not (w.center[1] >= 460 and w.text in {"口", "日"} and 0 <= w.score < .65)]
    labels = {w.text.replace("：", ":"): w for w in panel}
    matches = current.keys() & labels.keys()
    if len(matches) != 1:
        return Scene(UNKNOWN)
    selected = matches.pop()
    expected[selected] = (638, 417)
    if (len(panel) != len(expected) or labels.keys() != expected.keys()
            or any(not 0.95 <= labels[key].score <= 1 or dist(labels[key].center, pt) > 25
                   for key, pt in expected.items())):
        return Scene(UNKNOWN)
    target = {"current": current[selected], "android": "官网安卓区", "ios": "官网iOS区"}.get(login_platform)
    if target is None:
        raise Blocked("高清版登录平台设置无效。")
    return Scene(PLATFORM, labels[target].center, page=target)


def classify(words: list[Word], image: np.ndarray, reader: Reader, login_platform: str = "current",
             *, read_line: LineReader | None = None) -> Scene:
    if image.shape[:2] != (720, 1280):
        return Scene(UNKNOWN)
    boot = boot_scene(words, international=reader.international)
    if not reader.international and (not boot or boot.name == TITLE):
        if platform := platform_scene(words, login_platform):
            return platform
    if boot:
        return boot

    def lit(key: str) -> bool:
        x, y, width, height = reader.regions[key]
        return bool(np.percentile(image[y:y + height, x:x + width, :3].min(axis=2), 99) >= 222)

    nav_lit = any(lit(k) for k in ("nav_home", "nav_shop", "nav_solo", "nav_park"))
    page = reader.read(words, 1, time.monotonic(), nav_lit, cues=visual_cues(image, reader, words),
                       read_line=read_line)
    if page.page == "blocked":
        return Scene(BLOCKED)
    if page.page == "unknown":
        page = home_link(reader, page, words, lit) or page
    if (page.page in {"park_receipt", "login_pack_result", "reward_receipt"}
            or (page.page == "pack_animation" and page.status == "skip_verified")) and page.button:
        # The daily queue re-reads the receipt and checks the reservation before
        # any input. Startup has no authority to dismiss a reward dialog.
        return Scene(READY, page=page.page, account=page.account)
    if page.page == "park_bingo" and page.button:
        return Scene(READY, page=page.page, account=page.account)
    if page.page in {"home", "menu", "missions", "shop", "packs", "solo", "computer", "park", "park_lobby",
                     "park_tasks", "login", "notice", "dungeon",
                     "legacy_progress", "beginner_mission", "beginner_preview", "special_login",
                     "pass_intro", "pass_notice", "park_setup"}:
        return Scene(READY, page=page.page, account=page.account)
    return Scene(UNKNOWN)


def wait_for_daily(observe: Callable[[], Scene], click: Callable[[Point], bool | None],
                   stopped: Callable[[], bool], status: Callable[[str], None],
                   can_restart: bool, on_login: Callable[[], None] | None = None) -> bool:
    """Return True only after dispatching a validated restart confirmation."""
    previous = None
    sent_title = False
    sent_platform = False
    sent_link = False
    reconnects = 0
    deadline = time.monotonic() + READY_TIMEOUT
    limit = time.monotonic() + 2700
    while time.monotonic() < min(deadline, limit):
        check_stop(stopped)
        captured = time.monotonic()
        current = observe()
        check_stop(stopped)
        # The start prompt can linger or fade in and out while the game loads,
        # regardless of whether the login dialog appeared before or after it.
        if sent_title and current.name in (TITLE, UNKNOWN):
            if previous is None or previous.name not in (TITLE, UNKNOWN):
                status("已点击「开始游戏」，等待游戏加载完成")
            previous = current
            pause(0.6, stopped)
            continue
        if previous is None or current.name != previous.name:
            status(current.name)
        if current.name == NETEASE_LOGIN:
            if not on_login:
                raise Blocked(NETEASE_LOGIN)
            on_login()
            previous = None
            deadline = time.monotonic() + READY_TIMEOUT
            continue
        if current.name in (LOGIN, BLOCKED):
            raise Blocked(current.name)
        if current.name in (DOWNLOAD, OPTIMIZE):
            deadline = time.monotonic() + READY_TIMEOUT
        if current.matches(previous):
            if current.name == READY:
                return False
            if current.name in (TITLE, PLATFORM, RESTART, RECONNECT, ACCOUNT_LINK):
                if current.name == PLATFORM and sent_platform:
                    raise Blocked("平台选择窗口仍未关闭，未确认进入游戏，不重复点击。")
                if current.name == ACCOUNT_LINK and sent_link:
                    raise Blocked("账号关联提示仍未关闭，请手动处理后再运行。")
                if current.name == RECONNECT and reconnects >= 2:
                    raise Blocked("游戏重连次数已用完，请检查网络。")
                if current.name == RESTART and not can_restart:
                    raise Blocked("游戏有更新请重启。当前窗口未获自动重启授权或已重启一次。")
                if not current.button or time.monotonic() - captured > 4:
                    raise Blocked("按钮不唯一或画面已过期，未发送输入。")
                check_stop(stopped)
                if click(current.button) is False:
                    # A dialog or a foreground recovery invalidated the observation pair.
                    previous = None
                    continue
                if current.name == RESTART:
                    return True
                if current.name == RECONNECT:
                    reconnects += 1
                elif current.name == PLATFORM:
                    sent_platform = True
                    status(f"已点击登录平台 · {current.page}")
                elif current.name == ACCOUNT_LINK:
                    sent_link = True
                    status("已选择稍后设置，跳过账号关联")
                else:
                    sent_title = True
                    deadline = time.monotonic() + READY_TIMEOUT
                previous = None
                pause(1 if current.name == ACCOUNT_LINK else 3, stopped)
                continue
        previous = current
        pause(2 if current.name in (DOWNLOAD, OPTIMIZE) else 0.2 if current.name == TITLE else 0.6, stopped)
    if sent_title and previous and previous.name == TITLE:
        raise Blocked("等待游戏就绪超时，仍显示标题页，未重复点击「开始游戏」。")
    raise Blocked(f"等待游戏就绪超时，当前状态为{previous.name if previous else UNKNOWN}。")


def connect_for_start(window: hd.GameWindow, stopped: Callable[[], bool], *, for_input: bool = False):
    """Unity can expose the HWND before rendering its first frame."""
    deadline = time.monotonic() + 30
    while True:
        check_stop(stopped)
        if for_input:
            restore_game(window, stopped)
        hd.check_window(window)
        try:
            return hd.connect_windows(window, mouse=hd.Input.Seize if for_input else hd.Input.PostMessage)
        except RuntimeError:
            if time.monotonic() >= deadline:
                raise
            pause(1, stopped)


def bind_mouse(window: hd.GameWindow, controller, lease: DeviceLease, stopped: Callable[[], bool]) -> GameMouse:
    """Lend the same verified input guard to startup, the monitor and all hosted callbacks."""
    if not lease.matches(window.address):
        raise Blocked("当前任务未持有目标设备锁")
    mouse = GameMouse(window, controller, lambda: lease.revoked or stopped())
    mouse.client_account = lease.client_account
    lease.pointer_guard = mouse.check
    return mouse


def scene_reader(root: Path, window: hd.GameWindow, controller, login_platform: str = "current",
                 *, tasker: Tasker | None = None) -> Callable[[], Scene]:
    if tasker is None:
        tasker = create_tasker(root, controller, extra_actions={})
    reader = Reader(find_resource_root(root) / "layouts" / "daily.json", platform=window.platform)

    def observe() -> Scene:
        hd.check_window(window)
        windows_hdr.require_sdr(window)
        if hd.login_window(window):
            return Scene(NETEASE_LOGIN)
        frame = controller.post_screencap().wait()
        if not frame.succeeded:
            raise Blocked("等待游戏时截图失败。")
        image = frame.get()
        if not hd.valid_frame(image):
            return Scene(UNKNOWN)
        if image.shape[:2] != (720, 1280):
            raise Blocked("游戏画面比例已变化，请将客户区设为 16:9。")
        words = words_on_screen(tasker, image)
        if hd.login_window(window):
            return Scene(NETEASE_LOGIN)
        return classify(words, image, reader, login_platform,
                        read_line=lambda roi: words_on_screen(tasker, image, roi))

    return observe


def wait_for_title(observe: Callable[[], Scene], stopped: Callable[[], bool]) -> Scene:
    """Read two matching frames. This operation cannot send input to the game."""
    previous = None
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        check_stop(stopped)
        current = observe()
        check_stop(stopped)
        if previous is None or current.name != previous.name:
            print(f"游戏画面 · {current.name}", flush=True)
        if current.name in (NETEASE_LOGIN, LOGIN, BLOCKED):
            return current
        if current.name != UNKNOWN and current.matches(previous):
            return current
        previous = current
        # The title text fades in and out. Confirm within the same visible
        # interval instead of repeatedly sampling on the alternating phase.
        pause(0.2 if current.name == TITLE else 0.8, stopped)
    raise Blocked("已发现游戏窗口，但未确认标题页。未向游戏发送输入。")


def prepare_game(root: Path, window: hd.GameWindow, controller, stopped: Callable[[], bool],
                 status: Callable[[str], None], can_restart: bool, *,
                 on_login: Callable[[], None] | None = None, login_platform: str = "current",
                 mouse: GameMouse, tasker: Tasker | None = None) -> bool:
    read_scene = scene_reader(root, window, controller, login_platform, tasker=tasker)

    def observe() -> Scene:
        if mouse.recover() is True:
            return Scene(UNKNOWN)  # Require two new observations after a switch.
        return read_scene()

    def login() -> None:
        assert on_login is not None
        on_login()
        mouse.focus()

    def click(point: Point) -> bool:
        try:
            if mouse.recover() is True:
                return False
            verify_input_area(window, controller, stopped)
            check_no_login(window)
            mouse.check(point)
        except Blocked:
            if on_login and hd.login_window(window):
                return False
            raise
        check_stop(stopped)
        if not controller.post_click(*point).wait().succeeded:
            raise Blocked("未能向游戏窗口发送点击。")
        return True

    status("游戏会尝试自动切回前台并占用鼠标，请暂停操作")
    mouse.focus()
    return wait_for_daily(observe, click, stopped, status, can_restart, login if on_login else None)


def wait_closed(window: hd.GameWindow, stopped: Callable[[], bool]) -> bool:
    for _ in range(40):
        if hd._owner(window.hwnd) != window.pid:
            return True
        pause(0.5, stopped)
    return False


def close_started_game(window: hd.GameWindow, stopped: Callable[[], bool]) -> bool:
    """Request a normal exit, never kill the game, launcher or emulator."""
    check_stop(stopped)
    if window not in hd.game_windows(platform=window.platform) or not hd.input_allowed(window):
        return False
    check_no_login(window)
    check_stop(stopped)
    if not ctypes.windll.user32.PostMessageW(wintypes.HWND(window.hwnd), 0x0010, 0, 0):  # WM_CLOSE
        return False
    return wait_closed(window, stopped)
