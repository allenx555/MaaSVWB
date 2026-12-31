from __future__ import annotations

from contextlib import redirect_stderr
from dataclasses import replace
from io import StringIO
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, call, patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))

from actions.execute_liquefy import ExecuteLiquefy
from actions.registry import instances
from daily.screen import Word
from routine import Platform
from routine.device import Blocked, Cancelled, DeviceLease
from runtime.liquefy import View, recognize, same_card
from runtime.liquefy_runner import LiquefyRunner
from runtime.runner_cli import parse_args, task_entry
from solution_engine.layout import BoardLayout


LAYOUT = BoardLayout.load(ROOT / "assets/resource/layouts/liquefy.json")
EMPTY = (0,) * 8
SELECTION = View("selection", page=1, pages=1, slots=("available",) + ("locked",) * 7,
                 filtered=True, counts=EMPTY)


def words(*items: tuple[str, int, int]):
    return [Word(label, .99, (x, y)) for label, x, y in items]


def image():
    return np.zeros((720, 1280, 3), dtype=np.uint8)


def paint(frame, name, color):
    x, y, w, h = LAYOUT.region(name)
    frame[y:y+h, x:x+w] = color


def read(frame, labels, line=lambda rect: []):
    return recognize(frame, labels, line, LAYOUT)


