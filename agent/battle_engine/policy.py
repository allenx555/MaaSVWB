from __future__ import annotations

from dataclasses import dataclass, replace
from functools import lru_cache

from .models import (
    ActionPlan,
    BattleProfile,
    BattleState,
    CardCatalog,
    CardRule,
    ComboStep,
    ObservedCard,
)

from .objectives import BattleGoals
from .simulation import Play, PlayRules
from .strategies import STRATEGIES, BattleOptions, GenericStrategy, MidrangeStrategy


@dataclass(frozen=True)
class _RankedPlan:
    plan: ActionPlan
    tie_order: int
    combo: bool
    route: tuple[Play, ...]


class BattlePolicy:
    """把已识别盘面映射为确定性的出牌计划，不执行任何设备操作。"""

    def __init__(self, profile: BattleProfile, catalog: CardCatalog, *,
                 options: BattleOptions = BattleOptions()) -> None:
        self.profile = profile
        self.catalog = catalog
        self.options = options
        self.strategy: GenericStrategy = STRATEGIES[profile.strategy]()
        self.use_extra_energy = (self.strategy.use_extra_energy if profile.use_extra_energy is None
                                 else profile.use_extra_energy)
        self.playable_ids = self.strategy.card_pool(profile, catalog) | options.extra_cards
        self.rules = PlayRules(profile, catalog, self.strategy, self.playable_ids,
                               options.require_self_damage_hp or self.strategy.require_self_damage_hp)
        self._fallback: PlayRules | None = None
        if self.strategy.follower_fallback:
            # Keep the deck, mulligan and lethal search scoped to the profile.
            # Only consider other followers after exhausting its legal plays.
            midrange = MidrangeStrategy()
            followers = frozenset(
                cid for cid, card in catalog.cards.items()
                if cid not in self.playable_ids and card.type == "follower"
                and (profile.cards.get(cid, CardRule()).target or card.default_target).type == "none"
            )
            self._fallback = PlayRules(profile, catalog, midrange, followers, midrange.require_self_damage_hp)

    def rules_for(self, card: ObservedCard) -> PlayRules:
        if self._fallback and card.card_id not in self.playable_ids:
            return self._fallback
        return self.rules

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
            if not card.playable or not self.rules_for(card).accepts(card):
                continue
            cost = self.rules.cost(card)
            if cost > state.energy + 1:
                continue
            rule = self.rules.rule(card.card_id)
            if not rule.enabled:
                continue
            total += cost
            if total > state.energy or rule.when.minimum_energy > cost:
                break
        else:
            return None
        return replace(state, energy=state.energy + 1, remaining_actions=budget - 1, hand=hand)

    def choose_play_plan(self, state: BattleState, *, extra_available: bool = False) -> ActionPlan | None:
        return self.choose_from_preview(state, self.extra_energy_state(state) if extra_available else None)

    def choose_from_preview(self, state: BattleState, extra: BattleState | None) -> ActionPlan | None:
        """按策略选择下一次操作。额外能量只预览，点击确认后必须重新规划。"""
        lethal = self.choose_lethal_plan(state)
        if lethal is not None:
            return lethal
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
        if state.ally_health is None and any(self.catalog.played_card(p.step.card_id).effects.self_damage for p in boosted):
            return plan
        if plan is None or self._benefit(extra, boosted) > self._benefit(state, route):
            return replace(alternative, use_extra_energy=True)
        return plan

    def _benefit(self, state: BattleState, route: tuple[Play, ...]) -> tuple[tuple[int, ...], int, int, int]:
        """Score the same ordered transitions as the planner, including combo targets."""
        cards = tuple(self.catalog.played_card(p.step.card_id) for p in route)
        goals = state.goals.route_score(cards, empty_board=state.board_slots == 5) if state.goals.active else ()
        bodies = damage = 0
        for play in route:
            damage += play.damage + self.rules.storm(play.step.card_id, replace(state, board_slots=state.board_slots - bodies))
            bodies += play.bodies
        return goals, damage, bodies, len(route)

    def _ordinary_plan(self, state: BattleState) -> tuple[ActionPlan | None, tuple[Play, ...]]:
        candidates: list[_RankedPlan] = []
        for index, combo in enumerate(self.profile.combos):
            route = self._plan_steps(combo.steps, state)
            if route:
                plan = ActionPlan(f"combo:{combo.id}", combo.priority, tuple(p.step for p in route))
                candidates.append(_RankedPlan(plan, index, True, route))

        def available_plays(rules: PlayRules) -> tuple[Play, ...]:
            return tuple(p for c in state.hand if (p := rules.simulate_play(c, state)) is not None)

        rules = self.rules
        singles = available_plays(rules)
        if not singles and not candidates and self._fallback:
            rules = self._fallback
            singles = available_plays(rules)
        if rules is self.rules and self.profile.play_mode == "maximize_energy" and len(singles) <= 12:
            routes = self._energy_routes(state, singles)
        else:
            routes = [(p,) for p in singles]
        for route in routes:
            step = route[0].step
            cid = step.card_id
            priority = rules.strategy.priority(cid, route[0].cost, self.profile, self.catalog)
            plan = ActionPlan(f"card:{cid}@hand:{step.hand_index}", priority, (step,))
            candidates.append(_RankedPlan(plan, step.hand_index, False, route))
        if not candidates:
            return None, ()
        chosen = min(candidates, key=lambda item: (
            tuple(-v for v in state.goals.route_score(
                (self.catalog.played_card(item.plan.steps[0].card_id),), empty_board=state.board_slots == 5
            )) if state.goals.active and not self.profile.combos else (),
            -item.plan.priority, not item.combo, item.tie_order,
        ))
        return chosen.plan, chosen.route

    def needs_health(self, state: BattleState, *, comparing_extra: bool = False) -> bool:
        if not state.enemy_has_ward and any(state.ally_attacks):
            return True
        for card in state.hand:
            if not self.rules_for(card).can_play(card, state):
                continue
            effects = self.catalog.played_card(card.card_id).effects
            if (effects.leader_damage or effects.self_damage or self.rules.storm(card.card_id, state)
                    or (comparing_extra and effects.summon_if_ahead)
                    or (state.goals.draws and effects.last_words_self_damage)):
                return True
        return False

    def choose_lethal_plan(self, state: BattleState) -> ActionPlan | None:
        if state.ally_health is None or state.enemy_health is None:
            return None
        limit = self.profile.safety.max_actions_per_turn
        budget = min(limit, state.remaining_actions if state.remaining_actions is not None else limit)
        policy = self.profile.attack
        attackers = sorted(
            ((i, attack) for i, attack in enumerate(state.ally_attacks, 1) if attack),
            key=lambda item: -item[1],
        )[:budget] if not state.enemy_has_ward and policy.otherwise == "enemy_leader" else []
        # Only verified bodies can contribute a storm buff in a lethal search.
        cards = tuple(c for c in state.hand if self.rules.can_play(c, state)
                      and (self.catalog.played_card(c.card_id).effects.leader_damage or self.rules.storm(c.card_id, state)))
        if not budget or len(cards) > 12:
            return None
        storm = {c.card_id: self.rules.storm(c.card_id, state) for c in cards}
        upper = sum(self.catalog.played_card(c.card_id).effects.leader_damage + storm[c.card_id] for c in cards)
        if upper + sum(value for _, value in attackers) < state.enemy_health:
            return None

        @lru_cache(maxsize=None)
        def search(current: BattleState, closing_damage: int) -> tuple[Play, ...] | None:
            routes: list[tuple[Play, ...]] = []
            for card in current.hand:
                play = self.rules.simulate_play(card, current)
                if play is None:
                    continue
                after = play.after
                if after is None:
                    routes.append((play,))
                    continue
                hit = storm[card.card_id]
                if not (play.damage or hit):
                    continue
                assert after.enemy_health is not None and after.remaining_actions is not None
                enemy = after.enemy_health
                tail = closing_damage
                if enemy > tail and hit and after.remaining_actions:
                    # Storm costs an extra input. A legacy profile may attack only after its cards.
                    if policy.resume_play:
                        enemy -= hit
                    else:
                        tail += hit
                    after = replace(after, remaining_actions=after.remaining_actions - 1)
                if enemy <= tail:
                    routes.append((play,))
                elif after.remaining_actions:
                    rest = search(replace(after, enemy_health=enemy), tail)
                    if rest is not None:
                        routes.append((play,) + rest)
            return min(routes, key=lambda route: (
                sum(p.cost for p in route), len(route),
                tuple((-self.rules.rule(p.step.card_id).play_priority,
                       p.step.hand_index) for p in route),
            ), default=None)

        hit = 0
        for used in range(len(attackers) + 1):
            if used:
                hit += attackers[used - 1][1]
            if hit >= state.enemy_health:
                return ActionPlan("lethal:attack", 1000, (), attack_index=attackers[0][0])
            if hit + upper < state.enemy_health:
                continue
            # Without resume_play the cards must be legal *before* any attacks.
            current = replace(state, hand=cards, remaining_actions=budget - used,
                              enemy_health=state.enemy_health - hit if policy.resume_play else state.enemy_health)
            route = search(current, 0 if policy.resume_play else hit)
            if route:
                if used and policy.resume_play:
                    return ActionPlan("lethal:attack", 1000, (), attack_index=attackers[0][0])
                combined = used or any(storm[p.step.card_id] for p in route)
                return ActionPlan("lethal:combined" if combined else "lethal:direct_damage", 1000, (route[0].step,))
        return None

    def _energy_routes(self, state: BattleState, singles: tuple[Play, ...]) -> list[tuple[Play, ...]]:
        """Keep order and target information. Only the first play is ever dispatched."""
        def extend(current: BattleState, play: Play, added: int) -> tuple[tuple[int, ...], int, int, tuple[Play, ...]]:
            goals: tuple[int, ...] = ()
            spent = setup = 0
            rest: tuple[Play, ...] = ()
            if play.after is not None and play.after.remaining_actions:
                goals, spent, setup, rest = best(play.after, added + play.bodies)
            route = (play,) + rest
            if state.goals.active:
                # Score the complete set for this branch, not a sum of independently capped goals.
                remaining = {c.hand_index for c in play.after.hand} if play.after else {
                    c.hand_index for c in current.hand if c.hand_index != play.step.hand_index
                }
                remaining.difference_update(p.step.hand_index for p in rest)
                cards = tuple(self.catalog.played_card(c.card_id) for c in state.hand if c.hand_index not in remaining)
                goals = state.goals.route_score(cards, empty_board=state.board_slots == 5)
            return goals, play.cost + spent, setup + self.strategy.setup_bonus(play.step.card_id, added), route

        @lru_cache(maxsize=None)
        def best(current: BattleState, added: int) -> tuple[tuple[int, ...], int, int, tuple[Play, ...]]:
            return max((extend(current, p, added) for c in current.hand if (p := self.rules.simulate_play(c, current))),
                       key=lambda result: result[:3], default=((), 0, 0, ()))

        routes = [extend(state, p, 0) for p in singles]
        optimum = max((v[:3] for v in routes), default=None)
        return [v[3] for v in routes if v[:3] == optimum]

    def choose_mulligan_replacements(
        self, hand: tuple[ObservedCard, ...], *, goals: BattleGoals = BattleGoals()
    ) -> tuple[int, ...]:
        """返回应交换的起手序号；未识别卡牌不会出现在 hand 中，因而会安全保留。"""
        if not self.profile.mulligan.enabled:
            return ()
        keep = frozenset(self.profile.mulligan.keep)
        if self.options.keep_extra_one_drops:
            keep |= frozenset(cid for cid in self.options.extra_cards if self.catalog.cards[cid].base_cost == 1)
        if self.options.strict_mulligan:
            hand = tuple(item for item in hand if item.card_id in self.playable_ids)
        if goals.active:
            keep = keep | frozenset(
                item.card_id for item in hand
                if item.card_id is not None and item.card_id in self.playable_ids
                and self.profile.cards.get(item.card_id, CardRule()).enabled
                and self.rules.cost(item) <= 2
                and any(goals.route_score((self.catalog.cards[item.card_id],), empty_board=True))
            )
            return tuple(card.hand_index for card in hand if card.card_id in self.playable_ids and card.card_id not in keep)
        if self.profile.mulligan.keep_all_if_any_kept and any(
            card.card_id in keep for card in hand
        ):
            return ()
        return tuple(card.hand_index for card in hand if card.card_id not in keep)

    def refresh_play_plan(self, plan: ActionPlan, state: BattleState) -> ActionPlan | None:
        steps = tuple(ComboStep(step.card_id, step.target) for step in plan.steps if step.card_id is not None)
        if len(steps) != len(plan.steps):
            return None
        route = self._plan_steps(steps, state)
        return replace(plan, steps=tuple(p.step for p in route)) if route else None

    def _plan_steps(self, steps: tuple[ComboStep, ...], state: BattleState) -> tuple[Play, ...] | None:
        current: BattleState | None = state
        route: list[Play] = []
        for step in steps:
            if current is None:
                return None
            match = next((c for c in current.hand if c.card_id == step.card_id and c.playable), None)
            if match is None or (play := self.rules.simulate_play(match, current, step.target)) is None:
                return None
            route.append(play)
            current = play.after
        return tuple(route)
