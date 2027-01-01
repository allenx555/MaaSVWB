from __future__ import annotations

from dataclasses import asdict
from functools import partial
import time

from daily.observation import Point, Screen
from daily.planner import (
    MatchChoice, advanced, choose_match, choose_refresh, mission_keys, mission_summary,
    progress_details, refresh_result, unique_target,
)
from daily.park import collect_park_key, verify_key
from daily.park_activities import run_activity
from daily.rewards import collect_reward, verify_reward
from runtime.battle_runner import BattleOutcome
from runtime.solo import available_modes, play_one
from routine.device import Blocked, ItemBlocked
from routine.runner import Outcome, RoutineRunner
from runtime.navigation import Navigator, ParkSetupRequired
from solution_engine.models import SolutionError


class DailyTasks:
    def __init__(self, run: RoutineRunner, nav: Navigator):
        self.run = run
        self.nav = nav
        self.journal = run.journal

    def _reward(self, screen: Screen, operation: str, button: Point | None) -> None:
        self.nav.input(screen, operation.split("/")[0], button, operation)

    def recover_receipt(self) -> None:
        """On restart, close only a matching receipt for an item in this queue."""
        if not self.journal.has_pending_receipt():
            return
        screen = self.nav.observe()
        if (screen.page == "park_receipt" and "park_key" in self.run.plan.tasks
                and self.journal.operations().get("park_key") == "pending"):
            verify_key(self.nav, screen)
            self.run.event("receipt_recovered", "已核对上次乐园钥匙领取结果")
        elif (screen.page == "reward_receipt" and screen.status in self.run.plan.tasks
              and self.journal.operations().get(screen.status) == "pending"):
            verify_reward(self.nav, screen.status, screen)
            self.run.event("receipt_recovered", "已核对上次直接领取的奖励")
        elif ((screen.page == "login_pack_result" or
               (screen.page == "pack_animation" and screen.status == "skip_verified"))
              and "daily_free_pack" in self.run.plan.tasks
              and self.journal.pending_evidence("free_pack").get("offer") == "login_pack"):
            self._finish_login_pack(screen)
            self.run.event("receipt_recovered", "已核对上次登录卡包结果")

    def login_rewards(self) -> Outcome:
        screen = self.nav.observe()
        if screen.page == "notice":
            self.nav.input(screen, "close_notice", screen.button)
            screen = self.nav.observe({"home", "login"})
        ledger = self.journal.operations()
        if (screen.page, screen.status) in {("login", "pack_link"), ("packs", "login_pack")}:
            if ledger.get("login") == "pending" or ledger.get("free_pack") == "pending":
                raise Blocked("上次登录奖励或免费包结果待核对，未继续操作")
            # Checking the link is part of login. Only daily_free_pack may open it.
            if screen.page == "login":
                self.nav.input(screen, "visit_pack", screen.button)
                screen = self.nav.observe({"packs"})
                if screen.status != "login_pack":
                    raise ItemBlocked("登录提示与卡包页不一致，未开包")
            return Outcome("succeeded", "已核对登录奖励的免费包入口", "login_pack_link", screen.frame)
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

    def _observe_missions(self, screen: Screen | None = None) -> Screen:
        screen = screen or self.nav.goto("missions")
        if any(g.state == "unknown" for g in screen.missions):
            self.nav.pause(0.8)
            screen = self.nav.observe({"missions"})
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
            paid = screen.status in {"paid", "regular_purchase"}
            return Outcome("partial", "检测到付费或用券入口，无法确认免费包是否已领，未开包" if paid else "免费资格不明，未开包",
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
        self.nav.input(confirm, "open_login_pack", confirm.button, "free_pack", evidence={"offer": "login_pack"})
        # On a fast PC the initial animation can outlast twelve OCR frames.
        result = self.nav.observe({"pack_animation", "login_pack_result"}, extra_reads=18)
        return self._finish_login_pack(result)

    def _finish_login_pack(self, result: Screen) -> Outcome:
        if result.page == "pack_animation":
            self.nav.input(result, "skip_pack_animation", result.button)
            # During the fade the paid shop is visible behind a still unreadable
            # result. Wait for the overlay, keeping the normal payment guard.
            self.nav.pause(4.5)
            result = self.nav.observe({"login_pack_result"}, extra_reads=12)
        self.nav.input(result, "close_login_pack", result.button)
        checked = self.nav.observe({"packs"})
        if checked.status not in {"regular_purchase", "used"}:
            raise Blocked("已看到获得卡牌，免费入口消失情况待核对")
        evidence = f"cards={result.frame} rechecked={checked.frame}"
        self.journal.confirm("free_pack", evidence)
        self.journal.confirm("login", evidence)
        previous = self.run.results.get("login_rewards")
        if previous and previous.state == "partial" and previous.reason == "login_unknown":
            self.run.record("login_rewards", Outcome("succeeded", "已通过免费包领取结果核实登录奖励",
                                                     "login_pack_verified", checked.frame))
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
            if refresh_result(self.journal.pending_evidence(operation), screen.missions) != "changed":
                raise Blocked("上次任务变更结果待核对，未重复变更")
            self.journal.confirm(operation, f"reconciled frame={screen.frame}")
            self.run.event("missions_rechecked", "已从任务页核对上次变更，未重复点击")
            return screen
        before = mission_keys(screen.missions)
        if status or not self.nav.io.supports(operation) or not before:
            return screen
        goal = choose_refresh(screen.missions, self.run.plan.refresh_strategy)
        if not goal:
            return screen
        evidence = {"before": before, "target": goal.target_id}
        self.nav.input(screen, operation, goal.change, operation, evidence=evidence)
        pages = {"missions", "change_dialog"}
        for attempt in range(2):
            if attempt:
                self.nav.pause(0.8)
            result = self.nav.observe(pages, extra_reads=4)
            if result.page == "change_dialog":
                self.nav.input(result, "confirm_free_change", result.button)
                pages = {"missions"}
                result = self.nav.observe(pages, extra_reads=4)
            if refresh_result(evidence, result.missions) == "changed":
                break
        screen = self._observe_missions(result)
        outcome = refresh_result(evidence, screen.missions)
        if outcome == "unchanged":
            self.journal.mark_attempted(operation)
            self.run.event("missions_rechecked", "任务未变，今日不再变更")
        elif outcome == "changed":
            self.journal.confirm(operation, f"replaced frame={screen.frame}")
            self.run.event("missions_rechecked", f"已确认替换「{goal.label}」")
        else:
            raise Blocked("无法核对被替换的任务，未重复变更")
        return screen

    def _match_limit(self, screen: Screen) -> Outcome | None:
        matches = self.run.matches
        if len(matches) >= self.run.plan.max_matches:
            return Outcome("partial", "已达本轮地城局数上限", "match_limit", screen.frame)
        if matches and self.nav.remaining_seconds <= matches[-1]["duration_seconds"]:
            return Outcome("partial", "剩余时间不足以再打一局，未再开局", "match_time_limit", screen.frame)
        return None

    def _play(self, screen: Screen, choice: MatchChoice) -> dict:
        mode, goals = choice.mode, choice.battle_goals()
        targets = {goal.target_id: goal.current for goal in choice.targets}
        focus = {key: value for key, value in asdict(goals).items() if value}
        number = len(self.run.matches) + 1
        started = time.monotonic()
        entry: dict = dict(mode=mode, number=number, outcome="unknown",
                           before_frame=screen.frame, targets=list(targets), focus=focus)
        attempt = ""

        def before_start() -> str:
            nonlocal attempt
            attempt = self.journal.begin_match(mode, targets)
            return attempt

        def on_started() -> None:
            entry["attempt_id"] = attempt
            self.run.matches.append(entry)
            title = "、".join(g.label for g in choice.targets) or "取得 1 场胜利"
            self.run.event("match_started", f"地城试炼 · 第 {number} 局 · {title}", **entry)

        def on_settled(outcome: BattleOutcome) -> None:
            # Persist before any return click, navigation or mission recheck can fail.
            entry["outcome"] = outcome.value
            entry["duration_seconds"] = round(time.monotonic() - started, 1)
            self.journal.end_match(attempt, outcome.value, entry)
            previous = self.run.results.get("dungeon_once")
            if (mode == "dungeon" and outcome == BattleOutcome.VICTORY and targets
                    and "dungeon_once" in self.run.plan.tasks and (not previous or previous.state == "partial")):
                self.run.record("dungeon_once", Outcome(
                    "succeeded", "完成每日任务时已取得地城胜利", "dungeon_credited", self.nav.last_frame))

        outcome = play_one(self.nav, mode, before_start, on_started=on_started,
                           on_settled=on_settled, goals=goals)
        if outcome == BattleOutcome.UNKNOWN:
            raise Blocked("单局结束未确认，停止后续操作")
        return entry

    def dungeon_once(self) -> Outcome:
        screen = self.nav.observe()
        if self.journal.dungeon_completed():
            return Outcome("succeeded", "今日已有地城胜场，无需再战", "dungeon_credited", screen.frame)
        if self.journal.pending_match():
            raise Blocked("上一局结果未确认，未重新开局")
        while True:
            self.nav.check()
            if any(m["mode"] == "dungeon" and m["outcome"] == BattleOutcome.SETTLED for m in self.run.matches):
                return Outcome("partial", "地城已结算，未确认胜负，本轮不再补打", "dungeon_unconfirmed", screen.frame)
            if limit := self._match_limit(screen):
                return limit
            entry = self._play(screen, MatchChoice("dungeon", ()))
            result = {BattleOutcome.VICTORY: "胜利", BattleOutcome.DEFEAT: "失败"}.get(entry["outcome"], "胜负未确认")
            self.run.event("match_finished", f"地城第 {entry['number']} 局 · {result}", **entry)
            if entry["outcome"] == BattleOutcome.VICTORY:
                return Outcome("succeeded", "今日地城已取得 1 场胜利", "dungeon_played", self.nav.last_frame)
            screen = self.nav.observe()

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
                if self.journal.operations().get("change_random") == "attempted":
                    return Outcome("partial", f"变更未确认，跳过 {skipped} 项多人目标，今日不再变更",
                                   "refresh_unconfirmed", screen.frame)
                return Outcome("succeeded", f"已复查单人目标，执行 {played} 局，跳过 {skipped} 项多人目标",
                               "solo_checked", screen.frame)
            if limit := self._match_limit(screen):
                return limit
            played += 1
            entry = self._play(screen, choice)
            before = screen.missions
            screen = self._observe_missions()
            changes = advanced(choice, screen.missions, before)
            if not changes:
                self.nav.pause(0.8)
                screen = self._observe_missions()
                changes = advanced(choice, screen.missions, before)
            details = progress_details(choice, screen.missions, changes)
            entry.update(after_frame=screen.frame, progressed=list(changes), progress=details)
            summary = "、".join(f"{d['label']} {d['before']}→{d['after'] if d['after'] is not None else '?'}"
                               for d in details)
            self.run.event("match_finished", f"第 {entry['number']} 局 · {summary}", **entry)
            if not changes:
                excluded.add(choice.mode)

    def finish(self) -> None:
        if self.run.plan.finish == "home":
            self.nav.goto("home")

    def recover_item(self) -> bool:
        # Never start another task while an action or match still needs a receipt.
        if (not self.journal.account or self.journal.pending_match()
                or "pending" in self.journal.operations().values()):
            return False
        self.run.event("window_state", "当前任务未完成，正在核对账号并返回主页")
        self.nav.goto("home")
        self.run.event("window_state", "已确认返回主页，继续下一项")
        return True


HANDLERS = {
    "login_rewards": DailyTasks.login_rewards,
    "scan_missions": DailyTasks.scan_missions,
    "daily_free_pack": DailyTasks.daily_free_pack,
    "advance_solo_missions": DailyTasks.advance_solo_missions,
    "dungeon_once": DailyTasks.dungeon_once,
    "park_key": DailyTasks.park_key,
    "park_guild_emote": lambda tasks: run_activity(tasks.nav, "park_guild_emote"),
    "park_spectate": lambda tasks: run_activity(tasks.nav, "park_spectate"),
    "gift_box": lambda tasks: collect_reward(tasks.nav, "gift_box"),
    "free_pass": lambda tasks: collect_reward(tasks.nav, "free_pass"),
}


def execute_daily(run: RoutineRunner, nav: Navigator) -> bool:
    tasks = DailyTasks(run, nav)
    park_skip: Outcome | None = None

    def dispatch(name, method) -> Outcome:
        nonlocal park_skip
        if park_skip and name.startswith("park_"):
            return park_skip
        if not run.results:
            tasks.recover_receipt()
        try:
            return method(tasks)
        except ParkSetupRequired as error:
            if not name.startswith("park_"):
                raise
            park_skip = Outcome("partial", str(error), "park_setup_required", error.frame)
            return park_skip
        except ItemBlocked as error:
            return Outcome("blocked", str(error), "item_blocked")
        except SolutionError as error:
            # Battle steps can also raise SolutionError when Maa requests a stop.
            nav.check()
            return Outcome("failed", str(error), "item_failed")

    def finish() -> None:
        # Do not try to navigate out of an editor. A subsequent non-park task
        # may already have observed a fresh, navigable screen.
        if park_skip is None or nav.last_frame:
            tasks.finish()

    handlers = {key: partial(dispatch, key, method) for key, method in HANDLERS.items()}
    return run.execute(handlers, nav.check, finish, recover=tasks.recover_item)
