"""Read the visible dungeon deck grid and the single deck on its confirmation dialog."""
from __future__ import annotations


from runtime.game_text import game_pattern
from daily.screen import LineReader, Point, Word
from solution_engine.layout import Rect


_VARIANTS = str.maketrans("靈護衛師龍夢魘（）組無擁鎖過", "灵护卫师龙梦魇()组无拥锁过")


def normalize_name(name: str) -> str:
    return name.strip().translate(_VARIANTS)


def class_alias(name: str) -> str:
    # The same default name often reads 梦魔 in the grid and 梦魇 on confirmation.
    return game_pattern("dungeon_deck.alias").sub("梦魇", name)


def _name(word: Word, *, detected: bool) -> str:
    text = normalize_name(word.raw_text or word.text)
    if text == "快梦" or game_pattern("dungeon_deck.className").fullmatch(class_alias(text)):
        return text if word.score >= .85 else ""
    # Require a detected box for isolated glyphs (common noise on empty tiles).
    compact = word.text.translate(_VARIANTS)
    if (word.score >= .95 and (detected or len(text) >= 2) and 1 <= len(text) <= 32
            and any(c.isalnum() for c in text) and not game_pattern("dungeon_deck.unavailable").search(compact)
            and (not game_pattern("screen.dialogDanger").search(compact) or game_pattern("dungeon_deck.safeNames").fullmatch(text))
            and not game_pattern("dungeon_deck.dialog").search(compact)):
        return text
    return ""


def deck_dialog_text(words: list[Word], labels: tuple[tuple[str, Point], ...]) -> str:
    """Disambiguate 水晶教 and 阶位法 only in verified name boxes, never across the whole page."""
    safe = {label for label in labels if game_pattern("dungeon_deck.safeNames").fullmatch(label[0])}
    return "".join(w.text for w in words if (_name(w, detected=True), w.center) not in safe)


def _split_class_name(row: list[Word], cx: int) -> str:
    # Steam can detect a two-character class name in reverse order. Never
    # concatenate arbitrary names or drop a suffix detected on the same row.
    if len(row) != 2 or any(w.score < .95 or len(w.text) != 1 for w in row):
        return ""
    left, right = sorted(row, key=lambda w: w.center[0])
    lx, ly = left.center
    rx, ry = right.center
    if (not lx < cx < rx or not 10 <= rx - lx <= 22
            or abs(lx + rx - 2 * cx) > 8 or abs(ly - ry) > 4):
        return ""
    name = normalize_name(left.text + right.text)
    return name if game_pattern("dungeon_deck.className").fullmatch(class_alias(name)) else ""


def deck_label(words: list[Word], roi: Rect, read_line: LineReader | None) -> tuple[str, Point] | None:
    x, y, width, height = roi
    cx, cy = x + width // 2, y + height // 2
    # Warnings sit above the name, and only invalidate their own tile.
    tile = [w for w in words if w.score >= .45 and abs(w.center[0] - cx) < 168
            and cy - 80 <= w.center[1] < y + height]
    if game_pattern("dungeon_deck.unavailable").search("".join(w.text for w in tile).translate(_VARIANTS)):
        return None
    row = [w for w in tile if w.center[1] >= y]
    labels = [w for w in row if abs(w.center[0] - cx) <= 16]
    if len(labels) > 1:
        name = _split_class_name(row, cx)
        if not name:
            return None
        # The crop often scores below the standalone threshold. It can veto
        # conflicting text, but cannot turn two weak fragments into a name.
        hits = read_line(roi) if read_line else []
        if len(hits) > 1 or (hits and class_alias(normalize_name(hits[0].raw_text or hits[0].text)) != class_alias(name)):
            return None
        return name, (cx, cy)
    fragment = ""
    if labels and (name := _name(labels[0], detected=True)):
        # A centred single glyph can be a real name. A box to one side may
        # contain just 快 from 快梦, even at nearly perfect confidence.
        if len(name) > 1 or abs(labels[0].center[0] - cx) <= 4:
            return name, labels[0].center
        fragment = name
    if labels and game_pattern("screen.dialogDanger").search(labels[0].text):
        return None  # A cropped line must not override a warning on the full frame.
    if read_line:
        hits = read_line(roi)
        if len(hits) == 1 and (name := _name(hits[0], detected=bool(fragment))):
            if fragment:
                edge = 0 if labels[0].center[0] < cx else -1
                if hits[0].score < .95 or name[edge] != fragment:
                    return None
            return name, (cx, cy)
    return None


def deck_decide_button(words: list[Word], roi: Rect, read_line: LineReader | None) -> Point | None:
    # A leading dot from the glow is a candidate for a clean reread only.
    matches = [w for w in words if w.text in {"决定", ".决定"}]
    if len(matches) != 1:
        return None
    button = matches[0]
    x, y, width, height = roi
    if not (x <= button.center[0] < x + width and y <= button.center[1] < y + height):
        return None
    if button.text == "决定" and button.score >= .95:
        return button.center
    # The blue glow can reduce full-frame confidence. Confirm only a detected
    # label at the expected position and keep its original tap point.
    if (not read_line or button.score < .84 or abs(button.center[0] - (x + width // 2)) > 8
            or abs(button.center[1] - (y + height // 2)) > 8):
        return None
    hits = read_line(roi)
    if len(hits) == 1 and hits[0].text == "决定" and .95 <= hits[0].score <= 1:
        return button.center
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
               if (m := game_pattern("dungeon_deck.format").fullmatch(w.text.translate(_VARIANTS)))]
    return matches[0] if len(matches) == 1 else ""
