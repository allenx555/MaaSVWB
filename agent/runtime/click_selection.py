"""Evidence for the first click in the PC 单击 control scheme."""
from __future__ import annotations

import numpy as np

_ATTACK_RADII = (90, 116)
_BORDER_MIN = 850
_BORDER_DELTA = 350


def _border(image: np.ndarray, left: int) -> int:
    b, g, r = image[310:450, left:left+49].astype(np.int16).transpose(2, 0, 1)
    return int(((r > 225) & (g > 95) & (g < 210) & (b < 95) & (r > g + 40)).sum())


def attack_border_unchanged(before: np.ndarray, frame: np.ndarray, x: int) -> bool:
    """Even a partial or pre-existing border makes an ignored click ambiguous."""
    for radius in _ATTACK_RADII:
        for left in (x - radius, x + radius - 49):
            old, new = _border(before, left), _border(frame, left)
            if max(old, new) >= _BORDER_MIN or new - old >= _BORDER_DELTA:
                return False
    return True


def selection_visible(before: np.ndarray, frame: np.ndarray, x: int, *, attack: bool) -> bool:
    if before.shape != (720, 1280, 3) or frame.shape != before.shape or not 130 <= x <= 1190:
        return False
    if attack:
        # Super-evolved portraits are wider. Require the new orange border
        # on BOTH sides of the same width, never a mix of the two sizes.
        for radius in _ATTACK_RADII:
            for left in (x - radius, x + radius - 49):
                marked = _border(frame, left)
                if marked < _BORDER_MIN or marked < _border(before, left) + _BORDER_DELTA:
                    break
            else:
                return True
        return False

    # A selected hand card rises above the expanded fan. Look for the newly
    # raised cost gem to the left of THIS card, never a change elsewhere.
    def gem(image: np.ndarray) -> np.ndarray:
        b, g, r = image[511:564, x-130:x-30].astype(np.int16).transpose(2, 0, 1)
        return (g > 125) & (g > r + 25) & (g > b + 50) & (r > b + 5)

    raised = gem(frame) & ~gem(before)
    columns = np.flatnonzero(raised.sum(axis=0) >= 8)
    return bool(raised.sum() >= 250 and columns.size and 16 <= columns[-1] - columns[0] <= 46)
