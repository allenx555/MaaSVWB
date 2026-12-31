"""Scan, preview, or submit explicitly bounded batches of normal cards."""
from __future__ import annotations

import time

from routine.device import Blocked, Cancelled
from runtime.backend import MaaBackend
from runtime.events import emit_event
from runtime.liquefy import View, can_apply_filter, recognize, same_card
from runtime.navigation import LiveScreen
from runtime.paths import find_resource_root
from solution_engine.layout import BoardLayout


MAX_KINDS = 40


class LiquefyRunner:
    def __init__(self, backend: MaaBackend, *, keep_three_normal: bool = False):
        self.backend = backend
        self.keep_three_normal = keep_three_normal
        self.screen = LiveScreen(backend, backend.menu_reader)
        self.layout = BoardLayout.load(find_resource_root() / "layouts" / "liquefy.json")
        self.account = ""
        self.automatic = False
        self.pending = False
        self.batches = self.total_copies = self.total_gain = 0
        self.deadline = time.monotonic() + 900

    def _check(self) -> None:
        if self.backend.is_stopping():
            raise Cancelled()
        if time.monotonic() >= self.deadline:
            raise Blocked("普卡分解超时，已停止操作")

    def _read(self) -> View | None:
        image = self.backend.capture_frame()
        if image is None or image.shape != (720, 1280, 3):
            raise Blocked("普卡分解需要完整的 1280×720 游戏截图")
        account, words, line = self.screen.read_cn_text(image)
        if not account:
            return None
        if self.account and self.account != account:
            raise Blocked("游戏账号已变化，停止普卡分解")
        self.account = account
        return recognize(image, words, line, self.layout, read_remaining=self.keep_three_normal,
                         verify_batch=self.automatic)

    @staticmethod
    def _same(first: View, second: View | None) -> bool:
        if first != second or second is None:
            return False
        if first.scene == "confirmation":
            return len(first.art) == len(second.art) and all(same_card(a, b) for a, b in zip(first.art, second.art))
        return True

    def _observe(self, *scenes: str, after: View | None = None) -> View:
        previous = None
        for _ in range(10):
            self._check()
            captured = time.monotonic()
            view = self._read()
            self._check()
            if view and view.scene == "completed" and "completed" not in scenes:
                raise Blocked("检测到已有的「一键分解卡牌已完成」弹窗，请先检查结果，任务已停止")
            if view and view.scene == "confirmation" and "confirmation" not in scenes and not self.pending:
                raise Blocked("已在分解确认框，未发送输入")
            if view and not self._same(view, after) and view.scene in scenes and time.monotonic() - captured < 4:
                if self._same(view, previous):
                    return view
                previous = view
            else:
                previous = None
            time.sleep(.18)
        raise Blocked(f"未能连续确认页面或操作结果（{' / '.join(scenes)}），停止且不重试输入")

    def _move(self, action: str, view: View, *scenes: str, slot: int = 0) -> View:
        self._check()
        point = self.layout.fixed_point
        if view.scene in ("confirmation", "completed"):
            raise Blocked("分解确认框和完成页不允许任何输入")
        if action == "apply":
            frame = self.backend.capture_frame()
            if view.scene != "plain" or frame is None or not can_apply_filter(frame, self.layout, view.row):
                raise Blocked("未复核普通筛选和蓝色决定按钮，未点击")
            self._check()
        if action in ("filter_down", "filter_up"):
            ok = self.backend.swipe(*point(action), *point(action + "_end"), 402 if action == "filter_down" else 650)
        elif action == "select":
            x, y = self.layout.indexed_point("owned", 8, slot)
            ok = self.backend.swipe(x, y, x, 275, 330)
        elif action == "normal":
            ok = self.backend.tap(point("normal")[0], view.row)
        else:
            ok = self.backend.tap(*point(action))
        if not ok:
            raise Blocked("普卡分解操作未能确认送达，未重试")
        time.sleep(.75 if action.startswith("filter_") else .34)
        return self._observe(*scenes, after=view)

    def _open(self, empty: View | None = None) -> View:
        view = empty or self._observe("home", "cards", "collection", "methods", "tutorial", "selection")
        if view.scene == "home":
            view = self._move("cards", view, "cards")
        if view.scene == "cards":
            view = self._move("collection", view, "collection")
        if view.scene == "collection":
            view = self._move("methods", view, "methods")
        if view.scene == "methods":
            view = self._move("selected_only", view, "tutorial", "selection")
        if view.scene == "tutorial":
            view = self._move("tutorial_ok", view, "selection")
        if view.gain:
            raise Blocked("已有选中的卡牌，未更改选卡")
        view = self._move("filter", view, "filter_top", "neutral", "plain", "filter_bottom")
        if view.scene == "filter_top":
            view = self._move("filter_down", view, "neutral", "plain", "filter_bottom")
        if view.scene == "filter_bottom":
            view = self._move("filter_up", view, "neutral", "plain")
        if view.scene == "neutral":
            view = self._move("normal", view, "plain")
        view = self._move("apply", view, "selection")
        if not view.filtered or view.gain:
            raise Blocked("未确认普通筛选后的空选区")
        while view.page > 1:
            view = self._turn(view, forward=False)
        return view

    def _turn(self, view: View, *, forward: bool) -> View:
        new = self._move("next" if forward else "previous", view, "selection")
        if (not new.filtered or new.page != view.page + (1 if forward else -1)
                or new.pages != view.pages or new.gain != view.gain):
            raise Blocked("翻页、筛选或已选卡牌发生异常，已停止")
        return new

    def run(self, *, select: bool, max_kinds: int = MAX_KINDS, automatic: bool = False,
            max_batches: int = 1, max_copies: int | None = None) -> None:
        if (type(select) is not bool or type(automatic) is not bool or type(self.keep_three_normal) is not bool
                or type(max_kinds) is not int or not 1 <= max_kinds <= MAX_KINDS
                or type(max_batches) is not int or not 1 <= max_batches <= 99
                or (not automatic and max_batches != 1) or (automatic and not select)
                or (max_copies is not None and (not select or type(max_copies) is not int or not 1 <= max_copies <= 999))):
            raise ValueError("普卡分解模式或批次上限无效")
        self.automatic = automatic
        empty = None
        for _ in range(max_batches):
            self.deadline = time.monotonic() + 900
            view = self._open(empty)
            if automatic and (view.balance is None or (empty and view.balance != empty.balance)):
                raise Blocked("无法核对本批开始前的乙太余额")
            empty = self._batch(view, select, max_kinds, max_copies)
            if empty is None:
                return
        self._report("finished", f"达到批次上限，已分解 {self.total_copies} 张，获得 {self.total_gain} 乙太")

    def _report(self, state: str, message: str) -> None:
        emit_event("liquefy", message, state=state, batches=self.batches,
                   total_copies=self.total_copies, total_gain=self.total_gain)

    def _batch(self, view: View, select: bool, max_kinds: int, max_copies: int | None) -> View | None:
        balance = view.balance
        picks: list[tuple[bytes, int]] = []
        candidates = unknown = selected = copies = 0
        while True:
            slots = view.candidates
            unknown += view.slots.count("unknown")
            if self.keep_three_normal:
                if len(view.remaining) != len(view.slots):
                    raise Blocked("未确认普通卡牌剩余张数")
                unknown += sum(view.remaining[i-1] == 0 for i in slots)
                slots = tuple(i for i in slots if view.remaining[i-1] > 3)
            candidates += len(slots)
            emit_event("liquefy", f"第 {view.page}/{view.pages} 页，找到 {len(slots)} 种可选普卡",
                       state="scan", page=view.page, pages=view.pages, slots=slots, unknown=unknown)
            if select:
                for slot in slots:
                    if selected >= max_kinds or copies == max_copies:
                        break
                    initial = view
                    view = self._select(view, slot, None if max_copies is None else max_copies - copies)
                    count = view.counts[slot-1]
                    if self.automatic:
                        picks.append((initial.art[slot-1], count))
                    selected += 1
                    copies += count
                    emit_event("liquefy", f"已选 {selected} 种，共 {copies} 张，预计获得 {view.gain} 乙太",
                               state="selected", kinds=selected, copies=copies, gain=view.gain)
            if view.page >= view.pages or selected >= max_kinds or copies == max_copies:
                break
            view = self._turn(view, forward=True)
            if self.automatic and not selected and view.balance != balance:
                raise Blocked("扫描时乙太余额发生变化")
        if not selected:
            emit_event("liquefy", f"扫描完成，找到 {candidates} 种可选普卡，{unknown} 格未识别，未选卡",
                       state="scanned", kinds=candidates, unknown=unknown)
            return None
        confirmation = self._move("preview", view, "confirmation")
        if view.gain != confirmation.gain:
            raise Blocked("确认框乙太与预览不一致，已停止，未提交")
        if not self.automatic:
            emit_event("liquefy", f"已停在分解确认框，{selected} 种普卡共 {copies} 张，预计获得 {view.gain} 乙太，未提交",
                       state="preview", kinds=selected, copies=copies, gain=view.gain, unknown=unknown)
            return None
        if balance is None or self.pending:
            raise Blocked("无法确认本批的初始状态")
        return self._submit(confirmation, balance, view.gain, picks)

    def _submit(self, dialog: View, balance: int, gain: int, picks: list[tuple[bytes, int]]) -> View:
        """Only a batch assembled by this invocation can reach the single submit tap."""
        if not self.automatic or self.pending or not picks or gain <= 0:
            raise Blocked("未授权本批自动分解")
        unmatched = picks.copy()
        while True:
            if (dialog.scene != "confirmation" or dialog.gain != gain or dialog.balance != balance
                    or dialog.projected != balance + gain or not dialog.art or len(dialog.art) != len(dialog.counts)):
                raise Blocked("无法核对确认框的卡牌或乙太明细，未提交")
            # The confirmation sorts cards differently than the selection tray.
            for art, count in zip(dialog.art, dialog.counts):
                matches = [i for i, (expected, n) in enumerate(unmatched) if n == count and same_card(expected, art)]
                if len(matches) != 1:
                    raise Blocked("确认框卡图或张数与本批选卡不符，未提交")
                unmatched.pop(matches[0])
            if bool(unmatched) != dialog.more or (unmatched and len(dialog.art) != 7):
                raise Blocked("确认框卡牌页数不符，未提交")
            if not unmatched:
                break
            self._tap_once("confirm_next")
            dialog = self._observe("confirmation", after=dialog)

        # Never retry a submit, even on lost input acknowledgement, timeout or stop.
        self._check()
        captured = time.monotonic()
        fresh = self._read()
        if not fresh or not self._same(fresh, dialog) or time.monotonic() - captured >= 4:
            raise Blocked("提交前确认框发生变化，未提交")
        self._check()
        self.pending = True
        self._report("submitting", f"正在提交第 {self.batches + 1} 批，等待核对到账")
        self._tap_once("submit")
        receipt = self._observe("completed")
        if receipt.balance != balance + gain:
            raise Blocked("已出现完成提示，乙太余额与预计值不符")
        self.pending = False
        self.batches += 1
        self.total_copies += sum(count for _, count in picks)
        self.total_gain += gain
        self._report("credited", f"第 {self.batches} 批到账，累计分解 {self.total_copies} 张，获得 {self.total_gain} 乙太")
        self._tap_once("receipt_ok")
        empty = self._observe("selection")
        if empty.gain or empty.balance != receipt.balance or any(empty.counts):
            raise Blocked("到账后选区或乙太余额异常，已停止后续批次")
        return empty

    def _tap_once(self, point: str) -> None:
        self._check()
        if not self.backend.tap(*self.layout.fixed_point(point)):
            raise Blocked("未能确认点击结果，未重试")
        time.sleep(.45)

    def _select(self, view: View, slot: int, budget: int | None = None) -> View:
        unit = None
        for n in range(1, 101):
            if view.slots[slot-1] != ("available" if n == 1 else "selecting"):
                raise Blocked("可选卡牌已变化，停止选卡")
            if self.keep_three_normal and view.remaining[slot-1] <= 3:
                raise Blocked("无法确认仍有超过 3 张普卡，停止选卡")
            before = view
            view = self._move("select", view, "selection", slot=slot)
            delta = view.gain - before.gain
            counts = list(before.counts)
            counts[slot-1] += 1
            if (not view.filtered or view.page != before.page or view.pages != before.pages
                    or view.counts != tuple(counts) or delta <= 0 or (unit is not None and delta != unit)):
                raise Blocked("未能核对选卡位置、张数或预计获得量，未重试")
            unit = delta
            if self.keep_three_normal:
                left = view.remaining[slot-1]
                if left != before.remaining[slot-1] - 1 or left < 3:
                    raise Blocked("普卡剩余数量未按预期减少，未继续选卡")
                if left == 3:
                    return view
            if view.slots[slot-1] == "limit" or n == budget:
                return view
        raise Blocked("单种卡牌上滑次数超限，停止选卡")
