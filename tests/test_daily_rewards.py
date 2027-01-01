"""Only explicitly free, uniquely attributable direct claims are eligible."""
from pathlib import Path
import sys
from unittest.mock import Mock

import numpy as np
from maa.define import OCRResult, Rect

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_daily as daily
from daily.screen import Word
from test_daily import lobby, step, word
from test_park_activities import board, page


def gifts(expect: str | None = "leave_rewards", *rows):
    return page(expect, (120, 50, "礼物"), (173, 99, "礼物"), (440, 99, "领取记录"),
                (316, 165, "超过期限的礼物将被自动删除。一次最多可以领取100份礼物。"),
                (1153, 162, "一键领取"), *rows, lit=True)


def free(expect="leave_rewards", *rows, cues=()):
    return page(expect, (161, 50, "对战通行证"), (432, 130, "第19赛季"),
                (881, 582, "对战通行证任务"), *rows, lit=True, cues=cues)


def receipt(expect, source="来自礼物箱"):
    return page(expect, (638, 118, "获得奖励"), (635, 210, source), (639, 542, "关闭"))


class Rewards(daily.DailyReplayCase):
    def test_hd_home_rechecks_split_shop_and_weak_pass_banner_before_offering_entry(self):
        reader = daily.Reader(daily.ROOT / "assets/resource/layouts/daily.json", platform=daily.Platform.WINDOWS)
        base = [Word("收藏等级", 1, (143, 74)), Word("主界面", 1, (639, 680)),
                Word("单人模式", 1, (270, 680))]
        shop = Word("商店", 1, (886, 680))
        parts = [Word("店", 1, (895, 681)), Word("商", .97, (876, 681))]
        banner = Word("对战通行证第19赛季", .9485, (179, 214))
        clear = Word(banner.text, .99, banner.center)

        def observe(labels, shop_hits, banner_hits):
            def line(roi):
                if roi == reader.regions["nav_shop_label"]:
                    return shop_hits
                self.assertEqual(roi, (84, 200, 190, 30))
                return banner_hits

            return reader.read([*base, banner, *labels], 1, 0, True, read_line=line)

        for labels in (parts, parts[:1], [shop]):
            page = observe(labels, [shop], [clear])
            self.assertEqual((page.page, page.options), ("home", (("free_pass", (179, 214)),)))
        for hits in ([], [banner], [clear, clear], [Word("对战通行证第18赛季", 1, banner.center)]):
            self.assertEqual(observe(parts, [shop], hits).options, ())
        for labels in ([shop, clear], [*parts, Word("购买", 1, (886, 680))], [*parts, base[1]]):
            self.assertEqual(observe(labels, [shop], [clear]).options, ())
        for hits in ([], [shop, shop], [Word("商店", .94, shop.center)]):
            self.assertEqual(observe(parts, hits, [clear]).page, "unknown")

    def test_season_announcement_requires_matching_season_and_only_closes(self):
        offer = [(627, 87, "对战通行证第19赛季开启！"), (589, 127, "第19赛季购买高级通行证获得限定奖励"),
                 (1134, 135, "购买等级"), (277, 588, "卡牌风格"), (639, 588, "主战者皮肤"),
                 (997, 551, "升级奖励"), (639, 647, "关闭")]
        notice = page("close_pass_notice", *offer)
        _, io = self.play("free_pass", [notice, free("leave_rewards", (651, 322, "免费奖励已全部领取")),
                                       step("home")])
        self.assertEqual(io.actions, ["close_pass_notice", "leave_rewards"])
        for rows in (offer[:-1], offer + [(450, 640, "取消")], offer + [(460, 641, "关闭")],
                     offer + [(605, 480, "消耗钻石")], [(627, 87, "对战通行证第20赛季开启！")] + offer[1:]):
            _, io = self.play("free_pass", [page(None, *rows)], code=3)
            self.assertEqual(io.actions, [])

    def test_pass_intro_only_dismisses_a_complete_single_button_explanation(self):
        explanation = [(639, 70, "对战通行证"), (634, 354, "提升对战通行证等级"),
                       (524, 513, "【对战通行证】是根据通行证等级获得相应奖励的功能。"),
                       (476, 543, "通过在线对战收集点数，提升等级获得奖励吧！")]
        ok = (638, 634, "好的")
        intro = page("close_pass_intro", *explanation, ok)
        run, io = self.play("free_pass", [step("home", "open_free_pass"), intro,
                                         free("leave_rewards", (651, 322, "免费奖励已全部领取")), step("home")])
        self.assertEqual(io.actions, ["open_free_pass", "close_pass_intro", "leave_rewards"])
        self.assertEqual(run.results["free_pass"].reason, "reward_empty")
        for noisy in ((648, 634, "好的：", .84), (637, 634, ".好的", .86)):
            frame = page(None, *explanation, noisy)
            observed = daily.Replay(self.reader, [frame]).read()
            self.assertEqual((observed.page, observed.button), ("unknown", None))
        for rows in (explanation[:-1] + [ok], [*explanation, ok, (420, 635, "取消")],
                     [*explanation, ok, (520, 430, "购买等级")], [*explanation, (835, 634, "好的")]):
            _, io = self.play("free_pass", [page(None, *rows)], code=3)
            self.assertEqual(io.actions, [])

    def test_empty_gifts_and_disabled_pass_with_truncated_claim_ocr(self):
        _, io = self.play("gift_box,free_pass", [
            dict(step("home", "open_gift_box"), cues=["gift_icon"], point=[1214, 198]),
            gifts("leave_rewards", (635, 407, "已经领取所有礼物。")),
            step("home", "open_free_pass"),
            free("leave_rewards", (424, 316, "一般"), (424, 334, "通行证"),
                 (425, 487, "高级"), (425, 504, "通行证"), (1175, 291, "领取"),
                 (1130, 150, "购买等级"), (1130, 580, "一键领取"), cues=["pass_disabled"]),
            step("home")])
        self.assertEqual(io.actions, ["open_gift_box", "leave_rewards", "open_free_pass", "leave_rewards"])

    def test_disabled_pass_rechecks_the_same_season_before_returning_home(self):
        image = np.full((720, 1280, 3), 60, dtype=np.uint8)
        image[660:690, 590:690] = 255
        rows = [word(161, 50, "对战通行证"), word(881, 582, "对战通行证任务"),
                word(424, 316, "一般"), word(424, 334, "通行证"),
                word(425, 487, "高级"), word(425, 504, "通行证"), word(1130, 580, "键领取"),
                word(640, 681, "主界面"), word(270, 680, "单人模式"), word(887, 680, "商店")]
        backend = Mock()
        live = daily.LiveScreen(backend, self.reader)

        def recognize(node, override=None, *, frame):
            self.assertIs(frame, image)
            if not override:
                return Mock(all_results=[OCRResult(*row) for row in full])
            self.assertTrue(override[node]["only_rec"])
            roi = tuple(override[node]["roi"])
            if roi == self.reader.regions["account_badge"]:
                return Mock(all_results=[OCRResult(*badge)])
            self.assertEqual(roi, (385, 111, 104, 38))
            return Mock(all_results=[OCRResult(Rect(*roi), .9851, "第19赛季")])

        badge = word(100, 708, "ID 000000000001")
        backend.recognize.side_effect = recognize
        for score, account in ((.9327, [badge]), (.9355, [])):
            with self.subTest(score=score):
                full = [*rows, *account, word(436, 130, "第19赛季", score)]
                screen = live.read_frame(image, 0)
                self.assertTrue(screen.account)
                self.assertEqual((screen.page, screen.status, screen.button), ("free_pass", "empty", None))
                self.assertEqual(dict(screen.options), {"back": (640, 681)})
        backend.tap.assert_not_called()

    def test_uncertain_pass_season_cannot_authorize_a_claim_or_a_menu_exit(self):
        rows = [Word("对战通行证", 1, (161, 50)), Word("对战通行证任务", 1, (881, 582)),
                Word("一般", 1, (424, 316)), Word("通行证", 1, (424, 334)),
                Word("高级", 1, (425, 487)), Word("通行证", 1, (425, 504))]
        season = Word("第19赛季", .9327, (436, 130))
        clean = Word("第19赛季", .99, season.center)

        def observe(words, result, *, disabled=True):
            cues = frozenset({"pass_disabled"}) if disabled else frozenset()
            return self.reader.read(words, 1, 0, True, cues=cues, read_line=lambda roi: result)

        for result in ([], [season], [Word("第18赛季", .99, season.center)], [clean, clean]):
            with self.subTest(result=result):
                screen = observe([*rows, season], result)
                self.assertEqual((screen.page, screen.status, screen.button), ("unknown", "loading", None))
        for words in (rows, [*rows, season, season], [*rows[:-1], season],
                      [*rows, Word("第19赛季", .89, season.center)], [*rows, Word("第19赛季", .93, (680, 130))]):
            with self.subTest(words=words):
                self.assertEqual(observe(words, [clean]).status, "loading")
        conflict = observe([*rows, season, Word("确认购买", 1, (600, 410))], [clean])
        self.assertEqual(conflict.page, "blocked")
        enabled = observe([*rows, season, Word("领取免费奖励", 1, (881, 300))], [clean], disabled=False)
        self.assertEqual((enabled.page, enabled.status, enabled.button), ("unknown", "loading", None))

    def test_missing_gift_icon_never_uses_fixed_position(self):
        _, io = self.play("gift_box", [step("home")], code=2)
        self.assertEqual(io.actions, [])

    def test_direct_gift_then_verify_and_no_repeat(self):
        available = gifts("claim_gift_box", (1000, 310, "领取"), (352, 312, "领取期限2天"))
        run, io = self.play("gift_box", [
            available, receipt("close_reward_receipt"), gifts("leave_rewards", (540, 400, "已经领取所有礼物。")),
            step("home")])
        self.assertEqual(run.results["gift_box"].reason, "reward_received")
        self.assertEqual(io.actions.count("claim_gift_box"), 1)
        _, again = self.play("gift_box", [dict(available, expect="leave_rewards"), step("home")], code=2)
        self.assertEqual(again.actions, ["leave_rewards"])

    def test_explicit_free_only_with_paid_upgrade_present(self):
        run, io = self.play("free_pass", [
            dict(free("claim_free_pass", (1180, 120, "购买等级"), (881, 300, "领取免费奖励"),
                      (882, 480, "领取"), (407, 480, "高级通行证")), point=[881, 300]),
            receipt("close_reward_receipt", "通行证免费奖励"),
            free("leave_rewards", (651, 322, "免费奖励已全部领取")), step("home")])
        self.assertEqual(run.results["free_pass"].reason, "reward_received")
        self.assertEqual(run.results["free_pass"].message, "通行证奖励已领取并核对")
        self.assertEqual(io.actions.count("claim_free_pass"), 1)

    def test_never_infer_free_from_a_paid_or_unlabelled_row(self):
        for sample in (free("leave_rewards", (420, 294, "免费奖励"), (880, 490, "领取")),
                       free("leave_rewards", (420, 294, "免费奖励"), (880, 290, "领取"), (880, 440, "购买高级通行证")),
                       free("leave_rewards", (851, 319, "领取免费奖励"), (865, 430, "领取免费奖励")),
                       free("leave_rewards", (981, 485, "一键领取"), (420, 290, "普通奖励"))):
            _, io = self.play("free_pass", [sample, step("home")], code=2)
            self.assertEqual(io.actions, ["leave_rewards"])

    def test_choice_or_uncertain_gifts_are_manual_only(self):
        for gift in ("自选卡包", "购买特典", "容量不足", "超出上限"):
            run, io = self.play("gift_box", [
                gifts("leave_rewards", (356, 265, gift), (881, 265, "领取"), (322, 380, "领取期限2天")),
                step("home")], code=2)
            self.assertEqual(io.actions, ["leave_rewards"])
            self.assertIn("2天", run.results["gift_box"].message)
        _, io = self.play("gift_box", [gifts("leave_rewards", (355, 305, "可领取")), step("home")], code=2)
        self.assertEqual(io.actions, ["leave_rewards"])

    def test_pending_wrong_receipt_recovered_only_from_matching_source(self):
        _, io = self.play("gift_box", [gifts("claim_gift_box", (826, 384, "直接领取")),
                                       receipt(None, "通行证免费奖励")], code=3)
        self.assertEqual(io.actions, ["claim_gift_box"])
        _, io = self.play("gift_box", [gifts(None, (826, 384, "领取"))], code=3)
        self.assertEqual(io.actions, [])
        _, io = self.play("gift_box", [receipt("close_reward_receipt"),
                                       gifts("leave_rewards", (640, 397, "已经领取所有礼物。")), step("home")])
        self.assertEqual(io.actions, ["close_reward_receipt", "leave_rewards"])

    def test_payment_and_confirmation_stop_before_claim(self):
        for label in ["确认购买", "是否付费", "消耗钻石", "确认领取"]:
            _, io = self.play("gift_box", [gifts(None, (870, 304, "直接领取"), (625, 374, label))], code=3)
            self.assertEqual(io.actions, [])

    def test_pass_can_leave_an_existing_bingo_or_event_page_without_following_offers(self):
        grid = page("return_park_tasks", (116, 35, "任务"), (101, 140, "乐园任务"), (432, 135, "宾果任务"),
                    (892, 227, "1列"), (900, 318, "2列"), (899, 499, "4列"), (1086, 574, "全收集奖励"),
                    *((x, y, "0/1") for x in (177, 417, 659) for y in (314, 474)))
        bingo = page("return_park_tasks", (116, 35, "任务"), (101, 135, "乐园任务"),
                     (433, 136, "宾果任务"), (565, 195, "连线奖励"), (700, 441, "领取"))
        events = page("leave_rewards", (137, 49, "庆典一览"), (75, 131, "共玩影之诗"),
                      (1114, 558, "前往"), lit=True)
        for route in ([bingo, board(), lobby("home")], [grid, board(), lobby("home")], [events]):
            _, io = self.play("free_pass", [*route, step("home", "open_free_pass"),
                                            free("leave_rewards", (651, 322, "免费奖励已全部领取")), step("home")])
            self.assertEqual(io.actions, [s["expect"] for s in route] + ["open_free_pass", "leave_rewards"])
