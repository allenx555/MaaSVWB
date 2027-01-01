from __future__ import annotations

from contextlib import closing
import sys
from unittest.mock import Mock, call, patch

import numpy as np
from maa.define import OCRResult, Rect

from test_daily import ROOT, DailyReplayCase, step, word
from daily.observation import Reader
from daily.screen import Word
from daily.session import ACCOUNT_LINK, BLOCKED, READY, RECONNECT, TITLE, Scene, boot_scene
from daily.visual import visual_cues
from routine import Platform
from routine.device import Blocked, Cancelled, Transient
from routine.journal import Journal
from runtime import windows_ready
from runtime.game_display import ensure_game
from runtime.navigation import LiveScreen, Navigator, Replay
import run_android


def title() -> dict:
    return dict(nav_lit=False, expect="continue_session", point=(639, 643),
                ocr=[word(110, 38, "菜单"), word(110, 99, "用户中心"),
                     word(109, 157, "平台选择"), word(639, 643, "点击开始游戏")])


def reconnect():
    return [word(640, 150, "提示"), word(640, 310, "网络连接中断，请重新连接。"),
            word(640, 524, "重新连接")]


def legacy_popup(expect=None, *, button="稍后检测") -> dict:
    return step("home", expect, [
        word(640, 210, "是否检测怀旧服进度?"),
        word(640, 310, "检测后，可以依据怀旧服进度和收藏内容获得奖励。"),
        word(640, 350, "请问您是否希望立即检测?"),
        word(520, 485, button), word(760, 485, "立即检测"),
    ], lit=False)


def beginner_popup(expect=None, *, button="好的") -> dict:
    return step("home", expect, [
        word(640, 300, "完成这些新手任务可以获得奖励，"),
        word(640, 340, "最终还可获得卡牌预组，"),
        word(640, 380, "不要忘了哦~"),
        word(640, 520, button),
    ], lit=False)


def special_login_popup() -> dict:
    return step("home", "close_special_login", [
        word(642, 199, "特別登录奖励", 0.949), word(639, 236, "开放期限：2027/01/16 23:59 为止"),
        word(273, 402, "获得！"), word(402, 513, "第4天"), word(522, 513, "第5天"),
        word(642, 513, "第6天"), word(639, 570, "关闭"),
    ], lit=False)


def windows_calendar_rows() -> list:
    # Full-frame OCR dropped 已 on two icons and read part of another as letters.
    return [
        word(642, 199, "特别登录奖励"), word(638, 236, "开放期限：2027/01/16 23:59 为止"),
        word(677, 282, "额外"), word(543, 310, "领取"), word(679, 335, "礼物"),
        word(628, 445, "es", .457), word(770, 451, "领取"),
        word(522, 512, "第5天"), word(643, 512, "第6天"), word(765, 512, "第7天"),
        word(884, 512, "第8天"), word(638, 568, "关闭"),
    ]


def beginner_preview() -> dict:
    return dict(step("home", "close_beginner_preview", [
        word(639, 71, "新手任务"), word(632, 165, "完成任务，获得虹卡吧！"),
        word(639, 529, "完成所有任务可获得1套卡牌套装和价值5包卡包的奖励！"),
        word(637, 634, "新手任务"), word(1174, 71, "X", 0.875),
    ], lit=False), point=(1174, 71))


def promotion_image() -> np.ndarray:
    image = np.zeros((720, 1280, 3), dtype=np.uint8)
    for dy in range(-10, 11):
        for x in (1175 - dy, 1175 + dy):
            image[72 + dy, x-2:x+3] = (165, 218, 240)
    image[127:129, 100:1180] = image[564:566, 100:1180] = (110, 135, 144)
    image[617:654, 526:752] = (195, 145, 20)
    return image


def promotion_rows(name="限定卡背套装", link="装饰商店"):
    return [word(638, 71, name), word(1174, 71, "X", .817), word(640, 165, "限时登场！"),
            word(640, 532, "敬请期待！"), word(638, 634, link, .97)]


