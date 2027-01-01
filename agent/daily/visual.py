"""Small, page-specific visual checks for controls without reliable OCR labels."""
from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from daily.screen import Word
from solution_engine.layout import Rect

if TYPE_CHECKING:
    from daily.observation import Reader


def page_ocr_image(image: np.ndarray, reader: Reader) -> np.ndarray:
    """Exclude the client's ID strip from full-frame OCR without changing the capture."""
    if reader.ocr_mask:
        x, y, w, h = reader.ocr_mask
        if image[y:y+h, x:x+w].any():
            image = image.copy()
            image[y:y+h, x:x+w] = 0
    return image


def tab_lit(image: np.ndarray, reader: Reader, key: str, *, exclude: Rect | None = None) -> bool:
    # OCR can read the labels of a dimmed tab behind a dialog.
    x, y, w, h = reader.regions[key]
    pixels = image[y:y+h, x:x+w, :3].min(axis=2)
    if exclude:
        left, top, width, height = exclude
        rows, cols = np.ogrid[y:y+h, x:x+w]
        pixels = pixels[(cols < left) | (cols >= left + width) | (rows < top) | (rows >= top + height)]
        if not pixels.size:
            return True  # Cannot verify a dim tab if the hint covers the entire crop.
    return bool(np.percentile(pixels, 99) >= 222)


def navigation_lit(image: np.ndarray, reader: Reader, *, ignore_park_hint: bool = False) -> bool:
    hint = reader.regions["park_receipt_hint"] if ignore_park_hint else None
    return tab_lit(image, reader, "nav_home", exclude=hint) or any(
        tab_lit(image, reader, key) for key in ("nav_shop", "nav_solo", "nav_park"))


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


def _promotion_panel(close: np.ndarray, banner: np.ndarray, footer: np.ndarray) -> bool:
    """Check the frame around the artwork, independent of the advertised content."""
    # OCR can miss the gold X. Check both diagonals and the gaps between them.
    blue, green, red = close.transpose(2, 0, 1)
    ink = (red > 200) & (green > 165) & (blue > 105)
    rows, cols = np.nonzero(ink)
    if not 130 <= len(rows) <= 270:
        return False
    x, y = round(float(cols.mean())), round(float(rows.mean()))
    if abs(x - close.shape[1] // 2) > 3 or abs(y - close.shape[0] // 2) > 3:
        return False
    cross = ink[y-9:y+10, x-9:x+10]
    if (cross.diagonal().mean() < .85 or np.fliplr(cross).diagonal().mean() < .85
            or (np.abs(abs(rows - y) - abs(cols - x)) > 4).mean() > .06):
        return False

    # The banner has a wide gold border above and below. The single blue
    # destination button is evidence only, never a click target.
    for edge in (banner[:12], banner[-12:]):
        blue, green, red = edge.astype(int).transpose(2, 0, 1)
        if ((red > 95) & (green > 80) & (red - blue > 15)).mean(axis=1).max() < .8:
            return False
    blue, green, red = footer[15:-15].astype(int).transpose(2, 0, 1)
    button = (blue > 160) & (green > 90) & (blue > green + 10) & (green > red + 55)
    mid = button.shape[1] // 2
    return bool(button[:, mid-100:mid+100].mean() > .6
                and button[:, :mid-150].mean() < .08 and button[:, mid+150:].mean() < .08)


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


def _dim_park_entry(image: np.ndarray, reader: Reader, words: list[Word]) -> bool:
    # Sample the text itself. In the first-visit captures its 95th percentile
    # is below 125 (over 210 when enabled), even with a bright adjacent tile.
    for word in words:
        if word.text != "乐园任务" or word.score < .84:
            continue
        cx, cy = word.center
        for key in ("park_lobby_header", "park_header"):
            x, y, w, h = reader.regions[key]
            if x <= cx < x + w and y <= cy < y + h:
                text = image[cy-10:cy+10, cx-32:cx+32, :3]
                if np.percentile(text.min(axis=2), 95) < 180:
                    return True
    return False


def _deck_warning(image: np.ndarray, name: Rect) -> bool:
    # The white exclamation mark has a red disc on both sides. Its horizontal
    # position depends on the length of the warning, just above the name.
    x, y, w, h = name
    cx, cy = x + w // 2, y + h // 2
    band = image[cy-24:cy-16, cx-128:cx+8, :3]
    b, g, r = band.astype(int).transpose(2, 0, 1)
    red = ((r > 140) & (r-g > 75) & (r-b > 60)).sum(axis=0) >= 6
    white = (band.min(axis=2) > 165).sum(axis=0) >= 5
    return bool(np.any(red[:-10] & red[2:-8] & white[5:-5] & red[8:-2] & red[10:]))


def visual_cues(image: np.ndarray, reader: Reader, words: list[Word]) -> frozenset[str]:
    def patch(key: str) -> np.ndarray:
        x, y, w, h = reader.regions[key]
        return image[y:y+h, x:x+w, :3]

    def yellow(key: str) -> float:
        blue, green, red = patch(key).transpose(2, 0, 1)
        return float(((green > 165) & (red > 220) & (blue < 157)).mean())

    cues = set()
    labels = {word.text for word in words}
    if labels & {"单人模式", "地城试炼"} and tab_lit(image, reader, "nav_solo"):
        cues.add("solo_tab_lit")
        if "地城试炼" in labels:
            cues.add("dungeon_tab_lit")
    if "常规" in labels and tab_lit(image, reader, "nav_home"):
        cues.add("home_tab_lit")
    if _promotion_panel(patch("promotion_close"), patch("promotion_banner"), patch("promotion_footer")):
        cues.add("promotion")
    if any(label.startswith("选择牌组") and label.endswith("地城试炼") for label in labels):
        for slot in range(1, 10):
            if _deck_warning(image, reader.regions[f"deck_name_{slot}"]):
                cues.add(f"deck_warning_{slot}")
    if reader.platform.pc and "乐园任务" in labels:
        if _dim_park_entry(image, reader, words):
            cues.add("park_entry_dimmed")
        if "广场一览" in labels and np.percentile(patch("park_plaza_label").min(axis=2), 95) < 180:
            cues.add("plaza_dimmed")
        if "任务" in labels and labels & {"每日任务", "宾果任务"}:
            if np.percentile(patch("park_tasks_tab").min(axis=2), 95) < 180:
                cues.add("park_board_dimmed")
            if "每日任务" in labels:
                for key in ("park_daily_entry", *(f"park_weekly_{slot}" for slot in range(1, 7))):
                    if np.median(patch(key).min(axis=2)) < 220:
                        cues.add(key + "_dimmed")
    if any("点击" in label for label in labels) and _pack_skip(patch("pack_skip_icon")):
        cues.add("pack_skip")
    # The receipt's white 点击 overlaps the top of Home. Only the park receipt
    # reader may use this second measurement; other dialogs keep the full bar.
    if {"领取结果", "点击"} <= labels and not navigation_lit(image, reader, ignore_park_hint=True):
        cues.add("park_receipt_nav_dark")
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
