"""Positions and attack attempts within a single turn, independent of the device."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from .models import CardCatalog, CardDefinition, UnknownFollower


class Attack(Enum):
    FACE = "face"
    FOLLOWER_ONLY = "follower_only"
    UNCERTAIN = "uncertain"
    BLOCKED = "blocked"
    SPENT = "spent"


@dataclass
class Follower:
    card_id: str | None = None
    existing: bool = True
    attack: Attack = Attack.FACE


@dataclass
class TurnBoard:
    # Only an unread turn-start board can initialise every attacker as fresh.
    followers: list[Follower] | None = None

    def observe(self, count: int) -> list[Follower]:
        if self.followers is None:
            self.followers = [Follower() for _ in range(count)]
        elif len(self.followers) != count:
            self.invalidate(count)
        assert self.followers is not None
        return self.followers

    def invalidate(self, count: int) -> None:
        self.followers = [Follower(None, False, Attack.SPENT) for _ in range(count)]

    def indexes(self, *statuses: Attack) -> tuple[int, ...]:
        return tuple(i for i, body in enumerate(self.followers or (), 1) if body.attack in statuses)

    def after_attack(self, index: int, count: int | None) -> None:
        bodies = self.followers
        assert bodies is not None
        if count == len(bodies):
            bodies[index - 1].attack = Attack.SPENT
        elif count == len(bodies) - 1:
            del bodies[index - 1]
        else:
            # Never reopen spent positions when the result of a swipe is unclear.
            self.invalidate(len(bodies) if count is None else count)

    def after_play(self, card: CardDefinition | UnknownFollower, before: int, after: int, catalog: CardCatalog,
                   possible_grants: set[str]) -> None:
        bodies = self.observe(before)
        main = int(card.type == "follower")
        tokens = after - before - main
        if tokens < 0 or (not card.name_only and tokens > card.effects.summon_count):
            self.invalidate(after)
            return
        if card.effects.grants_storm_to:
            possible_grants.add(card.effects.grants_storm_to)
        for cid in [card.id] * main + [card.effects.summon_card_id] * tokens:
            status = self._entry_attack(cid, bodies, catalog, possible_grants)
            bodies.append(Follower(cid, False, status))

    @staticmethod
    def _entry_attack(cid: str | None, bodies: list[Follower], catalog: CardCatalog,
                      possible_grants: set[str]) -> Attack:
        if cid is None or catalog.cards[cid].name_only:
            return Attack.UNCERTAIN
        traits = catalog.cards[cid].traits
        if "storm" in traits or any(b.card_id and catalog.cards[b.card_id].effects.grants_storm_to == cid
                                    for b in bodies):
            return Attack.FACE
        if "conditional_storm" in traits or (cid in possible_grants and any(b.card_id is None for b in bodies)):
            return Attack.UNCERTAIN
        return Attack.FOLLOWER_ONLY if "rush" in traits else Attack.BLOCKED
