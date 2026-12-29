"""Small, page-specific visual checks for controls without reliable OCR labels."""
from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from daily.screen import Word

if TYPE_CHECKING:
    from daily.observation import Reader


def _checked(pixels: np.ndarray) -> bool:
    red, green, blue = pixels[:, :, 2], pixels[:, :, 1], pixels[:, :, 0]
    gold = (red > 210) & (green > 166) & (blue < 117)
    # Both strokes, the lower corner and two empty corners of a 48x34 tick.
    return bool(0.15 < gold.mean() < 0.30 and gold[16:22, 6:12].mean() > 0.45
                and gold[25:31, 16:22].mean() > 0.6 and gold[9:15, 34:40].mean() > 0.6
                and gold[6:12, 8:14].mean() < 0.1 and gold[23:29, 34:40].mean() < 0.1)


def gift_icon(pixels: np.ndarray) -> bool:
    """The unlabelled gold gift has two panels separated by a dark ribbon."""
    if pixels.shape[:2] != (46, 46):
        return False
    blue, green, red = (pixels[:, :, i].astype(int) for i in range(3))
    gold = (red > 185) & (green > 145) & (red - blue > 32)
    return bool(0.30 < gold.mean() < 0.51 and gold[28:39, 14:21].mean() > 0.8
                and gold[28:39, 25:31].mean() > 0.8 and gold[28:39, 22:24].mean() < 0.2
                and gold[5:9, 7:15].mean() > 0.6 and gold[5:9, 31:39].mean() > 0.6)


def _pack_skip(pixels: np.ndarray) -> bool:
    """Two white triangles followed by a vertical bar on the pack animation."""
    if pixels.shape[:2] != (32, 48):
        return False
    white = pixels.min(axis=2) > 214
    return bool(0.24 < white.mean() < 0.36 and white[4:28, 40:44].mean() > 0.85
                and white[7:23, 18:20].mean() < 0.15
                and all(white[9:24, x:x+3].mean() > 0.85 and white[14:19, x+7:x+11].mean() > 0.8
                        and white[5:10, x+10:x+15].mean() < 0.1
                        and white[23:28, x+10:x+15].mean() < 0.1 for x in (3, 22)))


def _greeting(pixels: np.ndarray) -> bool:
    # The vertical green greeting has two centred characters and punctuation
    # underneath. Do not send another pack's first sticker or a scrolled row.
    if pixels.shape[:2] != (69, 40):
        return False
    b, g, r = pixels.astype(int).transpose(2, 0, 1)
    ink = (g > 130) & (g-r > 45) & (g-b > 45)
    return bool(0.24 < ink.mean() < 0.48 and ink[:23, 10:30].mean() > 0.47
                and ink[23:46, 10:30].mean() > 0.47 and ink[:46, 30:].mean() < 0.2
                and 0.13 < ink[46:].mean() < 0.43)


def visual_cues(image: np.ndarray, reader: Reader, words: list[Word]) -> frozenset[str]:
    def patch(key: str) -> np.ndarray:
        x, y, w, h = reader.regions[key]
        return image[y:y+h, x:x+w, :3]

    def yellow(key: str) -> float:
        blue, green, red = patch(key).transpose(2, 0, 1)
        return float(((green > 165) & (red > 220) & (blue < 157)).mean())

    cues = set()
    labels = {word.text for word in words}
    if any("点击" in label for label in labels) and _pack_skip(patch("pack_skip_icon")):
        cues.add("pack_skip")
    if {"每周任务", "本周获得点数"} <= labels:
        for slot in range(1, 6):
            key = f"park_tick_{slot}"
            if _checked(patch(key)):
                cues.add(key)
    if "收藏等级" in labels and gift_icon(patch("home_gift")):
        cues.add("gift_icon")
    if "消息" in labels and "管理好友" in labels and yellow("guild_selection") >= 0.68:
        cues.add("guild_selected")
        icon = yellow("guild_picker_icon")
        blue, green, red = np.median(patch("guild_picker_tabs"), axis=(0, 1))
        if icon > 0.35 and 95 < blue < 142 and 62 < green < 96 and 34 < red < 73:
            cues.add("picker_open")
            if _greeting(patch("guild_greeting_text")):
                cues.add("greeting")
        elif icon < 0.05 and min(blue, green, red) > 207:
            cues.add("picker_closed")
    if "对战通行证" in labels:
        button = patch("pass_claim_all")
        if np.percentile(button.min(axis=2), 99) < 140 and 35 < np.median(button.mean(axis=2)) < 90:
            cues.add("pass_disabled")
    return frozenset(cues)
