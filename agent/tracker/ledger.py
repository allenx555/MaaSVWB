from __future__ import annotations

import re
from collections import Counter

from battle_engine.models import BattleProfile, CardCatalog, ObservedCard

_DECK_CODE_RE = re.compile(r"\d+\.\d+(?:\.[A-Za-z0-9_-]+)+")


class DeckTracker:
    """An estimated multiset with shared, unidentified additions and removals.

    deck_counts records named copies *before* unidentified changes. One missed
    draw might affect any name, but costs exactly one card across the whole deck.
    The per-name minima need not add up to the deck size.
    """

    def __init__(self, initial_counts: dict[str, int], played_total: dict[str, int] | None = None,
                 hand_snapshot: dict[str, int] | None = None, unknown_count: int = 0,
                 observed_total: int | None = None) -> None:
        self.initial_counts = dict(initial_counts)
        self.deck_counts = dict(initial_counts)
        self.played_total = dict(played_total or {})
        self.hand_snapshot = dict(hand_snapshot or {})
        self.pending_gain = unknown_count
        self.pending_loss = 0
        self.observed_total = observed_total
        # A known shuffle *after* a missed draw cannot have been that draw.
        self._protected: Counter[str] = Counter()

    def restore(self, snapshot: DeckTracker) -> None:
        """Restore the contents of this same deck after replaying observations."""
        self.deck_counts = snapshot.deck_counts.copy()
        self.hand_snapshot = snapshot.hand_snapshot.copy()
        self.played_total = snapshot.played_total.copy()
        self.pending_gain = snapshot.pending_gain
        self.pending_loss = snapshot.pending_loss
        self.observed_total = snapshot.observed_total
        self._protected = snapshot._protected.copy()

    @classmethod
    def from_profile(cls, profile: BattleProfile) -> DeckTracker:
        return cls({entry.card_id: entry.copies for entry in profile.deck})

    @classmethod
    def from_validated_code(cls, code: object, catalog: CardCatalog) -> DeckTracker:
        """Execution requires one complete code, optionally inside multiline share text."""
        tokens = code.split() if isinstance(code, str) else ()
        codes = [token for token in tokens if _DECK_CODE_RE.fullmatch(token)]
        short_ids = codes[0].split(".")[2:] if len(codes) == 1 else ()
        if len(short_ids) != 40:
            raise ValueError("请提供一份完整的 40 张牌组码")
        unknown = set(short_ids).difference(catalog.by_deck_code)
        if unknown:
            raise ValueError("卡牌目录缺少这些牌组码 ID：" + ", ".join(sorted(unknown)))
        return cls.from_deck_code(codes[0], catalog)

    @classmethod
    def from_deck_code(cls, code: str, catalog: CardCatalog) -> DeckTracker:
        match = _DECK_CODE_RE.search(code)
        if not match:
            return cls({})
        mapping = catalog.by_deck_code
        return cls(dict(Counter(mapping.get(s, s) for s in match.group().split(".")[2:])))

    @property
    def unknown_count(self) -> int:
        """Number of unresolved changes, not the sum of interval widths."""
        return self.pending_gain + self.pending_loss

    @property
    def total_remaining(self) -> int:
        return sum(self.deck_counts.values()) + self.pending_gain - self.pending_loss

    @property
    def ranges(self) -> dict[str, list[int]]:
        """Keep zeroes, and never allocate the same remaining slot twice."""
        lower = {cid: max(self._protected[cid], n - self.pending_loss)
                 for cid, n in self.deck_counts.items()}
        slack = self.total_remaining - sum(lower.values())
        return {cid: [low, min(self.deck_counts[cid] + self.pending_gain, low + slack)]
                for cid, low in lower.items()}

    @property
    def remaining(self) -> dict[str, int]:
        return {cid: low for cid, (low, _) in self.ranges.items() if low}

    def _normalize(self) -> None:
        # A loss beyond the possible named copies must have consumed an
        # unidentified gain. This also handles decks with no known list.
        excess = self.pending_loss - (sum(self.deck_counts.values()) - sum(self._protected.values()))
        if excess > 0:
            self.pending_loss -= excess
            self.pending_gain -= excess
        if self.pending_loss and not self.pending_gain:
            limits = self.ranges
            if all(lo == hi for lo, hi in limits.values()):
                self.deck_counts = {cid: lo for cid, (lo, _) in limits.items()}
                self.pending_loss = 0
        if not self.pending_loss:
            self._protected.clear()

    def reconcile_total(self, total: int) -> None:
        """Record a stable observed size without distributing losses over names."""
        if type(total) is not int or total < 0:
            raise ValueError("牌库数量必须是非负整数")
        delta = total - self.total_remaining
        if delta < 0:
            self.pending_loss -= delta
            for cid in self._protected:
                self._protected[cid] = max(0, self._protected[cid] + delta)
        else:
            self.pending_gain += delta
        self._normalize()
        self.observed_total = total

    def _take(self, card_id: str, *, resolve: bool = False) -> bool:
        """A new draw reduces the total. Naming a previous loss does not."""
        if self.deck_counts.get(card_id, 0) > self._protected[card_id] and resolve and self.pending_loss:
            self.pending_loss -= 1
            self.deck_counts[card_id] -= 1
        elif self.deck_counts.get(card_id, 0) > 0:
            self.deck_counts[card_id] -= 1
            if self._protected[card_id]:
                self._protected[card_id] -= 1
        elif self.pending_gain:
            self.pending_gain -= 1
        else:
            return False
        self._normalize()
        return True

    def correct(self, card_id: str, delta: int) -> None:
        """Resolve one unknown movement first, or edit the estimated total."""
        before = self.total_remaining
        if delta == -1:
            if not self._take(card_id, resolve=True):
                raise ValueError("该卡牌已无剩余")
        elif delta == 1:
            self.deck_counts[card_id] = self.deck_counts.get(card_id, 0) + 1
            if self.pending_gain:
                self.pending_gain -= 1
            if self.pending_loss:
                self._protected[card_id] += 1
            self._normalize()
        else:
            raise ValueError("单次只能校正一张牌")
        if self.total_remaining != before:
            self.observed_total = None

    def update_hand(self, hand: tuple[ObservedCard, ...], *, infer_plays: bool = True) -> Counter[str]:
        """Debit only newly visible copies after a complete observation.

        A disappearance may be a discard, return or play. The session can log
        it separately, but only confirmed plays belong in played_total.
        """
        known = Counter(card.card_id for card in hand if card.card_id is not None)
        return self.update_counts(known) if known.total() == len(hand) else Counter()

    def update_counts(self, snapshot: Counter[str]) -> Counter[str]:
        """Apply a hand snapshot already reconciled with any partial reads."""
        debited: Counter[str] = Counter()
        for card_id, count in (snapshot - Counter(self.hand_snapshot)).items():
            for _ in range(count):
                if self._take(card_id):
                    debited[card_id] += 1
        if debited:
            self.observed_total = None
        self.hand_snapshot = dict(snapshot)
        return debited

    def record_played(self, card_id: str, *, already_left: bool = False, resolve: bool = False) -> None:
        """Never debit a copy twice for moving from deck to hand to play."""
        self.played_total[card_id] = self.played_total.get(card_id, 0) + 1
        if already_left:
            return
        if self.hand_snapshot.get(card_id, 0):
            self.hand_snapshot[card_id] -= 1
        elif resolve:
            # An out-of-deck card can be played without a previously seen draw.
            if self.deck_counts.get(card_id, 0):
                self.correct(card_id, -1)
        elif self._take(card_id):
            self.observed_total = None

    def record_returned(self, card_id: str, *, source: str = "other", count: int = 1,
                        resolve: bool = False) -> None:
        """Record a confirmed return, optionally identifying a previous gain."""
        if source not in {"hand", "other"} or type(count) is not int or count <= 0:
            raise ValueError("无效的洗回事件")
        if source == "hand":
            if self.hand_snapshot.get(card_id, 0) < count:
                raise ValueError("洗回数量超过已知手牌")
            self.hand_snapshot[card_id] -= count
        if resolve:
            for _ in range(count):
                self.correct(card_id, 1)
        else:
            self.deck_counts[card_id] = self.deck_counts.get(card_id, 0) + count
            if self.pending_loss:
                self._protected[card_id] += count
            self.observed_total = None
