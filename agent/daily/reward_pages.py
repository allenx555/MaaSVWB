"""Recognize direct free claim controls and safe exits from reward pages."""
from __future__ import annotations

from dataclasses import replace
import re
from typing import Callable

from runtime.game_text import game_labels, game_pattern
from daily.screen import LineReader, Point, Screen, Word, unique_button

Region = Callable[[str, float], list[Word]]
Reread = Callable[[str], list[Word]]


def _expiry(words: list[Word]) -> str:
    times = {m[1] for w in words if w.score >= 0.92 and (m := game_pattern("reward_pages.expiry").fullmatch(w.text))}
    return " · 期限 " + times.pop() if len(times) == 1 else ""


def pass_entry(words: list[Word], read_line: LineReader | None) -> Point | None:
    """A reread may open the pass, never authorize a reward claim."""
    labels = [w for w in words if "通行证" in w.text]
    if len(labels) != 1 or not game_pattern("reward_pages.pass").fullmatch(labels[0].text):
        return None
    label = labels[0]
    if label.score >= .95:
        return label.center
    # The seasonal banner can be one row lower. Keep its detected tap point.
    x, y = label.center
    if read_line and label.score >= .90 and abs(x - 179) <= 10 and 190 <= y <= 270:
        hits = read_line((x - 95, y - 14, 190, 30))
        if len(hits) == 1 and hits[0].text == label.text and .95 <= hits[0].score <= 1:
            return label.center
    return None


def _confirm_season(region: Region, reread: Reread) -> bool:
    candidates = region("pass_season", .45)
    if (len(candidates) != 1 or candidates[0].score < .90
            or not game_pattern("reward_pages.season").fullmatch(candidates[0].text)):
        return False
    hits = reread("pass_season")
    return len(hits) == 1 and hits[0].text == candidates[0].text and .95 <= hits[0].score <= 1


