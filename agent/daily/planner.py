"""Pure decisions from fresh task-page evidence. Never infer progress from a win."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import re

from runtime.game_text import game_pattern
from battle_engine.objectives import BattleGoals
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


def mission_keys(missions: tuple[Mission, ...]) -> list[str]:
    """Track the three identities, including repeated anonymous completion badges."""
    if len(missions) != 3 or any(g.state == "unknown" or g.confidence < 0.88 for g in missions):
        return []
    return [g.target_id or g.state for g in missions]


def refresh_result(evidence: dict, now: tuple[Mission, ...]) -> str:
    """Require a single replacement of the selected card, even after reordering."""
    before, target = evidence.get("before"), evidence.get("target")
    if (not isinstance(before, list) or len(before) != 3 or not all(isinstance(k, str) for k in before)
            or not isinstance(target, str) or not target or before.count(target) != 1):
        return "unknown"
    old, new = Counter(before), Counter(mission_keys(now))
    if new == old:
        return "unchanged"
    if old - new != Counter([target]) or (new - old).total() != 1:
        return "unknown"
    replacement = unique_target(now, next(iter(new - old)))
    if replacement and replacement.state == "manual" and replacement.confidence >= 0.95:
        return "changed"
    return "unknown"


@dataclass(frozen=True)
class MatchChoice:
    mode: str
    targets: tuple[Mission, ...]

    def battle_goals(self) -> BattleGoals:
        """Translate only the verified objectives that this mode can advance."""
        needed: dict[str, int] = {}
        kinds = {"随从": "followers", "法术": "spells", "护符": "amulets", "卡牌": "plays"}
        for goal in self.targets:
            if self.mode not in candidates(goal) or goal.current is None or goal.total is None:
                continue
            use = game_pattern("planner.playTarget").search(goal.label)
            if use:
                key = kinds[use[1]]
            elif "抽" in goal.label:
                key = "draws"
            elif "进化" in goal.label:
                key = "evolutions"
            else:
                continue
            # A single cast advances all overlapping spell targets.
            needed[key] = max(needed.get(key, 0), goal.total - goal.current)
        return BattleGoals(**needed)


# Full positive matches only. Keep unknown conditions, negations and all
# competitive goals out of the candidate pool. Availability is checked separately.
_OBJECTIVES = {
    "practice": ("练习", "练习对战"),
    "quest": ("Quest", "单人任务"),
    "dungeon": ("地城试炼",),
    "solo": ("单人对战",),
}

_COUNT = r"\d{1,3}[场次局]"
_RANKED = r"(?:随机|阶位)对战"
_LOW_COINS = 70
_WIN = rf"(?:累计)?(?:获得|取得|赢得)?(?:{_COUNT})?(?:胜利|获胜|胜场)(?:{_COUNT})?"
_BATTLE = (rf"(?:(?:进行|完成|参加)(?:{_COUNT})?对战(?:{_COUNT})?|(?:(?:在|于)?对战中?)?{_WIN}|"
           rf"对战{_COUNT}|赢得{_COUNT}对战)")
_ACTION = (r"(?:使用(?:\d+次)?(?:随从|法术|护符|卡牌)(?:\d+次)?|"
           r"抽(?:取)?\d+张(?:卡牌|牌|卡)|抽(?:取)?(?:卡牌|牌|卡)\d+次|"
           r"(?:进化或超进化|超进化|进化)\d+次|破坏\d+个敌方随从|对敌方主战者造成\d+点伤害)")


def forced_random(goal: Mission) -> bool:
    if (goal.mode != "pvp" or goal.state != "manual" or goal.confidence < 0.95
            or not goal.target_id or goal.current is None or goal.total is None or goal.current >= goal.total):
        return False
    # Positive wording only. An alternative, exclusion or unsupported qualifier
    # must never consume the daily change.
    return bool(re.fullmatch(
        rf"(?:(?:进行|完成|参加)(?:{_COUNT})?{_RANKED}(?:{_COUNT})?|{_RANKED}{_COUNT}|"
        rf"(?:在|于)?{_RANKED}中?{_WIN}|赢得{_COUNT}{_RANKED}|"
        rf"(?:在|于)?{_RANKED}中{_ACTION})(?:[（(]不可初期弃权[）)])?[。！]?", goal.label))


def candidates(goal: Mission) -> tuple[str, ...]:
    if (goal.state != "manual" or goal.confidence < 0.88
            or not goal.target_id or goal.current is None or goal.total is None or goal.current >= goal.total):
        return ()
    if goal.mode == "battle" and re.fullmatch(rf"(?:{_BATTLE}|(?:在对战中)?(?:累计)?{_ACTION})[。！]?", goal.label):
        return ("dungeon",)
    for name in _OBJECTIVES.get(goal.mode, ()):
        if re.fullmatch(rf"(?:(?:完成|进行|通关)(?:\d+[场次])?{name}(?:\d+[场次])?|"
                        rf"在{name}中(?:获得|取得)?(?:\d+[场次])?(?:胜利|获胜)(?:\d+[场次])?)", goal.label):
            return ("dungeon", "practice", "quest") if goal.mode == "solo" else (goal.mode,)
    return ()


def choose_refresh(missions: tuple[Mission, ...], strategy: str) -> Mission | None:
    """Pick the first safe card matching the selected policy, in screen order."""
    if strategy == "never" or any(g.state == "unknown" for g in missions):
        return None
    eligible = [g for g in missions if g.state == "manual" and g.confidence >= 0.95 and g.change
                and unique_target(missions, g.target_id)]
    if strategy == "low_coins":
        return next((g for g in eligible if g.coins == _LOW_COINS
                     and ("dungeon" in candidates(g) or forced_random(g))), None)
    ranked = next((g for g in eligible if forced_random(g)), None)
    if strategy == "random_only" or ranked or any(g.state == "manual" and re.search(_RANKED, g.label) for g in missions):
        return ranked
    # Only legacy schedules use a second criterion, and only before any progress.
    for goal in eligible:
        if goal.current != 0 or "dungeon" not in candidates(goal):
            continue
        if strategy == "random_then_win" and game_pattern("planner.win").search(goal.label):
            return goal
        if strategy == "random_then_low" and goal.coins == _LOW_COINS:
            return goal
    return None


def choose_match(missions: tuple[Mission, ...], allowed: tuple[str, ...],
                 available: set[str], excluded: set[str]) -> MatchChoice | None:
    best = None
    for mode in allowed:
        if mode not in available or mode in excluded:
            continue
        targets = tuple(g for g in missions if mode in candidates(g) and unique_target(missions, g.target_id))
        if targets and (best is None or len(targets) > len(best.targets)):
            best = MatchChoice(mode, targets)
    return best


def advanced(choice: MatchChoice, now: tuple[Mission, ...],
             before: tuple[Mission, ...] = ()) -> tuple[str, ...]:
    progressed = []
    for old in choice.targets:
        current = unique_target(now, old.target_id)
        if (current and current.confidence >= 0.88 and current.total == old.total
                and current.current is not None and old.current is not None and current.current > old.current):
            progressed.append(old.target_id)
    # Some cards lose their label on completion. Only attribute this when
    # every remaining card can be matched independently of its position.
    if before and len(before) == len(now) and not any(g.state == "unknown" for g in (*before, *now)):
        old_ids = {g.target_id for g in before if g.target_id}
        new_ids = {g.target_id for g in now if g.target_id}
        missing = old_ids - new_ids
        completed = sum(g.state == "complete" and not g.target_id and g.confidence >= 0.95 for g in now)
        previous = sum(g.state == "complete" and not g.target_id for g in before)
        if (missing and new_ids <= old_ids and completed - previous == len(missing)
                and missing <= {g.target_id for g in choice.targets}
                and all(unique_target(now, key) for key in new_ids)):
            progressed.extend(sorted(missing))
    return tuple(progressed)


def progress_details(choice: MatchChoice, now: tuple[Mission, ...], changes: tuple[str, ...]) -> list[dict]:
    """Use only re-read values, including unambiguous cards replaced by a completion badge."""
    rows = []
    for goal in choice.targets:
        current = unique_target(now, goal.target_id)
        after = current.current if current and current.confidence >= 0.88 else None
        if after is None and goal.target_id in changes:
            after = goal.total
        rows.append(dict(label=goal.label, before=goal.current, after=after, total=goal.total))
    return rows
