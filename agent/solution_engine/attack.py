"""Combat observations used by authored solution steps."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .models import Solution, SolutionError


def _slot(value: object, field: str, index: int) -> int:
    if type(value) is not int or not 1 <= value <= 5:
        raise SolutionError(f"第 {index} 步 {field} 必须是 1 到 5 的整数")
    return value


@dataclass(frozen=True)
class AttackCheck:
    index: int
    attacker: int
    target: int | None  # None means the enemy leader.
    allies: int | None
    enemies: int | None
    health_before: int | None
    ally_after: int | None
    enemy_after: int | None
    health_after: int | None
    final: bool
    tutorial: bool
    retry_if_ready: bool

    @classmethod
    def for_step(cls, solution: Solution, step: dict, index: int) -> AttackCheck | None:
        # A manual MCP action may reuse the index of a paused solution step.
        if (step["action"] != "attack" or not 1 <= index <= len(solution.steps)
                or step is not solution.steps[index - 1]):
            return None
        expected = step.get("attack_result", {})
        tutorial = solution.category == "tutorial"
        if not expected and (tutorial or solution.navigation is None):
            return None
        target = step.get("target")
        if not isinstance(target, dict) or target.get("type") not in ("enemy_follower", "enemy_leader"):
            return None
        leader = target["type"] == "enemy_leader"
        allies = _slot(step["ally_count"], "ally_count", index) if "ally_count" in step else None
        enemies = _slot(target["count"], "target.count", index) if "count" in target else None
        health_before = None
        if index > 1:
            # A resumed step must not bypass a known precondition for lethal.
            previous = solution.steps[index - 2].get("attack_result", {})
            health_before = previous.get("enemy_health")
            if leader:
                enemies = previous.get("enemy_followers")
        ally_after = expected.get("ally_followers")
        enemy_after = expected.get("enemy_followers")
        final = index == len(solution.steps) and solution.navigation is not None and not tutorial
        # A consecutive attack may depend on re-indexing either side. Never
        # infer an empty board from a switch to attacking the leader.
        if not leader and not tutorial and index < len(solution.steps):
            following = solution.steps[index]
            if following["action"] == "attack":
                next_target = following.get("target", {})
                next_allies = following.get("ally_count")
                if ally_after is None and allies and type(next_allies) is int and next_allies < allies:
                    ally_after = next_allies
                if isinstance(next_target, dict) and next_target.get("type") == "enemy_follower":
                    next_enemies = next_target.get("count")
                    if enemy_after is None and enemies and type(next_enemies) is int and next_enemies < enemies:
                        enemy_after = next_enemies
        return cls(
            index=index, attacker=_slot(step.get("attacker_index"), "attacker_index", index),
            target=None if leader else _slot(target.get("index"), "target.index", index),
            allies=allies, enemies=enemies, health_before=health_before,
            ally_after=ally_after, enemy_after=enemy_after,
            health_after=expected.get("enemy_health"), final=final, tutorial=tutorial,
            retry_if_ready=expected.get("retry_if_ready", False),
        )


@dataclass(frozen=True)
class AttackState:
    frame: Any
    health: int | None
    enemies: tuple[int, ...]  # Defence badge centres from left to right.
    allies: tuple[int, ...]
