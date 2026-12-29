from __future__ import annotations

from collections import Counter
from copy import deepcopy
from dataclasses import dataclass

from battle_engine.models import CardCatalog
from .ledger import DeckTracker

_GAIN = "牌库增加"
_LOSS = "牌库减少"


@dataclass(frozen=True)
class _Observation:
    counts: dict[str, int]
    total: int | None
    infer_plays: bool
    partial: bool = False


@dataclass(frozen=True)
class _Move:
    kind: str
    card_id: str = ""
    source: str = "manual"
    count: int = 1
    from_hand: bool = False


class MatchHistory:
    """Separate inputs from displayed events so undo preserves newer observations."""

    _CARD_COMMANDS = {"minus", "plus", "played", "overdraw", "generated", "returned", "opponent"}

    def __init__(self, tracker: DeckTracker, catalog: CardCatalog) -> None:
        self.tracker = tracker
        self.catalog = catalog
        self.turn = 1
        self.events: list[dict] = []
        self._initial = deepcopy(tracker)
        self._inputs: list[_Observation | _Move] = []
        self._manual_indices: list[int] = []
        self.has_partial_draws = False
        self._remaining_after_partial: int | None = None
        # A manually played/returned copy can remain visible during animation.
        self._departures: Counter[str] = Counter()

    @property
    def can_undo(self) -> bool:
        return bool(self._manual_indices)

    def _append(self, kind: str, card_id: str, source: str, count: int = 1, name: str = "") -> None:
        card = self.catalog.cards.get(card_id)
        self.events.append(dict(turn=self.turn, kind=kind, card_id=card_id,
                                name=name or (card.name if card else card_id),
                                source=source, count=count))

    def _claim(self, card_id: str, kinds: tuple[str, ...], *, name: str = "") -> str:
        """Replace one same-turn estimate with the user's confirmed event."""
        for i in range(len(self.events) - 1, -1, -1):
            row = self.events[i]
            if row["turn"] != self.turn:
                break
            if name and row["name"] != name:
                continue
            if row["card_id"] == card_id and row["source"] == "estimated" and row["kind"] in kinds:
                if row["count"] == 1:
                    del self.events[i]
                else:
                    self.events[i] = {**row, "count": row["count"] - 1}
                return row["kind"]
        return ""

    def observe(self, counts: dict[str, int], total: int | None, *, infer_plays: bool) -> None:
        if total is not None and (type(total) is not int or total < 0):
            raise ValueError("牌库数量必须是非负整数")
        self._commit(_Observation(counts.copy(), total, infer_plays))

    def observe_partial(self, visible: Counter[str], total: int | None) -> bool:
        # Save only the evidence, never fill the replay input with inferred
        # cards. Undo may remove a previous manual addition to the hand.
        return self._commit(_Observation(dict(visible), total, infer_plays=False, partial=True))

    def _observe(self, sample: _Observation) -> bool:
        before = Counter(self.tracker.hand_snapshot)
        seen = Counter(sample.counts)
        new = seen - before
        reference = self.tracker.observed_total if not self.has_partial_draws else self._remaining_after_partial
        if sample.partial:
            new -= self._departures
            new &= Counter(self.tracker.deck_counts)
            # Use the displayed total only as a limit here. Reconciling it
            # early would charge later identified cards as unknown losses.
            if not new or (sample.total is not None and self.tracker.total_remaining - new.total() < sample.total):
                return False
            after = before + new
        else:
            # A complete hand can show the animation ended, or the deck
            # can corroborate a fresh draw of the same name in this turn.
            self._departures &= new
            if (self._departures and sample.total is not None and reference is not None
                    and reference - sample.total >= new.total()):
                self._departures.clear()
            after = seen - self._departures
        debited = self.tracker.update_counts(after)
        # Partial draws invalidate the displayed total. Carry forward only the
        # unexplained balance from the last complete read, never the partial OCR.
        self._remaining_after_partial = reference - debited.total() if sample.partial and reference is not None else None
        self.has_partial_draws = sample.partial
        for cid, count in debited.items():
            self._append("draw", cid, "estimated", count)
        if sample.partial:
            return True
        for cid, count in (after - before - debited).items():
            card = self.catalog.cards.get(cid)
            # The catalog can identify a token, but a screenshot does not prove
            # which effect added it, or that it wasn't shuffled into the deck.
            kind = "generated" if card and "generated" in card.traits else "uncertain"
            self._append(kind, cid, "estimated", count)
        if sample.infer_plays:
            for cid, count in (before - after).items():
                self._append("left_hand", cid, "estimated", count)
        if sample.total is None:
            self.tracker.observed_total = None
        else:
            delta = sample.total - self.tracker.total_remaining
            self.tracker.reconcile_total(sample.total)
            if delta:
                self._append("uncertain", "", "estimated", abs(delta), _GAIN if delta > 0 else _LOSS)
        return True

    def set_turn(self, turn: int) -> bool:
        if type(turn) is not int or turn < 1:
            raise ValueError("回合数必须是正整数")
        if turn <= self.turn:
            return False
        self._commit(_Move("next_turn", source="confirmed", count=turn))
        return True

    def record_played(self, card_id: str) -> None:
        self._commit(_Move("played", card_id, "confirmed"))

    def record_returned(self, card_id: str, *, source: str, count: int) -> None:
        if source not in {"hand", "other"}:
            raise ValueError("无效的洗回来源")
        self._commit(_Move("returned", card_id, "confirmed", count, source == "hand"))

    def apply_command(self, command: dict) -> None:
        if not isinstance(command, dict) or not isinstance(command.get("kind"), str):
            raise ValueError("无效的记牌指令")
        kind = command["kind"]
        if kind == "undo":
            self._undo()
        elif kind == "next_turn":
            self._commit(_Move(kind))
        elif kind in self._CARD_COMMANDS:
            cid = command.get("card_id")
            if not isinstance(cid, str) or not cid or cid not in self.catalog.cards:
                raise ValueError("未找到指定卡牌")
            self._commit(_Move(kind, cid))
        else:
            raise ValueError("不支持的记牌指令")

    def _commit(self, step: _Observation | _Move) -> bool:
        if isinstance(step, _Observation):
            if not self._observe(step):
                # Undoing e.g. "generated" may turn a previously covered
                # sighting into a draw. Keep the evidence once, without
                # publishing a duplicate event on every frame.
                if self.can_undo and self._inputs[-1] != step:
                    self._inputs.append(step)
                return False
        else:
            self._move(step)
            if step.source == "manual":
                self._manual_indices.append(len(self._inputs))
        self._inputs.append(step)
        return True

    def _move(self, step: _Move) -> None:
        kind, cid = step.kind, step.card_id
        manual = step.source == "manual"
        if kind == "next_turn":
            self._departures.clear()
            self.turn = self.turn + 1 if manual else step.count
            self._append(kind, "", step.source, name=f"第 {self.turn} 回合")
            return
        loss, gain = self.tracker.pending_loss, self.tracker.pending_gain
        before_total = self.tracker.total_remaining
        held = self.tracker.hand_snapshot.get(cid, 0)
        if kind == "overdraw" and not loss and self._claim("", ("uncertain",), name=_LOSS):
            # A sole remaining name (including the last card in the deck)
            # allowed OCR to settle the count already, but not the cause.
            self._append(kind, cid, step.source)
            return
        if kind in {"minus", "overdraw", "plus"}:
            self.tracker.correct(cid, 1 if kind == "plus" else -1)
        elif kind == "played":
            left = manual and bool(self._claim(cid, ("left_hand",)))
            self.tracker.record_played(cid, already_left=left, resolve=manual)
        elif kind == "returned":
            hand = step.from_hand
            if manual:
                left = self._claim(cid, ("left_hand",))
                hand = not left and self.tracker.hand_snapshot.get(cid, 0) > 0
            self.tracker.record_returned(cid, source="hand" if hand else "other",
                                         count=step.count, resolve=manual)
        elif kind == "generated":
            hand = self.tracker.hand_snapshot
            seen = self._claim(cid, ("draw", "generated", "uncertain")) if hand.get(cid) else ""
            if seen == "draw":
                # A same-name token was provisionally debited as a draw.
                self.tracker.correct(cid, 1)
            elif not seen:
                hand[cid] = hand.get(cid, 0) + 1
        if self.tracker.total_remaining != before_total:
            self._remaining_after_partial = None
        if manual and self.tracker.hand_snapshot.get(cid, 0) < held:
            self._departures[cid] += 1
        if manual and self.tracker.pending_loss < loss:
            self._claim("", ("uncertain",), name=_LOSS)
        if manual and self.tracker.pending_gain < gain:
            self._claim("", ("uncertain",), name=_GAIN)
        # Public opposing plays only enter the timeline, never our deck.
        self._append(kind, cid, step.source, step.count)

    def _undo(self) -> None:
        if not self.can_undo:
            raise ValueError("没有可以撤销的手动记录")
        skip = self._manual_indices[-1]
        rebuilt = MatchHistory(deepcopy(self._initial), self.catalog)
        for index, step in enumerate(self._inputs):
            if index == skip:
                continue
            if isinstance(step, _Move) and step.from_hand:
                # Undo can remove the only observation of a generated card.
                # A later confirmed hand return still proves that copy existed.
                hand = rebuilt.tracker.hand_snapshot
                hand[step.card_id] = max(step.count, hand.get(step.card_id, 0))
            rebuilt._commit(step)
        # BattleRunner retains its reference to the original tracker.
        self.tracker.restore(rebuilt.tracker)
        self.turn = rebuilt.turn
        self.events = rebuilt.events
        self._inputs = rebuilt._inputs
        self._manual_indices = rebuilt._manual_indices
        self._departures = rebuilt._departures
        self.has_partial_draws = rebuilt.has_partial_draws
        self._remaining_after_partial = rebuilt._remaining_after_partial