def read_rewards(base: Screen, region: Region, nav_lit: bool, cues: frozenset[str], reread: Reread) -> Screen | None:
    titles = {w.text for w in region("panel_header", 0.95)}
    main = {w.text for w in region("title", 0.95)}
    seasons = [m[1] for s in titles if (m := game_pattern("reward_pages.seasonBanner").fullmatch(s))]
    if not (titles & {"礼物箱", "礼物", "对战通行证", "庆典一览", "任务", "宾果任务"}
            or seasons
            or any(w.text in {"领取成功", "获得奖励", "获得道具", "领取结果"}
                   for w in region("dialog_title", 0.95))):
        return None
    body = region("panel_body", 0.45)
    footer = region("panel_footer", 0.45)
    text = "".join(w.text for w in body + footer)
    labels = {w.text for w in body + footer if w.score >= 0.94}
    unsafe = game_pattern("reward_pages.payment").search(text)
    if seasons:
        # A season announcement can show shop controls through its backdrop.
        # Match the announcement itself and only its central "关闭" control.
        controls = region("pass_notice_close", 0.45)
        close = unique_button(controls, game_labels("close"))
        if (nav_lit or unsafe or game_pattern("reward_pages.confirm").search(text)
                or len(seasons) != 1 or not {"卡牌风格", "主战者皮肤", "升级奖励"} <= labels
                or not any(re.fullmatch(f"(?:第{seasons[0]}赛季)?购买高级通行证获得限定奖励", s) for s in titles)
                or len(controls) != 1 or not close or text.count("关闭") != 1):
            return replace(base, page="blocked")
        return replace(base, page="pass_notice", status="dismiss", button=close)
    # First visit to the pass. The explanatory panel is not a receipt.
    if "对战通行证" in titles and "提升对战通行证等级" in labels:
        controls = [w for w in footer if w.center[1] >= 575]
        ok = unique_button(controls, game_labels("ok"))
        if (nav_lit or unsafe or game_pattern("reward_pages.claimConflict").search(text)
                or "【对战通行证】是根据通行证等级获得相应奖励的功能。" not in labels
                or "通过在线对战收集点数，提升等级获得奖励吧！" not in labels
                or len(controls) != 1 or abs(controls[0].center[0] - 640) > 60):
            return replace(base, page="blocked")
        if not ok:
            # Punctuation can appear during the fade. Wait for an exact button.
            if game_pattern("reward_pages.accept").fullmatch(controls[0].text):
                return replace(base, page="unknown", status="loading")
            return replace(base, page="blocked")
        return replace(base, page="pass_intro", status="dismiss", button=ok)
    # Full-screen receipts share the pack animation's bottom hint. Never
    # offer a generic tap when we cannot verify the source of the reward.
    if (("领取结果" in titles or "已领取以下奖励。" in labels)
            and any(game_pattern("reward_pages.dismiss").fullmatch(w.text) for w in region("pack_animation", 0.45))):
        hint = region("park_receipt_hint", 0.45)
        if (unsafe or len(hint) != 1 or game_pattern("reward_pages.tapConflict").search(text)):
            return replace(base, page="blocked")
        point = unique_button(hint, game_labels("tap"))
        if (point and (not nav_lit or "park_receipt_nav_dark" in cues)
                and "任务" in main and "领取结果" in titles and "已领取以下奖励。" in labels
                and unique_button(region("park_receipt_item", 0.95), game_labels("chestKey"))):
            tab = region("park_tasks_tab", 0.84)
            if unique_button(tab, game_labels("parkMissions")):
                return replace(base, page="park_receipt", status="received", button=point)
            if len(tab) == 1 and tab[0].text in {"园任务", "乐园任务"}:
                return replace(base, page="unknown", status="loading")
        return replace(base, page="blocked" if nav_lit else "unknown")
    # Only navigate out if the run started on an event or bingo page.
    if ("庆典一览" in main and "前往" in labels and region("events_list", 0.95)
            and not labels & {"确认", "取消", "关闭", "确认购买", "确定"}):
        back = unique_button(region("nav_home", 0.95), game_labels("home"))
        return replace(base, page="events", options=(("back", back),) if back else ())

    if ("宾果任务" in main or ("任务" in main and any(w.text == "宾果任务" for w in region("park_bingo_tab", 0.95))
                               and not any(w.text == "每日任务" for w in region("park_daily_header", 0.84)))):
        # The plaza's grid has no separate bingo title or countdown. These
        # landmarks identify a route back only, never a completed reward.
        grid = ("全收集奖励" in labels and len(labels & {"1列", "2列", "3列", "4列"}) >= 3
                and sum(w.score >= .95 and bool(re.fullmatch(r"\d+/\d+", w.text)) for w in body) >= 6)
        if not grid and not any(game_pattern("reward_pages.bingo").search(s)
                                for s in labels):
            return None
        if unsafe or labels & {"确认", "取消", "购买", "确定", "关闭"}:
            return replace(base, page="blocked")
        back = unique_button(region("park_tasks_tab", 0.95), game_labels("parkMissions"))
        return replace(base, page="park_bingo", button=back)

    dialog = {w.text for w in region("dialog_title", 0.95)}
    if not nav_lit and dialog & {"领取成功", "获得奖励", "获得道具", "领取结果"}:
        sources = [name for name, names in (("gift_box", {"来自礼物箱", "礼物箱奖励", "已领取礼物"}),
                                            ("free_pass", {"通行证免费奖励", "已领取免费奖励", "免费通行证奖励"}))
                   if names & labels]
        if len(sources) == 1 and not unsafe and not game_pattern("reward_pages.selection").search(text):
            return replace(base, page="reward_receipt", status=sources[0],
                           button=unique_button(region("dialog_action", 0.95), game_labels("dismissReward")))

    gift_tabs = {w.text for w in region("gift_header", 0.95)}
    gift = "礼物箱" in titles and (any(game_pattern("reward_pages.giftExpiry").search(s)
                                    for s in labels) or labels & {"没有礼物", "暂无礼物", "没有可领取的礼物", "礼物箱为空"})
    gift = gift or ("礼物" in main and {"礼物", "领取记录"} <= gift_tabs
                    and any("超过期限的礼物" in t for t in gift_tabs))
    pass_label = any(game_pattern("reward_pages.freeTrack").fullmatch(s) for s in labels)
    pass_tasks = nav_lit and "对战通行证任务" in labels
    free = "对战通行证" in titles and (pass_label or pass_tasks)
    if not gift and not free:
        return None
    if (gift and free) or unsafe or labels & {"确认", "取消", "确定", "领取确认", "获得奖励", "获得道具"}:
        return replace(base, page="blocked")
    back = unique_button(region("panel_return", 0.95), game_labels("back"))
    if not back and nav_lit:
        back = unique_button(region("nav_home", 0.95), game_labels("home"))
    options = (("back", back),) if back else ()
    controls = region("reward_actions", 0.45)
    manual = game_pattern("reward_pages.choice").search(text)
    if gift:
        empty = labels & {"没有礼物", "暂无礼物", "没有可领取的礼物", "礼物箱为空", "已全部领取", "已经领取所有礼物。"}
        manual = manual or game_pattern("reward_pages.premium").search(text)
        button = unique_button(controls, game_labels("claimGift"))
        # An unqualified bulk button may also include off-screen choice gifts.
        if not button and (labels & {"共1件", "共1个", "仅含可直接领取的礼物"}):
            button = unique_button(controls, game_labels("claimAll"))
    else:
        normal_row = {w.text for w in region("pass_free", 0.95)}
        premium_row = {w.text for w in region("pass_premium", 0.95)}
        split_tracks = {"一般", "通行证"} <= normal_row and {"高级", "通行证"} <= premium_row
        # In this layout '已领取' is sometimes detected as '领取'. Disabled
        # bulk action + both labelled tracks is evidence of no claimable reward.
        if (split_tracks and pass_tasks and "pass_disabled" in cues and not manual
                and (pass_label or _confirm_season(region, reread))):
            return replace(base, page="free_pass", status="empty", options=options)
        # A weak season can only confirm an empty pass. Wait for a clearer
        # frame instead of offering a claim or falling back to the Home menu.
        if not pass_label:
            return replace(base, page="unknown", status="loading")
        empty = labels & {"暂无可领取的免费奖励", "免费奖励已全部领取", "免费奖励已领取", "没有可领取的免费奖励"}
        button = unique_button(controls, game_labels("claimFree"))
        if not button and not split_tracks and not game_pattern("reward_pages.premiumTier").search(text):
            # Only a single control on the same row as the free label is eligible.
            line = [w for w in body if w.text == "免费奖励" and w.score >= 0.95]
            if len(line) == 1:
                aligned = [w for w in controls if abs(w.center[1] - line[0].center[1]) <= 18
                           and w.center[0] > line[0].center[0]]
                button = unique_button(aligned, game_labels("claimSingle"))
    claims = any(game_pattern("reward_pages.claim").fullmatch(w.text) for w in controls)
    if manual or (empty and claims):
        status = "manual"
    elif empty:
        status = "empty"
    else:
        status = "available" if button else "manual"
    return replace(base, page="gift_box" if gift else "free_pass", status=status, options=options,
                   button=button if status == "available" else None, notice=_expiry(body + footer))
