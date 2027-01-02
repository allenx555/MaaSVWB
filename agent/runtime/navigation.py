"""Only edges in this file can change daily pages. No generic back or centre tap."""
from __future__ import annotations

import json
from pathlib import Path
import time
from typing import Callable, Protocol

import numpy as np
from maa.define import OCRResult

from daily.menu import home_link
from daily.observation import Point, Reader, Screen, Word
from daily.visual import navigation_lit, page_ocr_image, tab_lit, visual_cues
from routine.config import Plan
from routine.device import Blocked, Cancelled, InputBlocked, ItemBlocked, NotSubmitted, Transient
from routine.journal import Journal
from runtime.backend import MaaBackend
from runtime.events import emit_event
from runtime.i18n import tr
from runtime.navigation_messages import after_action, button_label, page_label, page_timeout
from solution_engine.layout import Rect


class ParkSetupRequired(Blocked):
    def __init__(self, frame: int, *, restricted: bool = False):
        super().__init__("乐园任务入口置灰，请检查入园引导或遮挡，本次不再执行乐园任务" if restricted else
                         "请先手动完成乐园新手引导和虚拟形象设置，本次不再执行乐园任务")
        self.frame = frame


class ScreenIO(Protocol):
    def read(self) -> Screen: ...
    def supports(self, action: str) -> bool: ...
    def validate(self, action: str, point: Point) -> None: ...
    def tap(self, action: str, point: Point) -> bool: ...
    def scroll_dungeon(self) -> bool: ...
    def stopping(self) -> bool: ...
    def wait(self, seconds: float) -> None: ...


class _DailyActions:
    reader: Reader

    # Only allow named actions. Configuration and OCR labels cannot create inputs.
    VERIFIED_ACTIONS = frozenset({
        "continue_session", "reconnect", "close_notice", "close_login",
        "defer_legacy_progress", "close_beginner_mission", "defer_account_link",
        "close_special_login", "close_beginner_preview", "close_promotion", "close_pass_intro", "close_pass_notice",
        "home", "missions", "shop", "packs", "solo", "computer", "dungeon",
        "next_dungeon_intro", "close_dungeon_intro",
        "dungeon_first", "challenge_stage", "open_deck_list", "switch_deck_format", "select_deck", "play_dungeon",
        "change_random", "confirm_free_change",
        "park_menu", "exit_park", "confirm_home",
        "park_lobby", "enter_plaza", "park_tasks", "leave_park_tasks", "park_key", "close_key_receipt",
        "open_park_messages", "guild_channel", "guild_picker", "guild_greeting",
        "open_spectators", "spectate_list", "watch_public", "exit_spectator",
        "spectator_menu", "prepare_spectator", "confirm_spectator_end", "spectator_leave",
        "close_spectator_room", "return_plaza",
        "open_gift_box", "open_free_pass", "claim_gift_box", "claim_free_pass", "close_reward_receipt",
        "leave_rewards", "return_park_tasks",
        "visit_pack", "login_pack_offer", "open_login_pack", "skip_pack_animation", "close_login_pack",
    })

    def supports(self, action: str) -> bool:
        return action in self.VERIFIED_ACTIONS

    def validate(self, action: str, point: Point) -> None:
        if action == "dungeon_first":
            regions = ("shifted_stage_1", "rewound_stage_1") if self.reader.platform.pc else ("shifted_stage_1",)
            for key in regions:
                x, y, w, h = self.reader.regions[key]
                if x <= point[0] < x + w and y <= point[1] < y + h:
                    return
        if not self.supports(action) or (action in self.reader.points and self.reader.points[action] != point):
            raise Blocked("该操作尚未完成实机校准，未点击")


