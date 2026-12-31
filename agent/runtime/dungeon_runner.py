from __future__ import annotations

import logging
import time
from collections.abc import Callable
from functools import partial

from maa.context import Context

from battle_engine.policy import BattlePolicy
from battle_engine.repository import BattleProfileRepository, CardCatalogRepository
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
from routine.device import current_platform
from solution_engine.layout import BoardLayout
from solution_engine.models import SolutionError

from .backend import MaaBackend
from .battle_runner import BattleOutcome, BattleRunner
from .dungeon_session import DungeonSession, DungeonSettlementAction
from .events import emit_event
from .navigation import LiveScreen
from .paths import load_layout, resolve_project_root
from .solo_menu import open_solo_list


LOGGER = logging.getLogger("maasvwb.dungeon")


class DungeonRunner:
    """负责地城入口、牌组确认和战后连战，不包含基础对战逻辑。"""

    def __init__(
        self,
        backend: MaaBackend,
        layout: BoardLayout,
        battle_runner: BattleRunner,
        session: DungeonSession,
    ) -> None:
        self.backend = backend
        self.layout = layout
        self.battle_runner = battle_runner
        self.session = session

    def play_one(self, *, enter: Callable[[], None] | None = None) -> BattleOutcome:
        """Stop at settlement. The caller owns persistence and return navigation."""
        self.battle_runner.reset_tracker()
        if enter is None:
            self._enter_or_resume_battle()
        else:
            enter()
        return self.battle_runner.run()

    def run(self) -> None:
        enter = None
        while True:
            outcome = self.play_one(enter=enter)
            if outcome is BattleOutcome.VICTORY:
                action = self.session.record_victory()
                emit_event(
                    "dungeon",
                    f"胜利 {self.session.victories}/{self.session.battle_count}",
                    state="progress",
                )
            elif outcome is BattleOutcome.DEFEAT:
                action = self.session.record_defeat()
                emit_event(
                    "dungeon",
                    f"本局失败，连续失败 {self.session.consecutive_failures} 次",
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
        stage_clicked = False
        challenged = False
        deck_confirmed = False
        replay_attempts = 0
        check_menu = not replay
        while time.monotonic() < deadline:
            if self.backend.is_stopping():
                raise SolutionError("地城试炼已停止")
            frame = self.backend.capture_frame()
            if frame is None:
                time.sleep(0.5)
                continue
            # The home screen advertises ranked play. Route it only on a cold
            # start, then re-read the dungeon list with all battle guards intact.
            listed = not replay and not challenged and self.backend.verify(DUNGEON_LIST, frame)
            if check_menu:
                check_menu = False
                if not listed and open_solo_list(self.backend, frame, DUNGEON_LIST):
                    continue
            blocked = self.backend.probe(DUNGEON_BLOCKED, frame)
            if blocked is None:
                raise SolutionError("未能排除地城冲突提示，已停止地城试炼")
            if blocked or self.backend.probe(BATTLE_INTERRUPTION, frame) is not False:
                raise SolutionError("检测到其他对战模式、消费或不可用提示，已停止地城试炼")
            if self.battle_runner.is_start_state(frame):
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
            elif listed:
                # The stage and the button must belong to this exact frame.
                challenge = self.backend.recognize(DUNGEON_CHALLENGE, frame=frame)
                if challenge and challenge.hit:
                    self._tap_button(challenge.box, "点击地城挑战按钮")
                    challenged = True
                    time.sleep(1.0)
                    continue
                if not stage_clicked and self._select_first_stage(frame):
                    stage_clicked = True
                    time.sleep(1.0)
                    continue
            elif self.backend.verify(DUNGEON_CHALLENGE, frame):
                raise SolutionError("未确认地城模式，请返回地城关卡列表重新开始")
            time.sleep(0.5)
        raise SolutionError("120 秒内未能进入地城战斗")

    def _select_first_stage(self, frame) -> bool:
        if current_platform().pc:
            # On PC a cleared stage 1 moves left and stage 2 occupies the normal slot.
            menus = LiveScreen(self.backend, self.backend.menu_reader)
            page = menus.read_solo_menu(frame, "dungeon")
            if not page or page.page != "dungeon" or not page.button:
                return False
            LOGGER.info("[入口] 选择已核对的地城关卡1")
            if not self.backend.tap(*page.button):
                raise SolutionError("点击地城关卡失败")
            return True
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
    profile_id: str,
    battle_count: int,
    deck_code: str | None = None,
    *, checkpoint: Callable[[], None] | None = None,
    before_first_input: Callable[[], None] | None = None,
) -> None:
    project_root = resolve_project_root()
    catalog = CardCatalogRepository.for_project(project_root).load()
    profile = BattleProfileRepository.for_project(project_root, catalog).load(profile_id)
    layout = load_layout(project_root)
    backend = MaaBackend(context, layout, checkpoint=checkpoint, before_first_input=before_first_input)
    battle_runner = BattleRunner(
        backend,
        layout,
        catalog,
        BattlePolicy(profile, catalog),
        deck_code=deck_code,
    )
    session = DungeonSession(battle_count=battle_count)
    emit_event(
        "dungeon",
        f"开始地城试炼：目标 {battle_count} 场胜利",
        state="starting",
    )
    DungeonRunner(backend, layout, battle_runner, session).run()
    emit_event("dungeon", "地城试炼目标完成", state="succeeded")
