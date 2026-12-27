"""Optional direct claims and read-only reminders."""
from __future__ import annotations

from daily.park import open_tasks, visit
from daily.screen import Screen
from routine.journal import Blocked
from routine.runner import Outcome
from runtime.navigation import Navigator


_LABELS = {"gift_box": "礼物箱", "free_pass": "通行证免费奖励"}


def verify_reward(nav: Navigator, key: str, page: Screen) -> Outcome:
    label = _LABELS[key]
    if nav.journal.operations().get(key) != "pending":
        raise Blocked(f"缺少{label}领取记录")
    receipt = page.page == "reward_receipt" and page.status == key
    if receipt:
        nav.input(page, "close_reward_receipt", page.button)
        page = nav.observe({key}, extra_reads=6)
    if page.page != key:
        raise Blocked("奖励回执来源不符，未继续操作")
    if page.status != "empty" and not receipt:
        nav.pause(0.8)
        page = nav.observe({key})
        if page.status != "empty":
            raise Blocked(f"{label}领取后未能核实结果，未重复点击")
    nav.journal.confirm(key, f"receipt={receipt} frame={page.frame}")
    if page.status != "empty":
        return Outcome("partial", f"{label}已收到回执，剩余奖励请手动核对" + page.notice,
                       "reward_remaining", page.frame)
    return Outcome("succeeded", f"{label}已领取并核对", "reward_received", page.frame)


def collect_reward(nav: Navigator, key: str) -> Outcome:
    label = _LABELS[key]
    current = nav.observe()
    state = nav.journal.operations().get(key)
    if current.page == key:
        page = current
    else:
        home = current if current.page == "home" else nav.goto("home")
        point = dict(home.options).get(key)
        if not point:
            return Outcome("partial", f"未确认{label}入口", "reward_entry_missing", home.frame)
        nav.input(home, "open_" + key, point)
        page = nav.observe({key}, extra_reads=6)
    if state == "pending":
        if page.status != "empty":
            raise Blocked(f"上次{label}领取结果未确认，未重复点击")
        return verify_reward(nav, key, page)
    if page.status == "empty":
        return Outcome("succeeded", f"{label}暂无可领项目", "reward_empty", page.frame)
    if state or page.status != "available" or not page.button:
        return Outcome("partial", f"{label}请手动核对，已跳过领取" + page.notice, "reward_manual", page.frame)
    nav.input(page, "claim_" + key, page.button, key)
    return verify_reward(nav, key, nav.observe({"reward_receipt", key}, extra_reads=6))


def bingo_reminder(nav: Navigator) -> Outcome:
    current = nav.observe()
    if current.page != "park_bingo":
        tasks = open_tasks(nav, current)
        if "bingo" not in dict(tasks.options):
            tasks = visit(nav, tasks)
        point = dict(tasks.options).get("bingo")
        if not point:
            return Outcome("partial", "广场内未看到宾果任务入口", "bingo_unseen", tasks.frame)
        nav.input(tasks, "open_bingo", point)
        current = nav.observe({"park_bingo"}, extra_reads=4)
    return Outcome("succeeded", current.notice, "bingo_checked", current.frame)


def event_reminder(nav: Navigator) -> Outcome:
    page = nav.observe()
    if page.page not in {"home", "events"}:
        page = nav.goto("home")
    if page.page == "home" and not page.notice:
        button = dict(page.options).get("events")
        if button:
            nav.input(page, "open_events", button)
            page = nav.observe({"events"}, extra_reads=4)
    if page.notice:
        return Outcome("succeeded", page.notice, "event_seen", page.frame)
    return Outcome("partial", "未确认当前限时活动，请查看庆典一览", "event_unseen", page.frame)
