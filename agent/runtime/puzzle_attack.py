"""Observe puzzle combat on fresh frames, independently of general scene changes."""
from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING

import numpy as np

from pipeline_nodes import BATTLE_PLAYER_TURN, PUZZLE_OPERABLE
from solution_engine.attack import AttackCheck, AttackState
from solution_engine.layout import Rect
from solution_engine.models import SolutionError

if TYPE_CHECKING:
    from .backend import MaaBackend


LOGGER = logging.getLogger("maasvwb.solution")


def _peaks(mask: np.ndarray, minimum: int) -> list[int]:
    # Widest part of a badge. Suppress neighbouring samples of the same badge.
    scores = np.convolve(mask.sum(axis=0), np.ones(34, dtype=int), mode="same")
    peaks = []
    while scores.max() >= minimum:
        x = int(scores.argmax())
        peaks.append(x)
        scores[max(0, x - 55):x + 56] = 0
    return peaks


def defence_badges(frame: np.ndarray, region: Rect) -> tuple[int, ...] | None:
    """Pair blue attack and red defence badges even on wider evolved followers."""
    x, y, w, h = region
    if (frame.ndim != 3 or frame.shape[2] < 3 or x < 0 or y < 0
            or x + w > frame.shape[1] or y + h > frame.shape[0]):
        return None
    blue, green, red = frame[y:y+h, x:x+w, :3].astype(np.float32).transpose(2, 0, 1)
    attack = _peaks((blue > 90) & (blue > red * 1.6) & (blue > green * 1.15) & (red < 90), 300)
    defence = _peaks((red > 100) & (red > green * 1.7) & (red > blue * 1.5)
                     & (green < 83) & (blue < 98), 185)
    badges = sorted(x + d for d in defence if any(79 <= d - a <= 137 for a in attack))
    if len(badges) > 5 or any(b - a < 110 for a, b in zip(badges, badges[1:])):
        return None
    return tuple(badges)


def _observe(backend: MaaBackend, check: AttackCheck, frame: np.ndarray | None) -> AttackState | None:
    if (frame is None or not backend.verify(BATTLE_PLAYER_TURN, frame)
            or not check.tutorial and not backend.verify(PUZZLE_OPERABLE, frame)):
        return None
    hp = None
    if check.target is None or check.health_after is not None or check.health_before is not None:
        hp = backend.leader_health_digit("enemy_leader_health", frame)
        if hp is None:
            # A bright shield rim can lower OCR confidence on a lone 4 or 9.
            hp = backend.leader_health_digit("puzzle_enemy_health_digits", frame)
        if hp is None:
            return None
    enemies = allies = ()
    if check.target is not None or check.enemies is not None:
        enemies = defence_badges(frame, backend.layout.region("puzzle_enemy_badges"))
    if check.ally_after is not None or check.allies is None:
        allies = defence_badges(frame, backend.layout.region("puzzle_ally_badges"))
    if enemies is None or allies is None:
        return None
    return AttackState(frame, hp, enemies, allies)


def _same_board(a: AttackState, b: AttackState) -> bool:
    return (a.health == b.health and len(a.enemies) == len(b.enemies) and len(a.allies) == len(b.allies)
            and all(abs(i - j) <= 10 for i, j in zip(a.enemies + a.allies, b.enemies + b.allies)))


def _yellow_outline(backend: MaaBackend, check: AttackCheck, state: AttackState) -> bool:
    # Available rush attackers glow yellow along the upper edge of their card.
    if not 1 <= check.attacker <= len(state.allies):
        return False
    x = state.allies[check.attacker - 1] - 55
    y = backend.layout.region("puzzle_ally_badges")[1] - 134
    blue, green, red = state.frame[y:y+42, x-65:x+65, :3].astype(np.float32).transpose(2, 0, 1)
    return int(np.count_nonzero((red >= 220) & (green > 155) & (green < red * 1.1) & (blue < 90))) >= 300


def _ready(backend: MaaBackend, check: AttackCheck, state: AttackState) -> bool:
    if check.target is not None and len(state.enemies) < check.target:
        return False
    if (check.enemies is not None and (check.target is None or check.enemy_after is not None)
            and len(state.enemies) != check.enemies):
        return False
    if check.allies is None and len(state.allies) < check.attacker:
        return False
    if check.ally_after is not None and check.allies is not None and len(state.allies) != check.allies:
        return False
    if check.health_before is not None and state.health != check.health_before:
        return False
    if check.health_after is not None and (state.health is None or state.health <= check.health_after):
        return False
    return not check.retry_if_ready or _yellow_outline(backend, check, state)