class CardRecognitionTests(unittest.TestCase):
    def test_receipt_never_matches_tutorial_even_with_its_background(self):
        labels = words(("分解所选卡牌", 173, 49), ("一键分解卡牌已完成", 639, 172),
                       ("卡牌已被一键分解。", 633, 346), ("好的", 636, 533))
        self.assertEqual(read(image(), labels), View("completed"))
        self.assertIsNone(read(image(), labels[:-1]))

    def test_automatic_receipt_needs_blue_button_and_a_legible_balance_for_credit(self):
        labels = words(("一键分解卡牌已完成", 639, 172), ("卡牌已被一键分解。", 633, 346), ("好的", 636, 533))
        frame = image()
        def line(rect):
            return words(("130", 600, 125)) if rect == LAYOUT.region("balance") else []
        self.assertIsNone(recognize(frame, labels, line, LAYOUT, verify_batch=True))
        paint(frame, "receipt_button", (240, 203, 27))
        self.assertEqual(recognize(frame, labels, line, LAYOUT, verify_batch=True), View("completed", balance=130))
        self.assertEqual(recognize(frame, labels, lambda _: [], LAYOUT, verify_batch=True), View("completed"))

    def test_automatic_dialog_reads_each_badge_and_rejects_an_unreadable_tile(self):
        labels = words(("分解所选卡牌", 640, 70), ("取消", 510, 635), ("分解", 768, 635),
                       ("确定一键分解以上卡牌吗?", 634, 449), ("可获得30个乙太，", 649, 412))
        frame = image()
        paint(frame, "dialog_button", (70, 58, 141))
        values = {LAYOUT.region("before"): "100", LAYOUT.region("after"): "130"}
        for n, x in enumerate((207, 351), 1):
            frame[178:192, x+18:x+56] = 230
            frame[238:318, x-48:x+48] = 80 * n
            values[(x+19, 175, 40, 20)] = f"×{n}"
        def line(rect):
            return words((values[rect], 0, 0)) if rect in values else []
        dialog = recognize(frame, labels, line, LAYOUT, verify_batch=True)
        assert dialog
        self.assertEqual((dialog.gain, dialog.balance, dialog.projected, dialog.counts), (30, 100, 130, (1, 2)))
        self.assertTrue(same_card(dialog.art[0], bytes([80]) * 288))
        self.assertFalse(same_card(dialog.art[0], dialog.art[1]))
        del values[(370, 175, 40, 20)]
        unreadable = recognize(frame, labels, line, LAYOUT, verify_batch=True)
        assert unreadable
        self.assertEqual((unreadable.art, unreadable.counts), ((), ()))

    def test_first_visit_requires_both_instructions_and_one_specific_ok(self):
        labels = words(("分解所选卡牌", 640, 70), ("分解所选卡牌", 387, 130),
                       ("可以一次性分解选择的复数卡牌。在画面下方的持有卡牌一览中进行操作。", 605, 513),
                       ("请将想要分解的卡牌上滑后选定，想拿出卡牌时请下滑移除。", 539, 542), ("好的", 638, 634))
        self.assertEqual(read(image(), labels), View("tutorial"))
        for i in (0, 2, 3, 4):
            self.assertIsNone(read(image(), labels[:i] + labels[i+1:]))
        self.assertIsNone(read(image(), labels + words(("确定一键分解以上卡牌吗?", 634, 449))))

    def test_method_modal_covers_legible_collection(self):
        frame = image()
        frame[90:122, 605:782] = 255
        labels = words(("卡牌一览", 145, 50), ("持有卡牌", 171, 107), ("制作模式", 433, 106),
                       ("键分解卡牌", 697, 105), ("筛选", 1180, 104))
        self.assertEqual(read(frame, labels), View("collection"))
        self.assertIsNone(read(frame, labels + words(("卡牌加载中.", 648, 383))))
        labels += words(("键分解卡牌", 650, 148), ("请选择分解方法。", 632, 306),
                        ("分解多余卡牌", 476, 373), ("关闭", 639, 557))
        self.assertIsNone(read(frame, labels))
        self.assertEqual(read(frame, labels + words(("分解所选卡牌", 803, 373))), View("methods"))

    def test_only_plain_with_blue_apply_is_accepted(self):
        frame = image()
        labels = words(("卡牌筛选/搜索", 640, 70), ("通常", 227, 138), ("详情", 493, 138),
                       ("初始化", 1092, 142), ("取消", 510, 635), (".决定", 766, 635),
                       ("动画效果", 148, 458), ("普通", 565, 459), ("闪卡", 791, 460), ("重置", 407, 459))
        paint(frame, "dialog_button", (208, 174, 35))
        frame[448:469, 515:535] = (178, 144, 19)
        frame[452:457, 520:525] = 230
        frame[448:469, 740:760] = (58, 54, 48)
        self.assertEqual(read(frame, labels), View("plain", row=458))
        frame[448:469, 740:760] = frame[448:469, 515:535]
        self.assertIsNone(read(frame, labels))
        frame[448:469, 740:760] = (58, 54, 48)
        paint(frame, "dialog_button", (70, 58, 141))
        self.assertIsNone(read(frame, labels))
        confirm = words(("分解所选卡牌", 640, 70), ("取消", 510, 635), ("分解", 768, 635),
                        ("确定一键分解以上卡牌吗?", 634, 449), ("可获得30个乙太，", 649, 412))
        self.assertEqual(read(frame, confirm + labels), View("confirmation", gain=30))
        self.assertIsNone(read(frame, confirm[:-1]))

    def test_live_slot_regions_and_missing_red_label(self):
        frame = image()
        paint(frame, "filter_light", (156, 92, 34))
        frame[655:665, 1170:1190] = 255
        for x in (130, 276):
            frame[408:424, x+24:x+60] = 217
            frame[422:451, x-70:x-41] = 217
        frame[486:513, 247:307] = (22, 36, 183)
        frame[486:513, 100:160] = (108, 130, 232)  # red artwork behind a bright quantity badge
        labels = words(("分解所选卡牌", 176, 51), ("分解所选卡牌", 143, 126), ("获得", 319, 126),
                       ("筛选", 1186, 663), ("筛选", 1178, 125), ("搜索卡牌", 904, 664),
                       ("1/114页", 645, 664), ("持有张数", 422, 496))
        def line(rect):
            return words(("0", 400, 125)) if rect == LAYOUT.region("gain") else []
        view = read(frame, labels, line)
        self.assertIsNotNone(view)
        assert view
        self.assertEqual(view.candidates, (1,))
        self.assertEqual(view.slots[1:4], ("unknown", "locked", "empty"))
        self.assertTrue(view.filtered)
        for badge, digits, expected in (("×4", "4", 4), ("×3", "4", 0), ("×5", "", 0), ("×12", "12", 12)):
            def read_count(rect):
                if rect == (156, 406, 34, 19):
                    return words((badge, 171, 415))
                if rect in ((170, 405, 16, 21), (158, 405, 28, 21)):
                    return words((digits, 174, 416))
                return line(rect)
            counted = recognize(frame, labels, read_count, LAYOUT, read_remaining=True)
            assert counted
            self.assertEqual(counted.remaining, (expected,) + (0,)*7)
        paint(frame, "tray", (211, 211, 211))
        self.assertIsNone(read(frame, labels, line))
        paint(frame, "preview_light", (222, 222, 222))
        labels += words(("10", 406, 126), ("选择", 121, 495), ("×1", 130, 514))
        view = read(frame, labels, lambda rect: words(("选择中", 130, 495)) if rect == (88, 485, 84, 21) else [])
        assert view
        self.assertEqual((view.slots[0], view.counts[0]), ("selecting", 1))
        self.assertFalse(view.candidates)


