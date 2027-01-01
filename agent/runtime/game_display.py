"""MuMu can put each foreground game on a different Android display."""
from __future__ import annotations

from io import BytesIO
from collections.abc import Callable
import os
import re
import subprocess
import time

from maa.controller import Controller, CustomController
import numpy as np
from PIL import Image

from routine.device import Blocked, Cancelled, Transient
from runtime.events import emit_event
from runtime.i18n import tr
from runtime.session import connect_controller, matches_input_area


def _adb(device, *args: str) -> bytes:
    return subprocess.check_output([str(device.adb_path), "-s", str(device.address), *args], timeout=8,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def ensure_game(device, stopped: Callable[[], bool]) -> bool:
    """Bring only the CN Android client to the foreground on this device."""
    def check() -> None:
        if stopped():
            raise Cancelled()

    def foreground() -> bool:
        check()
        raw = _adb(device, "shell", "dumpsys", "activity", "activities").decode(errors="ignore")
        lines = re.findall(r"(?m)^\s*(?:topResumedActivity|mResumedActivity|ResumedActivity)\s*[:=]\s*(.+)$", raw)
        if not lines:
            raise Blocked("无法确认模拟器前台应用，未尝试切换游戏")
        return any(re.search(r"\bcom\.netease\.yzs/", line) for line in lines)

    if foreground():
        return False
    check()
    # MuMu may reject a package-only launch even when the launcher activity is
    # installed. Ask Android for its MAIN component, never start a foreign app.
    intent = ("-a", "android.intent.action.MAIN", "-c", "android.intent.category.LAUNCHER")
    resolved = _adb(device, "shell", "cmd", "package", "resolve-activity", "--brief",
                    *intent, "-p", "com.netease.yzs").decode(errors="replace").splitlines()
    components = [line.strip() for line in resolved if "/" in line]
    if len(components) != 1 or not re.fullmatch(r"com\.netease\.yzs/\.?[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*",
                                                components[0], re.ASCII):
        raise Blocked("无法唯一确认影之诗的国服启动入口，未启动其他应用")
    check()
    output = _adb(device, "shell", "am", "start", *intent, "-n", components[0])
    if b"Error" in output or b"Exception" in output:
        raise Blocked("启动影之诗失败，请检查国服客户端是否已安装")
    for _ in range(60):
        check()
        time.sleep(0.5)
        if foreground():
            return True
    raise Transient("等待影之诗进入前台超时")


def locate_display(activities: str, displays: str) -> tuple[int, str] | None:
    sections = re.split(r"(?m)^Display #(\d+) \(activities", activities)
    if len(sections) <= 3 and (len(sections) == 1 or sections[1] == "0"):
        return None
    active = [int(n) for n, section in zip(sections[1::2], sections[2::2])
              if re.search(r"topResumedActivity=[^\n]*\bcom\.netease\.yzs/", section)]
    if len(active) != 1:
        raise Blocked("多屏环境无法唯一定位影之诗，请保持游戏在前台")
    logical = active[0]
    physical = re.findall(rf'mOverrideDisplayInfo=[^\n]*displayId {logical}\b[^\n]*uniqueId "local:(\d+)"',
                          displays)
    if len(physical) != 1:
        raise Blocked("未找到影之诗对应的独立显示屏")
    return logical, physical[0]


class DisplayController(CustomController):
    def __init__(self, device, stopped: Callable[[], bool] | None = None):
        super().__init__()
        self.stopped = stopped
        self.address = str(device.address)
        self.device = device
        self.profile_capture = os.environ.get("MAASVWB_CAPTURE_TIMING") == "1"
        self._input_size: tuple[int, int] | None = None
        self.display = self.locate()

    def command(self, *args: str) -> bytes:
        return _adb(self.device, *args)

    def locate(self, expected_size: tuple[int, int] | None = None) -> tuple[int, str] | None:
        activities = self.command("shell", "dumpsys", "activity", "activities")
        displays = self.command("shell", "dumpsys", "display").decode(errors="ignore")
        target = locate_display(activities.decode(errors="ignore"), displays)
        if target and expected_size:
            # The logical and physical IDs can survive an Android resize.
            sizes = re.findall(rf'mOverrideDisplayInfo=[^\n]*displayId {target[0]}\b[^\n]*\breal (\d+) x (\d+)\b',
                               displays)
            if sizes != [(str(expected_size[0]), str(expected_size[1]))]:
                return None
        return target

    def connect(self) -> bool:
        return self.display is not None

    def request_uuid(self) -> str:
        return self.address

    def get_features(self) -> int:
        return 0

    def screencap(self) -> np.ndarray:
        self._input_size = None
        start = time.perf_counter()
        if self.display is None or self.locate() != self.display:
            raise Blocked("游戏显示屏已变化")
        located = time.perf_counter()
        raw = self.command("exec-out", "screencap", "-d", self.display[1], "-p")
        received = time.perf_counter()
        with Image.open(BytesIO(raw)) as image:
            frame = np.ascontiguousarray(np.asarray(image.convert("RGB"))[:, :, ::-1])
            if matches_input_area(frame, image.size):
                self._input_size = image.size
        if self.profile_capture:
            emit_event("capture_timing", tr("runner.androidSecondaryDisplayCaptureTime"),
                       locate_ms=round((located - start) * 1000, 2),
                       capture_ms=round((received - located) * 1000, 2),
                       decode_ms=round((time.perf_counter() - received) * 1000, 2))
        return frame

    def click(self, x: int, y: int) -> bool:
        return self._input("tap", x, y)

    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration: int) -> bool:
        return self._input("swipe", x1, y1, x2, y2, duration)

    def _input(self, command: str, *values: int) -> bool:
        if self.display is None or self._input_size is None:
            return False
        try:
            if self.locate(self._input_size) != self.display or (self.stopped and self.stopped()):
                return False
            self.command("shell", "input", "-d", str(self.display[0]), command, *map(str, values))
            return True
        except (Blocked, OSError, subprocess.SubprocessError):
            return False


def connect_daily_controller(device, stopped: Callable[[], bool] | None = None) -> Controller:
    controller = DisplayController(device, stopped)
    if controller.display is None:
        return connect_controller(device)
    if not controller.set_screenshot_target_short_side(720):
        raise Blocked("无法设置独立显示屏截图短边")
    if not controller.post_connection().wait().succeeded:
        raise Blocked("无法连接影之诗所在显示屏")
    return controller
