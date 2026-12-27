"""Each selected weekly activity is authorised by its own current task card."""
from __future__ import annotations

import json

from daily.park import open_tasks, visit
from daily.screen import Screen
from routine.journal import Blocked
from routine.runner import Outcome
from runtime.navigation import Navigator

_RETURNED = {"park_tasks", "park"}
_PANELS = {"park_chat", "park_battle_menu", "park_spectators"}


def _return(nav: Navigator, screen: Screen) -> Screen:
    for _ in range(4):
        if screen.page in _RETURNED:
            return open_tasks(nav, screen)
        if screen.page not in _PANELS:
            break
        nav.input(screen, "return_plaza", dict(screen.options).get("back"))
        screen = nav.observe(_RETURNED | _PANELS, extra_reads=4)
    raise Blocked("未能确认返回乐园任务页，停止后续操作")


def _skip(nav: Navigator, screen: Screen, message: str, reason: str) -> Outcome:
    tasks = _return(nav, screen)
    return Outcome("partial", message, reason, tasks.frame)


def _guild(nav: Navigator, tasks: Screen) -> Screen | Outcome:
    nav.input(tasks, "open_park_messages", dict(tasks.options)["park_guild_emote"])
    chat = nav.observe({"park_chat"})
    if chat.status == "select" and chat.button:
        nav.input(chat, "guild_channel", chat.button)
        chat = nav.observe({"park_chat"})
    if chat.status == "guild" and chat.button:
        nav.input(chat, "guild_picker", chat.button)
        chat = nav.observe({"park_chat"})
    if chat.status != "picker" or not chat.button:
        message = "未加入公会或无法发言" if chat.status == "unavailable" else "未确认公会频道和问候表情"
        return _skip(nav, chat, message + "，未发送", "guild_unavailable")
    nav.input(chat, "guild_greeting", chat.button, "park_guild_emote",
              evidence={"weekly_days_left": tasks.park.weekly_days_left if tasks.park else None})
    return _return(nav, nav.observe(_RETURNED | {"park_chat"}))


def _watch(nav: Navigator, tasks: Screen) -> Screen | Outcome:
    nav.input(tasks, "open_spectators", dict(tasks.options)["park_spectate"])
    page = nav.observe({"park_battle_menu", "park_spectators"})
    if page.page == "park_battle_menu" and page.button:
        nav.input(page, "spectate_list", page.button)
        page = nav.observe({"park_spectators"})
    if page.status != "available" or not page.button:
        message = "暂无可观战场次" if page.status == "empty" else "未确认公开观战入口"
        return _skip(nav, page, message, "spectate_unavailable")
    nav.input(page, "watch_public", page.button)
    room = nav.observe({"park_spectator_room", *_RETURNED}, extra_reads=10)
    if room.page != "park_spectator_room" or room.status != "ready":
        if room.page == "park_spectator_room":
            room = _leave_room(nav, room)
        return _skip(nav, room, "场次已结束或不能观战", "spectate_unavailable")
    nav.input(room, "prepare_spectator", room.button, "park_spectate")
    watching = nav.observe({"park_watching", *_RETURNED}, extra_reads=32)
    if watching.page == "park_watching":
        nav.pause(5)
        watching = nav.observe({"park_watching", "park_spectator_room", *_RETURNED})
    if watching.page == "park_watching":
        nav.input(watching, "spectator_menu", watching.button)
        menu = nav.observe({"park_spectator_menu"})
        nav.input(menu, "exit_spectator", menu.button)
        confirm = nav.observe({"park_spectator_end"})
        nav.input(confirm, "confirm_spectator_end", confirm.button)
        watching = nav.observe({"park_spectator_room", *_RETURNED}, extra_reads=16)
    if watching.page == "park_spectator_room":
        watching = _leave_room(nav, watching)
    return _return(nav, watching)


def _leave_room(nav: Navigator, room: Screen) -> Screen:
    nav.input(room, "spectator_leave", nav.reader.points["spectator_leave"])
    page = nav.observe({"park_room_exit", *_RETURNED})
    if page.page == "park_room_exit":
        nav.input(page, "close_spectator_room", page.button)
        page = nav.observe(_RETURNED, extra_reads=14)
    return page


_ACTIVITIES = {
    "park_guild_emote": ("公会表情", _guild),
    "park_spectate": ("乐园观战", _watch),
}


def run_activity(nav: Navigator, key: str) -> Outcome:
    label, perform = _ACTIVITIES[key]
    tasks = open_tasks(nav)
    guild = key == "park_guild_emote"
    period = "本周" if guild else "今日"
    for attempt in range(2):
        card = tasks.park.find(key) if tasks.park else None
        if not card:
            return Outcome("partial", f"{label}任务卡未确认，已跳过", "park_card_unknown", tasks.frame)
        days_left = tasks.park.weekly_days_left if tasks.park else None
        previous = nav.journal.guild_emote_state(days_left) if guild else nav.journal.operations().get(key)
        if card.done:
            if previous in {"pending", "attempted"}:
                nav.journal.confirm(key, json.dumps({"rechecked": tasks.frame, "weekly_days_left": days_left}))
            return Outcome("succeeded", f"{label}任务已完成，已跳过", "park_already_done", tasks.frame)
        if previous == "pending":
            raise Blocked(f"上次{label}结果仍未确认，未重复操作")
        if previous:
            return Outcome("partial", f"{period}已尝试{label}，未重复操作", "park_attempted", tasks.frame)
        if card.current == 0 and card.total == 1 and key in dict(tasks.options):
            break
        if attempt or card.shortcut:
            return Outcome("partial", f"未确认{label}专用入口，已跳过", "park_no_shortcut", tasks.frame)
        # Outside the plaza the same cards have no links. Re-check after entry.
        tasks = visit(nav, tasks)

    result = perform(nav, tasks)
    if isinstance(result, Outcome):
        return result
    for attempt in range(2):
        if attempt:
            nav.pause(0.8)
            result = nav.observe({"park_tasks"})
        after = result.park.find(key) if result.park else None
        if after and after.done:
            nav.journal.confirm(key, json.dumps({"complete": result.frame, "weekly_days_left": days_left}))
            return Outcome("succeeded", f"已核对{label}任务完成", "park_verified", result.frame)
    if not after:
        raise Blocked(f"操作后未确认{label}任务卡，未重复操作")
    nav.journal.mark_attempted(key)
    return Outcome("partial", f"{label}任务仍未完成，{period}不再尝试", "park_unchanged", result.frame)