def selected(n, *, limit, gain=None):
    return replace(SELECTION, gain=gain if gain is not None else n*10,
                   slots=("limit" if limit else "selecting",) + ("locked",)*7, counts=(n,) + (0,)*7)


class PreviewTests(unittest.TestCase):
    def setUp(self):
        self.backend = Mock()
        self.backend.is_stopping.return_value = False
        self.frame = image()
        paint(self.frame, "dialog_button", (208, 174, 35))
        self.frame[405:475, 515:535] = (178, 144, 19)
        self.frame[405:475, 522:526] = 230
        self.frame[405:475, 740:760] = (58, 54, 48)
        self.backend.capture_frame.return_value = self.frame
        self.runner = LiquefyRunner(self.backend)
        self.enterContext(patch("runtime.liquefy_runner.time.sleep"))
        self.events = self.enterContext(patch("runtime.liquefy_runner.emit_event"))

    def sequence(self, *views):
        # Every delivered action must stand on its own. A repeated input consumes the wrong frame here.
        return self.enterContext(patch.object(self.runner, "_read", side_effect=[v for v in views for _ in range(2)]))

    def test_first_and_later_visits_only_use_the_selected_method(self):
        for first in (True, False):
            with self.subTest(first=first):
                self.backend.reset_mock()
                path = [View("home"), View("cards"), View("collection"), View("methods")]
                if first:
                    path.append(View("tutorial"))
                self.sequence(*path, replace(SELECTION, filtered=False), View("filter_top"), View("filter_bottom"),
                              View("neutral", row=450), View("plain", row=451), SELECTION)
                self.runner.run(select=False)
                taps = [call(763, 680), call(250, 488), call(693, 105), call(803, 373)]
                if first:
                    taps.append(call(639, 635))
                self.assertEqual(self.backend.tap.call_args_list, taps + [call(1185, 663), call(525, 450), call(767, 635)])
                self.assertEqual(self.backend.swipe.call_args_list,
                                 [call(257, 535, 257, 210, 402), call(257, 305, 257, 495, 650)])
                self.assertEqual(self.events.call_args.kwargs["kinds"], 1)
                self.assertEqual(self.events.call_args.kwargs["state"], "scanned")

    def test_existing_filter_can_leave_selection_on_last_page(self):
        first = replace(SELECTION, pages=2)
        last = replace(first, page=2, slots=("locked",)*7 + ("empty",))
        self.sequence(last, View("plain", row=420), last, first, last)
        self.runner.run(select=False)
        self.assertEqual(self.backend.tap.call_args_list,
                         [call(1185, 663), call(767, 635), call(43, 510), call(1237, 510)])
        self.backend.swipe.assert_not_called()
        self.assertEqual(self.events.call_args.kwargs["kinds"], 1)

    def test_four_normal_two_foil_stops_at_the_third_normal_when_game_shows_limit(self):
        self.sequence(SELECTION, View("plain", row=444), SELECTION,
                      selected(1, limit=False), selected(2, limit=False), selected(3, limit=True),
                      View("confirmation", gain=30))
        self.runner.run(select=True)
        self.assertEqual(self.backend.swipe.call_args_list, [call(130, 530, 130, 275, 330)] * 3)
        self.assertEqual(self.backend.tap.call_args_list, [call(1185, 663), call(767, 635), call(143, 126)])
        self.assertEqual(self.events.call_args.kwargs, dict(state="preview", kinds=1, copies=3, gain=30, unknown=0))

    def test_batch_limit_counts_kinds_across_pages_and_does_not_select_a_locked_card(self):
        page1 = replace(SELECTION, pages=3)
        page2 = replace(page1, page=2, gain=10, slots=("locked", "available", "available") + ("unknown",)*5)
        self.sequence(page1, View("plain", row=444), page1,
                      replace(selected(1, limit=True), pages=3), page2,
                      replace(page2, gain=210, slots=("locked", "limit", "available") + ("unknown",)*5,
                              counts=(0, 1) + (0,)*6), View("confirmation", gain=210))
        self.runner.run(select=True, max_kinds=2)
        self.assertEqual(self.backend.swipe.call_args_list, [call(130, 530, 130, 275, 330), call(276, 530, 276, 275, 330)])
        self.assertEqual(self.events.call_args.kwargs, dict(state="preview", kinds=2, copies=2, gain=210, unknown=5))

    def test_keep_three_normal_ignores_foils_even_when_game_allows_more(self):
        self.runner.keep_three_normal = True
        four = replace(SELECTION, remaining=(4,) + (0,)*7)
        three = replace(selected(1, limit=False), remaining=(3,) + (0,)*7)
        self.sequence(SELECTION, View("plain", row=445), four, three, View("confirmation", gain=10))
        self.runner.run(select=True)
        self.backend.swipe.assert_called_once_with(130, 530, 130, 275, 330)
        self.assertEqual(self.events.call_args.kwargs["copies"], 1)

    def test_keep_three_respects_a_lower_game_limit_and_moves_to_the_next_card(self):
        self.runner.keep_three_normal = True
        start = replace(SELECTION, remaining=(5, 4) + (0,)*6, slots=("available", "available") + ("locked",)*6)
        limit = replace(start, gain=10, remaining=(4, 4) + (0,)*6, counts=(1, 0) + (0,)*6,
                        slots=("limit", "available") + ("locked",)*6)
        end = replace(limit, gain=30, remaining=(4, 3) + (0,)*6, counts=(1, 1) + (0,)*6,
                      slots=("limit", "selecting") + ("locked",)*6)
        self.sequence(SELECTION, View("plain", row=445), start, limit, end, View("confirmation", gain=30))
        self.runner.run(select=True)
        self.assertEqual(self.backend.swipe.call_args_list, [call(130, 530, 130, 275, 330), call(276, 530, 276, 275, 330)])
        self.assertEqual(self.events.call_args.kwargs["copies"], 2)

    def test_keep_three_normal_skips_unreadable_and_three_both_during_scan_and_selection(self):
        self.runner.keep_three_normal = True
        page = replace(SELECTION, remaining=(3, 0, 2, 1) + (0,)*4, slots=("available",)*4 + ("locked",)*4)
        for select in (True, False):
            self.sequence(SELECTION, View("plain", row=445), page)
            self.runner.run(select=select)
            self.assertEqual(self.events.call_args.kwargs, dict(state="scanned", kinds=0, unknown=1))
        self.backend.swipe.assert_not_called()

    def test_keep_three_normal_requires_proof_of_decrement_after_every_swipe(self):
        self.runner.keep_three_normal = True
        five = replace(SELECTION, remaining=(5,) + (0,)*7)
        for count in (0, 2, 3, 5):
            self.backend.reset_mock()
            after = replace(selected(1, limit=False), remaining=(count,) + (0,)*7)
            self.sequence(SELECTION, View("plain", row=445), five, after)
            with self.assertRaisesRegex(Blocked, "剩余数量"):
                self.runner.run(select=True)
            self.backend.swipe.assert_called_once()
            self.assertNotIn(call(143, 126), self.backend.tap.call_args_list)

    def test_red_button_replacing_blue_before_apply_gets_no_click(self):
        self.sequence(SELECTION, View("plain", row=450))
        paint(self.frame, "dialog_button", (70, 58, 141))
        with self.assertRaises(Blocked):
            self.runner.run(select=True)
        self.backend.tap.assert_called_once_with(1185, 663)

    def test_foil_toggled_after_stable_filter_gets_no_click(self):
        self.sequence(SELECTION, View("plain", row=450))
        self.frame[440:460, 740:760] = self.frame[440:460, 515:535]
        with self.assertRaisesRegex(Blocked, "筛选"):
            self.runner.run(select=True)
        self.backend.tap.assert_called_once_with(1185, 663)
        self.backend.swipe.assert_not_called()

    def test_existing_selection_or_confirm_receives_no_input(self):
        for automatic in (False, True):
            for current in (selected(1, limit=False), View("confirmation", gain=30), View("completed")):
                with self.subTest(current=current, automatic=automatic):
                    self.sequence(current)
                    with self.assertRaises(Blocked):
                        self.runner.run(select=True, automatic=automatic)
        self.backend.tap.assert_not_called()
        self.backend.swipe.assert_not_called()

    def test_unverified_selection_or_filter_change_does_not_retry(self):
        for result in (replace(selected(1, limit=True), filtered=False), selected(2, limit=False),
                       selected(1, limit=True, gain=0), replace(selected(1, limit=False), counts=(0, 1) + (0,)*6),
                       replace(SELECTION, gain=10), replace(selected(1, limit=True), pages=2)):
            with self.subTest(result=result):
                self.backend.reset_mock()
                self.sequence(SELECTION, View("plain", row=440), SELECTION, result)
                with self.assertRaises(Blocked):
                    self.runner.run(select=True)
                self.backend.swipe.assert_called_once()
                self.assertNotIn(call(143, 126), self.backend.tap.call_args_list)

    def test_no_acknowledgement_does_not_repeat_swipe(self):
        self.sequence(SELECTION, View("plain", row=440), SELECTION, *([SELECTION]*5))
        with self.assertRaises(Blocked):
            self.runner.run(select=True)
        self.backend.swipe.assert_called_once()

    def test_unexpected_total_at_confirmation_stays_there(self):
        self.sequence(SELECTION, View("plain", row=440), SELECTION, selected(1, limit=True),
                      View("confirmation", gain=999))
        with self.assertRaisesRegex(Blocked, "乙太"):
            self.runner.run(select=True)
        self.assertEqual(self.backend.tap.call_args_list[-1], call(143, 126))

    def test_forty_kind_ceiling_and_cancellation(self):
        for limit in (0, 41, True):
            with self.assertRaises(ValueError):
                self.runner.run(select=True, max_kinds=limit)
        self.backend.is_stopping.return_value = True
        with self.assertRaises(Cancelled):
            self.runner.run(select=True)
        self.backend.tap.assert_not_called()

    def test_account_change_before_input(self):
        self.backend.recognize.return_value = None
        self.backend.menu_reader.international = False
        self.backend.menu_reader.windows_hd = False
        self.backend.menu_reader.read.side_effect = [Mock(account="first"), Mock(account="other")]
        with patch("runtime.liquefy_runner.recognize", return_value=View("home")), self.assertRaisesRegex(Blocked, "账号"):
            self.runner.run(select=True)
        self.backend.tap.assert_not_called()

    def automatic_frames(self, balance, stock):
        art = (bytes([120]) * 288,)
        source = replace(SELECTION, balance=balance, remaining=(stock,) + (0,)*7, art=art)
        after = replace(selected(1, limit=False), remaining=(stock - 1,) + (0,)*7)
        dialog = View("confirmation", gain=10, balance=balance, projected=balance + 10, counts=(1,), art=art)
        receipt = View("completed", balance=balance + 10)
        empty = replace(source, balance=balance + 10, remaining=after.remaining)
        return [View("plain", row=445)] * 2 + [source] * 2 + [after] * 2 + [dialog] * 3 + [receipt] * 2 + [empty] * 2

    def test_two_verified_batches_with_one_copy_each_and_no_more_after_three(self):
        self.runner.keep_three_normal = True
        frames = [SELECTION] * 2 + self.automatic_frames(100, 5) + self.automatic_frames(110, 4)
        frames.extend([View("plain", row=445)] * 2 + [frames[-1]] * 2)
        with patch.object(self.runner, "_read", side_effect=frames):
            self.runner.run(select=True, automatic=True, max_kinds=1, max_batches=3, max_copies=1)
        self.assertEqual(self.backend.swipe.call_count, 2)
        self.assertEqual(self.backend.tap.call_args_list.count(call(768, 635)), 2)
        self.assertEqual(self.backend.tap.call_args_list.count(call(640, 534)), 2)
        self.assertEqual((self.runner.batches, self.runner.total_copies, self.runner.total_gain), (2, 2, 20))
        self.assertEqual(self.events.call_args.kwargs["state"], "scanned")

    def test_wrong_balance_art_quantity_page_or_changed_last_frame_never_submits(self):
        self.runner.keep_three_normal = True
        for field in [dict(balance=None), dict(projected=109), dict(art=(bytes(288),)),
                      dict(counts=(2,)), dict(more=True), dict(gain=12)]:
            with self.subTest(field=field):
                frames = [SELECTION] * 2 + self.automatic_frames(100, 4)
                frames[8:11] = [replace(frames[8], **field)] * 3
                with patch.object(self.runner, "_read", side_effect=frames), self.assertRaises(Blocked):
                    self.runner.run(select=True, automatic=True)
        frames = [SELECTION] * 2 + self.automatic_frames(100, 4)
        frames[10] = replace(frames[10], art=(bytes(288),))
        with patch.object(self.runner, "_read", side_effect=frames), self.assertRaises(Blocked):
            self.runner.run(select=True, automatic=True)
        self.assertNotIn(call(768, 635), self.backend.tap.call_args_list)

    def test_post_submit_timeout_or_wrong_credit_is_never_retried(self):
        for outcome in (None, View("completed", balance=99), View("completed", balance=None)):
            runner = LiquefyRunner(self.backend, keep_three_normal=True)
            self.backend.reset_mock()
            frames = [SELECTION] * 2 + self.automatic_frames(100, 4)[:9] + [outcome] * 10
            with patch.object(runner, "_read", side_effect=frames), self.assertRaises(Blocked):
                runner.run(select=True, automatic=True, max_batches=2)
            self.assertTrue(runner.pending)
            self.assertEqual(runner.batches, 0)
            self.assertEqual(self.backend.tap.call_args_list.count(call(768, 635)), 1)
            self.assertNotIn(call(640, 534), self.backend.tap.call_args_list)

    def test_unacknowledged_submit_and_last_moment_stop(self):
        for stopped in (True, False):
            runner = LiquefyRunner(self.backend, keep_three_normal=True)
            self.backend.reset_mock()
            self.backend.is_stopping.return_value = False
            def tap(x, y):
                return (x, y) != (768, 635)
            self.backend.tap.side_effect = tap
            frames = iter([SELECTION] * 2 + self.automatic_frames(100, 4))
            def read_next():
                result = next(frames)
                if stopped and result.scene == "confirmation" and read_call.call_count == 11:
                    self.backend.is_stopping.return_value = True
                return result
            with patch.object(runner, "_read", side_effect=read_next) as read_call, self.assertRaises(Cancelled if stopped else Blocked):
                runner.run(select=True, automatic=True)
            self.assertEqual(read_call.call_count, 11)
            self.assertEqual(self.backend.tap.call_args_list.count(call(768, 635)), 0 if stopped else 1)

    def test_receipt_with_stale_selection_prevents_further_batches(self):
        self.runner.keep_three_normal = True
        frames = [SELECTION] * 2 + self.automatic_frames(100, 4)
        frames[-2:] = [replace(frames[-1], balance=100)] * 2
        with patch.object(self.runner, "_read", side_effect=frames), self.assertRaises(Blocked):
            self.runner.run(select=True, automatic=True, max_batches=2)
        self.assertEqual(self.runner.batches, 1)
        self.assertEqual(self.backend.tap.call_args_list.count(call(768, 635)), 1)

    def test_confirmation_matches_reordered_art_and_page_count_before_submit(self):
        self.runner.automatic = True
        picks = [(bytes([n * 30]) * 288, n + 1) for n in range(8)]
        page = View("confirmation", gain=360, balance=100, projected=460, more=True,
                    counts=tuple(range(7, 0, -1)), art=tuple(card for card, _ in picks[6::-1]))
        last = replace(page, counts=(8,), art=(picks[-1][0],), more=False)
        with patch.object(self.runner, "_read", side_effect=[last] * 3 + [View("completed", balance=460)] * 2
                          + [replace(SELECTION, balance=460)] * 2):
            self.runner._submit(page, 100, 360, picks)
        self.assertEqual(self.backend.tap.call_args_list, [call(1156, 268), call(768, 635), call(640, 534)])
        self.assertEqual(self.runner.total_copies, 36)


