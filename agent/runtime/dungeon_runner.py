from __future__ import annotations

import logging
import time
from collections.abc import Callable
from functools import partial

from maa.context import Context

from battle_engine.policy import BattlePolicy
from battle_engine.repository import BattleProfileRepository, CardCatalogRepository
from daily.screen import Point, Screen
from pipeline_nodes import (
    BATTLE_INTERRUPTION,
    DUNGEON_BLOCKED,
    DUNGEON_CHALLENGE,
    DUNGEON_DECK_CONFIRM,
    DUNGEON_FIRST,
    DUNGEON_LIST,
    DUNGEON_REPLAY,
    DUNGEON_RETURN,
    DUNGEON_SHIFTED,
)
from routine.config import DungeonDeck
from routine.device import Blocked, current_platform
from solution_engine.layout import BoardLayout
from solution_engine.models import SolutionError

from .backend import MaaBackend
from .battle_runner import BattleOutcome, BattleRunner
from .dungeon_selection import DungeonRewind, matched_policy, select_deck
from .dungeon_session import DungeonSession, DungeonSettlementAction
from .events import emit_event
from .i18n import tr
from .navigation import LiveScreen
from .paths import load_layout, resolve_project_root
from .solo_menu import open_solo_list


LOGGER = logging.getLogger("maasvwb.dungeon")


def _check_conflicts(backend: MaaBackend, frame) -> None:
    blocked = backend.probe(DUNGEON_BLOCKED, frame)
    if blocked is None:
        raise SolutionError("未能排除地城冲突提示，已停止地城试炼")
    if blocked or backend.probe(BATTLE_INTERRUPTION, frame) is not False:
        raise SolutionError("检测到其他对战模式、消费或不可用提示，已停止地城试炼")


class _DeckNavigation:
    """Only handle the selector opened by this challenge, without daily login or reward actions."""

    def __init__(self, backend: MaaBackend, deadline: float):
        self.backend = backend
        self.reader = backend.menu_reader
        self.io = LiveScreen(backend, self.reader)
        self.deadline = deadline
        self.last_frame = 0

    def _check(self) -> None:
        if self.backend.is_stopping() or time.monotonic() >= self.deadline:
            raise SolutionError("地城试炼已停止或选牌超时")

    def observe(self, pages: set[str], *, extra_reads: int = 0, status: str | None = None) -> Screen:
        previous = None
        self.last_frame = 0
        for _ in range(12 + extra_reads):
            self._check()
            captured = time.monotonic()
            image = self.backend.capture_frame()
            if image is not None:
                _check_conflicts(self.backend, image)
                page = self.io.read_frame(image, captured)
                if page.page == "blocked":
                    raise Blocked("选牌时检测到异常提示，未开局")
                if (page.page in pages and page.status != "loading"
                        and (status is None or status == page.status)
                        and previous and previous.agrees_with(page)
                        and (page.page != "deck_confirm" or self.backend.verify(DUNGEON_DECK_CONFIRM, image))):
                    self.last_frame = page.frame
                    return page
                previous = page
            else:
                previous = None
            time.sleep(0.3)
        raise Blocked("未能连续确认地城选牌页面或赛制，未开局")

    def input(self, screen: Screen, action: str, point: Point | None) -> None:
        self._check()
        if (not point or not self.last_frame or screen.frame != self.last_frame
                or time.monotonic() - screen.captured > 4):
            raise Blocked("缺少有效的地城选牌画面或按钮，未点击")
        self.last_frame = 0
        if not self.io.tap(action, point):
            raise Blocked("地城选牌操作未确认，已停止")
        time.sleep(0.65)


