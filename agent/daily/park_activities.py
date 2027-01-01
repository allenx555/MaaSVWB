"""Each selected weekly activity is authorised by its own current task card."""
from __future__ import annotations

from daily.park import open_tasks, visit
from daily.screen import Screen
from routine.device import Blocked
from routine.runner import Outcome
from runtime.i18n import tr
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
    raise Blocked(tr("runner.parkReturn"))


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
        message = tr("park.noGuild") if chat.status == "unavailable" else tr("park.noGreeting")
        return _skip(nav, chat, message, "guild_unavailable")
    nav.input(chat, "guild_greeting", chat.button, "park_guild_emote")
    return _return(nav, nav.observe(_RETURNED | {"park_chat"}))


def _watch(nav: Navigator, tasks: Screen) -> Screen | Outcome:
    nav.input(tasks, "open_spectators", dict(tasks.options)["park_spectate"])
    page = nav.observe({"park_battle_menu", "park_spectators"})
    if page.page == "park_battle_menu" and page.button:
        nav.input(page, "spectate_list", page.button)
        page = nav.observe({"park_spectators"})
    if page.status != "available" or not page.button:
        message = tr("park.noSpectators") if page.status == "empty" else tr("park.noEntry")
        return _skip(nav, page, message, "spectate_unavailable")
    nav.input(page, "watch_public", page.button)
    room = nav.observe({"park_spectator_room", *_RETURNED}, extra_reads=10)
    if room.page != "park_spectator_room" or room.status != "ready":
        if room.page == "park_spectator_room":
            room = _leave_room(nav, room)
        return _skip(nav, room, tr("park.matchEnded"), "spectate_unavailable")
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
    "park_guild_emote": ("park.emote", _guild),
    "park_spectate": ("catalog.park_spectate.label", _watch),
}


def run_activity(nav: Navigator, key: str) -> Outcome:
    label_key, perform = _ACTIVITIES[key]
    label = tr(label_key)
    tasks = open_tasks(nav)
    for attempt in range(2):
        card = tasks.park.find(key) if tasks.park else None
        if not card:
            return Outcome("partial", tr("runner.missionUnconfirmedSkipped", label), "park_card_unknown", tasks.frame)
        previous = nav.journal.operations().get(key)
        if card.done:
            if previous in {"pending", "attempted"}:
                nav.journal.confirm(key, f"rechecked={tasks.frame}")
            return Outcome("succeeded", tr("runner.missionAlreadyCompleteSkipped", label), "park_already_done", tasks.frame)
        if previous == "pending":
            raise Blocked(tr("park.lastPending", label))
        if previous:
            return Outcome("partial", tr("runner.parkAttempted", label), "park_attempted", tasks.frame)
        if card.current == 0 and card.total == 1 and key in dict(tasks.options):
            break
        if attempt or card.shortcut:
            return Outcome("partial", tr("runner.couldNotVerifyEntrySkipped", label), "park_no_shortcut", tasks.frame)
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
            nav.journal.confirm(key, f"complete={result.frame}")
            return Outcome("succeeded", tr("runner.verifiedMissionCompletion", label), "park_verified", result.frame)
    if not after:
        raise Blocked(tr("park.noResult", label))
    nav.journal.mark_attempted(key)
    return Outcome("partial", tr("runner.parkIncomplete", label), "park_unchanged", result.frame)
