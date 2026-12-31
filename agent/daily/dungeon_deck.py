"""Read the visible dungeon deck grid and the single deck on its confirmation dialog."""
from __future__ import annotations

import re

from daily.screen import LineReader, Point, Word
from solution_engine.layout import Rect


_CLASS_NAME = re.compile(r"(精灵|皇家护卫|巫师|龙族|梦魇|主教|超越者)(?:\(\d+\))?")
_UNAVAILABLE = re.compile(r"未持有|未拥有|不足|不可|无法|不能|不符合|不完整|未解锁|已过期|禁用|缺少|缺卡|缺牌|新牌组")
_VARIANTS = str.maketrans("靈護衛師龍夢魘（）組無擁鎖過", "灵护卫师龙梦魇()组无拥锁过")


def normalize_name(name: str) -> str:
    return name.strip().translate(_VARIANTS)


def class_alias(name: str) -> str:
    # The same default name often reads 梦魔 in the grid and 梦魇 on confirmation.
    return re.sub(r"^梦魔(?=\(\d+\)$|$)", "梦魇", name)


def _name(word: Word, *, detected: bool) -> str:
    text = normalize_name(word.raw_text or word.text)
    if text == "快梦" or _CLASS_NAME.fullmatch(class_alias(text)):
        return text if word.score >= .85 else ""
    # Require a detected box for isolated glyphs (common noise on empty tiles).
    compact = word.text.translate(_VARIANTS)
    if (word.score >= .95 and (detected or len(text) >= 2) and 1 <= len(text) <= 32
            and any(c.isalnum() for c in text) and not _UNAVAILABLE.search(compact)
            and not re.search("取消|决定|确认|选择|变更|关闭|编辑|购买|消耗|匹配|挑战|返回|关卡", compact)):
        return text
    return ""


def deck_dialog_text(words: list[Word], labels: tuple[tuple[str, Point], ...]) -> str:
    """Disambiguate 水晶教 and 阶位法 only in verified name boxes, never across the whole page."""
    parts = []
    for word in words:
        text = word.text
        if (("水晶" in text or "阶位" in text) and (_name(word, detected=True), word.center) in labels
                and not re.search(r"^(水晶|阶位)$|对战|是否|需要|使用|花费|扣除|充值|兑换|\d+水晶|水晶[×xX\d]", text)):
            # Keep every other warning in the box, including payment and matchmaking.
            text = text.replace("水晶", "").replace("阶位", "")
        parts.append(text)
    return "".join(parts)


def deck_label(words: list[Word], roi: Rect, read_line: LineReader | None) -> tuple[str, Point] | None:
    x, y, width, height = roi
    cx, cy = x + width // 2, y + height // 2
    # Warnings sit above the name, and only invalidate their own tile.
    tile = [w for w in words if w.score >= .45 and abs(w.center[0] - cx) < 168
            and cy - 80 <= w.center[1] < y + height]
    if _UNAVAILABLE.search("".join(w.text for w in tile).translate(_VARIANTS)):
        return None
    labels = [w for w in tile if abs(w.center[0] - cx) <= 16 and w.center[1] >= y]
    if len(labels) > 1:
        return None
    if labels and (name := _name(labels[0], detected=True)):
        return name, labels[0].center
    if read_line:
        hits = read_line(roi)
        if len(hits) == 1 and (name := _name(hits[0], detected=False)):
            return name, (cx, cy)
    return None


def visible_decks(words: list[Word], regions: dict[str, Rect], cues: frozenset[str],
                  read_line: LineReader | None) -> tuple[tuple[str, Point], ...]:
    decks = []
    for slot in range(1, 10):
        roi = regions[f"deck_name_{slot}"]
        x, y, width, _ = roi
        # The creation tile marks the end of the occupied slots.
        if any(w.text in {"新牌组", "新牌組"} and w.score >= .85 and x <= w.center[0] < x + width
               and y - 45 <= w.center[1] < y for w in words):
            break
        if f"deck_warning_{slot}" in cues:
            continue
        deck = deck_label(words, roi, read_line)
        if deck:
            decks.append(deck)
    return tuple(decks)


def active_format(heading: list[Word]) -> str:
    # Both tabs remain visible. Only the centred series title identifies the grid.
    formats = {"指定系列": "ranked", "无限制": "unlimited", "基础系列": "basic"}
    matches = [formats[m[1]] for w in heading
               if (m := re.fullmatch(r"(指定系列|无限制|基础系列)[0-9０-９]*", w.text.translate(_VARIANTS)))]
    return matches[0] if len(matches) == 1 else ""