class SessionTests(DailyReplayCase):
    def test_promotion_handoff_and_dismissal_use_the_visual_cross_only(self):
        image = promotion_image()
        first = promotion_rows()
        second = promotion_rows("共玩影之诗庆典", "共玩影之诗庆典")
        del second[1]  # OCR missed the icon, but both strokes are visible.
        frames = []
        for rows in (first, second):
            words = [Word.from_ocr(*row) for row in rows]
            for platform in (Platform.WINDOWS, Platform.STEAM, Platform.EPIC):
                reader = Reader(ROOT / "assets/resource/layouts/daily.json", platform=platform)
                scene = windows_ready.classify(words, image, reader)
                self.assertEqual((scene.name, scene.page, scene.button), (READY, "promotion", None))
            frames.append(dict(ocr=rows, nav_lit=False, cues=visual_cues(image, self.reader, words),
                               expect="close_promotion", point=(1174, 72)))
        a, b = frames
        self.assertFalse(Replay(self.reader, [a]).read().agrees_with(Replay(self.reader, [b]).read()))
        full = [word(x, 325, "完成") for x in (471, 779, 1088)]
        _, io = self.play("scan_missions", [title(), a, b, step("home", "missions"),
                                            step("missions", "home", full), step("home")], auto_start=True)
        self.assertEqual(io.actions, ["continue_session", "close_promotion", "close_promotion", "missions", "home"])
        _, io = self.play("login_rewards", [a, a], code=3)
        self.assertEqual(io.actions, ["close_promotion"])
        other = [dict(a, ocr=promotion_rows(name)) for name in ("春日活动", "周末活动")]
        _, io = self.play("login_rewards", [a, b, *other], code=3)
        self.assertEqual(io.actions, ["close_promotion"] * 3)

    def test_promotion_requires_intact_cross_banner_and_single_button(self):
        rows = promotion_rows()
        words = [Word.from_ocr(*row) for row in rows]
        for part in ("cross", "one_stroke", "top", "bottom", "button", "second_button", "navigation"):
            with self.subTest(part=part):
                image = promotion_image()
                if part in ("cross", "one_stroke"):
                    image[46:98, 1148:1200] = 0
                    if part == "one_stroke":
                        for dy in range(-10, 11):
                            image[72 + dy, 1171+dy:1179+dy] = 255
                elif part == "top":
                    image[127:129] = 0
                elif part == "bottom":
                    image[564:566] = 0
                elif part == "button":
                    image[617:654] = 0
                elif part == "second_button":
                    image[617:654, 250:460] = (195, 145, 20)
                else:
                    image[665:690, 590:690] = 255
                self.assertNotEqual(windows_ready.classify(words, image, self.reader).name, READY)

    def test_promotion_does_not_mask_other_dialogs_or_ambiguous_controls(self):
        rows = promotion_rows()
        samples = [rows[1:], rows[:-1], rows + [word(1175, 72, "×")], rows + [word(440, 636, "详情")],
                   rows[:-1] + [word(760, 634, "前往活动")], rows[:-1] + [word(638, 634, "确定")]]
        for text in ("确认购买", "消耗钻石", "退出", "取消", "是否领取奖励", "安全验证", "用户协议", "发生错误"):
            samples.append(rows + [word(640, 315, text)])
        for sample in samples:
            with self.subTest(sample=sample):
                popup = dict(ocr=sample, nav_lit=False, cues=["promotion"])
                self.assertIsNone(Replay(self.reader, [popup]).read().button)

    def test_known_promotion_captions_cannot_exempt_other_prompts(self):
        for title, link, text, x, y in (
            ("欧丝正在发放新年红包", "影之诗乐园", "去影之诗乐园领取新年红包吧！", 640, 463),
            ("赠送牌组庆典", "庆典一览", "举办期间：第12弹维护前", 1061, 539),
        ):
            rows = promotion_rows(title, link)
            caption = word(x, y, text)
            popup = dict(nav_lit=False, cues=["promotion"], ocr=rows + [caption],
                         expect="close_promotion", point=(1174, 72))
            _, io = self.play("login_rewards", [popup, step("home")], code=2)
            self.assertEqual(io.actions, ["close_promotion"])
            for extra in ("领取", "是否领取奖励", "维护", "系统维护中", "购买", "确认"):
                blocked = dict(popup, ocr=rows + [caption, word(640, 370, extra)])
                self.assertEqual(Replay(self.reader, [blocked]).read().page, "blocked")
            for other in (promotion_rows("其他活动", link) + [caption], promotion_rows(title, "详情") + [caption],
                          rows + [word(640, 370, text)], rows + [caption, caption], rows + [word(x, y, text, .7)]):
                self.assertEqual(Replay(self.reader, [dict(popup, ocr=other)]).read().page, "blocked")

    def test_beginner_preview_after_login_uses_only_the_header_close(self):
        preview = beginner_preview()
        _, io = self.play("login_rewards", [special_login_popup(), preview, step("home")], code=2)
        self.assertEqual(io.actions, ["close_special_login", "close_beginner_preview"])
        words = preview["ocr"]
        for sample in (words[:-1], words[:-1] + [word(1174, 71, "X", 0.8)],
                       words[:-1] + [word(637, 634, "X")], words + [word(1173, 69, "×")],
                       words + [word(640, 340, "是否确认领取")], words[:-3] + words[-2:]):
            with self.subTest(sample=sample):
                self.assertIsNone(Replay(self.reader, [dict(preview, ocr=sample)]).read().button)

    def test_special_login_calendar_is_dismissed_once_without_confirming_daily_rewards(self):
        popup = special_login_popup()
        _, io = self.play("login_rewards", [popup, step("home")], code=2)
        self.assertEqual(io.actions, ["close_special_login"])
        self.assertIn(io.actions[0], LiveScreen.VERIFIED_ACTIONS)
        _, io = self.play("login_rewards", [popup, popup], code=3)
        self.assertEqual(io.actions, ["close_special_login"])

    def test_special_login_calendar_requires_a_unique_safe_close(self):
        popup = special_login_popup()
        words = popup["ocr"]
        for sample in (words[:-1], words[:-1] + [word(639, 570, "领取")],
                       words[:-1] + [word(639, 570, "关闭", 0.8)],
                       words[:-1] + [word(840, 570, "关闭")], words + [word(490, 570, "关闭")],
                       words + [word(805, 570, "前往")], words + [word(640, 350, "消耗钻石")],
                       words[:-5] + words[-1:], [w for w in words if "期限" not in w[2]]):
            with self.subTest(sample=sample):
                self.assertIsNone(Replay(self.reader, [dict(popup, ocr=sample)]).read().button)
        self.assertIsNone(Replay(self.reader, [dict(popup, nav_lit=True)]).read().button)

    def test_steam_special_login_stamp_is_not_a_claim_control(self):
        reader = Reader(ROOT / "assets/resource/layouts/daily.json", platform=Platform.STEAM)
        popup = special_login_popup()
        stamp = word(532, 310, "已领取", 0.99)
        stamped = dict(popup, ocr=popup["ocr"] + [stamp])
        screen = Replay(reader, [stamped]).read()
        self.assertEqual((screen.page, screen.button), ("special_login", (639, 570)))
        self.assertIsNone(Replay(self.reader, [stamped]).read().button)
        for added in ([word(532, 310, "领取")], [word(532, 310, "已领取", 0.8)],
                      [word(532, 531, "已领取")], [word(532, 310, "已领取，继续领取")],
                      [stamp, word(550, 320, "领"), word(585, 320, "取")],
                      [stamp, word(700, 336, "确认购买")]):
            with self.subTest(added=added):
                sample = dict(popup, ocr=popup["ocr"] + added)
                self.assertIsNone(Replay(reader, [sample]).read().button)

    def test_hd_startup_excludes_id_from_full_frame_ocr(self):
        image = np.full((720, 1280, 3), 255, dtype=np.uint8)
        controller = Mock()
        controller.post_screencap.return_value.wait.return_value.get.return_value = image
        window = Mock(platform=Platform.WINDOWS)
        words = [Word.from_ocr(*row) for row in step("home")["ocr"]]
        observe = windows_ready.scene_reader(ROOT, window, controller, tasker=Mock())
        with (patch("runtime.windows_ready.hd.check_window"), patch("runtime.windows_ready.windows_hdr.require_sdr"),
              patch("runtime.windows_ready.hd.login_window", return_value=False),
              patch("runtime.windows_ready.hd.valid_frame", return_value=True),
              patch("runtime.windows_ready.words_on_screen", return_value=words) as recognize):
            scene = observe()
        self.assertEqual(scene, Scene(READY, page="home"))
        recognize.assert_called_once()
        self.assertFalse(recognize.call_args.args[1][:10, 1192:].any())
        self.assertTrue((image == 255).all())

    def test_windows_special_login_rechecks_stamps_on_the_same_frame(self):
        reader = Reader(ROOT / "assets/resource/layouts/daily.json", platform=Platform.WINDOWS)
        image = np.zeros((720, 1280, 3), dtype=np.uint8)
        rows = windows_calendar_rows()
        stamps = {(500, 298, 66, 24), (618, 442, 50, 19), (740, 442, 50, 19)}
        backend = Mock()
        backend.capture_frame.return_value = image

        def recognize(node, override=None, *, frame):
            if not override:
                np.testing.assert_array_equal(frame, image)
                return Mock(all_results=[OCRResult(*row) for row in rows])
            self.assertIs(frame, image)
            self.assertTrue(override[node]["only_rec"])
            roi = tuple(override[node]["roi"])
            self.assertIn(roi, stamps)
            return Mock(hit=True, all_results=[OCRResult(Rect(*roi), .96, "已领取")])

        backend.recognize.side_effect = recognize
        result = LiveScreen(backend, reader).read()
        self.assertEqual((result.page, result.button), ("special_login", (638, 568)))
        backend.capture_frame.assert_called_once()
        backend.tap.assert_not_called()
        words = [Word.from_ocr(*row) for row in rows]
        read_line = Mock(return_value=[Word("已领取", .96, (0, 0))])
        scene = windows_ready.classify(words, image, reader, read_line=read_line)
        self.assertEqual((scene.name, scene.page), (READY, "special_login"))
        self.assertCountEqual([c.args[0] for c in read_line.call_args_list], stamps)

    def test_windows_special_login_rejects_unverified_stamps_and_other_controls(self):
        reader = Reader(ROOT / "assets/resource/layouts/daily.json", platform=Platform.WINDOWS)
        words = [Word.from_ocr(*row) for row in windows_calendar_rows()]
        stamp = Word("已领取", .96, (0, 0))
        self.assertEqual(reader.read(words, 1, 0, False).page, "blocked")
        for extra in (word(640, 350, "领取"), word(800, 570, "领取"), word(640, 350, "消耗钻石"),
                      word(640, 350, "安全验证"), word(640, 350, "确认购买"), word(628, 445, "取消"),
                      word(770, 451, "立即领取"), word(490, 570, "关闭")):
            with self.subTest(extra=extra):
                page = reader.read([*words, Word.from_ocr(*extra)], 1, 0, False, read_line=lambda _: [stamp])
                self.assertEqual((page.page, page.button), ("blocked", None))
        for failed in ([], [stamp, stamp], [Word("领取", .99, (0, 0))], [Word("已领取", .94, (0, 0))]):
            for left in (500, 618, 740):
                with self.subTest(failed=failed, left=left):
                    page = reader.read(words, 1, 0, False, read_line=lambda roi: failed if roi[0] == left else [stamp])
                    self.assertEqual((page.page, page.button), ("blocked", None))
                    self.assertIn("特别登录奖励", page.status)

    def test_exit_confirmation_never_uses_beginner_text_behind_it(self):
        dialog = [word(640, 159, "确认"), word(640, 342, "是否退出对战？"),
                  word(485, 526, "取消"), word(780, 526, "确定")]
        background = [word(146, 100, "完成这些新手任务"), word(138, 150, "可以获得奖励"),
                      word(130, 200, "卡牌预组")]
        for words in (dialog, background + dialog, beginner_popup()["ocr"] + dialog):
            with self.subTest(labels=len(words)):
                # Replay repeats this frame until tapped. Accept the unsafe tap so it cannot
                # masquerade as a successful block due to an unexpected replay action.
                frame = dict(ocr=words, nav_lit=False, expect="close_beginner_mission", point=(780, 526))
                _, io = self.play("scan_missions", [frame], code=3)
                self.assertEqual(io.actions, [])

    def test_safe_legacy_and_beginner_popups_are_dismissed_before_navigation(self):
        legacy = legacy_popup("defer_legacy_progress")
        beginner = beginner_popup("close_beginner_mission", button="下一页")
        full = [word(x, 325, "完成") for x in (471, 779, 1088)]
        _, io = self.play("scan_missions", [legacy, beginner, step("home", "missions"),
                                            step("missions", "home", full), step("home")])
        self.assertEqual(io.actions, ["defer_legacy_progress", "close_beginner_mission", "missions", "home"])
        self.assertTrue(all(action in LiveScreen.VERIFIED_ACTIONS for action in io.actions))

    def test_risky_or_ambiguous_popup_buttons_are_never_tapped(self):
        reader = self.reader
        legacy = legacy_popup("defer_legacy_progress")
        words = [Word.from_ocr(*entry) for entry in legacy["ocr"]]
        self.assertEqual(reader.read(words, 1, 0, False).page, "legacy_progress")
        for button in ("立即检测", "确认进度"):
            with self.subTest(button=button):
                bad = legacy_popup(button=button)
                parsed = reader.read([Word.from_ocr(*entry) for entry in bad["ocr"]], 1, 0, False)
                self.assertEqual(parsed.page, "blocked")
        both = legacy["ocr"] + [word(750, 485, "稍后再说")]
        self.assertEqual(reader.read([Word.from_ocr(*entry) for entry in both], 1, 0, False).page, "blocked")
        for action in ("前往", "立即检测"):
            bad = beginner_popup(button=action)
            self.assertEqual(reader.read([Word.from_ocr(*entry) for entry in bad["ocr"]], 1, 0, False).page,
                             "blocked")

    def test_reopened_safe_popup_is_not_clicked_again(self):
        popup = legacy_popup("defer_legacy_progress")
        _, io = self.play("scan_missions", [popup, legacy_popup()], code=3)
        self.assertEqual(io.actions, ["defer_legacy_progress"])

    def test_safe_popup_is_a_session_control_before_the_home_page(self):
        popup = dict(ocr=[
            word(640, 210, "是否检测怀旧服进度?"),
            word(640, 310, "检测后，可以依据怀旧服进度和收藏内容获得奖励。"),
            word(520, 485, "稍后检测"), word(760, 485, "立即检测"),
        ], nav_lit=False, expect="defer_legacy_progress")
        full = [word(x, 325, "完成") for x in (471, 779, 1088)]
        _, io = self.play("scan_missions", [popup, step("home", "missions"),
                                            step("missions", "home", full), step("home")])
        self.assertEqual(io.actions, ["defer_legacy_progress", "missions", "home"])

    def test_windows_startup_hands_safe_popups_to_daily_recovery(self):
        image = np.zeros((720, 1280, 3), dtype=np.uint8)
        for page, frame in (("special_login", special_login_popup()), ("beginner_preview", beginner_preview()),
                            ("legacy_progress", legacy_popup()),
                            ("beginner_mission", beginner_popup())):
            with self.subTest(page=page):
                scene = windows_ready.classify([Word.from_ocr(*entry) for entry in frame["ocr"]], image, self.reader)
                self.assertEqual((scene.name, scene.page), (windows_ready.READY, page))

    def test_steam_park_setup_is_handed_off_without_a_dismiss_button(self):
        reader = Reader(ROOT / "assets/resource/layouts/daily.json", platform=Platform.STEAM)
        image = np.zeros((720, 1280, 3), dtype=np.uint8)
        words = [Word.from_ocr(*w) for w in (word(639, 56, "影之诗乐园"),
                 word(480, 548, "在【广场】中可以操作虚拟形象"), word(639, 659, "下一页"))]
        scene = windows_ready.classify(words, image, reader)
        self.assertEqual((scene.name, scene.page, scene.button), (READY, "park_setup", None))

    @patch("runtime.windows_ready.pause")
    def test_windows_hands_old_pack_result_to_daily_for_manual_review_without_clicking(self, _pause):
        image = np.zeros((720, 1280, 3), dtype=np.uint8)
        frame = step("pack_result", lit=False)
        words = [Word.from_ocr(*entry) for entry in frame["ocr"]]
        for platform in (Platform.WINDOWS, Platform.STEAM, Platform.EPIC):
            with self.subTest(platform=platform):
                self.use_store(platform)
                scene = windows_ready.classify(words, image, self.reader)
                self.assertEqual((scene.name, scene.page), (READY, "pack_result"))
                tap = Mock()
                self.assertFalse(windows_ready.wait_for_daily(Mock(side_effect=[scene, scene]), tap,
                                                              lambda: False, Mock(), False))
                tap.assert_not_called()
                run, io = self.play("daily_free_pack", [frame], code=3)
                self.assertIn("手动核对结果", run.reason)
                self.assertEqual(io.actions, [])
                self.assertEqual(windows_ready.classify(words[:-1], image, self.reader).name, windows_ready.UNKNOWN)

    def test_windows_pack_handoff_requires_isolated_hint_and_complete_skip_icon(self):
        reader = Reader(ROOT / "assets/resource/layouts/daily.json", platform=Platform.STEAM)
        image = np.zeros((720, 1280, 3), dtype=np.uint8)
        x, y, w, h = reader.regions["pack_skip_icon"]
        icon = image[y:y+h, x:x+w]
        prompt = Word.from_ocr(*word(639, 652, "点击"))
        for dx in (3, 22):
            for row in range(5, 28):
                icon[row, dx:dx + 15 - abs(row - 16)] = 255
        self.assertNotEqual(windows_ready.classify([prompt], image, reader).name, READY)
        icon[4:28, 40:44] = 255
        scene = windows_ready.classify([prompt], image, reader)
        self.assertEqual((scene.name, scene.page), (READY, "pack_animation"))
        for extra in ("购买", "确认", "领取", "其他内容"):
            words = [prompt, Word.from_ocr(*word(640, 315, extra))]
            self.assertNotEqual(windows_ready.classify(words, image, reader).name, READY)

    @patch("runtime.windows_ready.pause")
    def test_windows_startup_defers_steam_account_link_once_before_title(self, _pause):
        link = Scene(ACCOUNT_LINK, (509, 556), page="稍后设置")
        title = Scene(TITLE, (641, 647))
        ready = Scene(READY, page="home")
        tap = Mock(return_value=True)
        observe = Mock(side_effect=[link, link, title, title, ready, ready])
        self.assertFalse(windows_ready.wait_for_daily(observe, tap, lambda: False, Mock(), False))
        self.assertEqual(tap.call_args_list, [call((509, 556)), call((641, 647))])
        tap.reset_mock()
        observe = Mock(side_effect=[link, link, link, link])
        self.assertRaises(Blocked, windows_ready.wait_for_daily, observe, tap, lambda: False, Mock(), False)
        self.assertEqual(tap.call_args_list, [call((509, 556))])

    def test_launch_is_restricted_to_one_device_and_client(self):
        other = b" mResumedActivity: ActivityRecord{u0 other.app/Main}"
        game = b" topResumedActivity=ActivityRecord{u0 com.netease.yzs/Main}"
        device = Mock(adb_path="adb", address="selected")
        component = "com.netease.yzs/com.netease.ntunisdk.external.protocol.ProtocolLauncher"
        resolved = ("priority=0 preferredOrder=0\n" + component + "\n").encode()
        with patch("runtime.game_display.subprocess.check_output", side_effect=[other, resolved, b"Starting", game, game]) as adb, \
                patch("runtime.game_display.time.sleep"):
            self.assertTrue(ensure_game(device, lambda: False))
            self.assertFalse(ensure_game(device, lambda: False))
            commands = [call.args[0] for call in adb.call_args_list]
            self.assertTrue(all(command[:3] == ["adb", "-s", "selected"] for command in commands))
            self.assertEqual([c[-2:] for c in commands if "resolve-activity" in c], [["-p", "com.netease.yzs"]])
            self.assertEqual([c[-2:] for c in commands if "start" in c], [["-n", component]])
        for invalid in (b"other.app/.Main", resolved * 2, b"No activity found", b"com.netease.yzs/.Main; id"):
            with patch("runtime.game_display._adb", side_effect=[other, invalid]) as adb:
                self.assertRaises(Blocked, ensure_game, device, lambda: False)
                self.assertEqual(adb.call_count, 2)
        with patch("runtime.game_display._adb", return_value=b"unrecognized") as adb:
            self.assertRaises(Cancelled, ensure_game, device, lambda: True)
            self.assertRaises(Blocked, ensure_game, device, lambda: False)
            adb.assert_called_once()

    def test_explicit_start_reuses_session_then_checks_login_receipt(self):
        receipt = step("login", "close_login", [word(620, 306, "今日已领取"), word(640, 552, "关闭")], lit=False)
        _, io = self.play("login_rewards", [title(), step("notice", "close_notice", lit=False), receipt,
                                            step("home")], auto_start=True)
        self.assertEqual(io.actions, ["continue_session", "close_notice", "close_login"])
        self.assertTrue(all(action in LiveScreen.VERIFIED_ACTIONS for action in io.actions))
        self.assertRaises(ValueError, self.catalog.queue, {"tasks": ["login_rewards"], "auto_start": 1})
        self.assertFalse(self.catalog.resolve("quick").auto_start)
        _, io = self.play("login_rewards", [title()], code=3)
        self.assertFalse(io.actions)
        _, io = self.play("login_rewards", [title(), title()], auto_start=True, code=3)
        self.assertEqual(io.actions, ["continue_session"])

    def test_android_title_requires_the_scan_row_and_waits_during_loading(self):
        menu = word(109, 38, "菜单")
        scan = word(108, 99, "扫一扫")
        user = word(110, 158, "用户中心")
        platform = word(109, 218, "平台选择")
        start = word(640, 644, "点击开始游戏")
        labels = [menu, scan, user, platform, start]
        frame = dict(title(), ocr=labels, point=(640, 644))
        _, io = self.play("login_rewards", [frame, step("home")], auto_start=True, code=2)
        self.assertEqual(io.actions, ["continue_session"])
        for sample in (
            labels[:-1], labels + [start], labels + [scan], [menu, user, platform, start],
            [menu, word(108, 99, "扫一扫", 0.8), user, platform, start],
            [menu, word(198, 99, "扫一扫"), user, platform, start],
            [menu, scan, user, word(109, 260, "平台选择"), start],
            title()["ocr"] + [scan], labels + [word(640, 300, "扫码登录")],
            labels + [word(640, 300, "确认购买")],
        ):
            with self.subTest(sample=sample):
                self.assertIsNone(Replay(self.reader, [dict(frame, ocr=sample)]).read().button)
        loading = dict(frame, ocr=labels + [word(639, 376, "正在加载")])
        self.assertEqual(Replay(self.reader, [loading]).read().page, "unknown")

    def test_reconnect_requires_a_confirmed_session_and_does_not_replay_navigation(self):
        dialog = step("home", "reconnect", reconnect(), lit=False)
        full = [word(x, 325, "完成") for x in (471, 779, 1088)]
        _, io = self.play("scan_missions", [step("home", "missions"), dialog, step("missions", "home", full),
                                           step("home")])
        self.assertEqual(io.actions, ["missions", "reconnect", "home"])
        _, io = self.play("scan_missions", [dialog], code=3)
        self.assertEqual(io.actions, [])
        _, io = self.play("scan_missions", [step("home", "missions"), *([dialog] * 3)], code=3)
        self.assertEqual(io.actions, ["missions", "reconnect", "reconnect"])

    def test_sensitive_or_ambiguous_dialogs_are_never_tapped(self):
        for text in ["扫码登录", "用户协议", "验证码", "切换账号", "确认购买", "维护中", "领取", "取消", "重试"]:
            with self.subTest(text=text):
                dialog = step("home", extra=reconnect() + [word(410, 540, text)], lit=False)
                _, io = self.play("scan_missions", [dialog], code=3, auto_start=True)
                self.assertFalse(io.actions)
        for text in ["同意", "登录失效", "支付", "教程"]:
            frame = title()
            frame["ocr"].append(word(600, 330, text))
            _, io = self.play("scan_missions", [frame], code=3, auto_start=True)
            self.assertFalse(io.actions)
        for label, score in [("好的", 1), ("重新连接", 0.7)]:
            words = reconnect()[:2] + [word(640, 530, label, score)]
            self.assertEqual(boot_scene([Word.from_ocr(*w) for w in words]), windows_ready.Scene(BLOCKED))

    def test_capture_loss_invalidates_old_frames(self):
        plan = self.catalog.resolve("scan")
        io = Replay(self.reader, [step("home")])
        read = io.read
        io.read = Mock(side_effect=[read(), Transient(), read(), read()])
        with closing(Journal(self.folder, plan, "test")) as journal:
            nav = Navigator(io, self.reader, journal, plan, lambda: False)
            self.assertEqual(nav.observe().frame, 3)
            self.assertEqual(io.read.call_count, 4)
            self.assertEqual(io.actions, [])

    @patch("runtime.windows_ready.pause")
    def test_windows_startup_also_reconnects_with_a_limit(self, _pause):
        scene = boot_scene([Word.from_ocr(*w) for w in reconnect()])
        self.assertTrue(scene and scene.name == RECONNECT)
        tap = Mock()
        self.assertRaises(Blocked, windows_ready.wait_for_daily, Mock(return_value=scene), tap,
                          lambda: False, Mock(), False)
        self.assertEqual(tap.call_count, 2)

    def test_auto_start_must_never_leak_into_a_probe_or_another_plan(self):
        for options in ([], ["--execute", "--schedule", "id"], ["--execute", "--preset", "scan"],
                        ["--platform", "windows", "--execute"]):
            with patch.object(sys, "argv", ["runner", "--task", "daily", "--auto-start", *options]), \
                    patch("sys.stderr"):
                self.assertRaises(SystemExit, run_android.parse_args)
