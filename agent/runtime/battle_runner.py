from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field, replace
from enum import Enum
from functools import cache
from typing import Protocol

import numpy as np

from battle_controls import select_battle, uses_click_selection
from battle_engine.deck_tracker import DeckTracker
from battle_engine.models import ActionPlan, BattleState, CardCatalog, CardRule, PlannedCardPlay, Target
from battle_engine.objectives import BattleGoals
from battle_engine.observer import (
    HandText,
    ObservedHandCard,
    parse_hand_texts,
    recognition_results_to_hand_texts,
)
from battle_engine.policy import BattlePolicy
from battle_engine.simulation import damage_after
from battle_engine.turn_board import Attack, Follower, TurnBoard
from pipeline_nodes import (
    BATTLE_DEFEAT,
    BATTLE_END_CONFIRM,
    BATTLE_EXTRA_ENERGY,
    BATTLE_INTERRUPTION,
    BATTLE_MULLIGAN,
    BATTLE_MULLIGAN_NAMES,
    BATTLE_OPPONENT_TURN,
    BATTLE_PLAYER_TURN,
    BATTLE_TURN_ORDER,
    BATTLE_VICTORY,
    DUNGEON_REPLAY,
    DUNGEON_RETURN,
    PUZZLE_MENU_BUTTON,
    TUTORIAL_MULLIGAN_READY,
    evolution_buttons,
)
from routine.device import uses_pc_mouse
from solution_engine.layout import BoardLayout
from solution_engine.models import SolutionError

from .backend import AttackerNotSelected, LeaderHealth, MaaBackend
from .control_settings import prepare_controls
from .hand_observer import CostHandObserver, HandObserver, unchanged_unselected_slot
from .play_confirmation import PlayObservation
from .tracker_session import DeckTrackingSession


LOGGER = logging.getLogger("maasvwb.battle")


class BattleOutcome(str, Enum):
    VICTORY = "victory"
    DEFEAT = "defeat"
    SETTLED = "settled"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Settlement:
    """Mode-specific evidence. Dungeon silver is never a practice or Quest result."""
    mode: str
    victory: str
    defeat: str


DUNGEON_SETTLEMENT = Settlement("dungeon", BATTLE_VICTORY, BATTLE_DEFEAT)


class OutcomeReader(Protocol):
    def verify(self, node: str, frame, /) -> bool: ...
    def probe(self, node: str, frame, /) -> bool | None: ...


def recognize_outcome(backend: OutcomeReader, settlement: Settlement, frame) -> BattleOutcome | None:
    # A dialog can leave both the turn button and the result page visible.
    if backend.probe(BATTLE_INTERRUPTION, frame) is not False:
        return BattleOutcome.UNKNOWN
    # Wait for the result page, not an isolated title in an animation or dialog.
    if settlement.mode == "dungeon" and not backend.verify(DUNGEON_RETURN, frame):
        return None
    won = backend.probe(settlement.victory, frame)
    lost = backend.probe(settlement.defeat, frame)
    if won is None or lost is None or (won and lost):
        return BattleOutcome.UNKNOWN
    if won or lost:
        return BattleOutcome.VICTORY if won else BattleOutcome.DEFEAT
    if settlement.mode == "dungeon" and backend.verify(DUNGEON_REPLAY, frame):
        # The result page (including +0 silver) proves only that the match ended.
        return BattleOutcome.SETTLED
    return None


@dataclass(frozen=True)
class TurnReady:
    current_energy: int
    maximum_energy: int


class _TurnAdvanced(Exception):
    """The turn changed during observation. Discard all remaining inputs."""


@dataclass
class _TurnSession:
    remaining_actions: int
    played_counts: dict[str, int] = field(default_factory=dict)
    evolved: bool = False
    outcome: BattleOutcome | None = None
    deferred_hand: bool = False
    no_free_hand: tuple[int, int | None] | None = None
    board: TurnBoard = field(default_factory=TurnBoard)
    can_play: bool = True
    pending_plan: ActionPlan | None = None
    evolution_due: bool = False
    extra_available: bool = False
    evolution_types: tuple[str, ...] | None = None
    maximum_energy: int | None = None

    def spend_action(self) -> None:
        # Recovery may already have closed the turn while checking this input.
        self.remaining_actions = max(0, self.remaining_actions - 1)

    def finish_actions(self) -> None:
        self.remaining_actions = 0
        self.deferred_hand = False


