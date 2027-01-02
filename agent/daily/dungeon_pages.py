"""Dungeon instructions, cleared first stages and horizontally scrolled lists."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

from runtime.game_text import game_labels, game_pattern
from daily.screen import Point, Screen, Word, unique_button

Region = Callable[[str, float], list[Word]]
_INTRO: dict[tuple[str, ...], str] = {
    ("欢迎来到【地城试炼】", "在这里你可以与电脑进行特殊的挑战哦。", "不熟悉对战的玩家也请放心挑战。", "下一页"):
        "dungeon_welcome",
    ("在【地城商店】中，可以使用", "完成关卡获得的地城银币来换取奖励。", "详情请确认“玩法”。", "好的"):
        "dungeon_shop_intro",
}


def dungeon_intro(base: Screen, region: Region) -> Screen | None:
    """Only the complete second page explains the word 确认 in its last line."""
    title = region("dialog_title", .45)
    lines = sorted(region("panel_footer", .45), key=lambda w: w.center[1])
    page = _INTRO.get(tuple(w.text for w in lines))
    if (not page or len(title) != 1 or not unique_button(title, game_labels("dungeon"))
            or abs(title[0].center[0] - 640) > 30 or any(w.score < .95 for w in lines)
            or abs(lines[-1].center[0] - 640) > 30 or abs(lines[-1].center[1] - 634) > 14):
        return None
    if any(w not in lines and len(w.text) > 1 for w in region("panel_body", .45)):
        return None
    return replace(base, page=page, button=lines[-1].center)


def cleared_pc_stage(words: list[Word], region: Region, reread: Callable[[str], list[Word]], *,
                     rewound: bool) -> Point | None:
    """After closing a stage or dragging back, the centre can hit stage 2 or a gap."""
    stages = [w for w in words if game_pattern("observation.stageRow").fullmatch(w.text)]
    body = "".join(w.text for w in region("panel_body", .45))
    if (len(stages) != 3 or game_pattern("screen.dialogDanger").search(body)
            or game_pattern("observation.lockedStage").search(body)
            or game_pattern("dungeon_pages.controls").search(body)):
        return None
    prefix = "rewound" if rewound else "shifted"
    second = "rewound_stage_2" if rewound else "first_stage"
    first = unique_button(region(f"{prefix}_stage_1", .95), game_labels("stage1"))
    if (not first or not unique_button(region(second, .95), game_labels("stage2"))
            or not any(game_pattern("page.stageClear").fullmatch(w.text)
                       for w in region(f"{prefix}_stage_clear", .84))):
        return None
    third = f"{prefix}_stage_3"
    labels = region(third, .84)
    if unique_button(labels, game_labels("stage3")):
        return first
    # The rightmost card is partly off screen. Recheck only a weak, matching
    # label on the same frame. Never infer a missing or conflicting number.
    if rewound and len(labels) == 1 and labels[0].text in game_labels("stage3") and labels[0].score < .95:
        hits = reread(third)
        if len(hits) == 1 and unique_button(hits, game_labels("stage3")):
            return first
    return None


def _stage_order(label: str) -> float:
    return float("inf") if label == "隐藏关卡" else int(label[2:])


def moved_toward_start(previous: Screen, current: Screen) -> bool:
    """A lost OCR label alone is not evidence that the list moved."""
    if not previous.dungeon_row or not current.dungeon_row:
        return False
    before = dict(previous.dungeon_row)
    shifts = [x - before[name][0] for name, (x, _) in current.dungeon_row if name in before]
    if shifts:
        return min(shifts) > 8
    # A large drag can replace every visible card.
    return _stage_order(current.dungeon_row[-1][0]) < _stage_order(previous.dungeon_row[0][0])


def scrolled_list(base: Screen, region: Region) -> Screen:
    """The last floor can be at the far left and the first stage completely off screen."""
    menu = sorted(region("dungeon_menu", .45), key=lambda w: w.center[0])
    if ([w.text for w in menu] != ["玩法", "任务", "商店"] or any(w.score < .95 for w in menu)
            or not unique_button(region("title", .45), game_labels("dungeon"))
            or not unique_button(region("nav_solo", .45), game_labels("solo"))
            or not unique_button(region("nav_home", .45), game_labels("home"))):
        return base
    body = "".join(w.text for w in region("panel_body", .45))
    if game_pattern("screen.dialogDanger").search(body) or game_pattern("dungeon_pages.controls").search(body):
        return base

    # The wide floor strip only permits a drag. Entry still uses the narrow
    # client-specific floor crop and the calibrated positions of stage one.
    stages = sorted((w for w in region("dungeon_stage_row", .95)
                     if game_pattern("dungeon_pages.stage").fullmatch(w.text)), key=lambda w: w.center[0])
    if not stages or stages[-1].text == "关卡1":
        return base
    numbers = [_stage_order(w.text) for w in stages]
    if numbers != sorted(set(numbers)):
        return base
    if len(stages) == 1 and not any(game_pattern("dungeon_pages.number").fullmatch(w.text)
                                    for w in region("dungeon_floor_row", .95)):
        return base
    return replace(base, page="dungeon", status="scrolled",
                   dungeon_row=tuple((w.text, w.center) for w in stages))
