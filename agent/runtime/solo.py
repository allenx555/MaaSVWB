"""One match per call. Eligibility, navigation and settlement belong to the mode."""
from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Callable
import json
from pathlib import Path
import re

from battle_engine.policy import BattlePolicy
from battle_engine.objectives import BattleGoals
from battle_engine.repository import BattleProfileRepository, CardCatalogRepository
from daily.screen import Point, Word
from pipeline_nodes import DUNGEON_RETURN
from routine.config import SOLO_MODES
from routine.journal import Blocked
from runtime.backend import MaaBackend
from runtime.battle_runner import (
    BattleOutcome, BattleRunner, DUNGEON_SETTLEMENT, PRACTICE_SETTLEMENT, QUEST_SETTLEMENT, Settlement,
    recognize_outcome,
)
from runtime.dungeon_runner import DungeonRunner
from runtime.dungeon_session import DungeonSession
from runtime.navigation import LiveScreen, Navigator, Replay, Simulation
from runtime.paths import find_resource_root, resolve_project_root
from runtime.runner import _load_layout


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


def enter_dungeon(nav: Navigator, before_start: Callable[[], str]) -> None:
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
    nav.input(deck, "play_dungeon", deck.button, before_start=before_start)


def available_modes(nav: Navigator) -> set[str]:
    if isinstance(nav.io, Simulation):
        return set(SOLO_MODES)
    return {name for name in VERIFIED_MODES if nav.io.supports("play_" + name)}


class _ReplaySettlement:
    """Use recorded OCR for the same settlement nodes without running a controller."""
    def __init__(self, io: Replay, root: Path):
        self.io = io
        self.nodes = {}
        for name in ("battle", "dungeon"):
            path = find_resource_root(root) / "pipeline" / f"{name}.json"
            self.nodes.update(json.loads(path.read_text(encoding="utf-8")))
        self.words = [Word.from_ocr(*entry) for entry in io.steps[0]["ocr"]]

    def _hit(self, node: str) -> Point | None:
        rule = self.nodes[node]
        if rule["recognition"] != "OCR":
            raise Blocked("回放不支持当前结算识别方式")
        x, y, width, height = rule["roi"]
        expected = rule["expected"]
        patterns = [expected] if isinstance(expected, str) else expected
        for word in self.words:
            cx, cy = word.center
            if (word.score >= rule["threshold"] and x <= cx < x + width and y <= cy < y + height
                    and any(re.search(pattern, word.text) for pattern in patterns)):
                return word.center
        return None

    def verify(self, node: str, frame) -> bool:
        return self._hit(node) is not None

    def tap_recognition(self, node: str, timeout_ms: int) -> bool:
        point = self._hit(node)
        return bool(node == DUNGEON_RETURN and point and self.io.consume("return_dungeon", point))


def play_one(nav: Navigator, mode: str, before_start: Callable[[], str], *,
             on_started: Callable[[], None],
             on_settled: Callable[[BattleOutcome], None],
             goals: BattleGoals = BattleGoals()) -> BattleOutcome:
    nav.check()
    if mode not in available_modes(nav):
        raise Blocked("单人玩法尚未校准")
    if isinstance(nav.io, Simulation):
        before_start()
        on_started()
        result = nav.io.play_one(mode)
        outcome = BattleOutcome(result) if result in {"victory", "defeat", "settled"} else BattleOutcome.UNKNOWN
        if outcome != BattleOutcome.UNKNOWN:
            on_settled(outcome)
        nav.check()
        return outcome
    binding = MODES[mode]
    root = resolve_project_root()

    def enter() -> None:
        enter_dungeon(nav, before_start)
        on_started()

    if isinstance(nav.io, LiveScreen):
        layout = _load_layout(root)
        backend = MaaBackend(nav.io.backend.context, layout, checkpoint=nav.check)
        cards = CardCatalogRepository.for_project(root).load()
        profile = BattleProfileRepository.for_project(root, cards).load(binding.profile)
        supplements = DUNGEON_SUPPLEMENTS if mode == "dungeon" else frozenset()
        policy = BattlePolicy(profile, cards, supplemental_cards=supplements)
        battle = BattleRunner(backend, layout, cards, policy, settlement=binding.settlement, goals=goals)
        if mode == "dungeon":
            dungeon = DungeonRunner(backend, layout, battle, DungeonSession(1))
            outcome = dungeon.play_one(enter=enter)
    elif isinstance(nav.io, Replay) and mode == "dungeon":
        enter()
        result = nav.io.read()
        if result.account and result.account != nav.journal.account:
            raise Blocked("结算画面账号已变化")
        backend = _ReplaySettlement(nav.io, root)
        outcome = recognize_outcome(backend, binding.settlement, result) or BattleOutcome.UNKNOWN
    else:
        raise Blocked("不支持的单人控制器")
    if mode == "dungeon":
        if outcome != BattleOutcome.UNKNOWN:
            on_settled(outcome)
            nav.check()
            if not backend.tap_recognition(DUNGEON_RETURN, 15_000):
                raise Blocked("地城已结算，未能从结算页返回")
    else:
        menu = nav.goto("solo")
        nav.input(menu, binding.entry, dict(menu.options).get(binding.entry))
        entry = nav.observe({binding.entry})
        if entry.status != "free":
            raise Blocked("无法确认单人玩法开放且无需消耗")
        nav.input(entry, "play_" + mode, entry.button, before_start=before_start)
        on_started()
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
