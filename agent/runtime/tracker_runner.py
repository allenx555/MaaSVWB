from __future__ import annotations

import time
from collections import Counter
from typing import Any

from battle_engine.deck_tracker import DeckTracker
from battle_engine.models import CardCatalog
from pipeline_nodes import (
    BATTLE_DEFEAT, BATTLE_INTERRUPTION, BATTLE_MULLIGAN,
    BATTLE_OPPONENT_TURN, BATTLE_PLAYER_TURN, BATTLE_VICTORY,
)
from .backend import MaaBackend
from .hand_observer import HandObservation, HandObserver
from .tracker_input import TrackerInput
from .tracker_session import DeckTrackingSession
from .tracker_sight import TrackerSight


class TrackerRunner:
    """One device owner, screenshot/recognition only. No automation policy."""

    def __init__(self, backend: MaaBackend, catalog: CardCatalog, deck_code: str) -> None:
        self.backend = backend
        self.catalog = catalog
        self.deck_code = deck_code
        self.sight = TrackerSight(backend, catalog)
        self.commands = TrackerInput()
        self._reset()
        self.phase = "waiting"
        self._pending_phase = ""
        self._phase_hits = 0

    def _reset(self) -> None:
        tracker = DeckTracker.from_validated_code(self.deck_code, self.catalog)
        self.session = DeckTrackingSession(tracker, self.catalog, "standalone")
        self.session.selected_code = self.deck_code
        self.session.can_switch = True
        self.observer = HandObserver(self.backend, self.session.candidate_catalog(), sight=self.sight)
        self._opening_candidate: dict[str, int] = {}
        self._first_hand: HandObservation | None = None
        self._first_side = self._side = ""
        self._round = 1
        self._last_title = self._offered_title = ""

    def _select(self, code: str) -> None:
        old = self.session
        if not old.can_switch or not old.opening_hand or old.turn > 1:
            raise ValueError("只可在起手尚未变化时切换候选牌组")
        cards = DeckTracker.from_validated_code(code, self.catalog)
        if not Counter(old.opening_hand) <= Counter(cards.initial_counts):
            raise ValueError("候选牌组与起手不符")
        # Preserve the match identity and sequence. Rebuild from the single
        # committed hand, never mix this deck's counts with the previous one.
        self.session = DeckTrackingSession(cards, self.catalog, "standalone")
        self.session.selected_code = code
        self.session.session_id = old.session_id
        self.session.sequence = old.sequence
        self.session.opening_hand = old.opening_hand
        self.session.opponent_hint = old.opponent_hint
        self.session.can_switch = True
        self.observer = HandObserver(self.backend, self.session.candidate_catalog(), sight=self.sight)
        if self._first_hand:
            self.session.observe(self._first_hand)
            self.session.observe(self._first_hand)
        self.session.publish(self._edit_state("tracking"), "已按起手切换牌组")

    def _edit_state(self, fallback: str) -> str:
        # The desktop uses these phases to lock manual edits. Keep the lock
        # until a real phase change, including across missing frames.
        return "mulligan" if self.phase == "mulligan" else fallback

    def _wait(self, reason: str, state: str = "uncertain") -> None:
        if self.phase != "ended":
            self.session.invalidate(reason, self._edit_state(state))

    def apply_input(self, command: dict[str, Any]) -> None:
        if command.get("session_id") != self.session.session_id or self.phase == "ended":
            return
        kind = command.get("kind")
        try:
            if kind == "select":
                self._select(command.get("code", ""))
                return
            if not isinstance(command.get("card_id", ""), str):
                raise ValueError("无效卡牌")
            if kind == "confirm_opponent":
                if not self.session.opponent_hint or command.get("card_id") != self.session.opponent_hint:
                    raise ValueError("候选已变更，请重新确认")
                command = {**command, "kind": "opponent"}
            if self.phase == "mulligan":
                raise ValueError("换牌期间暂不记录手动事件")
            self.session.apply_command(command)
        except ValueError as error:
            self.session.publish(self._edit_state("uncertain"), str(error))

    def _phase(self, frame) -> str:
        if self.backend.verify(BATTLE_MULLIGAN, frame):
            return "mulligan"
        turn = self.backend.read_turn(frame)
        if turn == BATTLE_PLAYER_TURN:
            return "playing"
        won = self.backend.probe(BATTLE_VICTORY, frame)
        lost = self.backend.probe(BATTLE_DEFEAT, frame)
        if (won is not None and lost is not None and not (won and lost)
                and (won or lost or self.backend.verify("识别_记牌器通用结算", frame))
                and self.backend.probe(BATTLE_INTERRUPTION, frame) is False):
            return "ended"
        return "opponent" if turn == BATTLE_OPPONENT_TURN else "waiting"

    def _turn(self, side: str) -> None:
        if not self._first_side:
            self._first_side = side
        elif self._side != side and self._first_side == side:
            self._round += 1
            self.session.can_switch = False
            if self._round > self.session.turn:
                self.session.set_turn(self._round)
        self._side = side

    def _observe_hand(self, frame) -> None:
        observation = self.observer.observe(frame)
        if self.session.observe(observation):
            if self._first_hand is None:
                self._first_hand = observation
            elif self.session.can_switch:
                def signature(hand: HandObservation):
                    return Counter(item.card.card_id for item in hand.cards), hand.deck_count
                if signature(observation) != signature(self._first_hand):
                    self.session.can_switch = False
                    self.session.publish("tracking", "手牌已变化，已锁定本局牌组")

    def tick(self, frame) -> None:
        if frame is None:
            self._phase_hits = 0
            self._last_title = ""
            self._opening_candidate = {}
            self._wait("截图失败，保留上次结果")
            return
        detected = self._phase(frame)
        self._phase_hits = self._phase_hits + 1 if detected == self._pending_phase else 1
        self._pending_phase = detected
        if self._phase_hits < 2:
            self._last_title = ""
            self._opening_candidate = {}
            self._wait("正在确认对局画面")
            return
        if detected == "mulligan":
            if self.phase != "mulligan":
                self._reset()
            self.phase = "mulligan"
            if not self.session.opening_hand:
                opening = self.sight.opening(frame, self.session.tracker.initial_counts)
                if opening and opening == self._opening_candidate:
                    self.session.opening_hand = opening
                self._opening_candidate = opening
            self.session.invalidate("换牌中，正式回合开始后记牌", "mulligan")
        elif detected in {"playing", "opponent"}:
            if self.phase == "ended":
                self._reset()
            self.phase = detected
            self._turn(detected)
            if detected == "playing":
                self.session.opponent_hint = self._offered_title = ""
                self._observe_hand(frame)
            else:
                title = self.sight.public_title(frame)
                # A held title must not be suggested again after confirmation.
                if not title:
                    self._offered_title = ""
                elif title == self._last_title and title != self._offered_title:
                    self.session.opponent_hint = self._offered_title = title
                self._last_title = title
                self.session.invalidate("对手回合，公开出牌请核对后登记", "opponent")
        elif detected == "ended":
            self.phase = "ended"
            self.session.can_switch = False
            self.session.opponent_hint = ""
            self.session.invalidate("对局结束，等待下一局", "ended")
        else:
            self._wait("等待己方回合或展开手牌，保留上次结果", "waiting")

    def run(self) -> None:
        self.commands.start()
        self.session.publish("waiting", "监听已启动，请从开局开始并在己方回合展开手牌")
        try:
            while not self.backend.is_stopping():
                for _ in range(32):
                    command = self.commands.poll()
                    if command is None:
                        break
                    self.apply_input(command)
                self.tick(self.backend.capture_frame())
                time.sleep(0.5)
        finally:
            self.session.invalidate("监听已停止，显示最后一次估计", "stopped")
