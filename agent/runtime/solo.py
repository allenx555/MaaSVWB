"""One match per call. Eligibility, navigation and settlement belong to the mode."""
from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Callable

from battle_engine.policy import BattlePolicy
from battle_engine.objectives import BattleGoals
from battle_engine.repository import BattleProfileRepository, CardCatalogRepository
from pipeline_nodes import DUNGEON_RETURN
from routine.config import SOLO_MODES
from routine.journal import Blocked
from runtime.backend import MaaBackend
from runtime.battle_runner import (
    BattleOutcome, BattleRunner, DUNGEON_SETTLEMENT, PRACTICE_SETTLEMENT, QUEST_SETTLEMENT, Settlement,
)
from runtime.dungeon_runner import DungeonRunner
from runtime.dungeon_session import DungeonSession
from runtime.navigation import LiveScreen, Navigator, Replay
from runtime.runner import _load_layout, resolve_project_root


@dataclass(frozen=True)
class Mode:
    settlement: Settlement
    profile: str
    entry: str


# Entries and battle profiles are code-owned. Do not let a preset turn a
# replay-only route into live input. Each binding needs real goal-change evidence.
MODES = {
    "practice": Mode(PRACTICE_SETTLEMENT, "aggro_nightmare", "practice"),
    "quest": Mode(QUEST_SETTLEMENT, "aggro_nightmare", "quest"),
    "dungeon": Mode(DUNGEON_SETTLEMENT, "aggro_nightmare", "dungeon"),
}
VERIFIED_MODES = frozenset({"dungeon"})

# The in-game deck selector only confirms the class. Some accounts use the
# starter Nightmare cards instead of the configured aggro list. Allow only
# individually checked, untargeted plays here, never the zero-cost OCR catalog.
DUNGEON_SUPPLEMENTS = frozenset({
    "10001110", "10001130", "10002110",  # 不屈的剑斗士、激震的歌利亚、煌响使者
    "10051120", "10052110", "10052120",  # 黑夜鬼人、魅惑的魅魔、多情的唤灵师
    "11152310",  # 怪物的复活
})


def enter_dungeon(nav: Navigator, before_start: Callable[[], None]) -> None:
    menu = nav.goto("solo")
    if menu.status != "computer":
        raise Blocked("没有确认电脑对战入口")
    nav.input(menu, "computer", menu.button)
    computer = nav.observe({"computer"})
    nav.input(computer, "dungeon", computer.button)
    dungeon = nav.observe({"dungeon"})
    if dungeon.status != "ready":
        raise Blocked("地城第一层关卡不可用")
    nav.input(dungeon, "dungeon_first", dungeon.button)
    stage = nav.observe({"stage"})
    nav.input(stage, "challenge_stage", stage.button)
    deck = nav.observe({"deck_choice", "deck_confirm"})
    if deck.page == "deck_choice":
        nav.input(deck, "select_deck", deck.button)
        deck = nav.observe({"deck_confirm"})
    if not deck.button:
        raise Blocked("没有确认地城开局按钮")
    before_start()
    nav.input(deck, "play_dungeon", deck.button)


def available_modes(nav: Navigator) -> set[str]:
    if isinstance(nav.io, Replay):
        return set(SOLO_MODES)
    return {name for name in VERIFIED_MODES if nav.io.supports("play_" + name)}


def play_one(nav: Navigator, mode: str, before_start: Callable[[], None], *,
             on_settled: Callable[[BattleOutcome], None],
             goals: BattleGoals = BattleGoals()) -> BattleOutcome:
    nav.check()
    if mode not in available_modes(nav):
        raise Blocked("单人玩法尚未校准")
    if isinstance(nav.io, Replay):
        before_start()
        result = nav.io.play_one(mode)
        outcome = BattleOutcome(result) if result in {"victory", "defeat", "settled"} else BattleOutcome.UNKNOWN
        if outcome != BattleOutcome.UNKNOWN:
            on_settled(outcome)
        nav.check()
        return outcome
    if not isinstance(nav.io, LiveScreen):
        raise Blocked("不支持的单人控制器")

    binding = MODES[mode]
    root = resolve_project_root()
    layout = _load_layout(root)
    backend = MaaBackend(nav.io.backend.context, layout, checkpoint=nav.check)
    cards = CardCatalogRepository.for_project(root).load()
    profile = BattleProfileRepository.for_project(root, cards).load(binding.profile)
    supplements = DUNGEON_SUPPLEMENTS if mode == "dungeon" else frozenset()
    policy = BattlePolicy(profile, cards, supplemental_cards=supplements)
    battle = BattleRunner(backend, layout, cards, policy, settlement=binding.settlement, goals=goals)
    if mode == "dungeon":
        dungeon = DungeonRunner(backend, layout, battle, DungeonSession(1))
        outcome = dungeon.play_one(enter=lambda: enter_dungeon(nav, before_start))
        if outcome != BattleOutcome.UNKNOWN:
            on_settled(outcome)
            if not backend.tap_recognition(DUNGEON_RETURN, 15_000):
                raise Blocked("地城已结算，未能从结算页返回")
    else:
        menu = nav.goto("solo")
        nav.input(menu, binding.entry, dict(menu.options).get(binding.entry))
        entry = nav.observe({binding.entry})
        if entry.status != "free":
            raise Blocked("无法确认单人玩法开放且无需消耗")
        before_start()
        nav.input(entry, "play_" + mode, entry.button)
        battle.reset_tracker()
        outcome = battle.run()
        if outcome != BattleOutcome.UNKNOWN:
            result = nav.observe({mode + "_result"})
            if result.status != outcome.value:
                raise Blocked("单人结算证据不一致")
            on_settled(outcome)
            nav.input(result, "return_solo", result.button)
    if outcome != BattleOutcome.UNKNOWN:
        returned = nav.observe({"home", "solo", "computer", "park", binding.entry}, extra_reads=12)
        if returned.page == "park":
            nav.exit_park(returned)
    return outcome
