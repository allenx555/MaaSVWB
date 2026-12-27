"""Only explicitly free, uniquely attributable direct claims are eligible."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_daily as daily
from test_daily import lobby, plaza, step, word
from test_park_activities import board, finish, page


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

    def test_bingo_and_event_reminders_never_claim_or_follow_an_offer(self):
        bingo = page("return_park_tasks", (116, 35, "任务"), (101, 135, "乐园任务"),
                     (433, 136, "宾果任务"), (565, 195, "连线奖励"), (700, 441, "领取"),
                     (564, 576, "剩余时间 3小时47分钟"))
        home = step("home", extra=[word(999, 350, "圣诞活动"), word(993, 377, "正在举办！")])
        run, io = self.play("bingo_reminder,event_reminder", [
            board("open_bingo", bingo=True), bingo, board(), lobby("home"), home])
        self.assertEqual(io.actions, ["open_bingo", "return_park_tasks", "leave_park_tasks", "home"])
        self.assertIn("3小时47分钟", run.results["bingo_reminder"].message)
        self.assertIn("圣诞活动", run.results["event_reminder"].message)

    def test_bingo_absent_even_after_entering_plaza(self):
        run, io = self.play("bingo_reminder", [
            board(inside=False), lobby("enter_plaza"), plaza("park_tasks"), board(), *finish()], code=2)
        self.assertEqual(run.results["bingo_reminder"].reason, "bingo_unseen")
        self.assertNotIn("open_bingo", io.actions)

    def test_events_overview_reads_only_current_heading(self):
        run, io = self.play("event_reminder", [
            step("home", "open_events", [word(196, 155, "庆典一览")]),
            page("leave_rewards", (137, 49, "庆典一览"), (75, 131, "共玩影之诗"),
                 (139, 345, "角色兑换券卡包"), (469, 486, "共玩影之诗庆典"), (1114, 558, "前往"), lit=True),
            step("home")])
        self.assertEqual(run.results["event_reminder"].message, "共玩影之诗庆典")
        self.assertEqual(io.actions, ["open_events", "leave_rewards"])

    def test_inactive_event_no_false_positive(self):
        _, io = self.play("event_reminder", [step("home", extra=[
            word(999, 350, "节日活动"), word(993, 377, "已结束")])], code=2)
        self.assertEqual(io.actions, [])
