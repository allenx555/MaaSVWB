"""Recognise the bottom Home control on a known, unobstructed game menu."""
from __future__ import annotations

from collections.abc import Callable
from math import dist
import re

from daily.observation import Reader
from daily.screen import Screen, Word, unique_button


# The highlighted tab belongs to the source page, not necessarily to Home.
_TABS = {
    "盘面解密": "nav_solo", "对战教程": "nav_solo", "地城试炼": "nav_solo",
    "对战指南": "nav_solo", "电脑对战": "nav_solo", "练习": "nav_solo", "单人任务": "nav_solo",
    "任务": "nav_home", "礼物": "nav_home", "礼物箱": "nav_home",
    "对战通行证": "nav_home", "庆典一览": "nav_home",
    "对战": "nav_battle", "竞技场": "nav_arena", "卡牌": "nav_cards", "卡牌一览": "nav_cards",
    "牌组": "nav_cards", "编辑牌组": "nav_cards",
    "商店": "nav_shop", "购买卡包": "nav_shop", "影之诗乐园": "nav_park",
}
_TITLES = {"盘面解谜": "盘面解密", "盤面解謎": "盘面解密", "盤面解密": "盘面解密",
           "對戰教程": "对战教程", "地城試煉": "地城试炼", "电脑對战": "电脑对战"}
_DESTINATIONS = {"puzzle": "盘面解密", "tutorial": "对战教程", "dungeon": "地城试炼"}


def home_link(reader: Reader, page: Screen, words: list[Word], lit: Callable[[str], bool],
              *, target: str = "") -> Screen | None:
    """Offer only a return to Home. Never infer a back button from an unknown frame."""
    if page.status in {"loading", "unavailable"} or page.page not in {
        "unknown", "missions", "shop", "packs", "park_lobby", "dungeon", "computer",
        "practice", "quest", "events", "gift_box", "free_pass",
    }:
        return None

    def region(key: str) -> list[Word]:
        x, y, w, h = reader.regions[key]
        return [word for word in words if word.score >= .45
                and x <= word.center[0] < x+w and y <= word.center[1] < y+h]

    titles = [_TITLES.get(w.text, w.text) for w in region("title") if w.score >= .84]
    if len(titles) != 1 or titles[0] not in _TABS:
        return None
    title = titles[0]
    if title == _DESTINATIONS.get(target) or not lit(_TABS[title]):
        return None
    # Only the deck gallery has both the Edit List button and format tabs.
    # Never leave an individual deck editor with unsaved changes.
    if title == "编辑牌组":
        formats = region("deck_list_formats")
        if (not unique_button(region("deck_list_edit"), {"编辑列表"})
                or not unique_button(formats, {"指定系列"}) or not unique_button(formats, {"无限制"})):
            return None
    # A missing or ambiguous forward control on the requested route is not
    # evidence that the user started on the wrong page.
    if title == "对战指南":
        if (target in {"puzzle", "tutorial"}
                or not unique_button(region("tutorial_option"), {"对战教程", "對戰教程"})
                or not unique_button(region("puzzle_option"), {"盘面解谜", "盘面解密", "盤面解謎", "盤面解密"})):
            return None
    if title == "电脑对战" and (target == "dungeon" or not unique_button(region("dungeon_option"), {"地城试炼"})):
        return None
    if title == "地城试炼" and not any(re.fullmatch(r"第\d+[层層]", w.text) and w.score >= .84
                                    for w in region("floor")):
        return None
    # An undimmed pack shop can display a login offer in the purchase row.
    # A login or purchase dialog above it must still block navigation.
    offers = region("pack_actions") if page.page == "packs" and page.status == "login_pack" else []
    if title == "购买卡包" and (
        not unique_button(region("details"), {"详情"}) or any(w.text == "购买卡包" for w in region("dialog_title"))
    ):
        return None
    for word in words:
        if word.score < .45 or word.center[1] >= 650 or (word.text == "登录奖励" and word in offers):
            continue
        if re.search(r"确认|取消|关闭|确定|是否|退出|保存|支付|充值|消耗|匹配|等待对手|加入房间|"
                     r"重新连接|点击空白|弹窗|提示|公告|维护中|登录奖励|重试|返回标题|放弃对战|结束回合|再战",
                     word.text):
            return None
    # Full-frame OCR sometimes omits the Shop label on puzzle/tutorial lists.
    # Require the Home label itself and independently located neighbours on both sides.
    home = [w for w in region("nav_home") if w.text == "主界面"]
    point = reader.points["home"]
    if (len(home) != 1 or home[0].score < .95 or dist(home[0].center, point) > 16
            or not unique_button(region("nav_solo"), {"单人模式"})
            or not (unique_button(region("nav_shop"), {"商店"}) or unique_button(region("nav_park"), {"乐园"}))):
        return None
    return Screen("menu", page.frame, page.captured, page.account, status=title, button=point)
