from __future__ import annotations

from dataclasses import dataclass

from .models import BattleProfile, BattleState, CardCatalog, CardDefinition, CardRule, ObservedCard, UnknownFollower


@dataclass(frozen=True)
class BattleOptions:
    """Entry-point constraints, independent of deck strategy and mission goals."""
    extra_cards: frozenset[str] = frozenset()
    trust_profile_deck: bool = True
    strict_mulligan: bool = False
    keep_extra_one_drops: bool = False
    require_self_damage_hp: bool = False
    skip_targeted_evolution: bool = False


class GenericStrategy:
    use_extra_energy = False
    live_cost = False
    follower_fallback = False
    require_self_damage_hp = False
    skip_targeted_evolution = False

    def card_pool(self, profile: BattleProfile, catalog: CardCatalog) -> frozenset[str]:
        return frozenset(item.card_id for item in profile.deck) | frozenset(
            cid for cid, card in catalog.cards.items() if "generated" in card.traits
        )

    def accepts(self, card: ObservedCard, catalog: CardCatalog) -> bool:
        return card.card_id is not None and not catalog.cards[card.card_id].name_only

    def priority(self, cid: str | None, cost: int, profile: BattleProfile, catalog: CardCatalog) -> int:
        return profile.cards.get(cid, CardRule()).play_priority if cid is not None else 0

    def allow_card(self, card: CardDefinition | UnknownFollower, state: BattleState) -> bool:
        return True

    def setup_bonus(self, card_id: str | None, added_followers: int) -> int:
        return 0


class MidrangeStrategy(GenericStrategy):
    live_cost = True
    require_self_damage_hp = True
    skip_targeted_evolution = True

    def allow_card(self, card: CardDefinition | UnknownFollower, state: BattleState) -> bool:
        return (not card.effects.damage_lowest_health or
                (state.ally_health is not None and state.enemy_health is not None and state.ally_health >= state.enemy_health))

    def card_pool(self, profile: BattleProfile, catalog: CardCatalog) -> frozenset[str]:
        return frozenset(cid for cid, card in catalog.cards.items()
                         if (profile.cards.get(cid, CardRule()).target or card.default_target).type
                         in {"none", "enemy_leader", "ally_leader"})

    def accepts(self, card: ObservedCard, catalog: CardCatalog) -> bool:
        if card.observed_cost is None:
            return False
        if card.card_id is None or catalog.cards[card.card_id].name_only:
            return card.observed_type == "follower"
        return True

    def priority(self, cid: str | None, cost: int, profile: BattleProfile, catalog: CardCatalog) -> int:
        if cid is not None and cid in profile.cards:
            return profile.cards[cid].play_priority
        return (100 if catalog.played_card(cid).type == "follower" else 0) + cost


class AggroNightmareStrategy(GenericStrategy):
    """Deck-specific choices, not card mechanics or device operations."""

    use_extra_energy = True
    live_cost = True
    follower_fallback = True
    skip_targeted_evolution = True

    def allow_card(self, card: CardDefinition | UnknownFollower, state: BattleState) -> bool:
        if card.id == "10552310":  # 残虐的炸裂：快攻不主动用它只打自己。
            return (state.ally_health is not None and state.enemy_health is not None
                    and state.enemy_health <= state.ally_health)
        return True

    def setup_bonus(self, card_id: str | None, added_followers: int) -> int:
        return added_followers if card_id == "10253120" else 0  # 艾瑟拉


STRATEGIES = {
    "generic": GenericStrategy,
    "midrange": MidrangeStrategy,
    "aggro_nightmare": AggroNightmareStrategy,
}
