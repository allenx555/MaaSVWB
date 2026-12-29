from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field, replace
from enum import Enum
from functools import cache
from typing import Protocol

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
from battle_engine.strategies import UNNAMED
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
    EVOLVE_BUTTON,
    SUPER_EVOLVE_BUTTON,
)
from solution_engine.layout import BoardLayout
from solution_engine.models import SolutionError

from .backend import LeaderHealth, MaaBackend
from .hand_observer import CostHandObserver, HandObserver, hand_is_expanded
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


class _Attack(Enum):
    FACE = "face"
    FOLLOWER_ONLY = "follower_only"
    UNCERTAIN = "uncertain"
    BLOCKED = "blocked"
    SPENT = "spent"


@dataclass
class _TurnSession:
    remaining_actions: int
    played_counts: dict[str, int] = field(default_factory=dict)
    evolved: bool = False
    outcome: BattleOutcome | None = None
    deferred_hand: bool = False
    # None disables tracking for this strategy. An empty list tracks an empty board.
    followers: list[tuple[str | None, bool]] | None = None
    attack_flags: list[_Attack] | None = None
    extra_available: bool = False
    evolution_types: tuple[str, ...] | None = None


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
        self.catalog = policy.catalog if policy.by_cost else catalog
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
        self._play_observer = CostHandObserver(backend, self.catalog) if policy.by_cost else HandObserver(backend, catalog)
        self._hand_expanded = False
        self._going_second: bool | None = None
        self._possible_storm_grants: set[str] = set()
        self._last_hand_frame = None
        self._tracker_signature: tuple | None = None
        self._has_zero_cost_cards = policy.by_cost or any(catalog.cards[cid].base_cost == 0 for cid in policy.playable_ids)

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
        if self.policy.by_cost:
            return DeckTracker({}, unknown_count=40)
        if self.policy.supplemental_cards:
            # Only the class is known. Do not display an invented deck list.
            return DeckTracker({}, unknown_count=sum(entry.copies for entry in self.policy.profile.deck))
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

    def is_start_state(self, frame) -> bool:
        """判断画面是否已经进入基础战斗流程。"""
        return self.backend.verify(
            BATTLE_MULLIGAN, frame
        ) or self.backend.verify(BATTLE_PLAYER_TURN, frame)

    def run(self) -> BattleOutcome:
        """从换牌或己方回合开始，运行到能够确认胜负为止。"""
        self._prepare_initial_hand()
        return self._play_until_settlement()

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
                if not self.backend.tap(*self.layout.fixed_point("mulligan_confirm")):
                    raise SolutionError("换牌阶段点击决定失败")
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
        for turn in range(1, 51):
            state = self._wait_for_turn_or_settlement(
                120_000, previous_maximum=previous_maximum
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
            outcome = self._execute_turn(state.maximum_energy)
            if outcome is not None:
                return outcome
            ended = self._end_turn(state.maximum_energy)
            if isinstance(ended, BattleOutcome):
                return ended
            if not ended:
                raise SolutionError("结束回合后未确认回合切换，已停止")
            previous_maximum = state.maximum_energy
            time.sleep(1.0)
        raise SolutionError("战斗超过 50 个己方回合，已安全停止")

    def _end_turn(self, maximum: int) -> bool | BattleOutcome:
        if self.backend.is_stopping():
            return False
        first = self.backend.capture_frame()
        if first is None:
            return False
        outcome = self._recognize_outcome(first)
        if outcome is not None:
            return outcome
        if not self.backend.verify(BATTLE_PLAYER_TURN, first):
            return False
        original = self.backend.read_energy_points(frame=first)
        if original is None or original[1] != maximum:
            return False
        if not self.backend.tap(*self.layout.fixed_point("end_turn")):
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
        return False

    def _wait_for_turn_or_settlement(
        self,
        timeout_ms: int,
        *,
        previous_maximum: int | None,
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
            if self.backend.verify(BATTLE_PLAYER_TURN, frame):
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
        session = _TurnSession(self.policy.profile.safety.max_actions_per_turn)
        if self.policy.use_extra_energy:
            frame = self.backend.capture_frame()
            session.extra_available = frame is not None and self.backend.verify(BATTLE_EXTRA_ENERGY, frame)
            if session.extra_available:
                self._going_second = True
        session.evolution_types = self._available_evolutions(maximum_energy)
        board = self.backend.observe_board_state()
        session.followers = [(None, True) for _ in range(board.ally_count)] if board is not None else []
        session.attack_flags = [_Attack.FACE] * len(session.followers)
        if board is not None and not board.ally_count:
            self._possible_storm_grants.clear()
        evolution = self.policy.profile.evolution
        if session.evolution_types and not evolution.after_play:
            session.evolved = self._try_evolve_existing_follower(session)
            if session.evolved:
                session.remaining_actions -= 1
                if self._current_outcome(session) is not None:
                    return session.outcome
        if self.policy.profile.attack.resume_play:
            return self._execute_interleaved_turn(session)

        played = self._play_cards(session) if session.remaining_actions > 0 else ()
        if session.outcome is not None:
            return session.outcome
        if session.evolution_types and not session.evolved and session.remaining_actions > 0:
            session.evolved = (self._try_evolve_after_play(session) if evolution.after_play
                               else self._try_evolve_played_followers(session, played))
            if session.evolved:
                session.remaining_actions -= 1
        if self._current_outcome(session) is None and session.remaining_actions > 0:
            self._attack_phase(session)
        return self._finish_turn(session)

    def _finish_turn(self, session: _TurnSession) -> BattleOutcome | None:
        outcome = self._current_outcome(session)
        if outcome is None and session.deferred_hand and not self.backend.is_stopping():
            self._sync_tracker(self._observe_hand(0))
            return self._current_outcome(session)
        return outcome

    def _try_use_extra_energy(self, expected: tuple[int, int] | None = None) -> bool:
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
        # 点击只发出一次；等待实际能量增加，避免动画期间使用旧费用规划。
        for _ in range(10):
            if self.backend.is_stopping():
                raise SolutionError("战斗已停止")
            time.sleep(0.5)
            after = self.backend.read_energy_points()
            if after is not None and after == (before[0] + 1, before[1]):
                LOGGER.info("[回合] 使用额外能量点：%d → %d", before[0], after[0])
                return True
        raise SolutionError("使用额外能量点后未确认能量增加，已停止")

    def _current_outcome(self, session: _TurnSession) -> BattleOutcome | None:
        if session.outcome is None:
            frame = self.backend.capture_frame()
            if frame is not None:
                session.outcome = self._recognize_outcome(frame)
        return session.outcome

    def _execute_interleaved_turn(self, session: _TurnSession) -> BattleOutcome | None:
        evolution_checked = False
        while session.remaining_actions > 0:
            if self.backend.is_stopping():
                raise SolutionError("战斗已停止")
            if self._current_outcome(session) is not None:
                return session.outcome
            played = self._play_cards(session)
            if self._current_outcome(session) is not None:
                return session.outcome
            if session.remaining_actions <= 0:
                break
            if session.evolution_types and not session.evolved and (played or not evolution_checked):
                session.evolved = self._try_evolve_after_play(session)
                evolution_checked = True
                if session.evolved:
                    session.remaining_actions -= 1
                    if self._current_outcome(session) is not None:
                        return session.outcome
            if session.remaining_actions <= 0 or not self._attack_phase(session, one_action=True):
                break
        return self._finish_turn(session)

    def _play_cards(self, session: _TurnSession) -> tuple[str, ...]:
        played_counts = session.played_counts
        played_followers: list[str] = []
        pending_plan: ActionPlan | None = None
        failures = 0
        while session.remaining_actions > 0:
            if self.backend.is_stopping():
                raise SolutionError("战斗已停止")
            if failures >= self.policy.profile.safety.no_progress_limit:
                if pending_plan is not None:
                    break
                raise SolutionError("派发前未确认手牌位置、费用或盘面，已停止")
            # Only observations can retry. A swipe either consumes an action
            # or aborts the turn, even if the controller reports a failure.
            failures += 1
            energy_pair = self.backend.read_energy_points()
            if energy_pair is None:
                self._tracker_signature = None
                self._tracker_session.invalidate("能量识别失败，保留上次记牌结果")
                break
            energy, maximum = energy_pair
            if energy > maximum or session.remaining_actions < 2:
                session.extra_available = False
            if energy == 0 and not self._has_zero_cost_cards and not session.extra_available:
                session.deferred_hand = True
                break
            hand = self._observe_hand(energy)
            session.deferred_hand = False
            self._sync_tracker(hand)
            if hand is None:
                LOGGER.warning("[出牌] 手牌观测失败，重新观察")
                time.sleep(0.2)
                continue
            if not hand:
                if pending_plan is not None:
                    raise SolutionError("组合剩余步骤无法执行：未识别到所需手牌，已停止")
                break
            if pending_plan is None and not any(
                item.card.card_id in self.policy.playable_ids
                and (item.card.playable or session.extra_available and item.card.observed_cost == energy + 1)
                for item in hand
            ):
                break  # No play competes with the normal attack phase; skip attack and HP OCR here.
            attack_indexes = tuple(i for i, flag in enumerate(session.attack_flags or (), 1)
                                   if flag == _Attack.FACE)
            consider_attacks = (pending_plan is None and bool(attack_indexes)
                                and self.policy.profile.attack.otherwise == "enemy_leader")
            board = (self.backend.observe_board_state(include_attacks=True, attack_indexes=attack_indexes, face_only=True)
                     if consider_attacks else self.backend.observe_board_state())
            if board is None:
                LOGGER.warning("[出牌] 场上状态截图失败，跳过本次观测并重试")
                time.sleep(0.2)
                continue
            attacks: tuple[int | None, ...] = ()
            if (consider_attacks and not board.enemy_ward_indexes
                    and len(session.attack_flags or ()) == board.ally_count == len(board.ally_attacks)):
                attacks = tuple(value if i in attack_indexes else None for i, value in enumerate(board.ally_attacks, 1))
            state = BattleState(
                energy=energy,
                board_slots=max(0, 5 - board.ally_count),
                enemy_has_ward=bool(board.enemy_ward_indexes),
                hand=tuple(item.card for item in hand),
                played_counts=played_counts,
                remaining_actions=session.remaining_actions,
                goals=self._goals,
                ally_attacks=attacks,
            )
            preview = self.policy.extra_energy_state(state) if session.extra_available and pending_plan is None else None
            if self.policy.needs_health(state) or (preview and self.policy.needs_health(preview, comparing_extra=True)):
                observed_health = self.backend.read_leader_health(hand_expanded=self._hand_expanded)
                if isinstance(observed_health, LeaderHealth):
                    state = replace(state, ally_health=observed_health.ally, enemy_health=observed_health.enemy)
            if pending_plan is not None:
                plan = self.policy.refresh_play_plan(pending_plan, state)
                if plan is None:
                    raise SolutionError("组合剩余步骤无法执行：手牌、能量或盘面条件已变化，已停止")
            else:
                plan = self.policy.choose_play_plan(state, extra_available=session.extra_available)
            if plan is not None and plan.attack_index is not None:
                if not self._attack_phase(session, one_action=True, face_index=plan.attack_index):
                    continue  # The board changed before the swipe. Reobserve within the retry limit.
                failures = 0
                if self._current_outcome(session) is not None or not self.policy.profile.attack.resume_play:
                    break
                continue
            if plan is None or not plan.steps:
                break
            step = plan.steps[0]
            self._validate_play_target(step.target)
            selected = next(
                (item for item in hand if item.card.hand_index == step.hand_index),
                None,
            )
            if selected is None or selected.card.card_id != step.card_id:
                break
            before = self.backend.capture_frame()
            if before is not None:
                session.outcome = self._recognize_outcome(before)
                if session.outcome is not None:
                    break
            baseline = PlayObservation.read(self.backend, before)
            if (baseline is None or baseline.energy != energy_pair
                    or baseline.allies != board.ally_count or baseline.hand < len(hand)
                    or (sources := self._recheck_hand(before, state, selected, extra=plan.use_extra_energy)) is None):
                LOGGER.warning("[出牌] 动作前状态缺失或已改变，重新观察")
                time.sleep(0.2)
                continue
            if plan.use_extra_energy:
                session.extra_available = False
                if self._try_use_extra_energy(energy_pair):
                    session.remaining_actions -= 1
                    self._hand_expanded = False
                failures = 0
                continue
            failures = 0
            fresh = sources[step.hand_index - 1]
            LOGGER.info("[出牌] %s（手牌 %d，策略优先级 %d）",
                        fresh.name, fresh.card.hand_index, plan.priority)
            if self.backend.is_stopping():
                raise SolutionError("战斗已停止")
            if not self.backend.swipe(
                *fresh.source, *self.layout.fixed_point("play_area"), 350
            ):
                raise SolutionError(f"使用卡牌失败: {selected.name}")
            session.remaining_actions -= 1
            if step.target.type in {"enemy_leader", "ally_leader"}:
                time.sleep(0.7)
                if self.backend.is_stopping():
                    raise SolutionError("战斗已停止")
                if not self.backend.tap(*self.layout.fixed_point(step.target.type)):
                    raise SolutionError(f"选择目标 {step.target.type} 失败: {selected.name}")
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
            outcome = self._confirm_play(baseline, state, step, before, sources)
            if outcome is not None:
                # Settlement proves the result, not which card caused it.
                session.outcome = outcome
                break
            if step.card_id not in UNNAMED:
                played_counts[step.card_id] = played_counts.get(step.card_id, 0) + 1
            if self._deck_tracker.initial_counts and step.card_id not in UNNAMED:
                self._tracker_session.record_played(step.card_id)
            definition = self.catalog.cards[step.card_id]
            self._goals = self._goals.after_play(definition)
            if definition.type == "follower":
                played_followers.append(step.card_id)
            pending_plan = replace(plan, steps=plan.steps[1:]) if len(plan.steps) > 1 else None
            time.sleep(0.6)
            if session.followers is not None:
                self._record_follower_positions(session, step.card_id, board.ally_count)
            if self._current_outcome(session) is not None:
                break

        if pending_plan is not None and session.outcome is None:
            raise SolutionError("组合尚未完成：观测失败或达到安全限制，已停止")
        return tuple(played_followers)

    def _recheck_hand(self, frame, state: BattleState,
                      selected: ObservedHandCard, *, extra: bool = False) -> tuple[ObservedHandCard, ...] | None:
        cards = self._play_observer.battle_cards(frame, state.energy)
        if not cards or tuple(item.card for item in cards) != state.hand:
            return None
        fresh = cards[selected.card.hand_index - 1]
        # A small OCR box shift is harmless because we use the new source.
        if abs(fresh.source[0] - selected.source[0]) > 12:
            return None
        cost = fresh.card.observed_cost if self.policy.by_cost else self._play_observer.card_cost(frame, fresh)
        if cost is None or cost != selected.card.observed_cost or cost > state.energy + int(extra):
            return None
        return cards

    def _confirm_play(self, before: PlayObservation, state: BattleState,
                      step: PlannedCardPlay, source_frame,
                      sources: tuple[ObservedHandCard, ...]) -> BattleOutcome | None:
        """Observe only. Never retry a swipe whose result is uncertain."""
        @cache
        def cost_before(card: ObservedHandCard) -> int | None:
            # Read other gems only when the remaining titles cannot prove loss.
            return self._play_observer.card_cost(source_frame, card)

        selected = sources[step.hand_index - 1]
        definition = self.catalog.cards[step.card_id]
        cost = selected.card.observed_cost
        if cost is None:
            cost = definition.base_cost
        expected_hp = self.policy._damage_after(definition.effects, state, step.target)
        previous = None
        for sample in range(2 * self.policy.profile.safety.no_progress_limit):
            if sample:
                time.sleep(0.25)
            if self.backend.is_stopping():
                raise SolutionError("战斗已停止")
            frame = self.backend.capture_frame()
            if frame is not None:
                outcome = self._recognize_outcome(frame)
                if outcome is not None:
                    return outcome
            current = PlayObservation.read(self.backend, frame)
            if current is None or not current.matches(before, definition, cost):
                previous = None
                continue
            visible = self._play_observer.battle_cards(frame, current.energy[0]) if current.hand else ()
            if visible is None or not current.identifies(before, sources, selected, visible,
                                                         self.catalog, cost_before):
                previous = None
                continue
            if current != previous:
                previous = current
                continue
            if expected_hp != (state.ally_health, state.enemy_health):
                health = self.backend.read_leader_health()
                if health is None or (health.ally, health.enemy) != expected_hp:
                    previous = None
                    continue
            return None
        self._tracker_session.invalidate(f"未确认出牌：{selected.name}，保留上次记牌结果")
        raise SolutionError(f"未确认出牌：{selected.name}，已停止后续操作")

    def _sync_tracker(self, hand: tuple[ObservedHandCard, ...] | None) -> None:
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
            return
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

    def _entry_attack(self, card_id: str | None, known: list[tuple[str | None, bool]]) -> _Attack:
        if card_id is None or card_id in UNNAMED:
            return _Attack.UNCERTAIN
        traits = self.catalog.cards[card_id].traits
        if "storm" in traits or any(cid and self.catalog.cards[cid].effects.grants_storm_to == card_id
                                    for cid, _ in known):
            return _Attack.FACE
        if "conditional_storm" in traits or (card_id in self._possible_storm_grants
                                              and any(cid is None for cid, _ in known)):
            return _Attack.UNCERTAIN
        return _Attack.FOLLOWER_ONLY if "rush" in traits else _Attack.BLOCKED

    def _record_follower_positions(self, session: _TurnSession, card_id: str, before_count: int) -> None:
        """Bind identities only when the observed addition matches the card's slot model."""
        board = self.backend.observe_board_state()
        if board is None:
            session.followers = []
            if session.attack_flags is not None:
                session.attack_flags = []
            return
        known = session.followers or []
        definition = self.catalog.cards[card_id]
        if definition.effects.grants_storm_to:
            self._possible_storm_grants.add(definition.effects.grants_storm_to)
        added = board.ally_count - before_count
        if len(known) == before_count:
            main = int(definition.type == "follower")
            if main <= added and (card_id in UNNAMED or added <= main + definition.effects.summon_count):
                entrants = [card_id] * main + [definition.effects.summon_card_id] * (added - main)
                session.followers = list(known)
                if session.attack_flags is not None and len(session.attack_flags) != before_count:
                    session.attack_flags = [_Attack.SPENT] * before_count
                for entrant in entrants:
                    if session.attack_flags is not None:
                        session.attack_flags.append(self._entry_attack(entrant, session.followers))
                    session.followers.append((entrant, False))
                return
        # Deaths, unexpected summons or uncertain observations invalidate index
        # identities; do not guess that the last N bodies are the N played cards.
        session.followers = [(None, False) for _ in range(board.ally_count)]
        if session.attack_flags is not None:
            session.attack_flags = [_Attack.SPENT] * board.ally_count

    def _try_evolve_after_play(self, session: _TurnSession) -> bool:
        board = self.backend.observe_board_state()
        if board is None or board.ally_count <= 0:
            return False
        known = session.followers or []
        if len(known) != board.ally_count:
            known = [(None, False)] * board.ally_count
        priority = {card_id: index for index, card_id in enumerate(self.policy.profile.evolution.card_priority)}

        def rank(item: tuple[int, tuple[str | None, bool]]) -> tuple[int, int, int]:
            index, (card_id, existing) = item
            storm = (card_id is not None and "storm" in self.catalog.cards[card_id].traits
                     or not existing and session.attack_flags is not None
                     and len(session.attack_flags) == board.ally_count and session.attack_flags[index - 1] == _Attack.FACE)
            # Readiness is a preference based on known unconditional storm or a
            # surviving turn-start body, not a claim to detect freezes/exhaustion.
            readiness = (0 if storm else 1 if existing else 2) if self.policy.profile.evolution.prefer_can_attack else 0
            return readiness, priority.get(card_id or "", len(priority)), index

        ordered = sorted(enumerate(known, 1), key=rank)
        return self._try_evolve_candidates(board.ally_count, tuple(
            (index, card_id) for index, (card_id, _existing) in ordered
            if not ((self.policy.supplemental_cards or self.policy.by_cost) and board.enemy_count and card_id
                    and self.catalog.cards[card_id].effects.evolve_targets_enemy)
        ), session=session)

    def _try_evolve_existing_follower(self, session: _TurnSession | None = None) -> bool:
        board = self.backend.observe_board_state()
        if board is None or board.ally_count <= 0:
            return False
        candidates = tuple(
            (index, None) for index in range(1, board.ally_count + 1)
        )
        return self._try_evolve_candidates(board.ally_count, candidates, session=session)

    def _try_evolve_played_followers(
        self, session: _TurnSession, played_followers: tuple[str, ...]
    ) -> bool:
        if not played_followers:
            return False
        if any(self.catalog.cards[card_id].effects.summon_count for card_id in played_followers):
            # Legacy timing cannot reconstruct identities from played-card count
            # when any of those cards can add multiple bodies.
            return self._try_evolve_after_play(session)
        board = self.backend.observe_board_state()
        if board is None or board.ally_count <= 0:
            return False

        known_count = min(len(played_followers), board.ally_count)
        known_cards = played_followers[-known_count:]
        first_index = board.ally_count - known_count + 1
        candidates = [
            (first_index + offset, card_id)
            for offset, card_id in enumerate(known_cards)
        ]
        priority = {
            card_id: index
            for index, card_id in enumerate(
                self.policy.profile.evolution.card_priority
            )
        }
        candidates.sort(
            key=lambda item: (
                0 if self.policy.profile.evolution.prefer_can_attack and "storm" in self.catalog.cards[item[1]].traits else 1,
                priority.get(item[1], len(priority)),
                item[0],
            )
        )
        return self._try_evolve_candidates(board.ally_count, tuple(candidates), session=session)

    def _try_evolve_candidates(
        self,
        ally_count: int,
        candidates: tuple[tuple[int, str | None], ...],
        *, session: _TurnSession | None = None,
    ) -> bool:
        evolution_nodes = {
            "normal": EVOLVE_BUTTON,
            "super": SUPER_EVOLVE_BUTTON,
        }
        types = session.evolution_types if session is not None else None
        if types is None:
            types = self.policy.profile.evolution.type_order
        if not types:
            return False
        for index, card_id in candidates:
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
                    if session and session.attack_flags and len(session.attack_flags) == ally_count:
                        if session.attack_flags[index - 1] == _Attack.BLOCKED:
                            session.attack_flags[index - 1] = _Attack.FOLLOWER_ONLY
                    time.sleep(1.0)
                    return True

        if candidates and not self.backend.dismiss_card_details():
            raise SolutionError("关闭随从详情失败")
        return False

    def _read_mulligan(self, texts: tuple[HandText, ...], source_y: int) -> tuple[ObservedHandCard, ...]:
        # A noisy fragment must not acquire a high play priority just because
        # it resembles a mission card. Compare against the full name catalog.
        strict = self._initial_goals.active or bool(self.policy.supplemental_cards)
        if strict:
            texts = tuple(t for t in texts if t.confidence >= 0.8 and not t.text.isdigit())
        return parse_hand_texts(texts, self.catalog, energy=20, source_y=source_y,
                                minimum_score=0.72 if strict else 0.52,
                                minimum_margin=0.08 if strict else 0.0)

    def _observe_hand(self, energy: int) -> tuple[ObservedHandCard, ...] | None:
        self._last_hand_frame = None
        for attempt in range(2):
            expanded = self._expand_hand_for_observation()
            if expanded is None:
                return ()
            time.sleep(0.4)
            frame = self.backend.capture_frame()
            if frame is None:
                return None
            if self.policy.by_cost:
                cards = self._play_observer.battle_cards(frame, energy)
                if cards is None:
                    return None
                if cards:
                    self._last_hand_frame = frame
                    LOGGER.info("[手牌] %s", ", ".join(f"{c.name}({c.card.observed_cost}费)" for c in cards))
                    return cards
                self._hand_expanded = False
                continue
            texts = self._play_observer.read_titles(frame)
            if texts is None:
                return None
            if hand_is_expanded(texts):
                self._last_hand_frame = frame
                observed = self._play_observer.parse_battle_cards(texts, energy)
                LOGGER.info(
                    "[手牌] %s",
                    ", ".join(
                        f"{item.name}({item.score:.2f})" for item in observed
                    )
                    or "已展开，但未匹配到已登记卡名",
                )
                return observed

            LOGGER.warning(
                "[手牌] 第 %d 次识别仍是折叠牌扇，重新点击展开",
                attempt + 1,
            )
            self._hand_expanded = False

        LOGGER.warning("[手牌] 连续两次未确认展开，本次按观测失败重试")
        return None

    def _expand_hand_for_observation(self) -> bool | None:
        if self._hand_expanded:
            return True
        hand_count = self.backend.read_hand_count()
        if hand_count == 0:
            LOGGER.info("[手牌] 当前没有手牌，无需展开")
            return None
        point = self.layout.fixed_point("hand_expand")
        LOGGER.info(
            "[手牌] 点击实机校准位置展开手牌（数量=%s，坐标=%s）",
            hand_count if hand_count is not None else "未知",
            point,
        )
        if not self.backend.tap(*point):
            raise SolutionError("点击手牌展开失败")
        self._hand_expanded = True
        return True

    def _attack_phase(self, session: _TurnSession, *, one_action: bool = False,
                      face_index: int | None = None) -> bool:
        if session.attack_flags is not None and all(
            f in {_Attack.BLOCKED, _Attack.SPENT} for f in session.attack_flags
        ):
            return False
        board = self.backend.observe_board_state()
        if board is None or board.ally_count <= 0:
            return False
        if session.attack_flags is not None and len(session.attack_flags) != board.ally_count:
            # Losing the index mapping must not allow already-tried bodies to
            # attack again merely because a new phase started.
            session.attack_flags = [_Attack.SPENT] * board.ally_count
            return False
        flags = list(session.attack_flags or [_Attack.FACE] * board.ally_count)
        pending = {i for i, flag in enumerate(flags, 1) if flag not in {_Attack.BLOCKED, _Attack.SPENT}}
        performed = False
        previous_count = board.ally_count
        previous_index: int | None = None
        observation_failures = 0
        policy = self.policy.profile.attack
        while pending:
            if session.remaining_actions <= 0 or self._current_outcome(session) is not None:
                return performed
            board = self.backend.observe_board_state(
                include_attacks=face_index is None and policy.attacker_order != "left_to_right",
                attack_indexes=tuple(sorted(pending)),
            )
            if board is None:
                observation_failures += 1
                if observation_failures > self.policy.profile.safety.max_retries_per_action:
                    LOGGER.warning("[攻击] 连续截图失败，停止当前攻击阶段")
                    return performed
                time.sleep(0.2)
                continue
            observation_failures = 0
            if board.ally_count <= 0:
                return performed
            if board.ally_count != previous_count:
                if board.ally_count == previous_count - 1 and previous_index is not None:
                    pending = {index - int(index > previous_index) for index in pending}
                    del flags[previous_index - 1]
                else:
                    LOGGER.warning("[攻击] 随从数量异常变化，停止当前攻击阶段以避免重复操作")
                    return performed
            pending = {index for index in pending if index <= board.ally_count}
            if not board.enemy_ward_indexes and not (policy.otherwise == "enemy_follower" and board.enemy_count):
                pending = {i for i in pending if flags[i - 1] != _Attack.FOLLOWER_ONLY}
            if not pending:
                return performed
            attacks = board.ally_attacks
            if face_index is not None:
                if (board.enemy_ward_indexes or face_index not in pending
                        or flags[face_index - 1] != _Attack.FACE or policy.otherwise != "enemy_leader"):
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
                return performed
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
            if not self.backend.swipe(*source, *target, 350):
                raise SolutionError("随从攻击操作失败")
            performed = True
            self._hand_expanded = False
            session.remaining_actions -= 1
            pending.remove(index)
            previous_index = index
            previous_count = board.ally_count
            time.sleep(0.8)
            if one_action:
                flags[index - 1] = _Attack.SPENT
                self._update_after_attack(session, board.ally_count, index, flags)
                return True
        return performed

    def _update_after_attack(self, session: _TurnSession, before_count: int, index: int, flags: list[_Attack]) -> None:
        after = self.backend.observe_board_state()
        if after is None:
            session.followers = []
            session.attack_flags = []
            return
        known = session.followers or []
        if len(known) == before_count and after.ally_count in {before_count, before_count - 1}:
            if after.ally_count < before_count:
                del known[index - 1]
                del flags[index - 1]
            session.followers = known
            session.attack_flags = flags
        else:
            session.followers = [(None, False) for _ in range(after.ally_count)]
            session.attack_flags = [_Attack.SPENT] * after.ally_count
