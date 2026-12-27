"""MuMu can put each foreground game on a different Android display."""
from __future__ import annotations

from io import BytesIO
from collections.abc import Callable
import re
import subprocess

from maa.controller import Controller, CustomController
import numpy as np
from PIL import Image

from routine.journal import Blocked
from runtime.session import connect_controller


def locate_display(activities: str, displays: str) -> tuple[int, str] | None:
    sections = re.split(r"(?m)^Display #(\d+) \(activities", activities)
    if len(sections) <= 3 and (len(sections) == 1 or sections[1] == "0"):
        return None
    active = [int(n) for n, section in zip(sections[1::2], sections[2::2])
              if re.search(r"topResumedActivity=[^\n]*\bcom\.netease\.yzs/", section)]
    if len(active) != 1:
        raise Blocked("多屏环境无法唯一定位影之诗，请保持游戏在前台")
    logical = active[0]
    physical = re.findall(rf'mOverrideDisplayInfo=[^\n]*displayId {logical}"?[^\n]*uniqueId "local:(\d+)"',
                          displays)
    if len(physical) != 1:
        raise Blocked("未找到影之诗对应的独立显示屏")
    return logical, physical[0]


class DisplayController(CustomController):
    def __init__(self, device, stopped: Callable[[], bool] | None = None):
        super().__init__()
        self.stopped = stopped
        self.address = str(device.address)
        self.adb = [str(device.adb_path), "-s", self.address]
        self.display = self.locate()

    def command(self, *args: str) -> bytes:
        return subprocess.check_output([*self.adb, *args], timeout=8,
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def locate(self) -> tuple[int, str] | None:
        activities = self.command("shell", "dumpsys", "activity", "activities")
        displays = self.command("shell", "dumpsys", "display")
        return locate_display(activities.decode(errors="ignore"), displays.decode(errors="ignore"))

    def connect(self) -> bool:
        return self.display is not None

    def request_uuid(self) -> str:
        return self.address

    def get_features(self) -> int:
        return 0

    def screencap(self) -> np.ndarray:
        if self.display is None or self.locate() != self.display:
            raise Blocked("游戏显示屏已变化")
        raw = self.command("exec-out", "screencap", "-d", self.display[1], "-p")
        with Image.open(BytesIO(raw)) as image:
            return np.ascontiguousarray(np.asarray(image.convert("RGB"))[:, :, ::-1])

    def click(self, x: int, y: int) -> bool:
        return self._input("tap", x, y)

    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration: int) -> bool:
        return self._input("swipe", x1, y1, x2, y2, duration)

    def _input(self, command: str, *values: int) -> bool:
        if self.display is None or self.locate() != self.display or (self.stopped and self.stopped()):
            return False
        self.command("shell", "input", "-d", str(self.display[0]), command, *map(str, values))
        return True


def connect_daily_controller(device, stopped: Callable[[], bool] | None = None) -> Controller:
    controller = DisplayController(device, stopped)
    if controller.display is None:
        return connect_controller(device)
    if not controller.post_connection().wait().succeeded:
        raise Blocked("无法连接影之诗所在显示屏")
    return controller
