"""One set of card rules for single plays, combos, lethal and PP planning."""
from __future__ import annotations

from dataclasses import dataclass, replace

from .models import (
    BattleProfile, BattleState, CardCatalog, CardEffects, CardRule, ObservedCard,
    PlannedCardPlay, Target,
)
from .strategies import GenericStrategy


def damage_after(effects: CardEffects, state: BattleState, target: Target) -> tuple[int | None, int | None]:
    own, enemy = state.ally_health, state.enemy_health
    if target.type not in {"none", "enemy_leader"}:
        return own, enemy
    own_hit, enemy_hit = effects.self_damage, effects.leader_damage
    if effects.damage_lowest_health:
        if own is None or enemy is None:
            return own, enemy
        enemy_hit = effects.leader_damage if enemy <= own else 0
        own_hit += effects.leader_damage if own <= enemy else 0
    return own - own_hit if own is not None else None, enemy - enemy_hit if enemy is not None else None


@dataclass(frozen=True)
class Play:
    step: PlannedCardPlay
    cost: int
    damage: int
    bodies: int
    after: BattleState | None  # None only for a confirmed-by-rules lethal projection.


@dataclass(frozen=True)
class PlayRules:
    profile: BattleProfile
    catalog: CardCatalog
    strategy: GenericStrategy
    playable_ids: frozenset[str]
    require_self_damage_hp: bool

    def accepts(self, card: ObservedCard) -> bool:
        return ((card.card_id is None or card.card_id in self.playable_ids)
                and self.strategy.accepts(card, self.catalog))

    def rule(self, cid: str | None) -> CardRule:
        return self.profile.cards.get(cid, CardRule()) if cid is not None else CardRule()

    def cost(self, card: ObservedCard) -> int:
        if card.observed_cost is not None:
            return card.observed_cost
        assert card.card_id is not None
        return self.catalog.cards[card.card_id].base_cost

    def storm(self, cid: str | None, state: BattleState) -> int:
        if cid is None:
            return 0
        card = self.catalog.cards[cid]
        if (state.enemy_has_ward or self.profile.attack.otherwise != "enemy_leader"
                or "storm" not in card.traits or card.type != "follower"):
            return 0
        return card.effects.storm_attack + (5 - state.board_slots) * card.effects.attack_per_other_follower

    def can_play(self, card: ObservedCard, state: BattleState) -> bool:
        """Cheap checks before reading HP or applying target-dependent effects."""
        cid = card.card_id
        if not card.playable or not self.accepts(card) or state.remaining_actions == 0:
            return False
        rule = self.rule(cid)
        when = rule.when
        needs_slot = self.catalog.played_card(cid).type in {"follower", "amulet"}
        return (rule.enabled and (cid is None or state.played_counts.get(cid, 0) < rule.max_uses_per_turn)
                and state.energy >= max(self.cost(card), when.minimum_energy)
                and state.board_slots >= max(int(needs_slot), when.minimum_board_slots)
                and (when.enemy_ward == "any" or (when.enemy_ward == "present") == state.enemy_has_ward))

    def simulate_play(self, card: ObservedCard, state: BattleState, target: Target | None = None) -> Play | None:
        if not self.can_play(card, state):
            return None
        cid = card.card_id
        definition = self.catalog.played_card(cid)
        if not self.strategy.allow_card(definition, state):
            return None
        effects = definition.effects
        target = target or self.rule(cid).target or definition.default_target
        if (state.goals.active or self.require_self_damage_hp) and effects.self_damage and state.ally_health is None:
            return None
        if effects.damage_lowest_health and (state.ally_health is None or state.enemy_health is None):
            return None
        own, enemy = damage_after(effects, state, target)
        if own is not None and own <= 0:
            return None
        if state.goals.draws and effects.last_words_self_damage and (own is None or own <= effects.last_words_self_damage):
            return None

        main = int(definition.type in {"follower", "amulet"})
        summons = effects.summon_count
        expected = summons
        if effects.summon_if_ahead:
            if state.ally_health is None or state.enemy_health is None:
                expected = 0  # Reserve space conservatively, award no speculative benefit.
            elif state.ally_health <= state.enemy_health:
                summons = expected = 0
        bodies = min(state.board_slots - main, expected) + int(definition.type == "follower")
        cost = self.cost(card)
        after = None
        if enemy is None or enemy > 0:
            counts = dict(state.played_counts)
            if cid is not None:
                counts[cid] = counts.get(cid, 0) + 1
            budget = state.remaining_actions if state.remaining_actions is not None else self.profile.safety.max_actions_per_turn
            after = replace(state, energy=state.energy - cost, board_slots=max(0, state.board_slots - main - summons),
                            hand=tuple(c for c in state.hand if c.hand_index != card.hand_index), played_counts=counts,
                            ally_health=own, enemy_health=enemy, remaining_actions=budget - 1)
        damage = state.enemy_health - enemy if state.enemy_health is not None and enemy is not None else 0
        return Play(PlannedCardPlay(cid, target, card.hand_index), cost, damage, bodies, after)
