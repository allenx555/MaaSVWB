from __future__ import annotations

from dataclasses import dataclass, replace
from functools import lru_cache

from .models import (
    ActionPlan,
    BattleProfile,
    BattleState,
    CardCatalog,
    CardEffects,
    CardRule,
    ComboRule,
    ComboStep,
    ObservedCard,
    PlannedCardPlay,
    PlayCondition,
    Target,
)

from .objectives import BattleGoals
from .strategies import AggroNightmareStrategy, GenericStrategy, UNNAMED_CARD, midrange_catalog


@dataclass(frozen=True)
class _RankedPlan:
    plan: ActionPlan
    tie_order: int
    combo: bool


class BattlePolicy:
    """把已识别盘面映射为确定性的出牌计划，不执行任何设备操作。"""

    def __init__(self, profile: BattleProfile, catalog: CardCatalog, *,
                 supplemental_cards: frozenset[str] = frozenset()) -> None:
        self.profile = profile
        self.by_cost = profile.strategy == "midrange"
        self.catalog = midrange_catalog(catalog) if self.by_cost else catalog
        self.supplemental_cards = supplemental_cards
        self.strategy = AggroNightmareStrategy() if profile.strategy == "aggro_nightmare" else GenericStrategy()
        self.use_extra_energy = (self.strategy.use_extra_energy if profile.use_extra_energy is None
                                 else profile.use_extra_energy)
        if self.by_cost:
            self.playable_ids = frozenset(
                cid for cid, card in self.catalog.cards.items()
                if cid != UNNAMED_CARD and (profile.cards.get(cid, CardRule()).target or card.default_target).type
                in {"none", "enemy_leader", "ally_leader"}
            )
        else:
            self.playable_ids = supplemental_cards | frozenset(item.card_id for item in profile.deck) | frozenset(
                card_id for card_id, definition in catalog.cards.items() if "generated" in definition.traits
            )

    def extra_energy_state(self, state: BattleState) -> BattleState | None:
        """Preview one additional point, including the action spent activating it."""
        budget = state.remaining_actions if state.remaining_actions is not None else self.profile.safety.max_actions_per_turn
        if not self.use_extra_energy or budget < 2 or state.energy >= 20:
            return None
        # The battle observer marks affordability from the cost. Don't make
        # other disabled / unknown-cost cards playable in the preview.
        hand = tuple(replace(c, playable=True) if c.observed_cost == state.energy + 1 else c for c in state.hand)
        # If every candidate already fits, the extra point can only unlock a
        # minimum-energy rule. Don't run a second hand search just to spend PP.
        total = 0
        for card in hand:
            if not card.playable or card.card_id not in self.playable_ids:
                continue
            cost = self._cost(card)
            if cost > state.energy + 1:
                continue
            total += cost
            rule = self.profile.cards.get(card.card_id)
            if total > state.energy or (rule and rule.when.minimum_energy > cost):
                break
        else:
            return None
        return replace(state, energy=state.energy + 1, remaining_actions=budget - 1, hand=hand)

    def choose_play_plan(self, state: BattleState, *, extra_available: bool = False) -> ActionPlan | None:
        """按策略选择下一次操作。额外能量只预览，点击确认后必须重新规划。"""
        lethal = self.choose_lethal_plan(state)
        if lethal is not None:
            return lethal
        extra = self.extra_energy_state(state) if extra_available else None
        if extra is not None:
            finish = self.choose_lethal_plan(extra)
            if finish is not None:
                if finish.attack_index is not None:
                    return finish  # Attack and observe before paying for the extra point.
                return replace(finish, use_extra_energy=True)
        plan, route = self._ordinary_plan(state)
        if extra is None:
            return plan
        alternative, boosted = self._ordinary_plan(extra)
        if alternative is None or (plan and plan.steps == alternative.steps):
            return plan  # The same first play is affordable now. Reassess afterwards.
        if state.ally_health is None and any(self.catalog.cards[cid].effects.self_damage for cid in boosted):
            return plan
        if plan is None or self._benefit(extra, boosted) > self._benefit(state, route):
            return replace(alternative, use_extra_energy=True)
        return plan

    def _benefit(self, state: BattleState, route: tuple[str, ...]) -> tuple[tuple[int, ...], int, int, int]:
        """Extra PP must improve actual output. Spending more PP is not itself a benefit."""
        cards = tuple(self.catalog.cards[cid] for cid in route)
        goals = state.goals.route_score(cards, empty_board=state.board_slots == 5) if state.goals.active else ()
        damage = bodies = 0
        for card in cards:
            target = self.profile.cards.get(card.id, CardRule()).target or card.default_target
            effects = card.effects
            _, enemy = self._damage_after(effects, state, target)
            if enemy is not None and state.enemy_health is not None:
                damage += state.enemy_health - enemy
            damage += self._storm_damage(card.id, state)
            bodies += int(card.type == "follower")
            if not effects.summon_if_ahead or (state.ally_health is not None and state.enemy_health is not None
                                               and state.ally_health > state.enemy_health):
                bodies += effects.summon_count
        return goals, damage, min(state.board_slots, bodies), len(cards)

    def _ordinary_plan(self, state: BattleState) -> tuple[ActionPlan | None, tuple[str, ...]]:
        candidates: list[_RankedPlan] = []
        for index, combo in enumerate(self.profile.combos):
            plan = self._plan_combo(combo, state)
            if plan is not None:
                candidates.append(_RankedPlan(plan, index, True))

        for card in state.hand:
            plan = self._plan_single(card, state)
            if plan is not None:
                candidates.append(
                    _RankedPlan(plan, card.hand_index, False)
                )

        if not candidates:
            return None, ()
        optimal: dict[int, tuple[str, ...]] = {}
        if self.profile.play_mode == "maximize_energy":
            optimal = self._energy_routes(state)
            candidates = [
                item for item in candidates
                if item.combo or item.plan.steps[0].hand_index in optimal
            ]
        candidates.sort(
            key=lambda item: (
                # Among equally useful routes, play the scarce mission card
                # first. The next observation may change cost or board space.
                tuple(-v for v in state.goals.route_score(
                    (self.catalog.cards[item.plan.steps[0].card_id],), empty_board=state.board_slots == 5
                )) if state.goals.active and not self.profile.combos else (),
                -item.plan.priority,
                0 if item.combo else 1,
                item.tie_order,
                tuple(step.card_id for step in item.plan.steps),
            )
        )
        chosen = candidates[0]
        route = () if chosen.combo else optimal.get(chosen.plan.steps[0].hand_index)
        return chosen.plan, route or tuple(step.card_id for step in chosen.plan.steps)

    def needs_health(self, state: BattleState, *, comparing_extra: bool = False) -> bool:
        """Only read HP when it can affect this decision."""
        if not state.enemy_has_ward and any(state.ally_attacks):
            return True
        for card in state.hand:
            if not card.playable or card.card_id not in self.playable_ids:
                continue
            definition = self.catalog.cards[card.card_id]
            effects = definition.effects
            rule = self.profile.cards.get(card.card_id, CardRule())
            if not (effects.leader_damage or effects.self_damage or self._storm_damage(card.card_id, state)
                    or (comparing_extra and effects.summon_if_ahead)
                    or (state.goals.draws and effects.last_words_self_damage)):
                continue
            if self._cost(card) > state.energy or self._needs_slot(definition.type) and not state.board_slots:
                continue
            if state.remaining_actions != 0 and self._rule_available(rule, card.card_id, state):
                return True
        return False

    @staticmethod
    def _damage_after(effects: CardEffects, state: BattleState, target: Target) -> tuple[int | None, int | None]:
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

    def _damage_safe(self, card_id: str, state: BattleState, target: Target) -> bool:
        effects = self.catalog.cards[card_id].effects
        if (state.goals.active or self.supplemental_cards or self.by_cost) and effects.self_damage and state.ally_health is None:
            return False
        if effects.damage_lowest_health and (
            state.ally_health is None or state.enemy_health is None
            or (self.by_cost and state.ally_health < state.enemy_health)
        ):
            return False
        own, _enemy = self._damage_after(effects, state, target)
        if state.goals.draws and effects.last_words_self_damage:
            # Do not boost an immediately lethal Last Words risk for a draw.
            # The conditional damage is not subtracted from current HP.
            return own is not None and own > effects.last_words_self_damage
        return own is None or own > 0

    def _storm_damage(self, card_id: str, state: BattleState) -> int:
        card = self.catalog.cards[card_id]
        if (state.enemy_has_ward or self.profile.attack.otherwise != "enemy_leader"
                or "storm" not in card.traits or card.type != "follower"):
            return 0
        return card.effects.storm_attack + (5 - state.board_slots) * card.effects.attack_per_other_follower

    def choose_lethal_plan(self, state: BattleState) -> ActionPlan | None:
        """Return only the next action. Never credit predicted damage to the live turn."""
        if state.ally_health is None or state.enemy_health is None:
            return None
        budget = min(self.profile.safety.max_actions_per_turn,
                     state.remaining_actions if state.remaining_actions is not None else 100)
        attackers = sorted(
            ((i, attack) for i, attack in enumerate(state.ally_attacks, 1) if attack),
            key=lambda item: -item[1],
        )[:budget] if not state.enemy_has_ward and self.profile.attack.otherwise == "enemy_leader" else []
        cards = tuple(card for card in state.hand if card.playable and card.card_id in self.playable_ids
                      and self._cost(card) <= state.energy
                      and (self.catalog.cards[card.card_id].effects.leader_damage or self._storm_damage(card.card_id, state)))
        if not budget or len(cards) > 12:
            return None
        # The board has at most five slots. Only count observed bodies towards
        # a storm buff until a play has actually put another follower in play.
        storm = tuple(self._storm_damage(card.card_id, state) for card in cards)
        upper = sum(self.catalog.cards[card.card_id].effects.leader_damage + storm[i]
                    for i, card in enumerate(cards))
        if upper + sum(value for _, value in attackers) < state.enemy_health:
            return None

        @lru_cache(maxsize=None)
        def search(mask: int, own: int, enemy: int, slots: int, actions: int) -> tuple[int, ...] | None:
            if enemy <= 0:
                return ()
            if not actions:
                return None
            used = [card for index, card in enumerate(cards) if mask & (1 << index)]
            counts = dict(state.played_counts)
            for card in used:
                counts[card.card_id] = counts.get(card.card_id, 0) + 1
            current = replace(state, energy=state.energy - sum(self._cost(card) for card in used),
                              board_slots=slots, played_counts=counts, ally_health=own, enemy_health=enemy)
            routes: list[tuple[int, ...]] = []
            for index, card in enumerate(cards):
                if mask & (1 << index):
                    continue
                plan = self._plan_single(card, current)
                if plan is None:
                    continue
                effects = self.catalog.cards[card.card_id].effects
                next_own, next_enemy = self._damage_after(effects, current, plan.steps[0].target)
                if next_own is None or next_enemy is None or next_own <= 0:
                    continue
                cost = 1
                if storm[index] and next_enemy > 0:
                    next_enemy -= storm[index]
                    cost += 1  # Playing the follower and attacking are separate inputs.
                if next_enemy >= enemy or actions < cost:
                    continue
                occupied = int(self._needs_slot(self.catalog.cards[card.card_id].type)) + effects.summon_count
                rest = search(mask | (1 << index), next_own, next_enemy, max(0, slots - occupied), actions - cost)
                if rest is not None:
                    routes.append((index,) + rest)
            return min(routes, key=lambda route: (
                sum(self._cost(cards[index]) for index in route), len(route),
                tuple((-self.profile.cards.get(cards[index].card_id, CardRule()).play_priority,
                       cards[index].hand_index) for index in route),
            ), default=None)

        # No permutation search over the board. Taking the largest remaining
        # attack first gives the most face damage for any given action budget.
        enemy = state.enemy_health
        for used in range(len(attackers) + 1):
            if used:
                enemy -= attackers[used - 1][1]
            if enemy > upper:
                continue
            route = search(0, state.ally_health, enemy, state.board_slots, budget - used)
            if route is None:
                continue
            if used and (self.profile.attack.resume_play or not route):
                return ActionPlan("lethal:attack", 1000, (), attack_index=attackers[0][0])
            first = self._plan_single(cards[route[0]], state)
            if first is not None:
                reason = "lethal:combined" if used or any(storm[i] for i in route) else "lethal:direct_damage"
                return replace(first, reason=reason, priority=1000)
        return None

    def _energy_routes(self, state: BattleState) -> dict[int, tuple[str, ...]]:
        """Compare legal routes through this hand; execute only their first card.

        Draws and discounts are not predicted. Summons use a configured upper
        bound; the runner observes the actual result after each individual play.
        Explicit combos retain their existing priority/atomic execution contract.
        """
        cards = tuple(
            card for card in state.hand
            if card.playable and card.card_id in self.playable_ids
        )
        # A real hand has at most nine cards. Bound subset search even for noisy
        # OCR/custom callers; oversized observations keep the priority fallback.
        if len(cards) > 12:
            return {card.hand_index: (card.card_id,) for card in cards}
        costs = tuple(self._cost(card) for card in cards)
        base_slots = tuple(
            int(self._needs_slot(self.catalog.cards[card.card_id].type))
            for card in cards
        )
        rules = tuple(self.profile.cards.get(card.card_id, CardRule()) for card in cards)
        effects = tuple(self.catalog.cards[card.card_id].effects for card in cards)

        @lru_cache(maxsize=None)
        def objective_score(mask: int) -> tuple[int, ...]:
            if not state.goals.active:
                return ()
            selected = tuple(self.catalog.cards[card.card_id] for i, card in enumerate(cards)
                             if mask & (1 << i))
            return state.goals.route_score(selected, empty_board=state.board_slots == 5)

        def simulated_state(mask: int, board_slots: int, own: int | None, enemy: int | None) -> BattleState:
            energy = state.energy
            counts = dict(state.played_counts)
            for index, card in enumerate(cards):
                if mask & (1 << index):
                    energy -= costs[index]
                    counts[card.card_id] = counts.get(card.card_id, 0) + 1
            return replace(state, energy=energy, board_slots=board_slots, played_counts=counts,
                           ally_health=own, enemy_health=enemy)

        @lru_cache(maxsize=None)
        def best_route(mask: int, board_slots: int, added_followers: int, own: int | None,
                       enemy: int | None) -> tuple[tuple[int, ...], int, int, int]:
            if mask.bit_count() >= min(self.profile.safety.max_actions_per_turn,
                                       state.remaining_actions if state.remaining_actions is not None else 100):
                return objective_score(mask), 0, 0, mask
            current = simulated_state(mask, board_slots, own, enemy)
            return max((
                route_score(index, mask, board_slots, added_followers, own, enemy)
                for index, card in enumerate(cards)
                if not mask & (1 << index) and self._plan_single(card, current) is not None
            ), default=(objective_score(mask), 0, 0, mask))

        def route_score(index: int, mask: int, board_slots: int, added_followers: int,
                        own: int | None, enemy: int | None) -> tuple[tuple[int, ...], int, int, int]:
            next_slots = max(0, board_slots - base_slots[index] - effects[index].summon_count)
            added = board_slots - next_slots
            if self.catalog.cards[cards[index].card_id].type == "amulet":
                added -= 1
            current = simulated_state(mask, board_slots, own, enemy)
            target = rules[index].target or self.catalog.cards[cards[index].card_id].default_target
            own, enemy = self._damage_after(effects[index], current, target)
            used = mask | (1 << index)
            goals, spent, setup, selected = (objective_score(used), 0, 0, used) if enemy is not None and enemy <= 0 else best_route(
                used, next_slots, added_followers + added, own, enemy,
            )
            # The bonus only breaks equal-energy routes. Counting occupied slots
            # added by this route avoids assuming identities of existing cards.
            setup += self.strategy.setup_bonus(cards[index].card_id, added_followers)
            return goals, costs[index] + spent, setup, selected

        routes = {
            card.hand_index: route_score(index, 0, state.board_slots, 0, state.ally_health, state.enemy_health)
            for index, card in enumerate(cards)
            if self._plan_single(card, state) is not None
        }
        optimum = max((value[:3] for value in routes.values()), default=None)
        return {index: tuple(c.card_id for i, c in enumerate(cards) if value[3] & (1 << i))
                for index, value in routes.items() if value[:3] == optimum}

    def choose_mulligan_replacements(
        self, hand: tuple[ObservedCard, ...], *, goals: BattleGoals = BattleGoals()
    ) -> tuple[int, ...]:
        """返回应交换的起手序号；未识别卡牌不会出现在 hand 中，因而会安全保留。"""
        if not self.profile.mulligan.enabled:
            return ()
        keep = frozenset(self.profile.mulligan.keep)
        if self.supplemental_cards:
            keep |= frozenset(cid for cid in self.supplemental_cards if self.catalog.cards[cid].base_cost == 1)
            hand = tuple(item for item in hand if item.card_id in self.playable_ids)
        if goals.active:
            keep = keep | frozenset(
                item.card_id for item in hand
                if item.card_id in self.playable_ids
                and self.profile.cards.get(item.card_id, CardRule()).enabled
                and self._cost(item) <= 2
                and any(goals.route_score((self.catalog.cards[item.card_id],), empty_board=True))
            )
            return tuple(card.hand_index for card in hand if card.card_id in self.playable_ids and card.card_id not in keep)
        if self.profile.mulligan.keep_all_if_any_kept and any(
            card.card_id in keep for card in hand
        ):
            return ()
        return tuple(card.hand_index for card in hand if card.card_id not in keep)

    def _plan_single(
        self, observed: ObservedCard, state: BattleState
    ) -> ActionPlan | None:
        if state.remaining_actions == 0 or not observed.playable or observed.card_id not in self.playable_ids:
            return None
        definition = self.catalog.cards.get(observed.card_id)
        if definition is None:
            return None
        if self.by_cost and observed.observed_cost is None:
            return None
        rule = self.profile.cards.get(observed.card_id, CardRule())
        if not self._rule_available(rule, observed.card_id, state):
            return None
        cost = self._cost(observed)
        if cost > state.energy or self._needs_slot(definition.type) and state.board_slots < 1:
            return None
        target = rule.target or definition.default_target
        if not self.strategy.allow_card(observed.card_id, state) or not self._damage_safe(observed.card_id, state, target):
            return None
        priority = rule.play_priority
        if self.by_cost and observed.card_id not in self.profile.cards:
            # Greedy curve: a body first, then the biggest affordable play.
            priority = (100 if definition.type == "follower" else 0) + cost
        return ActionPlan(
            reason=f"card:{observed.card_id}@hand:{observed.hand_index}",
            priority=priority,
            steps=(PlannedCardPlay(observed.card_id, target, observed.hand_index),),
        )

    def _plan_combo(self, combo: ComboRule, state: BattleState) -> ActionPlan | None:
        planned = self._plan_steps(combo.steps, state)
        if planned is None:
            return None
        return ActionPlan(
            reason=f"combo:{combo.id}", priority=combo.priority, steps=planned
        )

    def refresh_play_plan(self, plan: ActionPlan, state: BattleState) -> ActionPlan | None:
        """重新校验待执行步骤并绑定实时手牌序号，不重新竞争优先级。"""
        steps = tuple(ComboStep(step.card_id, step.target) for step in plan.steps)
        planned = self._plan_steps(steps, state)
        return replace(plan, steps=planned) if planned is not None else None

    def _plan_steps(
        self, steps: tuple[ComboStep, ...], state: BattleState
    ) -> tuple[PlannedCardPlay, ...] | None:
        available = sorted(state.hand, key=lambda card: card.hand_index)
        remaining_energy = state.energy
        remaining_slots = state.board_slots
        own, enemy = state.ally_health, state.enemy_health
        if state.remaining_actions is not None and len(steps) > state.remaining_actions:
            return None
        local_uses = dict(state.played_counts)
        planned: list[PlannedCardPlay] = []

        for index, step in enumerate(steps):
            rule = self.profile.cards.get(step.card_id, CardRule())
            step_state = replace(
                state,
                energy=remaining_energy,
                board_slots=remaining_slots,
                ally_health=own,
                enemy_health=enemy,
            )
            if not self._rule_available(
                rule, step.card_id, step_state, played_counts=local_uses
            ):
                return None
            match = next(
                (
                    card
                    for card in available
                    if card.card_id == step.card_id and card.playable
                ),
                None,
            )
            if match is None:
                return None
            definition = self.catalog.cards.get(step.card_id)
            if definition is None:
                return None
            cost = self._cost(match)
            needs_slot = self._needs_slot(definition.type)
            if cost > remaining_energy or needs_slot and remaining_slots < 1:
                return None
            remaining_energy -= cost
            remaining_slots = max(0, remaining_slots - int(needs_slot) - definition.effects.summon_count)
            available.remove(match)
            local_uses[step.card_id] = local_uses.get(step.card_id, 0) + 1
            target = step.target or rule.target or definition.default_target
            if not self.strategy.allow_card(step.card_id, step_state) or not self._damage_safe(step.card_id, step_state, target):
                return None
            own, enemy = self._damage_after(definition.effects, step_state, target)
            if enemy is not None and enemy <= 0 and index < len(steps) - 1:
                return None
            planned.append(PlannedCardPlay(step.card_id, target, match.hand_index))

        return tuple(planned)

    def _rule_available(
        self,
        rule: CardRule,
        card_id: str,
        state: BattleState,
        *,
        played_counts: dict[str, int] | None = None,
    ) -> bool:
        counts = played_counts if played_counts is not None else state.played_counts
        if not rule.enabled or counts.get(card_id, 0) >= rule.max_uses_per_turn:
            return False
        return self._condition_matches(rule.when, state)

    @staticmethod
    def _condition_matches(condition: PlayCondition, state: BattleState) -> bool:
        if state.energy < condition.minimum_energy:
            return False
        if state.board_slots < condition.minimum_board_slots:
            return False
        if condition.enemy_ward == "present" and not state.enemy_has_ward:
            return False
        if condition.enemy_ward == "absent" and state.enemy_has_ward:
            return False
        return True

    def _cost(self, observed: ObservedCard) -> int:
        if observed.observed_cost is not None:
            return observed.observed_cost
        return self.catalog.cards[observed.card_id].base_cost

    @staticmethod
    def _needs_slot(card_type: str) -> bool:
        return card_type in {"follower", "amulet"}