class LiveScreen(_DailyActions):
    def __init__(self, backend: MaaBackend, reader: Reader):
        self.backend = backend
        self.reader = reader
        self.frame = 0

    def _page_words(self, image: np.ndarray, roi: Rect | None = None, *, only_rec: bool = True) -> list[Word]:
        node = "识别_日常页面"
        if roi:
            result = self.backend.recognize(node, {node: {"roi": list(roi), "only_rec": only_rec}}, frame=image)
        else:
            result = self.backend.recognize(node, frame=page_ocr_image(image, self.reader))
        if not result:
            return []
        # A missed line cannot confirm a button. Keep the text so a conflicting
        # crop can still veto a split deck name.
        matched = roi is None or result.hit
        return [Word.from_ocr(r.box, r.score if matched else 0, r.text)
                for r in result.all_results if isinstance(r, OCRResult)]

    def _lit(self, image: np.ndarray, key: str) -> bool:
        return tab_lit(image, self.reader, key)

    def _home_region(self, image: np.ndarray, roi: Rect) -> list[Word]:
        # The pass banner can occupy either of two rows. Detect text in the
        # original crop instead of treating the entire rectangle as one line.
        if not self._lit(image, "nav_home"):
            return []
        return self._page_words(image, roi, only_rec=False)

    def read_solo_menu(self, image: np.ndarray | None, target: str, *, allow_home: bool = False) -> Screen | None:
        """Inspect a standalone task's frame without running daily login or reward handling."""
        if not isinstance(image, np.ndarray) or image.shape != (720, 1280, 3):
            return None
        home, solo = self._lit(image, "nav_home"), self._lit(image, "nav_solo")
        if not home and not solo:
            other_tabs = ("nav_shop", "nav_park", "nav_battle", "nav_arena", "nav_cards")
            if not allow_home or not any(self._lit(image, key) for key in other_tabs):
                return None
        self.frame += 1
        captured = time.monotonic()
        words = self._page_words(image)
        cues = visual_cues(image, self.reader, words)
        page = self.reader.read(words, self.frame, captured, True, cues=cues, solo_target=target,
                                read_line=lambda roi: self._page_words(image, roi),
                                read_region=lambda roi: self._home_region(image, roi))
        branch = "computer" if target == "dungeon" else "guide"
        if allow_home and home and page.page == "home" and page.status == "loading":
            return page  # Only start the bounded wait. No button until two complete reads.
        if solo and page.page == target == "dungeon":
            return page
        if page.button and ((page.page == "home" and home) or (page.page in {"solo", branch} and solo)):
            return page
        if allow_home:
            return home_link(self.reader, page, words, lambda key: self._lit(image, key), target=target)
        return None

    def read(self) -> Screen:
        captured = time.monotonic()
        image = self.backend.capture_frame()
        if image is None:
            raise Transient("日常截图中断")
        return self.read_frame(image, captured)

    def read_frame(self, image: np.ndarray, captured: float) -> Screen:
        """Read the same frame already checked by the standalone dungeon guards."""
        self.frame += 1
        if image.shape[:2] != (720, 1280):
            raise Blocked("需要有效的 1280×720 横屏截图")
        words = self._page_words(image)
        x, y, w, h = self.reader.regions["park_daily_entry"]
        active = bool(np.median(image[y:y+h, x:x+w, :3].min(axis=2)) >= 220)
        nav_lit = navigation_lit(image, self.reader)
        cues = visual_cues(image, self.reader, words)
        screen = self.reader.read(words, self.frame, captured, nav_lit, active, cues,
                                  read_line=lambda roi: self._page_words(image, roi),
                                  read_region=lambda roi: self._home_region(image, roi))
        if screen.page == "unknown":
            screen = home_link(self.reader, screen, words, lambda key: self._lit(image, key)) or screen
        return screen

    def tap(self, action: str, point: Point) -> bool:
        self.validate(action, point)

        def stopped() -> None:
            raise NotSubmitted()

        return self.backend.tap(*point, on_stopped=stopped)

    def scroll_dungeon(self) -> bool:
        return self.backend.swipe(*self.reader.points["dungeon_scroll_start"],
                                  *self.reader.points["dungeon_scroll_end"], 450)

    def stopping(self) -> bool:
        return self.backend.is_stopping()

    def wait(self, seconds: float) -> None:
        time.sleep(seconds)


