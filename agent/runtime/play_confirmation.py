"""Read-only evidence for a single dispatched play. Pixels never commit a play."""
from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass

from battle_engine.models import CardCatalog, CardDefinition, UnknownFollower
from battle_engine.observer import ObservedHandCard
from .backend import MaaBackend


@dataclass(frozen=True)
class PlayObservation:
    energy: tuple[int, int]
    hand: int
    deck: int | None
    allies: int

    @classmethod
    def read(cls, backend: MaaBackend, frame, *, energy: tuple[int, int] | None = None) -> PlayObservation | None:
        if frame is None:
            return None
        if energy is None:
            energy = backend.read_energy_points(frame=frame)
        hand = backend.read_hand_count(frame=frame)
        board = backend.observe_board_state(frame=frame)
        if energy is None or hand is None or board is None:
            return None
        return cls(energy, hand, backend.read_deck_count(frame=frame), board.ally_count)

    def shows_play(self, before: PlayObservation, cost: int) -> bool:
        """Evidence of a spent card, independent of its name and expected effects."""
        if self.energy != (before.energy[0] - cost, before.energy[1]):
            return False
        # One physical copy leaves the hand. A draw (even the very same name)
        # can obscure that loss; require an independently observed deck change.
        if self.deck is None or before.deck is None or self.deck == before.deck:
            return self.hand == before.hand - 1
        drawn = before.deck - self.deck
        return drawn > 0 and (cost > 0 or self.allies > before.allies) and self.hand == min(9, before.hand - 1 + drawn)

    def matches(self, before: PlayObservation, card: CardDefinition | UnknownFollower, cost: int) -> bool:
        added = self.allies - before.allies
        minimum = int(card.type == "follower")
        # An unidentified follower may bring tokens. Only the observed bodies
        # count, never an assumed number of summons in the decision engine.
        maximum = 5 - before.allies if card.name_only else minimum + card.effects.summon_count
        return minimum <= added <= maximum and self.shows_play(before, cost)

    def can_continue(self, before: PlayObservation, cost: int) -> bool:
        """A generated card or refund can hide one change. Never use this to credit an ID."""
        return self.shows_play(before, cost) or (
            self.energy[1] == before.energy[1] and self.allies > before.allies
            and (self.hand < before.hand or self.energy[0] < before.energy[0])
        )

    def identifies(self, before: PlayObservation, hand: tuple[ObservedHandCard, ...],
                   source: ObservedHandCard, visible: tuple[ObservedHandCard, ...], catalog: CardCatalog,
                   cost_before: Callable[[ObservedHandCard], int | None]) -> bool:
        """After matching the play's effects, rule out losing another physical card."""
        selected = source.card.card_id
        if visible:
            if len(visible) != self.hand:
                return False
            if (source.cost_center and len(hand) == before.hand == self.hand + 1
                    and any(item.card.card_id is None for item in hand)):
                if selected is not None:
                    # Don't mistake the selected card for a previously unreadable
                    # neighbour, even when both have the same type and cost.
                    copies = sum(item.card.card_id == selected for item in hand)
                    if sum(item.card.card_id == selected for item in visible) >= copies:
                        return False
                    if any(item.card.card_id is None and item.card.observed_type == source.card.observed_type
                           and item.card.observed_cost == source.card.observed_cost for item in visible):
                        return False
                # Removing one card can uncover a previously truncated title.
                # Check the surviving slots in order, not just the number of
                # cards sharing a generic "unidentified" label.
                kept = [item.card for item in hand if item.card.hand_index != source.card.hand_index]
                return all(
                    (old.card_id == item.card.card_id and old.card_id is not None)
                    or (old.card_id is None and old.observed_cost is not None
                        and old.observed_cost == item.card.observed_cost
                        and old.observed_type == item.card.observed_type)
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
            if item.card.hand_index == source.card.hand_index or (selected is not None and item.card.card_id == selected):
                continue
            other = catalog.played_card(item.card.card_id)
            # OCR-only entries with a placeholder zero have no reliable effects.
            if not other.name_only and not self.matches(before, other, paid):
                continue
            if cost_before(item) in (None, paid):
                return False
        return True
