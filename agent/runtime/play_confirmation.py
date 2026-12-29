"""Read-only evidence for a single dispatched play. Pixels never commit a play."""
from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass

from battle_engine.models import CardCatalog, CardDefinition
from battle_engine.observer import ObservedHandCard
from battle_engine.strategies import UNNAMED, UNNAMED_FOLLOWER
from .backend import MaaBackend


@dataclass(frozen=True)
class PlayObservation:
    energy: tuple[int, int]
    hand: int
    deck: int | None
    allies: int

    @classmethod
    def read(cls, backend: MaaBackend, frame) -> PlayObservation | None:
        if frame is None:
            return None
        energy = backend.read_energy_points(frame=frame)
        hand = backend.read_hand_count(frame=frame)
        board = backend.observe_board_state(frame=frame)
        if energy is None or hand is None or board is None:
            return None
        return cls(energy, hand, backend.read_deck_count(frame=frame), board.ally_count)

    def matches(self, before: PlayObservation, card: CardDefinition, cost: int) -> bool:
        if self.energy != (before.energy[0] - cost, before.energy[1]):
            return False
        added = self.allies - before.allies
        minimum = int(card.type == "follower")
        # An unidentified follower may bring tokens. Only the observed bodies
        # count, never an assumed number of summons in the decision engine.
        maximum = 5 - before.allies if card.id == UNNAMED_FOLLOWER else minimum + card.effects.summon_count
        if not minimum <= added <= maximum:
            return False

        # One physical copy leaves the hand. A draw (even the very same name)
        # can obscure that loss; require an independently observed deck change.
        if self.deck is None or before.deck is None or self.deck == before.deck:
            return self.hand == before.hand - 1
        drawn = before.deck - self.deck
        return drawn > 0 and (cost > 0 or added > 0) and self.hand == min(9, before.hand - 1 + drawn)

    def identifies(self, before: PlayObservation, hand: tuple[ObservedHandCard, ...],
                   source: ObservedHandCard, visible: tuple[ObservedHandCard, ...], catalog: CardCatalog,
                   cost_before: Callable[[ObservedHandCard], int | None]) -> bool:
        """After matching the play's effects, rule out losing another physical card."""
        selected = source.card.card_id
        if visible:
            if len(visible) != self.hand:
                return False
            if (source.cost_center and len(hand) == before.hand == self.hand + 1
                    and any(item.card.card_id in UNNAMED for item in hand)):
                # Removing one card can uncover a previously truncated title.
                # Check the surviving slots in order, not just the number of
                # cards sharing a generic "unidentified" label.
                kept = [item.card for item in hand if item.card.hand_index != source.card.hand_index]
                return all(
                    (old.card_id == item.card.card_id and old.card_id not in UNNAMED)
                    or (old.card_id in UNNAMED and old.observed_cost is not None
                        and old.observed_cost == item.card.observed_cost
                        and (old.card_id == UNNAMED_FOLLOWER) == (catalog.cards[item.card.card_id].type == "follower"))
                    for old, item in zip(kept, visible, strict=True)
                )
            left = Counter(item.card.card_id for item in visible)
            expected = Counter(item.card.card_id for item in hand)
            expected[selected] -= 1
            if not expected <= left:
                return False
            if left[selected] == expected[selected]:
                return True

        # With a folded hand or same-name draw, a different card could have
        # produced the same effect at a discount. Check the actual pre-swipe cost.
        if len(hand) != before.hand:
            return False
        paid = before.energy[0] - self.energy[0]
        for item in hand:
            if item.card.card_id == selected:
                continue
            other = catalog.cards[item.card.card_id]
            # OCR-only entries with a placeholder zero have no reliable effects.
            if other.base_cost and not self.matches(before, other, paid):
                continue
            if cost_before(item) in (None, paid):
                return False
        return True
