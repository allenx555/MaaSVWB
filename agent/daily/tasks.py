from __future__ import annotations

from functools import partial

from daily.observation import Mission, Point, Screen
from daily.planner import mission_summary, next_claim, unique_target
from routine.journal import Blocked
from routine.runner import Outcome, RoutineRunner
from runtime.navigation import Navigator


class DailyTasks:
    def __init__(self, run: RoutineRunner, nav: Navigator):
        self.run = run
        self.nav = nav
        self.journal = run.journal
        self.scanned: tuple[Mission, ...] = ()

    def _reward(self, screen: Screen, operation: str, button: Point | None) -> None:
        self.nav.input(screen, operation.split("/")[0], button, operation)

    def login_rewards(self) -> Outcome:
        screen = self.nav.observe()
        if screen.page == "notice":
            self.nav.input(screen, "close_notice", screen.button)
            screen = self.nav.observe({"home", "login"})
        ledger = self.journal.operations()
        if screen.page == "login":
            if screen.status == "available":
                if not self.nav.io.supports("login"):
                    raise Blocked("检测到登录奖励提示，请手动处理后再运行")
                self._reward(screen, "login", screen.button)
                screen = self.nav.observe({"login"})
            if screen.status not in ("received", "received_with_pack"):
                raise Blocked("未看到登录奖励到账结果")
            if screen.status == "received_with_pack":
                self.journal.confirm("free_pack", f"login receipt frame={screen.frame}")
            self.journal.confirm("login", f"receipt frame={screen.frame}")
            self.nav.input(screen, "close_login", screen.button)
            self.nav.observe({"home"})
            return Outcome("succeeded", "已核对登录奖励结果", "login_received", screen.frame)
        if ledger.get("login") == "pending":
            raise Blocked("上次登录领奖结果待核对")
        home = screen if screen.page == "home" else self.nav.goto("home")
        if ledger.get("login") == "confirmed":
            return Outcome("succeeded", "今日登录奖励已有确认记录", "already_received", home.frame)
        return Outcome("partial", "未看到登录奖励结果，无法确认是否已领", "login_unknown", home.frame)

    def _observe_missions(self) -> Screen:
        screen = self.nav.goto("missions")
        summary = mission_summary(screen)
        self.run.missions = summary
        self.run.event("missions_observed", f"常规目标完成 {summary['complete']}/{summary['total']}",
                       mission_summary=summary)
        for name, state in self.journal.operations().items():
            if name.startswith("mission/") and state == "pending":
                match = unique_target(screen.missions, name.split("/")[1])
                if match and match.state == "claimed":
                    self.journal.confirm(name, f"claimed frame={screen.frame}")
                else:
                    raise Blocked("上次任务领奖结果仍无法核对，未重复点击")
        return screen

    def scan_missions(self) -> Outcome:
        screen = self._observe_missions()
        self.scanned = screen.missions
        if self.run.missions["unknown"]:
            return Outcome("partial", "部分常规任务无法识别", "scan_incomplete", screen.frame)
        return Outcome("succeeded", "已读取三个常规任务格", "scanned", screen.frame)

    def daily_free_pack(self) -> Outcome:
        screen = self.nav.goto("packs")
        status = self.journal.operations().get("free_pack")
        if screen.status == "used":
            self.journal.confirm("free_pack", f"used frame={screen.frame}")
            return Outcome("succeeded", "今日免费资格已用", "pack_used", screen.frame)
        if status == "pending":
            raise Blocked("上次免费包结果待核对，未重复点击")
        if status == "confirmed":
            return Outcome("succeeded", "今日免费包已有确认记录", "already_opened", screen.frame)
        if screen.status != "available":
            paid = screen.status == "paid"
            return Outcome("partial", "检测到付费或用券入口，未开包" if paid else "免费资格不明，未开包",
                           "paid_offer" if paid else "unknown_offer", screen.frame)
        if not self.nav.io.supports("free_pack"):
            return Outcome("partial", "发现免费包提示，开包待校准，请手动核对", "pack_manual", screen.frame)
        self._reward(screen, "free_pack", screen.button)
        result = self.nav.observe({"pack_result"})
        self.nav.input(result, "close_pack_result", result.button)
        checked = self.nav.goto("packs")
        if checked.status != "used":
            raise Blocked("未能确认免费资格已用，禁止重复开包")
        self.journal.confirm("free_pack", f"result={result.frame} used={checked.frame}")
        return Outcome("succeeded", "已开包并核实免费资格已用", "pack_verified", checked.frame)

    def claim_missions(self) -> Outcome:
        screen = self._observe_missions()
        for _ in range(len(self.scanned)):
            goal = next_claim(screen.missions, self.scanned)
            if not goal:
                break
            if not self.nav.io.supports("mission"):
                return Outcome("partial", "有可领取任务，请手动核对并领取", "claim_manual", screen.frame)
            operation = f"mission/{goal.target_id}"
            self._reward(screen, operation, goal.button)
            # _observe_missions requires the same objective to be explicitly marked claimed.
            screen = self._observe_missions()
        if any(m.state in ("unknown", "complete", "claimable") for m in screen.missions):
            return Outcome("partial", "未能核实全部领奖状态，未重复操作", "claim_unknown", screen.frame)
        return Outcome("succeeded", "复查完成，当前无待领项目", "no_unclaimed", screen.frame)

    def finish(self) -> None:
        if self.run.plan.finish == "home":
            self.nav.goto("home")


HANDLERS = {
    "login_rewards": DailyTasks.login_rewards,
    "scan_missions": DailyTasks.scan_missions,
    "daily_free_pack": DailyTasks.daily_free_pack,
    "claim_missions": DailyTasks.claim_missions,
}


def execute_daily(run: RoutineRunner, nav: Navigator) -> bool:
    tasks = DailyTasks(run, nav)
    handlers = {key: partial(method, tasks) for key, method in HANDLERS.items()}
    return run.execute(handlers, nav.check, tasks.finish)