class BattleRunner:
    """可由不同玩法复用的基础对战状态机。"""

    def __init__(
        self,
        backend: MaaBackend,
        layout: BoardLayout,
        catalog: CardCatalog,
        policy: BattlePolicy,
        deck_code: str | None = None,
        *,
        settlement: Settlement = DUNGEON_SETTLEMENT,
        goals: BattleGoals = BattleGoals(),
    ) -> None:
        self.backend = backend
        self.layout = layout
        self.catalog = catalog
        self.policy = policy
        self._initial_goals = self._goals = goals
        self._validate_play_targets()
        self._deck_code = deck_code
        self._deck_tracker = self._make_tracker()
        self.settlement = settlement
        self._tracker_session = DeckTrackingSession(self._deck_tracker, catalog, settlement.mode)
        self._tracker_observer = HandObserver(backend, self._tracker_session.candidate_catalog())
        # The full catalog distinguishes other cards from legal policy choices,
        # even when the deck estimate contains no named cards.
        self._play_observer = CostHandObserver(backend, self.catalog) if policy.strategy.live_cost else HandObserver(backend, catalog)
        self._hand_expanded = False
        self._going_second: bool | None = None
        self._possible_storm_grants: set[str] = set()
        self._last_hand_frame = None
        self._tracker_signature: tuple | None = None
        self._has_zero_cost_cards = policy.strategy.live_cost or any(catalog.cards[cid].base_cost == 0 for cid in policy.playable_ids)

    @staticmethod
    def _validate_play_target(target: Target) -> None:
        if target.type not in {"none", "enemy_leader", "ally_leader"}:
            raise SolutionError(
                f"当前自动战斗暂不支持出牌目标 {target.type!r}"
                f"（selector={target.selector!r}），请使用无需目标或主战者目标的策略"
            )

    def _validate_play_targets(self) -> None:
        # Validate effective targets, including defaults and combo overrides,
        # before the first mulligan, play or other device action.
        for card_id in sorted(self.policy.playable_ids):
            rule = self.policy.profile.cards.get(card_id, CardRule())
            if rule.enabled:
                self._validate_play_target(rule.target or self.catalog.cards[card_id].default_target)
        for combo in self.policy.profile.combos:
            for step in combo.steps:
                rule = self.policy.profile.cards.get(step.card_id, CardRule())
                self._validate_play_target(
                    step.target or rule.target or self.catalog.cards[step.card_id].default_target
                )

    def _make_tracker(self) -> DeckTracker:
        if self._deck_code is not None:
            return DeckTracker.from_validated_code(self._deck_code, self.catalog)
        if not self.policy.profile.deck or not self.policy.options.trust_profile_deck:
            size = sum(entry.copies for entry in self.policy.profile.deck) or 40
            return DeckTracker({}, unknown_count=size)
        return DeckTracker.from_profile(self.policy.profile)

    def reset_tracker(self) -> None:
        """Reinitialise the deck tracker at the start of a new battle."""
        self._goals = self._initial_goals
        self._going_second = None
        self._possible_storm_grants.clear()
        self._deck_tracker = self._make_tracker()
        self._tracker_signature = None
        self._tracker_session = DeckTrackingSession(self._deck_tracker, self.catalog, self.settlement.mode)
        self._tracker_observer = HandObserver(self.backend, self._tracker_session.candidate_catalog())
        self._tracker_session.publish("waiting", "新对局：等待确认起手")

    @staticmethod
    def is_start_state(backend: MaaBackend, frame) -> bool:
        """Check for an existing battle even before a deck has been selected."""
        return backend.verify(BATTLE_MULLIGAN, frame) or backend.verify(BATTLE_PLAYER_TURN, frame)

    def run(self) -> BattleOutcome:
        """从换牌或己方回合开始，运行到能够确认胜负为止。"""
        self._prepare_initial_hand()
        outcome = self._play_until_settlement()
        if outcome is BattleOutcome.SETTLED and self._can_replan:
            # The return/replay controls can appear before the result text.
            for _ in range(6):
                if self.backend.is_stopping():
                    raise SolutionError("战斗已停止")
                time.sleep(0.5)
                frame = self.backend.capture_frame()
                if frame is not None:
                    result = self._recognize_outcome(frame)
                    if result is not None and result is not BattleOutcome.SETTLED:
                        return result
        return outcome

    def _prepare_initial_hand(self) -> None:
        deadline = time.monotonic() + 120
        saw_mulligan = False
        while time.monotonic() < deadline:
            if self.backend.is_stopping():
                raise SolutionError("战斗已停止")
            frame = self.backend.capture_frame()
            if frame is None:
                time.sleep(0.5)
                continue
            if self.backend.verify(BATTLE_PLAYER_TURN, frame):
                prepare_controls(self.backend, "battle")
                if not saw_mulligan:
                    # A mid-battle attach cannot rule out an existing storm aura.
                    self._possible_storm_grants.update(
                        grant for cid in self.policy.playable_ids
                        if (grant := self.catalog.cards[cid].effects.grants_storm_to)
                    )
                return
            if self.backend.verify(BATTLE_MULLIGAN, frame):
                saw_mulligan = True
                if self.policy.profile.evolution.enabled:
                    order = self.backend.recognize(BATTLE_TURN_ORDER, frame=frame)
                    # The unfiltered OCR also includes the heading above the label.
                    labels = {getattr(r, "text", "").strip() for r in order.filtered_results} if order and order.hit else set()
                    if labels == {"先手"}:
                        self._going_second = False
                    elif labels in ({"后手"}, {"後手"}):
                        self._going_second = True
                self._apply_mulligan(frame)
                if not self.backend.tap_recognition(TUTORIAL_MULLIGAN_READY, 3_000, 200):
                    raise SolutionError("换牌确认失败，未能点击亮起的「决定」按钮。")
                time.sleep(4.0)
                continue
            time.sleep(0.5)
        raise SolutionError("120 秒内未能进入己方回合")

    def _apply_mulligan(self, frame) -> None:
        if not self.policy.profile.mulligan.enabled:
            LOGGER.info("[开局] 当前策略不交换起手，直接决定")
            return

        detail = self.backend.recognize(BATTLE_MULLIGAN_NAMES, frame=frame)
        if not detail or not detail.hit:
            LOGGER.warning("[开局] 未识别到起手卡名，安全保留全部手牌")
            return
        source_y = self.layout.fixed_point("mulligan_card_anchor")[1]
        target_y = self.layout.fixed_point("mulligan_replace_anchor")[1]
        texts = recognition_results_to_hand_texts(detail.all_results)
        observed = self._read_mulligan(texts, source_y)
        replacement_indexes = frozenset(
            self.policy.choose_mulligan_replacements(
                tuple(item.card for item in observed), goals=self._goals
            )
        )
        replacements = tuple(
            item for item in observed if item.card.hand_index in replacement_indexes
        )
        LOGGER.info(
            "[开局] 起手识别：%s；交换：%s",
            ", ".join(item.name for item in observed) or "无",
            ", ".join(item.name for item in replacements) or "无",
        )

        for item in replacements:
            changed = False
            for attempt in range(self.policy.profile.safety.max_retries_per_action + 1):
                before = self.backend.capture_frame()
                if before is None:
                    continue
                if not self.backend.swipe(
                    *item.source,
                    item.source[0],
                    target_y,
                    450,
                ):
                    if self._can_replan:
                        raise SolutionError(f"选择交换起手失败: {item.name}")
                    continue
                changed = self.backend.wait_changed(
                    before,
                    self.layout.region("mulligan_selection"),
                    3_000,
                    1.0,
                    250,
                )
                if changed:
                    break
                if self._can_replan:
                    # This optional swap was submitted. Don't toggle it again.
                    current = self.backend.capture_frame()
                    if (current is not None and self.backend.verify(BATTLE_MULLIGAN, current)
                            and self.backend.probe(BATTLE_INTERRUPTION, current) is False):
                        LOGGER.info("[开局] 未确认交换 %s，保留当前选择", item.name)
                        return
                    raise SolutionError("交换后无法确认起手页面，已停止")
                LOGGER.warning(
                    "[开局] 选择交换卡牌后画面未变化：%s（第 %d 次）",
                    item.name,
                    attempt + 1,
                )
            if not changed:
                raise SolutionError(f"选择交换起手失败: {item.name}")
            time.sleep(0.4)

    def _play_until_settlement(self) -> BattleOutcome:
        previous_maximum: int | None = None
        require_opponent = False
        for turn in range(1, 51):
            state = self._wait_for_turn_or_settlement(
                120_000, previous_maximum=previous_maximum, require_opponent=require_opponent
            )
            if isinstance(state, BattleOutcome):
                return state
            LOGGER.info(
                "[回合 %d] 开始自动操作，能量 %d/%d",
                turn,
                state.current_energy,
                state.maximum_energy,
            )
            self._tracker_session.set_turn(turn)
            try:
                outcome = self._execute_turn(state.maximum_energy)
            except _TurnAdvanced as change:
                LOGGER.info("[回合] %s，等待下一回合", change)
                ended = True
            else:
                if outcome is not None:
                    return outcome
                ended = self._end_turn(state.maximum_energy)
            if isinstance(ended, BattleOutcome):
                return ended
            if not ended and not self._can_replan:
                raise SolutionError("未能安全结束回合，已停止")
            if not ended:
                LOGGER.warning("[回合] 未确认结束，不再点击，等待新回合或结算")
            # Below ten, the next full, increased maximum proves a transition.
            # At the cap we need a positive opponent turn before resuming.
            require_opponent = not ended and state.maximum_energy == 10
            previous_maximum = state.maximum_energy
            time.sleep(1.0)
        raise SolutionError("战斗超过 50 个己方回合，已安全停止")

    def _end_turn(self, maximum: int) -> bool | BattleOutcome:
        # Allow a final effect to clear before the first click. Only retry
        # observations, never cross a turn boundary to recover a missing button.
        # Below the cap an increased maximum also protects against clicking
        # through an unusually long animation into the next turn.
        attempts = 30 if maximum < 10 and self.settlement.mode == "dungeon" else 6
        for sample in range(attempts):
            if sample:
                time.sleep(.25)
            if self.backend.is_stopping():
                return False
            first = self.backend.capture_frame()
            if first is None:
                continue
            outcome = self._recognize_outcome(first)
            if outcome is not None:
                return outcome
            if not self.backend.verify(BATTLE_PLAYER_TURN, first):
                if self.backend.verify(BATTLE_OPPONENT_TURN, first):
                    LOGGER.info("[回合] 已进入对方回合，未点击结束回合")
                    return True
                continue
            original = self.backend.read_energy_points(frame=first)
            if original is None:
                continue
            if original[1] != maximum:
                LOGGER.warning("[回合] 能量上限已变化，未点击结束回合")
                return False
            break
        else:
            LOGGER.warning("[回合] 未能确认己方回合和能量，未点击结束回合")
            return False
        if not self.backend.tap(*self.layout.fixed_point("end_turn")):
            LOGGER.warning("[回合] 结束回合点击失败")
            return False

        # At the energy cap, a full bar can belong to either turn. Never
        # resend after a positive confirmation or contradictory energy reading.
        retry_allowed = original != (10, 10)
        confirmed = False
        missing = same = advanced = 0
        time.sleep(0.7)
        for sample in range(1, 31):
            if self.backend.is_stopping():
                return False
            frame = self.backend.capture_frame()
            if frame is None:
                missing = same = advanced = 0
                time.sleep(0.5)
                continue
            outcome = self._recognize_outcome(frame)
            if outcome is not None:
                return outcome
            prompt = self.backend.probe(BATTLE_END_CONFIRM, frame)
            player = self.backend.probe(BATTLE_PLAYER_TURN, frame) if prompt is False else None
            if prompt:
                missing = same = advanced = 0
                if not confirmed:
                    LOGGER.info("[回合] 仍有可用卡牌，确认结束回合")
                    if not self.backend.tap_recognition(BATTLE_END_CONFIRM, 3_000):
                        return False
                    confirmed = True
                    retry_allowed = False
            elif player is None:
                missing = same = advanced = 0
            elif not player:
                same = advanced = 0
                missing += 1
                if maximum == 10:
                    # At the cap, another 10/10 can be the very same turn.
                    retry_allowed = False
                    if self.backend.verify(BATTLE_OPPONENT_TURN, frame):
                        return True
                elif missing >= 2:
                    return True  # Below the cap the caller still requires an increased maximum.
            else:
                missing = 0
                energy = self.backend.read_energy_points(frame=frame)
                same = same + 1 if energy == original else 0
                if energy is not None and energy != original:
                    retry_allowed = False
                advanced = advanced + 1 if (
                    energy and (maximum < 10 or energy[0] > original[0])
                    and self._is_new_turn_energy(*energy, maximum)
                ) else 0
                if advanced >= 2:
                    return True
                if retry_allowed and same >= 2 and sample in (10, 20):
                    if self.backend.is_stopping() or not self.backend.tap(*self.layout.fixed_point("end_turn")):
                        return False
                    same = 0
                    time.sleep(0.7)
                    continue
            time.sleep(0.5)
        LOGGER.warning("[回合] 点击结束回合后未确认回合切换")
        return False

    def _wait_for_turn_or_settlement(
        self,
        timeout_ms: int,
        *,
        previous_maximum: int | None,
        require_opponent: bool = False,
    ) -> TurnReady | BattleOutcome:
        deadline = time.monotonic() + timeout_ms / 1000
        while time.monotonic() < deadline:
            if self.backend.is_stopping():
                raise SolutionError("战斗已停止")
            frame = self.backend.capture_frame()
            if frame is None:
                time.sleep(0.5)
                continue
            outcome = self._recognize_outcome(frame)
            if outcome is not None:
                return outcome
            if require_opponent:
                if self.backend.verify(BATTLE_OPPONENT_TURN, frame):
                    require_opponent = False
            elif self.backend.verify(BATTLE_PLAYER_TURN, frame):
                energy = self.backend.read_energy_points(frame=frame)
                if energy is None:
                    time.sleep(0.3)
                    continue
                current, maximum = energy
                if self._is_new_turn_energy(current, maximum, previous_maximum):
                    return TurnReady(current, maximum)
                LOGGER.debug(
                    "结束回合按钮已出现，但能量尚未满足新回合条件: "
                    "%d/%d，上回合上限=%d",
                    current,
                    maximum,
                    previous_maximum,
                )
            time.sleep(0.5)
        return BattleOutcome.UNKNOWN

    def _recognize_outcome(self, frame) -> BattleOutcome | None:
        return recognize_outcome(self.backend, self.settlement, frame)

    @property
    def _can_replan(self) -> bool:
        return (self.settlement.mode == "dungeon" and self.policy.strategy.live_cost
                and not self.policy.profile.combos)

    def _recover_turn(self, session: _TurnSession, reason: str, *, maximum: int | None = None,
                      finishing: bool = False) -> PlayObservation | None:
        """Wait without input. A prediction, including lethal, never proves a result."""
        LOGGER.info("[回合] %s，等待%s", reason, "对战结算" if finishing else "盘面稳定")
        self._hand_expanded = False
        self._tracker_signature = None
        session.no_free_hand = None
        maximum = session.maximum_energy if maximum is None else maximum
        previous = None
        last_energy = None
        stable_energy = 0
        deadline = time.monotonic() + 20
        for sample in range(40):
            if sample:
                time.sleep(0.5)
            if self.backend.is_stopping():
                raise SolutionError("战斗已停止")
            if time.monotonic() >= deadline:
                break
            frame = self.backend.capture_frame()
            if frame is not None:
                session.outcome = self._recognize_outcome(frame)
                if session.outcome is not None:
                    return None
            # The HUD disappears during the leader's defeat animation. If
            # damage was prevented, a normal playable turn can still return.
            if frame is not None and self.backend.verify(BATTLE_OPPONENT_TURN, frame):
                raise _TurnAdvanced("已进入对方回合")
            if (frame is None or (finishing and sample < 10)
                    or not self.backend.verify(BATTLE_PLAYER_TURN, frame)
                    or not self.backend.verify(PUZZLE_MENU_BUTTON, frame)
                    or self.backend.probe(BATTLE_END_CONFIRM, frame) is not False):
                previous = None
                stable_energy = 0
                continue
            energy = self.backend.read_energy_points(frame=frame)
            if energy is None or (maximum is not None and energy[1] != maximum):
                if maximum is not None and energy and energy[1] > maximum:
                    raise _TurnAdvanced("能量上限已增加")
                previous = None
                stable_energy = 0
                continue
            current = PlayObservation.read(self.backend, frame, energy=energy)
            if current is not None and current == previous:
                if current.hand:
                    self._hand_expanded = bool(self.backend.hand_cost_gems(frame))
                return current
            stable_energy = stable_energy + 1 if energy == last_energy else 1
            last_energy = energy
            if stable_energy >= 4:
                LOGGER.info("[回合] 已确认己方回合，手牌或场上数量仍不稳定，跳过剩余操作")
                session.finish_actions()
                return None
            previous = current
        raise SolutionError(f"{reason}，未能重新确认己方回合或对战结算，已停止")

    @staticmethod
    def _is_new_turn_energy(
        current: int,
        maximum: int,
        previous_maximum: int | None,
    ) -> bool:
        if previous_maximum is None:
            # 允许从用户已操作过一部分的己方回合中途接管。
            return 0 <= current <= maximum + 1
        if previous_maximum < 10:
            return maximum > previous_maximum and current == maximum
        return current == maximum == 10

    def _available_evolutions(self, maximum_energy: int | None) -> tuple[str, ...]:
        evolution = self.policy.profile.evolution
        if not evolution.enabled:
            return ()
        # On a mid-battle attach the first observed turn need not be turn 1.
        # If turn order was unreadable, allow the earlier window and verify the button.
        first = 5 if self._going_second is False else 4
        return tuple(kind for kind in evolution.type_order
                     if maximum_energy is None or maximum_energy >= first + (2 if kind == "super" else 0))

    def _execute_turn(self, maximum_energy: int | None = None) -> BattleOutcome | None:
        self._hand_expanded = False
        session = _TurnSession(self.policy.profile.safety.max_actions_per_turn, maximum_energy=maximum_energy)
        if self.policy.use_extra_energy:
            frame = self.backend.capture_frame()
            session.extra_available = frame is not None and self.backend.verify(BATTLE_EXTRA_ENERGY, frame)
            if session.extra_available:
                self._going_second = True
        session.evolution_types = self._available_evolutions(maximum_energy)
        board = self.backend.observe_board_state()
        if board is not None:
            session.board.observe(board.ally_count)
            if not board.ally_count:
                self._possible_storm_grants.clear()
        session.evolution_due = self.policy.profile.evolution.after_play
        if session.evolution_types and not session.evolution_due:
            session.evolved = self._try_evolve(session, opening=True)
            if session.evolved:
                session.spend_action()
        return self._run_actions(session)

    def _run_actions(self, session: _TurnSession) -> BattleOutcome | None:
        """Each iteration dispatches at most one action, including a lethal attack."""
        while session.remaining_actions > 0:
            if self.backend.is_stopping():
                raise SolutionError("战斗已停止")
            if self._current_outcome(session) is not None:
                return session.outcome
            if session.can_play and self._play_one(session):
                continue
            if session.pending_plan is not None and session.outcome is None:
                raise SolutionError("组合尚未完成：观测失败或达到安全限制，已停止")
            if session.outcome is not None:
                return session.outcome
            # A storm finisher still needs one input to hit the leader. Never
            # spend the last attack budget on an optional post-play evolution.
            if (session.evolution_types and session.evolution_due and not session.evolved
                    and session.remaining_actions > len(session.board.indexes(Attack.FACE))):
                if self._current_outcome(session) is not None:
                    return session.outcome
                session.evolution_due = False
                session.no_free_hand = None
                session.evolved = self._try_evolve(session)
                if session.evolved:
                    session.spend_action()
                    continue
            if not self._attack_once(session):
                break
        return self._finish_turn(session)

    def _finish_turn(self, session: _TurnSession) -> BattleOutcome | None:
        outcome = self._current_outcome(session)
        if outcome is None and session.deferred_hand and not self.backend.is_stopping():
            self._sync_tracker(self._observe_hand(0))
            return self._current_outcome(session)
        return outcome

    def _try_use_extra_energy(self, expected: tuple[int, int] | None = None, *,
                              session: _TurnSession | None = None) -> bool:
        """Recheck the button and PP before the single activation attempt."""
        if not self.policy.use_extra_energy:
            return False
        if self.backend.is_stopping():
            raise SolutionError("战斗已停止")
        frame = self.backend.capture_frame()
        if frame is None or not self.backend.verify(BATTLE_EXTRA_ENERGY, frame):
            return False
        before = self.backend.read_energy_points(frame=frame)
        if before is None or (expected is not None and before != expected):
            return False
        if before[0] > before[1]:
            # Already toggled on, e.g. resuming a partially played turn.
            return True
        if not self.backend.tap(*self.layout.fixed_point("extra_energy")):
            raise SolutionError("点击额外能量点失败")
        self._hand_expanded = False
        # 点击只发出一次；等待实际能量增加，避免动画期间使用旧费用规划。
        for _ in range(10):
            if self.backend.is_stopping():
                raise SolutionError("战斗已停止")
            time.sleep(0.5)
            after = self.backend.read_energy_points()
            if after is not None and after == (before[0] + 1, before[1]):
                LOGGER.info("[回合] 使用额外能量点：%d → %d", before[0], after[0])
                return True
        if session is not None and self._can_replan:
            self._recover_turn(session, "未确认额外能量增加，本回合不再补费", maximum=before[1])
            return True  # Charge the input budget. The next decision reads actual PP.
        raise SolutionError("使用额外能量点后未确认能量增加，已停止")

    def _current_outcome(self, session: _TurnSession) -> BattleOutcome | None:
        if session.outcome is None:
            frame = self.backend.capture_frame()
            if frame is not None:
                session.outcome = self._recognize_outcome(frame)
        return session.outcome

    def _play_one(self, session: _TurnSession) -> bool:
        pending_plan = session.pending_plan
        for _ in range(self.policy.profile.safety.no_progress_limit):
            if self.backend.is_stopping():
                raise SolutionError("战斗已停止")
            # Only observations can retry. A swipe either consumes an action
            # or aborts the turn, even if the controller reports a failure.
            energy_pair = self.backend.read_energy_points()
            if energy_pair is None:
                self._tracker_signature = None
                self._tracker_session.invalidate("能量识别失败，保留上次记牌结果")
                if self._can_replan:
                    time.sleep(0.2)
                    continue
                return False
            energy, maximum = energy_pair
            if self._can_replan and session.maximum_energy is not None and maximum != session.maximum_energy:
                if maximum > session.maximum_energy:
                    raise _TurnAdvanced("出牌前能量上限已增加")
                continue
            if energy > maximum or session.remaining_actions < 2:
                session.extra_available = False
            if energy == 0 and not self._has_zero_cost_cards and not session.extra_available:
                session.deferred_hand = True
                return False
            # At zero PP a direct attack need not reopen an unchanged, fully
            # priced hand. This negative hint can never authorise a swipe.
            if energy == 0 and not session.extra_available and session.no_free_hand is not None:
                frame = self.backend.capture_frame()
                if frame is not None and session.no_free_hand == (
                    self.backend.read_hand_count(frame=frame), self.backend.read_deck_count(frame=frame)
                ):
                    return False
            session.no_free_hand = None
            hand = self._observe_hand(energy, extra=session.extra_available)
            session.deferred_hand = False
            deck_count = self._sync_tracker(hand)
            if hand is None:
                LOGGER.warning("[出牌] 手牌观测失败，重新观察")
                time.sleep(0.2)
                continue
            if (energy == 0 and not session.extra_available and self.policy.strategy.live_cost
                    and all(item.card.observed_cost is not None and item.card.observed_cost > 0 for item in hand)):
                session.no_free_hand = len(hand), deck_count
            if not hand:
                if pending_plan is not None:
                    raise SolutionError("组合剩余步骤无法执行：未识别到所需手牌，已停止")
                return False
            if pending_plan is None and not any(
                self.policy.rules_for(item.card).accepts(item.card)
                and (item.card.playable or session.extra_available and item.card.observed_cost == energy + 1)
                for item in hand
            ):
                return False  # No play competes with the normal attack phase; skip attack and HP OCR here.
            attack_indexes = session.board.indexes(Attack.FACE)
            consider_attacks = (pending_plan is None and (bool(attack_indexes) or session.board.followers is None)
                                and self.policy.profile.attack.otherwise == "enemy_leader")
            board = (self.backend.observe_board_state(include_attacks=True, attack_indexes=attack_indexes or None, face_only=True)
                     if consider_attacks else self.backend.observe_board_state())
            if board is None:
                LOGGER.warning("[出牌] 场上状态截图失败，跳过本次观测并重试")
                time.sleep(0.2)
                continue
            bodies = session.board.observe(board.ally_count)
            attack_indexes = session.board.indexes(Attack.FACE)
            attacks: tuple[int | None, ...] = ()
            if (consider_attacks and not board.enemy_ward_indexes
                    and len(bodies) == len(board.ally_attacks)):
                attacks = tuple(value if i in attack_indexes else None for i, value in enumerate(board.ally_attacks, 1))
            state = BattleState(
                energy=energy,
                board_slots=max(0, 5 - board.ally_count),
                enemy_has_ward=bool(board.enemy_ward_indexes),
                hand=tuple(item.card for item in hand),
                played_counts=session.played_counts,
                remaining_actions=session.remaining_actions,
                goals=self._goals,
                ally_attacks=attacks,
            )
            preview = self.policy.extra_energy_state(state) if session.extra_available and pending_plan is None else None
            if self.policy.needs_health(state) or (preview and self.policy.needs_health(preview, comparing_extra=True)):
                observed_health = self.backend.read_leader_health(hand_expanded=self._hand_expanded)
                if isinstance(observed_health, LeaderHealth):
                    state = replace(state, ally_health=observed_health.ally, enemy_health=observed_health.enemy)
                    if preview is not None:
                        preview = replace(preview, ally_health=observed_health.ally, enemy_health=observed_health.enemy)
            if pending_plan is not None:
                plan = self.policy.refresh_play_plan(pending_plan, state)
                if plan is None:
                    raise SolutionError("组合剩余步骤无法执行：手牌、能量或盘面条件已变化，已停止")
            else:
                plan = self.policy.choose_from_preview(state, preview)
            if plan is not None and plan.attack_index is not None:
                if self._attack_once(session, face_index=plan.attack_index):
                    return True
                if session.outcome is not None:
                    return False
                continue  # Board changed before the swipe. Retry observation only.
            if plan is None or not plan.steps:
                return False
            step = plan.steps[0]
            self._validate_play_target(step.target)
            selected = next(
                (item for item in hand if item.card.hand_index == step.hand_index),
                None,
            )
            if selected is None or selected.card.card_id != step.card_id:
                return False
            before = self.backend.capture_frame()
            if before is not None:
                session.outcome = self._recognize_outcome(before)
                if session.outcome is not None:
                    return False
            baseline = PlayObservation.read(self.backend, before)
            if (baseline is None or baseline.energy != energy_pair
                    or baseline.allies != board.ally_count or baseline.hand < len(hand)
                    or (sources := self._recheck_hand(before, state, hand, selected, baseline.hand,
                                                     extra=plan.use_extra_energy)) is None):
                LOGGER.warning("[出牌] 动作前状态缺失或已改变，重新观察")
                time.sleep(0.2)
                continue
            if plan.use_extra_energy:
                session.extra_available = False
                if self._try_use_extra_energy(energy_pair, session=session):
                    session.spend_action()
                return True  # Even an unavailable button is now excluded from planning.
            self._dispatch_play(session, plan, state, baseline, before, sources)
            return True
        if pending_plan is not None:
            return False
        if self._can_replan:
            self._recover_turn(session, "手牌或盘面连续复核失败，跳过本次选牌")
            return False
        raise SolutionError("派发前未确认手牌位置、费用或盘面，已停止")

    def _dispatch_play(self, session: _TurnSession, plan: ActionPlan, state: BattleState,
                       baseline: PlayObservation, before, sources: tuple[ObservedHandCard, ...]) -> None:
        """Never retry a dispatched play, even on a controller error."""
        step = plan.steps[0]
        fresh = sources[step.hand_index - 1]
        LOGGER.info("[出牌] %s（手牌 %d，策略优先级 %d）",
                    fresh.name, fresh.card.hand_index, plan.priority)
        if self.backend.is_stopping():
            raise SolutionError("战斗已停止")
        if not select_battle(self.backend, fresh.source, self.layout.fixed_point("play_area"), 350):
            raise SolutionError(f"使用卡牌失败: {fresh.name}")
        session.spend_action()
        if uses_pc_mouse() and not self.backend.clear_card_hover():
            raise SolutionError("未能移开出牌后的悬停指针")
        if step.target.type in {"enemy_leader", "ally_leader"}:
            time.sleep(0.7)
            if self.backend.is_stopping():
                raise SolutionError("战斗已停止")
            if not self.backend.tap(*self.layout.fixed_point(step.target.type)):
                raise SolutionError(f"选择目标 {step.target.type} 失败: {fresh.name}")
            self._hand_expanded = False
        # A pixel difference only shortens the wait before observing again.
        self.backend.wait_changed(
            before,
            self.layout.region("hand_and_board"),
            5_000,
            2.0,
            350,
        )
        self._hand_expanded = False
        self._tracker_signature = None
        result = self._confirm_play(session, baseline, state, step, before, sources)
        if result is None:
            return
        definition = self.catalog.played_card(step.card_id)
        if step.card_id is not None:
            session.played_counts[step.card_id] = session.played_counts.get(step.card_id, 0) + 1
            if self._deck_tracker.initial_counts:
                self._tracker_session.record_played(step.card_id)
        self._goals = self._goals.after_play(definition)
        session.pending_plan = replace(plan, steps=plan.steps[1:]) if len(plan.steps) > 1 else None
        session.board.after_play(definition, baseline.allies, result.allies, self.catalog, self._possible_storm_grants)
        if result.allies > baseline.allies:
            session.evolution_due = True
        time.sleep(0.6)

    def _recheck_hand(self, frame, state: BattleState, hand: tuple[ObservedHandCard, ...],
                      selected: ObservedHandCard, hand_count: int, *, extra: bool = False) -> tuple[ObservedHandCard, ...] | None:
        cards = self._play_observer.battle_cards(frame, state.energy, hand_count=hand_count)
        if not cards or len(cards) != len(hand):
            return None
        for old, new in zip(hand, cards, strict=True):
            if old.card != new.card and (old.card.hand_index == selected.card.hand_index
                                         or not unchanged_unselected_slot(old, new, self._last_hand_frame, frame)):
                return None
        fresh = cards[selected.card.hand_index - 1]
        # A small OCR box shift is harmless because we use the new source.
        if abs(fresh.source[0] - selected.source[0]) > 12:
            return None
        cost = self._play_observer.card_cost(frame, fresh)
        if cost is None or cost != selected.card.observed_cost or cost > state.energy + int(extra):
            return None
        return cards

    def _confirm_play(self, session: _TurnSession, before: PlayObservation, state: BattleState,
                      step: PlannedCardPlay, source_frame, sources: tuple[ObservedHandCard, ...]) -> PlayObservation | None:
        """Only a fully verified play may update named counters or grant abilities."""
        @cache
        def cost_before(card: ObservedHandCard) -> int | None:
            # Read other gems only when the remaining titles cannot prove loss.
            return self._play_observer.card_cost(source_frame, card)

        selected = sources[step.hand_index - 1]
        definition = self.catalog.played_card(step.card_id)
        cost = self.policy.rules.cost(selected.card)
        expected_hp = damage_after(definition.effects, state, step.target)
        finishing = self._can_replan and expected_hp[1] is not None and expected_hp[1] <= 0
        previous = None
        attempts = 0 if finishing else 2 * self.policy.profile.safety.no_progress_limit
        for sample in range(attempts):
            if sample:
                time.sleep(0.25)
            if self.backend.is_stopping():
                raise SolutionError("战斗已停止")
            frame = self.backend.capture_frame()
            if frame is not None:
                session.outcome = self._recognize_outcome(frame)
                if session.outcome is not None:
                    return None
            current = PlayObservation.read(self.backend, frame)
            if current is None or not current.matches(before, definition, cost):
                previous = None
                continue
            visible = (self._play_observer.battle_cards(frame, current.energy[0], hand_count=current.hand)
                       if current.hand else ())
            if visible is None or not current.identifies(before, sources, selected, visible,
                                                         self.catalog, cost_before):
                previous = None
                continue
            if current != previous:
                previous = current
                continue
            if expected_hp != (state.ally_health, state.enemy_health):
                # A swipe can leave the card fan expanded, moving our HP
                # above the usual region. Use the observed post-play layout.
                health = self.backend.read_leader_health(hand_expanded=bool(visible))
                if health is None or (health.ally, health.enemy) != expected_hp:
                    previous = None
                    continue
            self._hand_expanded = self._can_replan and bool(visible)
            return current

        reason = f"{selected.name} 预计造成致命伤害" if finishing else f"未确认出牌：{selected.name}"
        if not self._can_replan:
            self._tracker_session.invalidate(f"{reason}，保留上次记牌结果")
            raise SolutionError(f"{reason}，已停止后续操作")
        current = self._recover_turn(session, reason, maximum=before.energy[1], finishing=finishing)
        if current is None:
            return None
        self._tracker_session.invalidate("出牌结果不明，保留上次记牌结果")
        if not current.can_continue(before, cost):
            LOGGER.info("[出牌] 未确认消耗，跳过本回合剩余操作")
            session.finish_actions()
            return None
        LOGGER.info("[出牌] 已确认盘面变化，卡名或效果未核实，按当前盘面继续")
        if current.allies > before.allies:
            session.board.after_play(self.catalog.played_card(None), before.allies, current.allies,
                                     self.catalog, self._possible_storm_grants)
            session.evolution_due = True
        else:
            session.board.observe(current.allies)
        return None

    def _sync_tracker(self, hand: tuple[ObservedHandCard, ...] | None) -> int | None:
        if hand is None:
            self._tracker_signature = None
            self._tracker_session.invalidate("手牌观测失败，保留上次记牌结果")
            return
        frame = self._last_hand_frame
        if frame is None:
            frame = self.backend.capture_frame()
        if frame is None:
            self._tracker_signature = None
            return
        deck_count = self.backend.read_deck_count(frame=frame)
        deck_count = deck_count if isinstance(deck_count, int) else None
        if not self._deck_tracker.initial_counts:
            if deck_count is not None and deck_count != self._deck_tracker.observed_total:
                if self.backend.read_deck_count(frame=self.backend.capture_frame()) == deck_count:
                    self._deck_tracker.reconcile_total(deck_count)
                    self._tracker_session.publish("uncertain", "未指定牌组，仅识别牌库张数")
            return deck_count
        hand_signature = (tuple(item.card.card_id for item in hand), deck_count)
        signature = (*hand_signature, self._tracker_session.sequence)
        if signature == self._tracker_signature:
            return
        # Only cache a hand that the independent strict observer has confirmed
        # twice. Deck total changes also force a new confirmation, even if card
        # names/count stay the same. Never use this cache for play decisions.
        confirmed = False
        for sample in range(2):
            if sample:
                time.sleep(0.15)
            observed = self._tracker_observer.observe(frame if sample == 0 else self.backend.capture_frame())
            # Only a confirmed swipe can increment automatic play counts.
            confirmed = self._tracker_session.observe(observed, infer_plays=False)
        strict_signature = (tuple(item.card.card_id for item in observed.cards), observed.deck_count)
        self._tracker_signature = (*hand_signature, self._tracker_session.sequence) if confirmed and hand_signature == strict_signature else None

    def _try_evolve(self, session: _TurnSession, *, opening: bool = False) -> bool:
        board = self.backend.observe_board_state()
        if board is None or not board.ally_count:
            return False
        bodies = session.board.observe(board.ally_count)
        evolution = self.policy.profile.evolution
        priority = {cid: i for i, cid in enumerate(evolution.card_priority)}

        def rank(item: tuple[int, Follower]) -> tuple[int, int, int]:
            index, body = item
            if opening:
                return 0, 0, index
            ready = 0
            if evolution.prefer_can_attack:
                ready = (3 if body.attack == Attack.SPENT else
                         0 if not body.existing and body.attack == Attack.FACE else
                         1 if body.existing else 2)
            return ready, priority.get(body.card_id or "", len(priority)), index

        candidates = tuple(
            (index, body.card_id) for index, body in sorted(enumerate(bodies, 1), key=rank)
            if (opening or evolution.after_play or not body.existing)
            and not ((self.policy.options.skip_targeted_evolution or self.policy.strategy.skip_targeted_evolution) and board.enemy_count
                     and body.card_id and self.catalog.cards[body.card_id].effects.evolve_targets_enemy)
        )
        if not self._try_evolve_candidates(board.ally_count, candidates, session=session):
            return False
        self._wait_after_evolution(session)
        return True

    def _wait_after_evolution(self, session: _TurnSession) -> None:
        # Energy can remain readable while the animation hides most followers.
        # Never plan an attack or end the turn from one of those partial frames.
        previous = None
        deadline = time.monotonic() + 15
        for sample in range(40):
            if self.backend.is_stopping():
                raise SolutionError("战斗已停止")
            if time.monotonic() >= deadline:
                break
            time.sleep(0.3)
            if sample < 2:  # The pre-animation board can linger after the tap.
                continue
            frame = self.backend.capture_frame()
            if frame is None:
                previous = None
                continue
            session.outcome = self._recognize_outcome(frame)
            if session.outcome is not None:
                return
            if not self.backend.verify(BATTLE_PLAYER_TURN, frame):
                if self.backend.verify(BATTLE_OPPONENT_TURN, frame):
                    if self._can_replan:
                        raise _TurnAdvanced("进化后已进入对方回合")
                    raise SolutionError("进化后已进入对方回合，停止当前回合操作")
                previous = None
                continue
            energy = self.backend.read_energy_points(frame=frame)
            board = self.backend.observe_board_state(frame=frame)
            if energy is None or board is None:
                previous = None
                continue
            if session.maximum_energy is not None and energy[1] != session.maximum_energy:
                if not self._can_replan:
                    raise SolutionError("进化后能量上限已变化，停止当前回合操作")
                if energy[1] > session.maximum_energy:
                    raise _TurnAdvanced("进化后能量上限已增加")
                previous = None
                continue
            current = energy, board.ally_count, board.enemy_count, board.enemy_ward_indexes
            if current == previous:
                session.board.observe(board.ally_count)
                return
            previous = current
        if self._can_replan:
            recovered = self._recover_turn(session, "进化后未能连续确认己方回合、能量上限和场上状态")
            if recovered is not None:
                session.board.observe(recovered.allies)
            return
        raise SolutionError("进化后未能连续确认己方回合和场上状态，已停止")

    def _try_evolve_candidates(
        self,
        ally_count: int,
        candidates: tuple[tuple[int, str | None], ...],
        *, session: _TurnSession | None = None,
    ) -> bool:
        evolution_nodes = evolution_buttons(both_sides=uses_pc_mouse())
        types = session.evolution_types if session is not None else None
        if types is None:
            types = self.policy.profile.evolution.type_order
        if not types:
            return False
        for position, (index, card_id) in enumerate(candidates):
            point = self.layout.indexed_point("ally_followers", ally_count, index)
            if not self.backend.open_card_details(*point):
                raise SolutionError("选择进化随从失败")
            time.sleep(0.35)
            for evolution_type in types:
                node = evolution_nodes[evolution_type]
                if self.backend.tap_recognition(node, 900, 150):
                    name = self.catalog.cards[card_id].name if card_id else f"随从 {index}"
                    LOGGER.info("[进化] %s（%s）", name, evolution_type)
                    self._goals = self._goals.after_evolution()
                    if session and session.board.followers:
                        body = session.board.followers[index - 1]
                        if body.attack == Attack.BLOCKED:
                            body.attack = Attack.FOLLOWER_ONLY
                    return True

            # On PC a pinned panel can cover the next candidate.
            if (uses_pc_mouse() or position == len(candidates) - 1) and not self.backend.dismiss_card_details():
                raise SolutionError("关闭随从详情失败")
        return False

    def _read_mulligan(self, texts: tuple[HandText, ...], source_y: int) -> tuple[ObservedHandCard, ...]:
        # A noisy fragment must not acquire a high play priority just because
        # it resembles a mission card. Compare against the full name catalog.
        strict = self.policy.options.strict_mulligan
        if strict:
            texts = tuple(t for t in texts if t.confidence >= 0.8 and not t.text.isdigit())
        return parse_hand_texts(texts, self.catalog, energy=20, source_y=source_y,
                                minimum_score=0.72 if strict else 0.52,
                                minimum_margin=0.08 if strict else 0.0, index=self._play_observer.names)

    def _observe_hand(self, energy: int, *, extra: bool = False) -> tuple[ObservedHandCard, ...] | None:
        self._last_hand_frame = None
        for attempt in range(2):
            frame = None
            if not self._hand_expanded:
                hand_count = self.backend.read_hand_count()
                if hand_count == 0:
                    LOGGER.info("[手牌] 当前没有手牌，无需展开")
                    return ()
                frame = self._expand_hand_for_observation(hand_count)
                self._hand_expanded = True
            if frame is None:
                time.sleep(0.4)
                frame = self.backend.capture_frame()
            if frame is None:
                return None
            hand = self._play_observer.read_battle_hand(frame, energy, max_cost=energy + int(extra))
            if hand is None:
                return None
            if hand.expanded:
                self._last_hand_frame = frame
                LOGGER.info("[手牌] %s", ", ".join(f"{c.name}({c.card.observed_cost}费)" for c in hand.cards)
                            or "已展开，但未匹配到已登记卡名")
                return hand.cards

            LOGGER.warning(
                "[手牌] 第 %d 次识别仍是折叠牌扇，重新点击展开",
                attempt + 1,
            )
            self._hand_expanded = False

        LOGGER.warning("[手牌] 连续两次未确认展开，本次按观测失败重试")
        return None

    def _expand_hand_for_observation(self, hand_count: int | None) -> np.ndarray | None:
        """Single-click mode already captures a settled frame while checking for a pickup."""
        point = self.layout.fixed_point("hand_expand")
        LOGGER.info(
            "[手牌] 点击实机校准位置展开手牌（数量=%s，坐标=%s）",
            hand_count if hand_count is not None else "未知",
            point,
        )
        if uses_click_selection():
            frame = self.backend.expand_hand_by_click(point)
            if frame is None:
                raise SolutionError("无法确认展开的手牌已取消选中，停止操作")
            return frame
        if not self.backend.tap(*point):
            raise SolutionError("点击手牌展开失败")
        return None

    def _attack_once(self, session: _TurnSession, *, face_index: int | None = None) -> bool:
        if session.remaining_actions <= 0 or session.outcome is not None:
            return False
        policy = self.policy.profile.attack
        pending = session.board.indexes(Attack.FACE, Attack.FOLLOWER_ONLY, Attack.UNCERTAIN)
        if session.board.followers is not None and not pending:
            return False
        for attempt in range(self.policy.profile.safety.max_retries_per_action + 1):
            if attempt:
                time.sleep(0.2)
            frame = self.backend.capture_frame()
            if frame is None:
                continue
            session.outcome = self._recognize_outcome(frame)
            if session.outcome is not None:
                return False
            board = self.backend.observe_board_state(
                frame=frame,
                include_attacks=face_index is None and policy.attacker_order != "left_to_right",
                attack_indexes=pending or None,
            )
            if board is not None:
                break
        else:
            LOGGER.warning("[攻击] 连续截图失败，停止当前攻击阶段")
            return False
        bodies = session.board.observe(board.ally_count)
        pending = session.board.indexes(Attack.FACE, Attack.FOLLOWER_ONLY, Attack.UNCERTAIN)
        if not board.enemy_ward_indexes and not (policy.otherwise == "enemy_follower" and board.enemy_count):
            pending = tuple(i for i in pending if bodies[i - 1].attack != Attack.FOLLOWER_ONLY)
        if not pending:
            return False
        attacks = board.ally_attacks
        if face_index is not None:
            if (board.enemy_ward_indexes or face_index not in pending
                    or bodies[face_index - 1].attack != Attack.FACE or policy.otherwise != "enemy_leader"):
                return False
            index = face_index
        elif policy.attacker_order == "left_to_right":
            index = min(pending)
        elif len(attacks) == board.ally_count and all(attacks[index - 1] is not None for index in pending):
            direction = -1 if policy.attacker_order == "highest_attack_first" else 1
            index = min(pending, key=lambda index: (direction * int(attacks[index - 1] or 0), index))
        else:
            # Missing/ambiguous digits must not be interpreted as zero attack.
            index = max(pending)
            LOGGER.debug("[攻击] 攻击力识别不完整，回退从右向左尝试")
        target = self.layout.fixed_point("enemy_leader")
        if board.enemy_ward_indexes and policy.clear_ward:
            target_index = board.enemy_ward_indexes[0]
            target_name = f"敌方守护 {target_index}"
        elif policy.otherwise == "enemy_follower" and board.enemy_count:
            target_index = 1
            target_name = "敌方随从 1"
        elif board.enemy_ward_indexes:
            # The profile explicitly declines clearing wards; a leader
            # attack would be blocked, so keep the follower unspent.
            return False
        else:
            target_index = 0
            target_name = "敌方主战者"
        if target_index:
            target = self.layout.indexed_point("enemy_followers", board.enemy_count, target_index)
            if len(board.enemy_centers) == board.enemy_count:
                target = (board.enemy_centers[target_index - 1], target[1])
        source = self.layout.indexed_point(
            "ally_followers", board.ally_count, index
        )
        LOGGER.info("[攻击] 我方随从 %d -> %s", index, target_name)
        try:
            if not select_battle(self.backend, source, target, 350, attack=True):
                raise SolutionError("随从攻击操作失败")
        except AttackerNotSelected:
            # The backend verified an idle board, unchanged source and no target click.
            if bodies[index - 1].attack != Attack.UNCERTAIN and not self._can_replan:
                raise
            LOGGER.info("[攻击] 我方随从 %d 未能选中，本回合不再尝试", index)
            after = board
        else:
            self._hand_expanded = False
            time.sleep(0.8)
            after = self.backend.observe_board_state()
            if (target_index or after is None or after.ally_count != board.ally_count
                    or after.enemy_count != board.enemy_count or after.enemy_ward_indexes != board.enemy_ward_indexes):
                session.no_free_hand = None
        # An attempted conditional attack consumes the same budget even if
        # the follower did not gain Storm and no destination was clicked.
        session.spend_action()
        session.can_play = policy.resume_play
        session.board.after_attack(index, after.ally_count if after else None)
        return True
