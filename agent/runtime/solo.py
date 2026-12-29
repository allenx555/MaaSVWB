"""One daily dungeon match, from verified entry through settlement and return."""
from __future__ import annotations

from collections.abc import Callable
import json
from pathlib import Path
import re

from battle_engine.policy import BattlePolicy
from battle_engine.strategies import BattleOptions
from battle_engine.objectives import BattleGoals
from battle_engine.repository import BattleProfileRepository, CardCatalogRepository
from daily.screen import Point, Word
from pipeline_nodes import DUNGEON_RETURN
from routine.device import Blocked, ItemBlocked
from runtime.backend import MaaBackend
from runtime.battle_runner import (
    BattleOutcome, BattleRunner, DUNGEON_SETTLEMENT, recognize_outcome,
)
from runtime.dungeon_runner import DungeonRunner
from runtime.dungeon_session import DungeonSession
from runtime.navigation import LiveScreen, Navigator, Replay
from runtime.paths import find_resource_root, load_layout, resolve_project_root


# The in-game deck selector only confirms the class. Some accounts use the
# starter Nightmare cards instead of the configured aggro list. Allow only
# individually checked, untargeted plays here, never the zero-cost OCR catalog.
DUNGEON_SUPPLEMENTS = frozenset({
    "10001110", "10001130", "10002110",  # 不屈的剑斗士、激震的歌利亚、煌响使者
    "10051120", "10052110", "10052120",  # 黑夜鬼人、魅惑的魅魔、多情的唤灵师
    "11152310",  # 怪物的复活
})


DAILY_DUNGEON_OPTIONS = BattleOptions(
    extra_cards=DUNGEON_SUPPLEMENTS,
    trust_profile_deck=False,
    strict_mulligan=True,
    keep_extra_one_drops=True,
    require_self_damage_hp=True,
    skip_targeted_evolution=True,
)


def enter_dungeon(nav: Navigator, before_start: Callable[[], str]) -> None:
    menu = nav.goto("solo")
    if menu.status != "computer":
        raise ItemBlocked("没有确认电脑对战入口")
    nav.input(menu, "computer", menu.button)
    computer = nav.observe({"computer"})
    nav.input(computer, "dungeon", computer.button)
    dungeon = nav.observe({"dungeon"})
    if dungeon.status != "ready":
        raise ItemBlocked("地城第一层关卡不可用")
    nav.input(dungeon, "dungeon_first", dungeon.button)
    stage = nav.observe({"stage"})
    nav.input(stage, "challenge_stage", stage.button)
    deck = nav.observe({"deck_choice", "deck_confirm"})
    if deck.page == "deck_choice":
        nav.input(deck, "select_deck", deck.button)
        deck = nav.observe({"deck_confirm"})
    if not deck.button:
        raise ItemBlocked("没有确认地城开局按钮")
    nav.input(deck, "play_dungeon", deck.button, before_start=before_start)


def available_modes(nav: Navigator) -> set[str]:
    return {"dungeon"} if nav.io.supports("play_dungeon") else set()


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

    def probe(self, node: str, frame) -> bool:
        return self._hit(node) is not None

    verify = probe

    def tap_recognition(self, node: str, timeout_ms: int) -> bool:
        point = self._hit(node)
        return bool(node == DUNGEON_RETURN and point and self.io.consume("return_dungeon", point))


def play_one(nav: Navigator, mode: str, before_start: Callable[[], str], *,
             on_started: Callable[[], None],
             on_settled: Callable[[BattleOutcome], None],
             goals: BattleGoals = BattleGoals()) -> BattleOutcome:
    nav.check()
    if mode not in available_modes(nav):
        raise ItemBlocked("单人玩法尚未校准")
    root = resolve_project_root()

    def enter() -> None:
        enter_dungeon(nav, before_start)
        on_started()

    if isinstance(nav.io, LiveScreen):
        layout = load_layout(root)
        backend = MaaBackend(nav.io.backend.context, layout, checkpoint=nav.check)
        cards = CardCatalogRepository.for_project(root).load()
        profile = BattleProfileRepository.for_project(root, cards).load("aggro_nightmare")
        policy = BattlePolicy(profile, cards, options=DAILY_DUNGEON_OPTIONS)
        battle = BattleRunner(backend, layout, cards, policy, goals=goals)
        outcome = DungeonRunner(backend, layout, battle, DungeonSession(1)).play_one(enter=enter)
    elif isinstance(nav.io, Replay):
        enter()
        result = nav.io.read()
        if result.account and result.account != nav.journal.account:
            raise Blocked("结算画面账号已变化")
        if result.page in {"blocked", "reconnect"}:
            return BattleOutcome.UNKNOWN
        backend = _ReplaySettlement(nav.io, root)
        outcome = recognize_outcome(backend, DUNGEON_SETTLEMENT, result) or BattleOutcome.UNKNOWN
    else:
        raise Blocked("不支持的单人控制器")
    if outcome == BattleOutcome.UNKNOWN:
        return outcome
    on_settled(outcome)
    nav.check()
    if not backend.tap_recognition(DUNGEON_RETURN, 15_000):
        raise Blocked("地城已结算，未能从结算页返回")
    returned = nav.observe({"home", "solo", "computer", "park", "dungeon"}, extra_reads=12)
    if returned.page == "park":
        nav.exit_park(returned)
    return outcome
