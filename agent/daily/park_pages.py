"""Plaza chat and public spectating. Never treat free-form chat as a button."""
from __future__ import annotations

from dataclasses import replace
import re
from typing import Callable

from runtime.game_text import game_labels, game_pattern
from daily.screen import Point, Screen, Word, unique_button

Region = Callable[[str, float], list[Word]]


def _chat(base: Screen, region: Region, points: dict, cues: frozenset[str]) -> Screen:
    def chat(status: str, button: Point | None = None) -> Screen:
        return replace(base, page="park_chat", status=status, button=button,
                       options=(("back", points["leave_park_tasks"]),))

    badge = unique_button(region("guild_badge", 0.90), game_labels("guild"))
    guilds = [m[1] for w in region("guild_label", 0.95) if
              (m := re.fullmatch(r"(.{1,16})[(（]\d{1,3}[)）]", w.text))]
    if not badge or len(guilds) != 1:
        return chat("unavailable")
    if any(w.text == "未选择消息" for w in region("panel_body", 0.95)) and "guild_selected" not in cues:
        return chat("select", badge)
    # The highlighted guild's name (without the member count) must also be
    # the chat header. Never inspect or publish the conversation to find a target.
    header = region("guild_title", 0.90)
    controls = {w.text for w in region("guild_controls", 0.95)}
    if ("guild_selected" not in cues or len(header) != 1 or header[0].text != guilds[0]
            or not {"请输入文字", "发送"} <= controls):
        return chat("ambiguous")
    if "picker_open" in cues:
        return chat("picker", points["guild_greeting"] if "greeting" in cues else None)
    return chat("guild", points["guild_picker"] if "picker_closed" in cues else None)


def read_activity(base: Screen, region: Region, points: dict, cues: frozenset[str]) -> Screen | None:
    def labels(area: str, minimum: float = 0.95) -> set[str]:
        return {w.text for w in region(area, minimum)}

    title = labels("title")
    dialog = labels("dialog_title")
    actions = region("dialog_action", 0.45)
    exit_tab = (("back", points["leave_park_tasks"]),)
    if "消息" in title and "管理好友" in labels("panel_footer"):
        return _chat(base, region, points, cues)
    if "对战入口" in title and {"快速游戏", "回放"} <= labels("battle_tabs"):
        tabs = region("battle_tabs", 0.95)
        area = unique_button(tabs, game_labels("arena"))
        if not area:
            return None
        header = labels("spectate_header")
        if {"对战区域", "当前所选类别", "筛选类别"} <= header:
            watch = [w for w in region("spectate_list", 0.96) if w.text == "观战"]
            point = min(watch, key=lambda w: w.center[1]).center if watch else None
            empty = any(game_pattern("park_pages.noBattle").search(w.text) for w in region("panel_body", 0.95))
            if empty and point:
                return replace(base, page="unknown", status="loading")
            return replace(base, page="park_spectators", status="available" if point else "empty" if empty else "unknown",
                           button=point, options=exit_tab)
        if {"阶位对战", "连胜对战"} <= header and "乐园任务" in labels("panel_header"):
            return replace(base, page="park_battle_menu", button=area, options=exit_tab)
    if "私人对战" in labels("title", 0.93) and {"公开观战", "观战人数"} <= labels("spectate_status"):
        if "退出房间" in dialog and "确定要退出房间吗?" in {
                w.text.replace("？", "?") for w in region("dialog_text", 0.94)} and "取消" in labels("dialog_action"):
            return replace(base, page="park_room_exit", button=unique_button(actions, game_labels("exit")))
        if "取消" in labels("dialog_action") or "退出房间" in dialog:
            return replace(base, page="blocked")
        ready = unique_button(region("spectate_ready", 0.95), game_labels("watch"))
        if ready and "开始对战" in labels("spectate_ready", 0.45):
            return replace(base, page="unknown", status="loading")
        playing = [w for w in region("panel_header", 0.95) if w.text == "正在对战"]
        return replace(base, page="park_spectator_room", status="ready" if ready and len(playing) == 2 else "idle",
                       button=ready if len(playing) == 2 else None)
    if "对战菜单" in dialog and "返回对战" in labels("dialog_text"):
        end = unique_button(region("dialog_title", 0.95), game_labels("stopWatching"))
        if end:
            return replace(base, page="park_spectator_menu", button=end)
    if "结束观战" in dialog and "取消" in labels("dialog_action") and any(
            game_pattern("park_pages.finishWatching").fullmatch(w.text) for w in region("dialog_text", 0.95)):
        return replace(base, page="park_spectator_end", button=unique_button(actions, game_labels("end")))
    turn = labels("spectate_turn")
    if ("回合" in turn and turn & {"房主", "访客"} and
            all(any(s.startswith("能量点") for s in labels(k, 0.87))
                for k in ("spectate_top_energy", "spectate_bottom_energy"))):
        return replace(base, page="park_watching", button=points["spectator_menu"])
    return None