def _describe(check: AttackCheck, state: AttackState | None) -> str:
    if state is None:
        return "未能确认可操作盘面"
    fields = []
    if state.health is not None:
        fields.append(f"敌方生命值 {state.health}")
    if check.target is not None or check.enemies is not None:
        fields.append(f"敌方随从 {len(state.enemies)}")
    if check.ally_after is not None or check.allies is None:
        fields.append(f"己方随从 {len(state.allies)}")
    return "，".join(fields)


def wait_attack_ready(backend: MaaBackend, check: AttackCheck, retry_of: AttackState | None = None) -> AttackState:
    deadline = time.monotonic() + 6
    previous = None
    current = None
    while not backend.is_stopping():
        current = _observe(backend, check, backend.capture_frame())
        if retry_of is not None and (current is None or not _can_retry(backend, check, retry_of, current)):
            raise SolutionError(f"第 {check.index} 步无法再次确认原盘面，取消补攻")
        if current is not None and _ready(backend, check, current):
            if previous is not None and _same_board(previous, current):
                return current
            previous = current
        else:
            previous = None
        if time.monotonic() >= deadline or not backend._sleep_interruptible(250):
            break
    raise SolutionError(f"第 {check.index} 步攻击前未确认随从就位或可攻击，{_describe(check, current)}")


def _target_change(backend: MaaBackend, target: int, before: AttackState, after: AttackState) -> bool:
    # A non-lethal hit changes the defence numeral. A barrier absorbs the hit
    # without changing that number, but its blue ring disappears.
    x = before.enemies[target - 1]
    y = backend.layout.region("puzzle_enemy_badges")[1] + 17

    def digit(state: AttackState) -> np.ndarray:
        return state.frame[y-15:y+15, x-12:x+12, :3].astype(np.float32)

    def barrier(state: AttackState) -> int:
        blue, green, red = state.frame[y-127:y+16, x-125:x+28, :3].astype(np.float32).transpose(2, 0, 1)
        return int(np.count_nonzero((blue > 200) & (blue > red * 1.8) & (blue > green * 1.1)))

    delta = np.abs(digit(before) - digit(after)).mean(axis=2)
    return (int(np.count_nonzero(delta > 45)) >= 180
            or (barrier(before) >= 1500 and barrier(after) <= 500))


def _can_retry(backend: MaaBackend, check: AttackCheck, before: AttackState, current: AttackState) -> bool:
    return (check.retry_if_ready and check.target is not None and _same_board(before, current)
            and _yellow_outline(backend, check, current)
            and not any(_target_change(backend, i, before, current) for i in range(1, len(before.enemies) + 1)))


def _resolved(backend: MaaBackend, check: AttackCheck, before: AttackState, after: AttackState) -> bool:
    if check.target is None:
        return before.health is not None and after.health is not None and after.health < before.health
    if check.enemy_after is not None and len(after.enemies) != check.enemy_after:
        return False
    if check.ally_after is not None and len(after.allies) != check.ally_after:
        return False
    if check.health_after is not None and after.health != check.health_after:
        return False
    return (len(before.enemies) != len(after.enemies)
            or (check.ally_after is not None and len(before.allies) != len(after.allies))
            or (check.health_after is not None and before.health != after.health)
            or _target_change(backend, check.target, before, after))


def wait_attack_result(backend: MaaBackend, check: AttackCheck, before: AttackState, timeout_ms: int) -> bool:
    """Return False only for a positively identified, retryable missed gesture."""
    deadline = time.monotonic() + timeout_ms / 1000
    previous = current = None
    retry = check.retry_if_ready
    unchanged = missing = 0
    while not backend.is_stopping():
        frame = backend.capture_frame()
        current = _observe(backend, check, frame)
        if current is None:
            previous = None
            retry = False
            # A failed capture or an unreadable HP digit is not a transition.
            leaving = (check.final and frame is not None
                       and backend.probe(BATTLE_PLAYER_TURN, frame) is False)
            missing = missing + 1 if leaving else 0
            if missing >= 2:
                # A lethal hit can remove the entire HUD. The runner must
                # still confirm the reward/list transition before success.
                return True
        else:
            missing = 0
            if _resolved(backend, check, before, current):
                if previous is not None and _same_board(previous, current):
                    LOGGER.info("第 %d 步攻击已结算，%s", check.index, _describe(check, current))
                    return True
                previous = current
                retry = False
            else:
                previous = None
                if retry and _can_retry(backend, check, before, current):
                    unchanged += 1
                else:
                    retry = False
        if time.monotonic() >= deadline:
            break
        if not backend._sleep_interruptible(250):
            retry = False
            break
    if retry and unchanged >= 3 and not backend.is_stopping():
        return False
    raise SolutionError(
        f"第 {check.index} 步攻击未确认生效，停止后续操作。"
        f"攻击前{_describe(check, before)}，当前{_describe(check, current)}"
    )