class PreviewCliTests(unittest.TestCase):
    def args(self, *args):
        with patch.object(sys, "argv", ["run_android.py", *args]), redirect_stderr(StringIO()):
            return parse_args()

    def test_auto_requires_explicit_retention_and_valid_limits(self):
        base = ("--task", "liquefy", "--execute", "--serial", "offline", "--auto-liquefy")
        for extra in [(), ("--keep-three-normal", "--keep-three-total"), ("--select-for-preview", "--keep-three-normal"),
                      ("--keep-three-normal", "--max-batches", "0"), ("--keep-three-total", "--max-batches", "100"),
                      ("--keep-three-normal", "--max-copies", "0"), ("--keep-three-total", "--max-copies", "1000")]:
            with self.assertRaises(SystemExit):
                self.args(*base, *extra)
        for policy in ("--keep-three-normal", "--keep-three-total"):
            args = self.args(*base, policy, "--max-copies", "1", "--max-batches", "2", "--max-kinds", "1")
            entry, _, override = task_entry(args, None, None)
            self.assertEqual(override[entry]["custom_action_param"],
                             dict(automatic=True, max_batches=2, max_copies=1, max_kinds=1,
                                  select_for_preview=False, keep_three_normal=policy == "--keep-three-normal"))

    def test_scanning_is_default_and_preview_requires_explicit_target(self):
        base = ("--task", "liquefy", "--execute")
        args = self.args(*base, "--serial", "device")
        entry, _, override = task_entry(args, None, None)
        self.assertEqual(override[entry]["custom_action_param"], {"select_for_preview": False, "keep_three_normal": False})
        args = self.args(*base, "--platform", "windows", "--hwnd", "5", "--window-pid", "7",
                         "--select-for-preview", "--max-kinds", "8", "--keep-three-normal")
        entry, _, override = task_entry(args, None, None)
        self.assertEqual(override[entry]["custom_action_param"],
                         {"select_for_preview": True, "max_kinds": 8, "keep_three_normal": True})
        self.assertTrue(self.args(*base, "--serial", "device", "--keep-three-normal").keep_three_normal)
        for flags in (base, (*base, "--platform", "windows", "--hwnd", "1"),
                      (*base, "--platform", "steam"), ("--task", "liquefy", "--select-for-preview"),
                      ("--task", "daily", "--execute", "--select-for-preview"),
                      ("--task", "daily", "--execute", "--keep-three-normal"),
                      (*base, "--serial", "device", "--max-kinds", "1"),
                      (*base, "--serial", "device", "--select-for-preview", "--max-kinds", "41"),
                      (*base, "--serial", "device", "--confirm")):
            with self.subTest(flags=flags), self.assertRaises(SystemExit):
                self.args(*flags)

    def test_registered_action_receives_cli_policy_and_stops_after_lease_revocation(self):
        args = self.args("--task", "liquefy", "--serial", "offline", "--execute",
                         "--keep-three-normal", "--select-for-preview", "--max-kinds", "2")
        entry, _, override = task_entry(args, None, None)
        argv = Mock(custom_action_param=json.dumps(override[entry]["custom_action_param"]))
        lease = DeviceLease("offline")
        node = json.loads((ROOT / "assets/resource/pipeline/liquefy.json").read_text(encoding="utf-8"))[entry]
        action = instances(lease=lease)[node["custom_action"]]
        with patch("actions.execute_liquefy.LiquefyRunner") as runner, patch("actions.execute_liquefy.emit_event"):
            self.assertTrue(action.run(Mock(), argv))
            self.assertEqual(runner.call_args.kwargs, {"keep_three_normal": True})
            runner.return_value.run.assert_called_once_with(select=True, automatic=False, max_kinds=2,
                                                             max_batches=1, max_copies=None)
            lease.revoke()
            self.assertFalse(action.run(Mock(), argv))
            runner.assert_called_once()

    def test_unbound_action_and_unknown_parameters_cannot_reach_runner(self):
        with patch("actions.execute_liquefy.LiquefyRunner") as runner, \
                patch("actions.execute_liquefy.logging.getLogger"), patch("actions.execute_liquefy.emit_event"):
            action = ExecuteLiquefy()
            valid = {"select_for_preview": True, "keep_three_normal": True}
            self.assertFalse(action.run(Mock(), Mock(custom_action_param=json.dumps(valid))))
            action.lease = DeviceLease("offline")
            for params in ({"select_for_preview": True}, dict(valid, select_for_preview=1),
                           dict(valid, confirm=True), dict(valid, keep_three_normal="false"), {}):
                self.assertFalse(action.run(Mock(), Mock(custom_action_param=json.dumps(params))))
            action.lease.platform = Platform.STEAM
            self.assertFalse(action.run(Mock(), Mock(custom_action_param=json.dumps(valid))))
            runner.assert_not_called()
