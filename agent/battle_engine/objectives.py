"""Optional single-match preferences. Only the mission screen confirms progress."""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .models import CardDefinition, UnknownFollower


@dataclass(frozen=True)
class BattleGoals:
    followers: int = 0
    spells: int = 0
    amulets: int = 0
    plays: int = 0
    draws: int = 0
    evolutions: int = 0

    @property
    def active(self) -> bool:
        return any((self.followers, self.spells, self.amulets, self.plays, self.draws, self.evolutions))

    def route_score(self, cards: tuple[CardDefinition | UnknownFollower, ...], *, empty_board: bool) -> tuple[int, ...]:
        """Prefer covering several goals, then scarce spells and more useful plays.

        Playing a body is only an opportunity to evolve. A Last Words draw is
        conditional. Neither is counted as a confirmed mission action.
        """
        kinds = [card.type for card in cards]
        followers = kinds.count("follower")
        spells = min(self.spells, kinds.count("spell"))
        direct = (min(self.followers, followers), spells, min(self.amulets, kinds.count("amulet")),
                  min(self.plays, len(cards)))
        draw = min(self.draws, sum(card.effects.last_words_draw for card in cards))
        body = int(self.evolutions > 0 and empty_board and followers > 0)
        return sum(n > 0 for n in direct), spells, sum(direct), body, draw

    def after_play(self, card: CardDefinition | UnknownFollower) -> BattleGoals:
        """Cap the local bias once enough plays have been attempted in this battle."""
        if not self.active:
            return self
        return replace(self, followers=max(0, self.followers - (card.type == "follower")),
                       spells=max(0, self.spells - (card.type == "spell")),
                       amulets=max(0, self.amulets - (card.type == "amulet")),
                       plays=max(0, self.plays - 1))

    def after_evolution(self) -> BattleGoals:
        return replace(self, evolutions=self.evolutions - 1) if self.evolutions else self
