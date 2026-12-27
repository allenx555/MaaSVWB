from __future__ import annotations

from collections import Counter
from uuid import uuid4

from battle_engine.models import CardCatalog
from tracker import DeckTracker
from tracker.history import MatchHistory
from .events import emit_deck_update
from .hand_observer import HandObservation


class DeckTrackingSession:
    """Share a match ledger across automation and the read-only observer.

    Commit only matching, complete observations. Manual changes are local
    ledger edits and never issue device input.
    """

    def __init__(self, tracker: DeckTracker, catalog: CardCatalog, mode: str) -> None:
        self.tracker = tracker
        self.catalog = catalog
        self.mode = mode
        self.session_id = uuid4().hex
        self.sequence = 0
        self.opening_hand: dict[str, int] = {}
        self.opponent_hint = ""
        self.can_switch = False
        self.selected_code = ""
        self._history = MatchHistory(tracker, catalog)
        self._candidate: tuple[dict[str, int], int | None] | None = None
        self._committed: tuple[dict[str, int], int | None] | None = None
        self._last_payload: dict | None = None

    @property
    def turn(self) -> int:
        return self._history.turn

    @property
    def history(self) -> list[dict]:
        return self._history.events.copy()

    @property
    def can_undo(self) -> bool:
        return self._history.can_undo

    def publish(self, state: str, reason: str) -> None:
        deck = self.tracker
        if deck.pending_loss:
            reason += f"；{deck.pending_loss} 张减少待确认"
        if not deck.deck_counts and deck.unknown_count:
            reason += "；未指定牌组，仅记录总数"
        elif deck.pending_gain:
            reason += f"；{deck.pending_gain} 张增加待确认"
        payload = dict(
            state=state, reason=reason, confidence="estimated",
            unknown_count=deck.unknown_count, observed_total=deck.observed_total,
            deck_total=deck.total_remaining, ranges=deck.ranges,
            pending_loss=deck.pending_loss, pending_gain=deck.pending_gain if deck.deck_counts else 0,
            opening_hand=self.opening_hand.copy(), opponent_hint=self.opponent_hint,
            can_switch=self.can_switch, selected_code=self.selected_code,
            turn=self.turn, history=self.history, can_undo=self.can_undo,
        )
        if payload == self._last_payload:
            return
        self._last_payload = payload
        self.sequence += 1
        counts = deck.remaining
        names = {cid: self.catalog.cards[cid].name for cid in deck.deck_counts if cid in self.catalog.cards}
        if deck.unknown_count:
            counts["__unknown__"] = deck.unknown_count
            names["__unknown__"] = "构成未知"
        emit_deck_update(counts, names, session_id=self.session_id, sequence=self.sequence,
                         mode=self.mode, **payload)

    def invalidate(self, reason: str, state: str = "uncertain") -> None:
        self._candidate = None
        self.publish(state, reason)

    def observe(self, observation: HandObservation, *, infer_plays: bool = True) -> bool:
        if not observation.complete:
            self.invalidate(observation.reason)
            return False
        hand = tuple(c.card for c in observation.cards)
        counts = dict(Counter(c.card_id for c in hand))
        sample = counts, observation.deck_count
        if sample != self._candidate:
            self._candidate = sample
            self.publish("stabilizing", "正在确认手牌，请保持展开")
            return False
        # A repeated screenshot must not undo an edit or re-debit a card the
        # user just marked as played while the on-screen hand is still stale.
        if sample != self._committed:
            if not self.opening_hand and counts:
                self.opening_hand = counts.copy()
            self._history.observe(hand, observation.deck_count, infer_plays=infer_plays)
            self._committed = sample
        self.publish("tracking", "手牌已更新；牌库总数已校验" if self.tracker.observed_total is not None
                     else "手牌已更新（估计）；等待牌库总数校验")
        return True

    def record_played(self, card_id: str) -> None:
        self._history.record_played(card_id)
        self._committed = None
        self.invalidate("已记录自动出牌，等待下一次手牌确认", "tracking")

    def record_returned(self, card_id: str, *, source: str = "other", count: int = 1) -> None:
        self._history.record_returned(card_id, source=source, count=count)
        self._committed = None
        self.invalidate("已记录确认的洗回事件，等待牌库总数校验", "tracking")

    def apply_command(self, command: dict) -> None:
        self._history.apply_command(command)
        self.can_switch = False
        if command["kind"] == "opponent" and command["card_id"] == self.opponent_hint:
            self.opponent_hint = ""
        self.publish("tracking", "已撤销上次手动记录" if command["kind"] == "undo" else "已应用手动记录")

    def set_turn(self, turn: int) -> None:
        if self._history.set_turn(turn):
            self.can_switch = False
            self.publish("tracking", f"已进入第 {turn} 回合")

    def candidate_catalog(self) -> CardCatalog:
        # Include known generated cards so they do not get forced onto deck cards.
        return CardCatalog(cards={cid: c for cid, c in self.catalog.cards.items()
                                  if cid in self.tracker.initial_counts
                                  or cid in self.tracker.deck_counts or "generated" in c.traits})
