"""Shared plaza task navigation and upper daily key collection."""
from __future__ import annotations

from daily.observation import Screen
from routine.device import Blocked, ItemBlocked
from routine.runner import Outcome
from runtime.i18n import tr
from runtime.navigation import Navigator


def _tasks(nav: Navigator, page: Screen) -> Screen:
    if page.page not in {"park_lobby", "park"}:
        raise ItemBlocked("未确认乐园任务入口")
    nav.input(page, "park_tasks", page.button)
    return nav.observe({"park_tasks"})


def open_tasks(nav: Navigator, current: Screen | None = None) -> Screen:
    current = current or nav.observe()
    if current.page == "park_tasks":
        return current
    if current.page == "park_bingo":
        return nav.goto("park_tasks")
    if current.page not in {"park_lobby", "park"}:
        current = nav.goto("park_lobby")
    return _tasks(nav, current)


def visit(nav: Navigator, tasks: Screen) -> Screen:
    nav.input(tasks, "leave_park_tasks", nav.reader.points["leave_park_tasks"])
    page = nav.observe({"park_lobby", "park"}, extra_reads=8)
    if page.page == "park_lobby":
        if page.status != "ready":
            raise ItemBlocked("未确认乐园广场入口")
        nav.input(page, "enter_plaza", nav.reader.points["enter_plaza"])
        # Joining a plaza loads a 3D scene and may take longer than a normal tab switch.
        page = nav.observe({"park"}, extra_reads=14)
    return _tasks(nav, page)


def collect_park_key(nav: Navigator) -> Outcome:
    current = nav.observe()
    ledger = nav.journal
    status = ledger.operations().get("park_key")
    if status == "confirmed":
        return Outcome("succeeded", tr("runner.todaySParkKeyAlready"), "park_recorded", current.frame)
    tasks = open_tasks(nav, current)

    if tasks.status == "done":
        ledger.confirm("park_key", f"already complete frame={tasks.frame}")
        return Outcome("succeeded", tr("runner.parkVisitAlreadyCompleteNo"), "park_already_done", tasks.frame)
    if status == "pending":
        raise Blocked("上次乐园钥匙领取结果未确认，未重复点击")
    if tasks.status == "visit":
        tasks = visit(nav, tasks)
        if tasks.status == "done":
            ledger.confirm("park_key", f"completed after visit frame={tasks.frame}")
            return Outcome("succeeded", tr("runner.missionCompleteAfterVisitingPlaza"), "park_completed", tasks.frame)
    if tasks.status != "claimable":
        return Outcome("partial", tr("runner.dailyParkKeyAvailabilityUnconfirmed"), "park_unconfirmed", tasks.frame)
    nav.input(tasks, "park_key", tasks.button, "park_key")
    result = nav.observe({"park_tasks", "park_receipt"}, extra_reads=6)
    return verify_key(nav, result)


def verify_key(nav: Navigator, result: Screen) -> Outcome:
    """Finish a reserved claim without ever touching the card again."""
    if nav.journal.operations().get("park_key") != "pending":
        raise Blocked("没有待核对的乐园钥匙领取记录")
    if result.page == "park_receipt":
        nav.input(result, "close_key_receipt", result.button)
        result = nav.observe({"park_tasks"}, extra_reads=6)
    if result.status != "done":
        nav.pause(0.8)
        result = nav.observe({"park_tasks"})
    if result.status != "done":
        raise Blocked("点击每日钥匙后未看到完成标记，未重复领取")
    nav.journal.confirm("park_key", f"complete={result.frame}")
    return Outcome("succeeded", tr("runner.parkVisitVerifiedAfterClaiming"), "park_claimed", result.frame)
