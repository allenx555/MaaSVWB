"""Recognise the Windows boot screens before handing control to the daily pipeline."""
from __future__ import annotations

from collections.abc import Callable
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
from math import dist
from pathlib import Path
import re
import time

from maa.define import OCRResult
from maa.pipeline import JOCR, JRecognitionType
import numpy as np

from daily.observation import Point, Reader, Word
from routine.journal import Blocked
from runtime import windows_hd as hd
from runtime.runner import find_resource_root
from runtime.session import create_tasker
from runtime.windows_launcher import check_stop, pause


@dataclass(frozen=True)
class Scene:
    name: str
    button: Point | None = None
    page: str = ""
    account: str = ""

    def matches(self, other: Scene | None) -> bool:
        return bool(other and self.name == other.name and self.page == other.page
                    and self.account == other.account and (self.button == other.button
                    or self.button and other.button and dist(self.button, other.button) <= 6))


TITLE = "标题页"
DOWNLOAD = "资源下载"
OPTIMIZE = "资源优化"
RESTART = "更新后需重启"
LOGIN = "需手动登录或验证"
BLOCKED = "需人工处理"
READY = "已识别日常页面"
UNKNOWN = "尚未识别页面"


def words_on_screen(tasker, image: np.ndarray) -> list[Word]:
    result = tasker.post_recognition(
        JRecognitionType.OCR, JOCR(expected=[".+"], order_by="Vertical"), image
    ).wait().get()
    if not result:
        raise RuntimeError("高清版 OCR 未返回结果")
    return [Word.from_ocr(hit.box, hit.score, hit.text)
            for node in result.nodes if node.recognition
            for hit in node.recognition.all_results if isinstance(hit, OCRResult)]


def boot_scene(words: list[Word]) -> Scene | None:
    def unique(text: str, x1: int, y1: int, x2: int, y2: int) -> Point | None:
        matches = [w for w in words if w.text == text and w.score >= 0.65]
        if len(matches) != 1 or matches[0].score < 0.90:
            return None
        x, y = matches[0].center
        return (x, y) if x1 <= x <= x2 and y1 <= y <= y2 else None

    labels = [w.text for w in words if w.score >= 0.60]
    if any(re.search(r"账号登录|手机登录|验证码|扫码登录|重新登录|登录失效|实名认证|账号验证|安全验证|密码登录|其他设备登录", s)
           or s in {"登录", "切换账号"} for s in labels):
        return Scene(LOGIN)
    if any(re.search("游戏有更新.*重启", s) for s in labels):
        button = unique("好的", 530, 486, 750, 580)
        if (button and unique("确认", 520, 125, 760, 215)
                and unique("游戏有更新请重启", 460, 292, 820, 400)
                and not any(re.search("购买|支付|消费|取消|充值|花费|同意|退出账号", s) for s in labels)):
            return Scene(RESTART, button)
        return Scene(BLOCKED)
    if any("正在根据您的设备优化游戏" in s for s in labels):
        return Scene(OPTIMIZE)
    if any("正在下载运行游戏所需的数据" in s or "下载速度" in s for s in labels):
        return Scene(DOWNLOAD)
    button = unique("点击开始游戏", 460, 595, 820, 690)
    if button and unique("用户中心", 15, 70, 230, 128) and unique("平台选择", 15, 130, 230, 190):
        if (unique("菜单", 15, 5, 230, 68) and
                not any(re.search("取消|确定|同意|确认|维护|网络异常|连接失败|关闭|下载|公告|购买|支付|好的", s)
                        for s in labels)):
            return Scene(TITLE, button)
        return Scene(BLOCKED)
    return None


def classify(words: list[Word], image: np.ndarray, reader: Reader) -> Scene:
    if image.shape[:2] != (720, 1280):
        return Scene(UNKNOWN)
    boot = boot_scene(words)
    if boot:
        return boot

    def lit(key: str) -> bool:
        x, y, width, height = reader.regions[key]
        return bool(np.percentile(image[y:y + height, x:x + width, :3].min(axis=2), 99) >= 222)

    nav_lit = any(lit(k) for k in ("nav_home", "nav_shop", "nav_solo", "nav_park"))
    page = reader.read(words, 1, time.monotonic(), nav_lit)
    if page.page == "blocked":
        return Scene(BLOCKED)
    if page.page in {"park_receipt", "login_pack_result", "reward_receipt"} and page.button:
        # The daily queue re-reads the receipt and checks the reservation before
        # any input. Startup has no authority to dismiss a reward dialog.
        return Scene(READY, page=page.page, account=page.account)
    if page.page in {"home", "missions", "shop", "packs", "solo", "park", "login", "notice"}:
        return Scene(READY, page=page.page, account=page.account)
    return Scene(UNKNOWN)


