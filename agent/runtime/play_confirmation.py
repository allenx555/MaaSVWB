"""Read-only evidence for a single dispatched play. Pixels never commit a play."""
from __future__ import annotations

from dataclasses import dataclass

from battle_engine.models import CardDefinition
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
        if not minimum <= added <= minimum + card.effects.summon_count:
            return False

        # One physical copy leaves the hand. A draw (even the very same name)
        # can obscure that loss; require an independently observed deck change.
        if self.deck is None or before.deck is None or self.deck == before.deck:
            return self.hand == before.hand - 1
        drawn = before.deck - self.deck
        return drawn > 0 and (cost > 0 or added > 0) and self.hand == min(9, before.hand - 1 + drawn)
