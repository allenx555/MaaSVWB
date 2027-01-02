"""Observe puzzle combat on fresh frames, independently of general scene changes."""
from __future__ import annotations

from collections.abc import Callable, Iterator
import logging
import time
from typing import TYPE_CHECKING

import numpy as np

from pipeline_nodes import BATTLE_INTERRUPTION, BATTLE_PLAYER_TURN, LEFT_CARD_INFO, PUZZLE_OPERABLE, RIGHT_CARD_INFO
from routine.device import uses_pc_mouse
from solution_engine.attack import AttackCheck, AttackState
from solution_engine.layout import Rect
from solution_engine.models import SolutionError

if TYPE_CHECKING:
    from .backend import MaaBackend


LOGGER = logging.getLogger("maasvwb.solution")
_MIN_BADGE_SPACING = 110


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
    if len(badges) > 5 or any(b - a < _MIN_BADGE_SPACING for a, b in zip(badges, badges[1:])):
        return None
    return tuple(badges)


def unobscured_frames(backend: MaaBackend, *, dismiss: bool, step: int | None = None,
                      can_dismiss: Callable[[np.ndarray], bool] | None = None) -> Iterator[np.ndarray | None]:
    """Do not count obscured followers or mistake a covered turn button for the end of combat."""
    previous = None
    while not backend.is_stopping():
        frame = backend.capture_frame()
        if frame is None or not uses_pc_mouse():
            previous = None
            yield frame
            continue
        right = backend.probe(RIGHT_CARD_INFO, frame)
        left = backend.probe(LEFT_CARD_INFO, frame)
        if right is False and left is False:
            previous = None
            yield frame
            continue
        # The opposite side must be clear. Never click through an ambiguous
        # overlay, a single transient frame, or a pending retry check.
        blank = None
        if right is True and left is False:
            blank = "battle_blank_left"
        elif left is True and right is False:
            blank = "battle_blank_right"
        if dismiss and blank and can_dismiss and not can_dismiss(frame):
            blank = None
        if dismiss and blank and blank == previous:
            prefix = f"第 {step} 步" if step is not None else ""
            if backend.probe(BATTLE_INTERRUPTION, frame) is not False:
                raise SolutionError(f"{prefix}未能排除对战异常提示，未收起卡牌信息")
            if not backend.tap(*backend.layout.fixed_point(blank)):
                raise SolutionError(f"{prefix}未能收起遮挡战场的卡牌信息")
            LOGGER.info("%s已点击战场空白处，等待卡牌信息收起", prefix)
            dismiss = False
        previous = blank
        yield None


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


def _target_badge(backend: MaaBackend, check: AttackCheck, state: AttackState) -> int | None:
    """Map an occupied slot to its one-based follower badge, skipping amulets."""
    if check.target is None:
        return None
    if check.enemies is None:
        return check.target if check.target <= len(state.enemies) else None
    if len(state.enemies) > check.enemies:
        return None
    x, _ = backend.layout.indexed_point("enemy_followers", check.enemies, check.target)
    # Defence is on the right. The minimum spacing guarantees a unique match.
    return next((i for i, badge in enumerate(state.enemies, 1) if x < badge < x + _MIN_BADGE_SPACING), None)


def _ready(backend: MaaBackend, check: AttackCheck, state: AttackState) -> bool:
    if check.target is not None and _target_badge(backend, check, state) is None:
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
    return True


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
    for frame in unobscured_frames(backend, step=check.index, dismiss=retry_of is None):
        current = _observe(backend, check, frame)
        if retry_of is not None and (current is None or not _can_retry(backend, check, retry_of, current)):
            raise SolutionError(f"第 {check.index} 步无法再次确认原盘面，取消补攻")
        if current is not None and _ready(backend, check, current):
            # The yellow rim pulses independently of the board. Require it
            # on the dispatch frame. A retry still checks every frame above.
            if (previous is not None and _same_board(previous, current)
                    and (not check.retry_if_ready or _yellow_outline(backend, check, current))):
                return current
            previous = current
        else:
            previous = None
        if time.monotonic() >= deadline or not backend._sleep_interruptible(250):
            break
    raise SolutionError(f"第 {check.index} 步攻击前未确认随从就位或可攻击，{_describe(check, current)}")


def _target_change(backend: MaaBackend, target: int, before: AttackState, after: AttackState,
                   *, for_retry: bool = False) -> bool:
    # A non-lethal hit changes the defence numeral. A barrier absorbs the hit
    # without changing that number, but its blue ring disappears.
    old_x, new_x = before.enemies[target - 1], after.enemies[target - 1]
    _, top, _, height = backend.layout.region("puzzle_enemy_badges")
    y = top + height // 2

    def digit(state: AttackState, x: int) -> np.ndarray:
        return state.frame[y-15:y+15, x-12:x+12, :3].astype(np.float32)

    def barrier(state: AttackState, x: int) -> int:
        blue, green, red = state.frame[y-127:y+16, x-125:x+28, :3].astype(np.float32).transpose(2, 0, 1)
        return int(np.count_nonzero((blue > 200) & (blue > red * 1.8) & (blue > green * 1.1)))

    def changed_at(x: int) -> bool:
        delta = np.abs(digit(before, old_x) - digit(after, x)).mean(axis=2)
        return (int(np.count_nonzero(delta > 45)) >= 180
                or (barrier(before, old_x) >= 1500 and barrier(after, x) <= 500))

    # A translated numeral can differ at the original location. Conversely,
    # a moving detection box alone must not turn an unchanged frame into a hit.
    # Either discrepancy still vetoes an automatic second swipe.
    fixed = changed_at(old_x)
    if old_x == new_x:
        return fixed
    if for_retry:
        return fixed or changed_at(new_x)
    return fixed and changed_at(new_x)


def _can_retry(backend: MaaBackend, check: AttackCheck, before: AttackState, current: AttackState) -> bool:
    return (check.retry_if_ready and check.target is not None and _same_board(before, current)
            and _yellow_outline(backend, check, current)
            and not any(_target_change(backend, i, before, current, for_retry=True)
                        for i in range(1, len(before.enemies) + 1)))


def _resolved(backend: MaaBackend, check: AttackCheck, before: AttackState, after: AttackState) -> bool:
    if check.target is None:
        return before.health is not None and after.health is not None and after.health < before.health
    if check.enemy_after is not None and len(after.enemies) != check.enemy_after:
        return False
    if check.ally_after is not None and len(after.allies) != check.ally_after:
        return False
    if check.health_after is not None and after.health != check.health_after:
        return False
    if len(before.enemies) != len(after.enemies):
        return True
    # When the solution specifies that all guards survive, losing the attacker
    # to a different guard is not enough. Check the intended target below.
    if check.enemy_after is None and (
        (check.ally_after is not None and len(before.allies) != len(after.allies))
        or (check.health_after is not None and before.health != after.health)
    ):
        return True
    badge = _target_badge(backend, check, before)
    return (badge is not None and badge == _target_badge(backend, check, after)
            and _target_change(backend, badge, before, after))


def wait_attack_result(backend: MaaBackend, check: AttackCheck, before: AttackState, timeout_ms: int) -> bool:
    """Return False only for a positively identified, retryable missed gesture."""
    deadline = time.monotonic() + timeout_ms / 1000
    previous = current = None
    retry = check.retry_if_ready
    unchanged = missing = 0
    for frame in unobscured_frames(backend, step=check.index, dismiss=not check.final):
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
