"""Shared dungeon list navigation and deck selection for both entry points."""
from __future__ import annotations

from typing import Protocol

from battle_engine.models import DEFAULT_DUNGEON_PROFILE, NIGHTMARE_PROFILE
from battle_engine.policy import BattlePolicy
from battle_engine.repository import BattleProfileRepository
from battle_engine.strategies import BattleOptions
from daily.dungeon_deck import class_alias, normalize_name
from daily.dungeon_pages import moved_toward_start
from daily.observation import Reader
from daily.screen import Point, Screen
from routine.config import DungeonDeck
from routine.device import Blocked, ItemBlocked
from runtime.events import emit_event


_FORMAT_LABEL = {"unlimited": "无限制", "ranked": "阶位"}

# Even an exact 快梦 name does not prove the deck list. Only supplement
# the aggro policy with individually checked, untargeted starter cards.
DUNGEON_SUPPLEMENTS = frozenset({
    "10001110", "10001130", "10002110",  # 不屈的剑斗士、激震的歌利亚、煌响使者
    "10051120", "10052110", "10052120",  # 黑夜鬼人、魅惑的魅魔、多情的唤灵师
    "11152310",  # 怪物的复活
})


NIGHTMARE_OPTIONS = BattleOptions(
    extra_cards=DUNGEON_SUPPLEMENTS,
    trust_profile_deck=False,
    strict_mulligan=True,
    keep_extra_one_drops=True,
    require_self_damage_hp=True,
    skip_targeted_evolution=True,
)


class DungeonRewind:
    """Track only the stable lists that authorised a drag in this entry attempt."""

    def __init__(self) -> None:
        self.previous: Screen | None = None
        self.drags = 0

    def before_drag(self, page: Screen) -> None:
        if page.page != "dungeon" or page.status != "scrolled" or not page.dungeon_row:
            raise Blocked("未确认可滑动的地城关卡列表")
        if self.previous is None:
            emit_event("navigation", "正在滑回地城第 1 层关卡 1")
        elif not moved_toward_start(self.previous, page):
            raise ItemBlocked("地城列表未继续向前移动，请手动滑回第 1 层关卡 1 后重试")
        if self.drags >= 8:
            raise ItemBlocked("滑动后仍未找到地城第 1 层关卡 1，已停止查找")
        self.previous = page
        self.drags += 1


class DeckNavigation(Protocol):
    reader: Reader

    def observe(self, pages: set[str], *, extra_reads: int = 0, status: str | None = None) -> Screen: ...
    def input(self, screen: Screen, action: str, point: Point | None) -> None: ...


def _open_format(nav: DeckNavigation, grid: Screen, target: str) -> Screen:
    if grid.status == target:
        return grid
    tab = dict(grid.deck_tabs).get(target)
    if not tab:
        raise Blocked("未能确认地城牌组的赛制标签，未切换")
    nav.input(grid, "switch_deck_format", tab)
    return nav.observe({"deck_choice"}, status=target, extra_reads=4)


def _grid_name(grid: Screen, name: str) -> str:
    names = [label for label, _ in grid.options]
    if name in names:
        return name
    # Only use the default class spelling as a fallback when no literal name matches.
    alias = class_alias(name)
    return next((label for label in names if class_alias(label) == alias), "")


def _preferred_name(grid: Screen, preference: DungeonDeck) -> str:
    if grid.status != preference.format or not preference.name.strip():
        return ""
    name = normalize_name(preference.name)
    # OCR can omit spaces typed in settings. Never discard spaces read on either screen.
    return _grid_name(grid, name) or _grid_name(grid, "".join(name.split()))


def _choose_deck(nav: DeckNavigation, grid: Screen, preference: DungeonDeck) -> tuple[Screen, str, Point]:
    if preference.name.strip() and preference.format == "ranked":
        grid = _open_format(nav, grid, "ranked")
        target = _preferred_name(grid, preference)
        for name, point in grid.options:
            if name == target:
                return grid, name, point

    grid = _open_format(nav, grid, "unlimited")
    if grid.options:
        target = _preferred_name(grid, preference)
        # Equal priorities keep the visible order, including when 快梦 is missing.
        return grid, *min(grid.options, key=lambda tile: (tile[0] != target, tile[0] != "快梦"))

    # Re-read the ranked grid after switching back. Never click a saved position.
    grid = _open_format(nav, grid, "ranked")
    if not grid.options:
        raise Blocked("地城无限制和阶位当前页均未识别到可用牌组，请检查名称和缺卡提示")
    return grid, *grid.options[0]


def select_deck(nav: DeckNavigation, preference: DungeonDeck) -> tuple[Screen, str]:
    """Only the verified dialog and the selected grid can determine the battle strategy."""
    grid = nav.observe({"deck_choice", "deck_confirm"})
    if grid.page == "deck_confirm":
        # The remembered deck's dialog doesn't show its format. Its cover opens
        # the selector, while the adjacent 确认牌组 button opens deck details.
        nav.input(grid, "open_deck_list", nav.reader.points["open_deck_list"])
        grid = nav.observe({"deck_choice"})
    grid, selected, point = _choose_deck(nav, grid, preference)
    if sum(name == selected for name, _ in grid.options) > 1:
        raise Blocked(f"地城当前页有多副同名牌组「{selected}」，请先改名，未开局")
    nav.input(grid, "select_deck", point)
    deck = nav.observe({"deck_confirm"})
    if not deck.deck_name:
        raise Blocked("无法核对地城牌组名称，未开局")
    if selected != _grid_name(grid, deck.deck_name):
        raise Blocked("地城确认页的牌组名称与所选牌组不一致，未开局")
    if not deck.button:
        raise ItemBlocked("没有确认地城开局按钮")
    requested = preference.name.strip()
    if requested and selected != _preferred_name(grid, preference):
        emit_event("navigation", f"当前页没有可用的{_FORMAT_LABEL[preference.format]}「{requested}」，"
                   f"已自动改选{_FORMAT_LABEL[grid.status]}「{selected}」")
    return deck, grid.status


def matched_policy(profiles: BattleProfileRepository, deck: Screen, deck_format: str) -> BattlePolicy:
    nightmare = deck_format == "unlimited" and deck.deck_name == "快梦"
    profile = profiles.load(NIGHTMARE_PROFILE if nightmare else DEFAULT_DUNGEON_PROFILE)
    options = NIGHTMARE_OPTIONS if nightmare else BattleOptions(trust_profile_deck=False)
    emit_event("navigation", f"地城 · {_FORMAT_LABEL[deck_format]}「{deck.deck_name}」 · {profile.name}")
    return BattlePolicy(profile, profiles.catalog, options=options)