class DungeonRunner:
    """负责地城入口、牌组确认和战后连战，不包含基础对战逻辑。"""

    def __init__(
        self,
        backend: MaaBackend,
        layout: BoardLayout,
        battle_runner: BattleRunner | None,
        session: DungeonSession,
        *,
        choose_deck: Callable[[float], BattleRunner] | None = None,
    ) -> None:
        self.backend = backend
        self.layout = layout
        self.battle_runner = battle_runner
        self.session = session
        self.choose_deck = choose_deck
        self._previous_list: Screen | None = None
        self._rewind = DungeonRewind()

    def play_one(self, *, enter: Callable[[], None] | None = None) -> BattleOutcome:
        """Stop at settlement. The caller owns persistence and return navigation."""
        if self.battle_runner is not None:
            self.battle_runner.reset_tracker()
        if enter is None:
            self._enter_or_resume_battle()
        else:
            enter()
        if self.battle_runner is None:
            raise SolutionError("未确认地城牌组和策略，已停止")
        return self.battle_runner.run()

    def run(self) -> None:
        enter = None
        while True:
            outcome = self.play_one(enter=enter)
            if outcome is BattleOutcome.VICTORY:
                action = self.session.record_victory()
                emit_event(
                    "dungeon",
                    tr("runner.winsDetail", self.session.victories, self.session.battle_count),
                    state="progress",
                )
            elif outcome is BattleOutcome.DEFEAT:
                action = self.session.record_defeat()
                emit_event(
                    "dungeon",
                    tr("runner.matchLostConsecutiveLosses", self.session.consecutive_failures),
                    state="progress",
                )
            else:
                action = self.session.record_unknown()

            if action is DungeonSettlementAction.RETURN_TO_DUNGEON:
                if not self.backend.tap_recognition(DUNGEON_RETURN, 15_000):
                    raise SolutionError("达到目标胜场后未能点击返回乐园（返回地城）")
                LOGGER.info("地城目标已完成：%d 场胜利", self.session.victories)
                return
            if action is DungeonSettlementAction.STOP:
                if outcome in (BattleOutcome.UNKNOWN, BattleOutcome.SETTLED):
                    raise SolutionError("无法确认战斗结算状态，已安全停止")
                raise SolutionError("连续失败超过两次，已停止地城试炼")
            # Only this loop may advance from a just-confirmed result. A new
            # invocation (including after interruption) always starts cold.
            enter = partial(self._enter_or_resume_battle, replay=True)

    def _enter_or_resume_battle(self, *, replay: bool = False) -> None:
        deadline = time.monotonic() + 120
        self._previous_list = None
        self._rewind = DungeonRewind()
        stage_clicked = False
        challenged = False
        deck_confirmed = False
        replay_attempts = 0
        # Loading frames can precede the first readable menu. Never restart
        # navigation once it has sent input or the dungeon list is visible.
        menu_reads = 0 if replay else 8
        while time.monotonic() < deadline:
            if self.backend.is_stopping():
                raise SolutionError("地城试炼已停止")
            captured = time.monotonic()
            frame = self.backend.capture_frame()
            if frame is None:
                self._previous_list = None
                time.sleep(0.5)
                continue
            listed = not replay and not challenged and self.backend.verify(DUNGEON_LIST, frame)
            if listed or self._previous_list is not None or self._rewind.drags:
                menu_reads = 0
            elif menu_reads:
                menu_reads -= 1
                if open_solo_list(self.backend, frame, DUNGEON_LIST):
                    menu_reads = 0
                    continue
            _check_conflicts(self.backend, frame)
            if BattleRunner.is_start_state(self.backend, frame):
                if deck_confirmed or replay_attempts:
                    return
                raise SolutionError("无法确认当前对局属于本次地城试炼，请返回地城关卡列表重新开始")
            if self.backend.verify(DUNGEON_REPLAY, frame):
                if not replay:
                    raise SolutionError("本次会话尚未完成地城对局，不能从结算页再战")
                if not self.backend.verify(DUNGEON_RETURN, frame):
                    time.sleep(0.5)
                    continue
                if replay_attempts >= 3:
                    raise SolutionError("点击再战 3 次后仍停留在结算页，未能进入下一场")
                replay_attempts += 1
                LOGGER.info("[连战] 点击再战按钮中心（第 %d/3 次），等待下一场", replay_attempts)
                # Settlement animation can move the OCR text outside the button.
                # Use OCR only as a gate, and keep the stable hit target in layout.
                if not self.backend.tap(*self.layout.fixed_point("dungeon_replay")):
                    raise SolutionError("结算后点击再战失败")
                time.sleep(3.0)
                continue
            if replay or deck_confirmed:
                time.sleep(0.5)
                continue
            if challenged:
                deck = self.backend.recognize(DUNGEON_DECK_CONFIRM, frame=frame)
                if deck and deck.hit:
                    self._tap_button(deck.box, "确认当前牌组")
                    deck_confirmed = True
                    time.sleep(4.0)
                    continue
            elif self.backend.probe(DUNGEON_DECK_CONFIRM, frame) is not False:
                # The stage and challenge button can still be visible behind
                # the dialog. They do not prove this session opened it.
                raise SolutionError("未确认地城模式，请返回地城关卡列表重新开始")
            else:
                # The stage and the button must belong to this exact frame.
                challenge = self.backend.recognize(DUNGEON_CHALLENGE, frame=frame)
                if challenge is None:
                    raise SolutionError("未能确认地城挑战按钮状态，已停止地城试炼")
                if challenge.hit:
                    if not listed or (self._rewind.drags and not stage_clicked):
                        raise SolutionError("未确认地城模式，请返回地城关卡列表重新开始")
                    if self._rewind.drags:
                        # The generic challenge node accepts any numbered stage.
                        # Reuse the daily floor-one check on this exact frame.
                        stage = LiveScreen(self.backend, self.backend.menu_reader).read_frame(frame, captured)
                        if stage.page != "stage" or not stage.button or time.monotonic() - captured > 4:
                            raise SolutionError("未能确认已选中地城第 1 层关卡 1，未点击挑战")
                    self._tap_button(challenge.box, "点击地城挑战按钮")
                    challenged = True
                    time.sleep(1.0)
                    if self.choose_deck is not None:
                        self.battle_runner = self.choose_deck(deadline)
                        deck_confirmed = True
                    continue
                if not stage_clicked and self._select_first_stage(frame, listed=listed):
                    stage_clicked = True
                    time.sleep(1.0)
                    continue
            time.sleep(0.5)
        raise SolutionError("120 秒内未能进入地城战斗")

    def _select_first_stage(self, frame, *, listed: bool = True) -> bool:
        if current_platform().pc:
            menus = LiveScreen(self.backend, self.backend.menu_reader)
            page = menus.read_solo_menu(frame, "dungeon")
            previous, self._previous_list = self._previous_list, page
            if not page or page.page != "dungeon" or time.monotonic() - page.captured > 4:
                self._previous_list = None
                return False
            # A floor title at the edge only permits a verified drag. Wait for
            # two agreeing frames before each drag and again before tapping.
            if page.status == "scrolled" or self._rewind.drags:
                if not previous or not previous.agrees_with(page):
                    return False
            if page.status == "scrolled":
                self._rewind.before_drag(page)
                self._previous_list = None
                if not menus.scroll_dungeon():
                    raise SolutionError("地城列表滑动结果未确认，已停止")
                time.sleep(0.4)  # The entry loop waits another 0.5s before reading.
                return False
            if not listed or page.status != "ready" or not page.button:
                return False
            LOGGER.info("[入口] 选择已核对的地城关卡1")
            menus.validate("dungeon_first", page.button)
            if not self.backend.tap(*page.button):
                raise SolutionError("点击地城关卡失败")
            return True
        if not listed:
            return False
        if self.backend.verify(DUNGEON_FIRST, frame):
            LOGGER.info("[入口] 选择当前第一个地城关卡")
            if not self.backend.tap(*self.layout.fixed_point("dungeon_stage_first")):
                raise SolutionError("点击地城关卡失败")
            return True
        shifted = self.backend.recognize(DUNGEON_SHIFTED, frame=frame)
        if not shifted or not shifted.hit:
            return False
        self._tap_button(shifted.box, "选择左侧地城关卡1")
        return True

    def _tap_button(self, box, action: str) -> None:
        if box is None or not self.backend.tap(box.x + box.w // 2, box.y + box.h // 2):
            raise SolutionError(f"{action}失败")


def run_dungeon(
    context: Context,
    profile_id: str | None,
    battle_count: int,
    deck_code: str | None = None,
    *, deck: DungeonDeck | None = None,
    checkpoint: Callable[[], None] | None = None,
    before_first_input: Callable[[], None] | None = None,
) -> None:
    project_root = resolve_project_root()
    catalog = CardCatalogRepository.for_project(project_root).load()
    profiles = BattleProfileRepository.for_project(project_root, catalog)
    layout = load_layout(project_root)
    backend = MaaBackend(context, layout, checkpoint=checkpoint, before_first_input=before_first_input)
    session = DungeonSession(battle_count=battle_count)
    if deck is not None:
        def choose_deck(deadline: float) -> BattleRunner:
            nav = _DeckNavigation(backend, deadline)
            confirmed, series = select_deck(nav, deck)
            policy = matched_policy(profiles, confirmed, series)
            battle = BattleRunner(backend, layout, catalog, policy)
            battle.reset_tracker()
            nav.input(confirmed, "play_dungeon", confirmed.button)
            return battle

        runner = DungeonRunner(backend, layout, None, session, choose_deck=choose_deck)
    else:
        # Explicit CLI profiles and tracker codes refer to the in-game selection.
        if not profile_id:
            raise ValueError("缺少地城策略")
        policy = BattlePolicy(profiles.load(profile_id), catalog)
        battle = BattleRunner(backend, layout, catalog, policy, deck_code=deck_code)
        runner = DungeonRunner(backend, layout, battle, session)
    emit_event(
        "dungeon",
        tr("runner.startingDungeonTargetWins", battle_count),
        state="starting",
    )
    try:
        runner.run()
    except Blocked as error:
        emit_event("dungeon", str(error), state="failed")
        raise
    emit_event("dungeon", tr("runner.dungeonWinTargetReached"), state="succeeded")