class Replay(_DailyActions):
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
        if not self.steps:
            raise Blocked("回放缺少后续画面")
        step = self.steps[0]
        words = [Word.from_ocr(*entry) for entry in step["ocr"]]
        screen = self.reader.read(words, self.frame, time.monotonic(), step["nav_lit"],
                                  step.get("park_card_active", False), frozenset(step.get("cues", ())))
        if screen.page == "unknown" and step["nav_lit"] and step.get("active_tab"):
            screen = home_link(self.reader, screen, words, lambda key: key == step["active_tab"]) or screen
        return screen

    def tap(self, action: str, point: Point) -> bool:
        self.validate(action, point)
        return self.consume(action, point)

    def scroll_dungeon(self) -> bool:
        return self.consume("scroll_dungeon", self.reader.points["dungeon_scroll_start"])

    def consume(self, action: str, point: Point) -> bool:
        step = self.steps[0]
        if step.get("expect") != action or ("point" in step and tuple(step["point"]) != point):
            raise Blocked(f"离线回放缺少正式路径所需的动作 {action} {point}")
        self.actions.append(action)
        self.steps.pop(0)
        return True

    def stopping(self) -> bool:
        return False

    def wait(self, seconds: float) -> None:
        pass


class Navigator:
    DISMISSIBLE = {
        "special_login": ("close_special_login", 1),
        "pass_intro": ("close_pass_intro", 1),
        "pass_notice": ("close_pass_notice", 1),
        "beginner_preview": ("close_beginner_preview", 1),
        "promotion": ("close_promotion", 3),
        "legacy_progress": ("defer_legacy_progress", 1),
        "beginner_mission": ("close_beginner_mission", 3),
        "account_link": ("defer_account_link", 1),
    }
    ROUTES = {("home", "missions"), ("home", "shop"), ("shop", "packs"), ("home", "solo"),
              ("missions", "home"), ("packs", "home"), ("shop", "home"), ("solo", "home"),
              ("practice", "home"), ("quest", "home"), ("dungeon", "home"), ("computer", "home"),
              ("home", "park_lobby"), ("park_lobby", "home")}

    def __init__(self, io: ScreenIO, reader: Reader, journal: Journal, plan: Plan,
                 stopped: Callable[[], bool]):
        self.io = io
        self.reader = reader
        self.journal = journal
        self.stopped = stopped
        self.visit_login = "daily_free_pack" in plan.tasks
        self.deadline = time.monotonic() + plan.run_minutes * 60
        self.retries = plan.recovery_attempts
        self.last_frame = 0
        self._pending_action = ""
        self.starting = plan.auto_start
        self._first_page = True
        self.title_sent = False
        self.reconnects = 0

    @property
    def remaining_seconds(self) -> float:
        return max(0.0, self.deadline - time.monotonic())

    @property
    def session_confirmed(self) -> bool:
        # A popup or a loading frame alone cannot establish a daily session.
        return not self._first_page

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

    def _resume(self, screen: Screen) -> None:
        # Never replay a previous game input after reconnecting.
        if screen.page == "title":
            if not self.starting or self.title_sent or self.session_confirmed:
                raise Blocked("请手动进入游戏，未重复点击标题页")
            self.title_sent = True
            action = "continue_session"
        elif screen.page == "reconnect":
            if self.reconnects >= self.retries:
                raise Blocked("重连次数已用完，请检查网络")
            if not (self.starting or self.session_confirmed):
                raise Blocked("尚未确认游戏会话，未尝试重连")
            self.reconnects += 1
            action = "reconnect"
        else:
            raise Blocked("未知登录状态")
        self.check()
        if not screen.button or time.monotonic() - screen.captured > 4 or not self.io.supports(action):
            raise Blocked("登录或重连按钮不明确，未操作")
        self.last_frame = 0
        if not self.io.tap(action, screen.button):
            raise Blocked("登录或重连输入结果未确认")
        self.pause(3)

    def observe(self, pages: set[str] | None = None, *, extra_reads: int = 0, status: str | None = None,
                returning_home: bool = False) -> Screen:
        # Only the first observation after an input can report that step.
        # A recovery read must not inherit a failed task's action.
        after, self._pending_action = self._pending_action, ""
        previous = None
        remaining = 2 + self.retries * 2 + extra_reads
        wait_until = time.monotonic() + 120 if self.starting else 0
        read_failures = 0
        dismissed: dict[str, list[str]] = {}
        # Also cap the number of frames for offline replays with a virtual wait.
        while remaining > 0 or (remaining > -200 and time.monotonic() < wait_until):
            if previous:
                self.pause(0.6 if self.starting else 0.3)
            self.check()
            try:
                current = self.io.read()
            except Transient:
                if read_failures >= self.retries:
                    raise
                read_failures += 1
                self.last_frame = 0
                previous = None
                self.pause(1)
                continue
            self.check()
            remaining -= 1
            if current.page == "blocked":
                raise Blocked(after_action(after, current.status or "检测到验证、消费或异常弹窗"))
            # Progress OCR can fluctuate around .95 while all three missions
            # agree. Only leaving via the fixed home tab is independent of it.
            stable = (previous and current.frame > previous.frame and previous.agrees_with(
                current, leaving_missions=returning_home and current.page == "missions"))
            if stable and self._first_page and (current.is_reward_receipt or current.page == "pack_animation"):
                raise Blocked("检测到本轮开始前的奖励画面，请先手动核对结果并返回主页")
            if stable and current.page == "park_setup":
                # First-time setup needs the user's choices.
                self.last_frame = 0
                raise ParkSetupRequired(current.frame, restricted=current.status == "restricted")
            if stable and current.page in self.DISMISSIBLE:
                action, limit = self.DISMISSIBLE[current.page]
                # Several promotions can appear in sequence. Never retry one
                # whose title and destination we already closed.
                seen = dismissed.setdefault(current.page, [])
                if current.page == "promotion" and current.status in seen:
                    raise Blocked("同一宣传弹窗再次出现，未重复点击")
                if len(seen) >= limit:
                    raise Blocked("已达到宣传弹窗关闭次数上限" if current.page == "promotion" else "弹窗未关闭，未重复点击")
                if (not current.button or time.monotonic() - current.captured > 4
                        or not self.io.supports(action)):
                    raise Blocked("弹窗按钮不明确或已过期，未操作")
                self.check()
                self.last_frame = 0
                if not self.io.tap(action, current.button):
                    self.check()
                    raise Blocked("弹窗关闭输入结果未确认")
                seen.append(current.status)
                previous = None
                remaining = 2 + self.retries * 2 + extra_reads
                if self.starting:
                    wait_until = max(wait_until, time.monotonic() + 15)
                self.pause(0.65)
                continue
            if current.page in ("title", "reconnect"):
                if stable:
                    self._resume(current)
                    previous = None
                    remaining = 2 + self.retries * 2 + extra_reads
                    wait_until = max(wait_until, time.monotonic() + 15)
                    continue
            elif (stable and current.page != "unknown" and current.status != "loading"
                  and (pages is None or current.page in pages) and (status is None or current.status == status)):
                self.last_frame = current.frame
                self.starting = False
                first, self._first_page = self._first_page, False
                if current.page == "menu":
                    if not first or self.journal.pending_match() or "pending" in self.journal.operations().values():
                        raise Blocked(tr("navigation.pending"))
                    emit_event("navigation", tr("navigation.returnHome", current.status))
                    self.input(current, "home", current.button)
                    try:
                        return self.observe({"home"}, extra_reads=8)
                    except ItemBlocked as error:
                        # Do not let per-item recovery send the same input again.
                        raise Blocked(str(error)) from error
                return current
            previous = current
        raise ItemBlocked(page_timeout(pages, status, after, previous))

    def _check_screen(self, screen: Screen) -> None:
        self.check()
        if not self.session_confirmed or time.monotonic() - screen.captured > 4:
            raise Blocked("缺少有效的新画面")

    def _check_observed(self, screen: Screen) -> None:
        self._check_screen(screen)
        if screen.frame != self.last_frame:
            raise Blocked("缺少有效的新画面")

    def scroll_dungeon(self, screen: Screen) -> None:
        self._check_observed(screen)
        if screen.page != "dungeon" or screen.status != "scrolled" or not screen.dungeon_row:
            raise Blocked("未确认可滑动的地城关卡列表")
        self.last_frame = 0
        if not self.io.scroll_dungeon():
            self.check()
            raise Blocked("地城列表滑动结果未确认，已停止")
        self._pending_action = "scroll_dungeon"
        self.pause(0.9)

    def input(self, screen: Screen, action: str, point: Point | None,
              operation: str | None = None, *, evidence: dict | None = None,
              before_start: Callable[[], str] | None = None) -> None:
        self._check_observed(screen)
        if not point:
            if label := button_label(action):
                raise ItemBlocked(tr("navigation.missingButton", label))
            raise ItemBlocked("未确认唯一按钮，未点击")
        self.last_frame = 0
        self.io.validate(action, point)
        if operation or before_start:
            sent = self._dispatch(screen, action, point, operation, evidence, before_start)
        else:
            self.check()
            sent = self.io.tap(action, point)
        if not sent:
            self.check()
            if label := button_label(action):
                raise Blocked(tr("navigation.unconfirmedTap", label))
            raise Blocked("输入结果未确认，已停止")
        # The battle runner takes over after the start button. The next
        # navigation read is after settlement, not a response to that tap.
        self._pending_action = "" if action == "play_dungeon" else action
        self.pause(0.65)

    def _dispatch(self, screen: Screen, action: str, point: Point, operation: str | None,
                  evidence: dict | None, before_start: Callable[[], str] | None) -> bool:
        previous = self.journal.action_started
        attempt = None
        # Roll back the reservation if the last guard fails before the frame recheck.
        with self.journal.preparing():
            if operation:
                self.journal.reserve(operation, screen.frame, evidence=evidence)
            elif before_start:
                attempt = before_start()
            self._check_screen(screen)

        # Never repeat a potentially submitted input during this run.
        submitting = False
        try:
            self._check_screen(screen)
            current = self.io.read()
            if current.frame <= screen.frame or not screen.agrees_with(current):
                raise Blocked("登记后画面或按钮已变化，未发送输入")
            self._check_screen(screen)
            submitting = True
            sent = self.io.tap(action, point)
        except BaseException as error:
            if not submitting or isinstance(error, (NotSubmitted, InputBlocked)):
                self.journal.finish_dispatch(operation, attempt, sent=False)
                self.journal.action_started = previous
            raise
        if sent:
            self.journal.finish_dispatch(operation, attempt, sent=True)
        return sent

    def exit_park(self, park: Screen) -> Screen:
        if park.page != "park":
            raise Blocked("未确认乐园广场")
        self.input(park, "park_menu", self.reader.points["park_menu"])
        menu = self.observe({"park_menu"})
        self.input(menu, "exit_park", menu.button)
        confirm = self.observe({"park_exit", "home"}, extra_reads=6)
        if confirm.page == "park_exit":
            self.input(confirm, "confirm_home", confirm.button)
            return self.observe({"home"}, extra_reads=12)
        return confirm

    def goto(self, target: str) -> Screen:
        # Every route out of Missions goes through the fixed Home tab, even
        # when the destination is Solo. A mission scan still needs strict OCR.
        current = self.observe(returning_home=target != "missions")
        for _ in range(7):
            if current.page == target:
                return current
            if current.page == "park_tasks":
                self.input(current, "leave_park_tasks", self.reader.points["leave_park_tasks"])
                current = self.observe({"park", "park_lobby"})
                continue
            if current.page == "park_bingo":
                self.input(current, "return_park_tasks", current.button)
                current = self.observe({"park_tasks"})
                continue
            if current.page in {"gift_box", "free_pass", "events"}:
                self.input(current, "leave_rewards", dict(current.options).get("back"))
                current = self.observe({"home"})
                continue
            if current.page == "park":
                current = self.exit_park(current)
                continue
            if current.page == "login" and current.status == "pack_link" and self.visit_login:
                self.input(current, "visit_pack", current.button)
                current = self.observe({"packs"})
                continue
            if current.page == "notice" or (current.page == "login" and current.status in (
                    "received", "received_with_pack")):
                self.input(current, "close_" + current.page, current.button)
                current = self.observe({"home", "login"} if current.page == "notice" else {"home"})
                continue
            if (current.page, target) in self.ROUTES:
                step = target
            elif target == "packs" and current.page == "home":
                step = "shop"
            else:
                step = "home"
            if (current.page, step) not in self.ROUTES:
                if (source := page_label(current.page, current.status)) and (destination := page_label(step)):
                    raise ItemBlocked(tr("navigation.noRoute", source, destination))
                raise ItemBlocked("当前页面没有已校准的导航路径")
            self.input(current, step, self.reader.points[step])
            current = self.observe({step}, extra_reads=8 if step == "park_lobby" else 0)
        raise ItemBlocked("超过导航步数上限")