def wait_for_daily(observe: Callable[[], Scene], click: Callable[[Point], None],
                   stopped: Callable[[], bool], status: Callable[[str], None],
                   can_restart: bool) -> bool:
    """Return True only after dispatching a validated restart confirmation."""
    previous = None
    sent_title = False
    deadline = time.monotonic() + 120
    limit = time.monotonic() + 2700
    while time.monotonic() < min(deadline, limit):
        check_stop(stopped)
        captured = time.monotonic()
        current = observe()
        check_stop(stopped)
        if previous is None or current.name != previous.name:
            status(current.name)
        if current.name in (LOGIN, BLOCKED):
            raise Blocked(current.name)
        if current.name in (DOWNLOAD, OPTIMIZE):
            deadline = time.monotonic() + 120
        if current.matches(previous):
            if current.name == READY:
                return False
            if current.name in (TITLE, RESTART):
                if current.name == RESTART and not can_restart:
                    raise Blocked("游戏有更新请重启。当前窗口未获自动重启授权或已重启一次。")
                if current.name == TITLE and sent_title:
                    raise Blocked("点击标题页后未进入游戏，不重复点击，请检查游戏窗口输入。")
                if not current.button or time.monotonic() - captured > 4:
                    raise Blocked("按钮不唯一或画面已过期，未发送输入。")
                check_stop(stopped)
                click(current.button)
                if current.name == RESTART:
                    return True
                sent_title = True
                previous = None
                pause(3, stopped)
                continue
        previous = current
        pause(2 if current.name in (DOWNLOAD, OPTIMIZE) else 0.2 if current.name == TITLE else 0.6, stopped)
    raise Blocked(f"等待高清版就绪超时，当前状态为{previous.name if previous else UNKNOWN}。")


def connect_for_start(window: hd.GameWindow, stopped: Callable[[], bool]):
    """Unity can expose the HWND before rendering its first frame."""
    deadline = time.monotonic() + 30
    while True:
        check_stop(stopped)
        hd.check_window(window)
        try:
            return hd.connect_windows(window)
        except RuntimeError:
            if time.monotonic() >= deadline:
                raise
            pause(1, stopped)


def scene_reader(root: Path, window: hd.GameWindow, controller) -> Callable[[], Scene]:
    tasker = create_tasker(root, controller, extra_actions={})
    reader = Reader(find_resource_root(root) / "layouts" / "daily.json")

    def observe() -> Scene:
        hd.check_window(window)
        frame = controller.post_screencap().wait()
        if not frame.succeeded:
            raise Blocked("等待游戏时截图失败。")
        image = frame.get()
        if not hd.valid_frame(image):
            return Scene(UNKNOWN)
        if image.shape[:2] != (720, 1280):
            raise Blocked("游戏画面比例已变化，请将客户区设为 16:9。")
        return classify(words_on_screen(tasker, image), image, reader)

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
            print(f"高清版画面 · {current.name}", flush=True)
        if current.name in (LOGIN, BLOCKED):
            return current
        if current.name != UNKNOWN and current.matches(previous):
            return current
        previous = current
        # The title text fades in and out. Confirm within the same visible
        # interval instead of repeatedly sampling on the alternating phase.
        pause(0.2 if current.name == TITLE else 0.8, stopped)
    raise Blocked("已发现游戏窗口，但未确认标题页。未向游戏发送输入。")


def prepare_game(root: Path, window: hd.GameWindow, controller, stopped: Callable[[], bool],
                 status: Callable[[str], None], can_restart: bool) -> bool:
    observe = scene_reader(root, window, controller)

    def click(point: Point) -> None:
        hd.check_window(window)
        if not hd.input_allowed(window) or hd.choose_window(window.hwnd, window.pid) != window:
            raise Blocked("高清版窗口或输入权限已变化。")
        check_stop(stopped)
        if not controller.post_click(*point).wait().succeeded:
            raise Blocked("高清版未能发送点击。")

    return wait_for_daily(observe, click, stopped, status, can_restart)


def wait_closed(window: hd.GameWindow, stopped: Callable[[], bool]) -> bool:
    for _ in range(40):
        if hd._owner(window.hwnd) != window.pid:
            return True
        pause(0.5, stopped)
    return False


def close_started_game(window: hd.GameWindow, stopped: Callable[[], bool]) -> bool:
    """Request a normal exit, never kill the game, launcher or emulator."""
    check_stop(stopped)
    if window not in hd.game_windows() or not hd.input_allowed(window):
        return False
    check_stop(stopped)
    if not ctypes.windll.user32.PostMessageW(wintypes.HWND(window.hwnd), 0x0010, 0, 0):  # WM_CLOSE
        return False
    return wait_closed(window, stopped)
