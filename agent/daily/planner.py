"""Non-combat decisions depend only on a stable observation and the operation ledger."""
from __future__ import annotations

from daily.observation import Mission, Screen


def mission_summary(screen: Screen) -> dict:
    missions = screen.missions
    return {
        "frame": screen.frame,
        "complete": sum(m.state in ("complete", "claimable", "claimed") for m in missions),
        "manual": sum(m.state == "manual" for m in missions),
        "unknown": sum(m.state == "unknown" for m in missions),
        "claimable": sum(m.state == "claimable" for m in missions),
        "total": len(missions),
        "goals": [dict(label=m.label, state=m.state, target_id=m.target_id, mode=m.mode,
                       current=m.current, total=m.total, confidence=m.confidence) for m in missions],
    }


def unique_target(missions: tuple[Mission, ...], target: str) -> Mission | None:
    matches = [m for m in missions if m.target_id and m.target_id == target]
    return matches[0] if len(matches) == 1 else None


def next_claim(missions: tuple[Mission, ...], scanned: tuple[Mission, ...]) -> Mission | None:
    for goal in missions:
        if (goal.state == "claimable" and goal.button and goal.confidence >= 0.95
                and unique_target(missions, goal.target_id)
                and unique_target(scanned, goal.target_id)):
            return goal
    return None
