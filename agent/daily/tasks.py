from __future__ import annotations

from functools import partial

from daily.observation import Point, Screen
from daily.planner import advanced, choose_match, choose_refresh, mission_summary, unique_target
from daily.park import collect_park_key
from runtime.battle_runner import BattleOutcome
from runtime.solo import available_modes, play_one
from routine.journal import Blocked
from routine.runner import Outcome, RoutineRunner
from runtime.navigation import Navigator


class DailyTasks:
    def __init__(self, run: RoutineRunner, nav: Navigator):
        self.run = run
        self.nav = nav
        self.journal = run.journal

    def _reward(self, screen: Screen, operation: str, button: Point | None) -> None:
        self.nav.input(screen, operation.split("/")[0], button, operation)

    def login_rewards(self) -> Outcome:
        screen = self.nav.observe()
        if screen.page == "notice":
            self.nav.input(screen, "close_notice", screen.button)
            screen = self.nav.observe({"home", "login"})
        ledger = self.journal.operations()
        if screen.page == "login":
            if screen.status == "pack_link" and "daily_free_pack" in self.run.plan.tasks:
                self.nav.input(screen, "visit_pack", screen.button)
                offer = self.nav.observe({"packs"})
                if offer.status != "login_pack":
                    raise Blocked("登录提示与卡包页不一致，未开包")
                return Outcome("succeeded", "已核对登录奖励是今日免费包", "login_pack_link", offer.frame)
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

    def _observe_missions(self, screen: Screen | None = None) -> Screen:
        screen = screen or self.nav.goto("missions")
        summary = mission_summary(screen)
        self.run.missions = summary
        self.run.event("missions_observed", f"常规目标完成 {summary['complete']}/{summary['total']}",
                       mission_summary=summary)
        return screen

    def scan_missions(self) -> Outcome:
        screen = self._observe_missions()
        if self.run.missions["unknown"]:
            return Outcome("partial", "部分常规任务无法识别", "scan_incomplete", screen.frame)
        return Outcome("succeeded", "已读取三个常规任务格", "scanned", screen.frame)

    def daily_free_pack(self) -> Outcome:
        if self.run.plan.open_login_pack and self.journal.account and self.journal.operations().get("free_pack") == "confirmed":
            return Outcome("succeeded", "今日免费包已有确认记录", "already_opened")
        screen = self.nav.goto("packs")
        status = self.journal.operations().get("free_pack")
        if screen.status == "used":
            self.journal.confirm("free_pack", f"used frame={screen.frame}")
            return Outcome("succeeded", "今日免费资格已用", "pack_used", screen.frame)
        if status == "pending":
            raise Blocked("上次免费包结果待核对，未重复点击")
        if status == "confirmed":
            return Outcome("succeeded", "今日免费包已有确认记录", "already_opened", screen.frame)
        if screen.status == "login_pack" and self.run.plan.open_login_pack:
            return self._open_login_pack(screen)
        if screen.status == "login_pack":
            return Outcome("partial", "有登录免费包，本轮仅检查", "pack_manual", screen.frame)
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

    def _open_login_pack(self, offer: Screen) -> Outcome:
        self.nav.input(offer, "login_pack_offer", offer.button)
        confirm = self.nav.observe({"login_pack_confirm"})
        self.nav.input(confirm, "open_login_pack", confirm.button, "free_pack")
        result = self.nav.observe({"pack_animation", "login_pack_result"})
        if result.page == "pack_animation":
            self.nav.input(result, "skip_pack_animation", result.button)
            result = self.nav.observe({"login_pack_result"})
        self.nav.input(result, "close_login_pack", result.button)
        checked = self.nav.observe({"packs"})
        if checked.status not in {"paid", "used"}:
            raise Blocked("已看到获得卡牌，免费入口消失情况待核对")
        evidence = f"cards={result.frame} rechecked={checked.frame}"
        self.journal.confirm("free_pack", evidence)
        self.journal.confirm("login", evidence)
        return Outcome("succeeded", "已获得登录奖励卡牌并核对免费入口消失", "login_pack_verified", checked.frame)

    def _reconcile_match(self, screen: Screen) -> None:
        pending = self.journal.pending_match()
        if not pending:
            return
        attempt, targets = pending
        for key, value in targets.items():
            current = unique_target(screen.missions, key)
            if current and current.confidence >= 0.88 and current.current is not None and current.current > value:
                self.journal.end_match(attempt, "reconciled", {"frame": screen.frame, "target": key})
                return
        raise Blocked("上一局结果未确认，未重新开局")

    def _refresh_mission(self, screen: Screen) -> Screen:
        # One daily change for the account, across all slots and repeated runs.
        operation = "change_random"
        status = self.journal.operations().get(operation)
        if status == "pending":
            raise Blocked("上次任务变更结果待核对，未重复变更")
        if (status or not self.nav.io.supports(operation)
                or any(g.state == "unknown" for g in screen.missions)):
            return screen
        goal = choose_refresh(screen.missions, self.run.plan.refresh_strategy)
        if not goal:
            return screen
        self.nav.input(screen, operation, goal.change, operation)
        result = self.nav.observe({"missions", "change_dialog"})
        if result.page == "change_dialog":
            self.nav.input(result, "confirm_free_change", result.button)
            result = self.nav.observe({"missions"})
        if unique_target(result.missions, goal.target_id):
            self.nav.pause(0.8)
            result = self.nav.observe({"missions"})
        screen = self._observe_missions(result)
        if any(g.state == "unknown" for g in screen.missions):
            raise Blocked("变更后任务信息不完整，未重复变更")
        self.journal.confirm(operation, f"attempted once, rechecked frame={screen.frame}")
        self.run.event("missions_rechecked", "已尝试变更并复查，剩余随机对战目标跳过")
        return screen

    def _play(self, screen: Screen, mode: str, targets: dict[str, int | None]) -> dict:
        number = len(self.run.matches) + 1
        entry = dict(mode=mode, number=number, outcome="unknown",
                     before_frame=screen.frame, targets=list(targets))
        attempt = ""

        def before_start() -> None:
            nonlocal attempt
            attempt = self.journal.begin_match(mode, targets)
            entry["attempt_id"] = attempt
            self.run.matches.append(entry)
            self.run.event("match_started", f"地城试炼 · 第 {number} 局", **entry)

        outcome = play_one(self.nav, mode, before_start)
        if outcome == BattleOutcome.UNKNOWN:
            raise Blocked("单局结束未确认，停止后续操作")
        entry["outcome"] = outcome.value
        # A verified settlement counts even if the subsequent mission scan fails.
        self.journal.end_match(attempt, outcome.value, entry)
        if (mode == "dungeon" and targets and "dungeon_once" in self.run.plan.tasks
                and "dungeon_once" not in self.run.results):
            self.run.record("dungeon_once", Outcome(
                "succeeded", "完成每日任务时已打完 1 局地城", "dungeon_credited", self.nav.last_frame))
        return entry

    def dungeon_once(self) -> Outcome:
        screen = self.nav.observe()
        if self.journal.dungeon_completed():
            return Outcome("succeeded", "今日已有地城结算，已计入 1 局", "dungeon_credited", screen.frame)
        if self.journal.pending_match():
            raise Blocked("上一局结果未确认，未重新开局")
        entry = self._play(screen, "dungeon", {})
        self.run.event("match_finished", "今日地城已完成 1 局", **entry)
        return Outcome("succeeded", "今日地城已完成 1 局", "dungeon_played", self.nav.last_frame)

    def park_key(self) -> Outcome:
        return collect_park_key(self.nav)

    def advance_solo_missions(self) -> Outcome:
        screen = self._observe_missions()
        self._reconcile_match(screen)
        screen = self._refresh_mission(screen)
        excluded: set[str] = set()
        plan = self.run.plan
        available = available_modes(self.nav)
        played = 0
        while True:
            self.nav.check()
            if any(g.state == "unknown" for g in screen.missions):
                return Outcome("partial", "任务信息不完整，未继续开局", "missions_unknown", screen.frame)
            choice = choose_match(screen.missions, plan.allowed_modes, available, excluded)
            if not choice:
                if any(g.state == "manual" and g.mode != "pvp" for g in screen.missions):
                    message = ("复查后未确认进展，已停用该玩法" if excluded
                               else "暂无已校准的适用玩法，请手动完成剩余目标")
                    return Outcome("partial", message, "no_progress" if excluded else "no_verified_mode", screen.frame)
                skipped = sum(g.state == "manual" and g.mode == "pvp" for g in screen.missions)
                return Outcome("succeeded", f"已复查单人目标，执行 {played} 局，跳过 {skipped} 项多人目标",
                               "solo_checked", screen.frame)
            if len(self.run.matches) >= plan.max_matches:
                return Outcome("partial", "已达单人场数上限", "match_limit", screen.frame)
            played += 1
            entry = self._play(screen, choice.mode, {g.target_id: g.current for g in choice.targets})
            before = screen.missions
            screen = self._observe_missions()
            changes = advanced(choice, screen.missions, before)
            if not changes:
                self.nav.pause(0.8)
                screen = self._observe_missions()
                changes = advanced(choice, screen.missions, before)
            entry.update(after_frame=screen.frame, progressed=list(changes))
            self.run.event("match_finished", f"第 {entry['number']} 局复查，{len(changes)} 项有进展", **entry)
            if not changes:
                excluded.add(choice.mode)

    def finish(self) -> None:
        if self.run.plan.finish == "home":
            self.nav.goto("home")


HANDLERS = {
    "login_rewards": DailyTasks.login_rewards,
    "scan_missions": DailyTasks.scan_missions,
    "daily_free_pack": DailyTasks.daily_free_pack,
    "advance_solo_missions": DailyTasks.advance_solo_missions,
    "dungeon_once": DailyTasks.dungeon_once,
    "park_key": DailyTasks.park_key,
}


def execute_daily(run: RoutineRunner, nav: Navigator) -> bool:
    tasks = DailyTasks(run, nav)
    handlers = {key: partial(method, tasks) for key, method in HANDLERS.items()}
    return run.execute(handlers, nav.check, tasks.finish)
