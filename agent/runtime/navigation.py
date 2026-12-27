"""Only edges in this file can change daily pages. No generic back or centre tap."""
from __future__ import annotations

import json
from pathlib import Path
import time
from typing import Callable, Protocol

import numpy as np
from maa.define import OCRResult

from daily.observation import Point, Reader, Screen, Word
from routine.config import Plan
from routine.journal import Blocked, Cancelled, Journal
from runtime.backend import MaaBackend


class ScreenIO(Protocol):
    def read(self) -> Screen: ...
    def supports(self, action: str) -> bool: ...
    def tap(self, action: str, point: Point) -> bool: ...
    def stopping(self) -> bool: ...
    def wait(self, seconds: float) -> None: ...


class LiveScreen:
    # Only verified navigation is enabled on a real controller. Do not let
    # presets or OCR labels enable a new type of irreversible input.
    VERIFIED_ACTIONS = frozenset({"home", "missions", "shop", "packs"})

    def __init__(self, backend: MaaBackend, reader: Reader):
        self.backend = backend
        self.reader = reader
        self.frame = 0

    def read(self) -> Screen:
        self.frame += 1
        captured = time.monotonic()
        image = self.backend.capture_frame()
        if image is None or image.shape[:2] != (720, 1280):
            raise Blocked("日常需要有效的 1280×720 横屏截图")
        result = self.backend.recognize("识别_日常页面", frame=image)
        words = [Word.from_ocr(r.box, r.score, r.text)
                 for r in result.all_results if isinstance(r, OCRResult)] if result else []
        # The active home/shop tab is bright white even on dark backgrounds.
        # OCR can still read the page behind a modal, so check the undimmed tab too.
        def lit(key: str) -> bool:
            x, y, w, h = self.reader.regions[key]
            pixels = image[y:y+h, x:x+w, :3]
            return bool(np.percentile(pixels.min(axis=2), 99) >= 222)
        return self.reader.read(words, self.frame, captured, lit("nav_home") or lit("nav_shop"))

    def supports(self, action: str) -> bool:
        return action in self.VERIFIED_ACTIONS

    def tap(self, action: str, point: Point) -> bool:
        if not self.supports(action) or (action in self.reader.points and self.reader.points[action] != point):
            raise Blocked("该操作尚未完成实机校准，未点击")
        return self.backend.tap(*point)

    def stopping(self) -> bool:
        return self.backend.is_stopping()

    def wait(self, seconds: float) -> None:
        time.sleep(seconds)


class Replay:
    """Each step lasts until its expected input. No Controller or ADB access."""
    def __init__(self, reader: Reader, steps: list[dict]):
        self.reader = reader
        self.steps = list(steps)
        self.frame = 0
        self.actions: list[str] = []

    @classmethod
    def load(cls, reader: Reader, path: Path) -> Replay:
        return cls(reader, json.loads(path.read_text(encoding="utf-8-sig"))["steps"])

    def read(self) -> Screen:
        self.frame += 1
        step = self.steps[0]
        words = [Word.from_ocr(*entry) for entry in step["ocr"]]
        return self.reader.read(words, self.frame, time.monotonic(), step["nav_lit"])

    def supports(self, action: str) -> bool:
        return True

    def tap(self, action: str, point: Point) -> bool:
        step = self.steps[0]
        if step.get("expect") != action or ("point" in step and tuple(step["point"]) != point):
            raise AssertionError(f"离线回放出现未预期输入 {action} {point}")
        self.actions.append(action)
        self.steps.pop(0)
        return True

    def stopping(self) -> bool:
        return False

    def wait(self, seconds: float) -> None:
        pass


class Navigator:
    ROUTES = {("home", "missions"), ("home", "shop"), ("shop", "packs"),
              ("missions", "home"), ("packs", "home"), ("shop", "home")}

    def __init__(self, io: ScreenIO, reader: Reader, journal: Journal, plan: Plan,
                 stopped: Callable[[], bool]):
        self.io = io
        self.reader = reader
        self.journal = journal
        self.stopped = stopped
        self.deadline = time.monotonic() + plan.run_minutes * 60
        self.retries = plan.recovery_attempts
        self.last_frame = 0

    def check(self) -> None:
        if self.stopped() or self.io.stopping():
            raise Cancelled()
        if time.monotonic() >= self.deadline:
            raise Blocked("已达到日常运行时限")
        self.journal.check_day()

    def pause(self, seconds: float) -> None:
        while seconds > 0:
            self.check()
            self.io.wait(min(seconds, 0.1))
            seconds -= 0.1

    def observe(self, pages: set[str] | None = None) -> Screen:
        previous = None
        for attempt in range(2 + self.retries * 2):
            if attempt:
                self.pause(0.3)
            self.check()
            current = self.io.read()
            self.check()
            if current.page == "blocked":
                raise Blocked("检测到验证、消费或异常弹窗")
            if current.account and self.journal.account and current.account != self.journal.account:
                raise Blocked("账号已变化，停止输入")
            if (current.page != "unknown" and (pages is None or current.page in pages)
                    and previous and previous.agrees_with(current)
                    and current.frame > previous.frame):
                self.journal.bind(current.account)
                self.last_frame = current.frame
                return current
            previous = current
        raise Blocked("未能连续确认目标页面，请检查登录、遮罩及分辨率")

    def input(self, screen: Screen, action: str, point: Point | None,
              operation: str | None = None) -> None:
        self.check()
        if (not point or screen.frame != self.last_frame or screen.account != self.journal.account
                or time.monotonic() - screen.captured > 4):
            raise Blocked("缺少有效的新画面或唯一按钮")
        self.last_frame = 0
        if not self.io.supports(action):
            raise Blocked("该操作尚未完成实机校准，未点击")
        if operation:
            self.journal.reserve(operation, screen.frame)
        self.check()
        if not self.io.tap(action, point):
            self.check()
            raise Blocked("输入结果未确认，已停止")
        self.pause(0.65)

    def goto(self, target: str) -> Screen:
        current = self.observe()
        for _ in range(4):
            if current.page == target:
                return current
            if current.page == "notice":
                self.input(current, "close_notice", current.button)
                current = self.observe({"home"})
                continue
            if (current.page, target) in self.ROUTES:
                step = target
            elif target == "packs" and current.page == "home":
                step = "shop"
            else:
                step = "home"
            if (current.page, step) not in self.ROUTES:
                raise Blocked("当前页面没有已校准的导航路径")
            self.input(current, step, self.reader.points[step])
            current = self.observe({step})
        raise Blocked("超过导航步数上限")
