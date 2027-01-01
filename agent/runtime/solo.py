"""One daily dungeon match, from verified entry through settlement and return."""
from __future__ import annotations

from collections.abc import Callable
import json
from pathlib import Path
import re

from battle_engine.objectives import BattleGoals
from battle_engine.repository import BattleProfileRepository, CardCatalogRepository
from daily.dungeon_pages import moved_toward_start
from daily.screen import Point, Screen, Word
from pipeline_nodes import DUNGEON_RETURN
from routine.config import DungeonDeck
from routine.device import Blocked, ItemBlocked
from runtime.backend import MaaBackend
from runtime.battle_runner import (
    BattleOutcome, BattleRunner, DUNGEON_SETTLEMENT, recognize_outcome,
)
from runtime.dungeon_runner import DungeonRunner
from runtime.dungeon_selection import matched_policy, select_deck
from runtime.dungeon_session import DungeonSession
from runtime.events import emit_event
from runtime.navigation import LiveScreen, Navigator, Replay
from runtime.paths import find_resource_root, load_layout, resolve_project_root


def _first_stage(nav: Navigator) -> Screen:
    # The two first-visit pages are only actionable immediately after entry.
    dungeon = nav.observe({"dungeon", "dungeon_welcome"})
    if dungeon.page == "dungeon_welcome":
        nav.input(dungeon, "next_dungeon_intro", dungeon.button)
        explanation = nav.observe({"dungeon_shop_intro"})
        nav.input(explanation, "close_dungeon_intro", explanation.button)
        dungeon = nav.observe({"dungeon"})
    for attempt in range(8):
        if dungeon.status != "scrolled":
            break
        if attempt == 0:
            emit_event("navigation", "正在滑回地城第 1 层关卡 1")
        previous = dungeon
        nav.scroll_dungeon(dungeon)
        dungeon = nav.observe({"dungeon"}, extra_reads=6)
        if dungeon.status == "scrolled" and not moved_toward_start(previous, dungeon):
            raise ItemBlocked("地城列表未继续向前移动，请手动滑回第 1 层关卡 1 后重试")
    if dungeon.status == "scrolled":
        raise ItemBlocked("滑动后仍未找到地城第 1 层关卡 1，已停止查找")
    if dungeon.status != "ready":
        raise ItemBlocked("地城第一层关卡不可用")
    return dungeon


def prepare_dungeon(nav: Navigator) -> tuple[Screen, str]:
    """Stop at the verified confirmation dialog so the policy is ready before starting."""
    menu = nav.goto("solo")
    if menu.status != "computer":
        raise ItemBlocked("没有确认电脑对战入口")
    nav.input(menu, "computer", menu.button)
    computer = nav.observe({"computer"})
    nav.input(computer, "dungeon", computer.button)
    dungeon = _first_stage(nav)
    nav.input(dungeon, "dungeon_first", dungeon.button)
    stage = nav.observe({"stage"})
    nav.input(stage, "challenge_stage", stage.button)
    plan = nav.journal.plan
    return select_deck(nav, DungeonDeck(plan.deck_format, plan.deck_name))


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
    if not isinstance(nav.io, (LiveScreen, Replay)):
        raise Blocked("不支持的单人控制器")
    root = resolve_project_root()
    deck, deck_format = prepare_dungeon(nav)

    def enter() -> None:
        nav.input(deck, "play_dungeon", deck.button, before_start=before_start)
        on_started()

    if isinstance(nav.io, LiveScreen):
        layout = load_layout(root)
        backend = MaaBackend(nav.io.backend.context, layout, checkpoint=nav.check)
        cards = CardCatalogRepository.for_project(root).load()
        policy = matched_policy(BattleProfileRepository.for_project(root, cards), deck, deck_format)
        battle = BattleRunner(backend, layout, cards, policy, goals=goals)
        outcome = DungeonRunner(backend, layout, battle, DungeonSession(1)).play_one(enter=enter)
    else:
        enter()
        result = nav.io.read()
        if result.account and result.account != nav.journal.account:
            raise Blocked("结算画面账号已变化")
        if result.page in {"blocked", "reconnect"}:
            return BattleOutcome.UNKNOWN
        backend = _ReplaySettlement(nav.io, root)
        outcome = recognize_outcome(backend, DUNGEON_SETTLEMENT, result) or BattleOutcome.UNKNOWN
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
