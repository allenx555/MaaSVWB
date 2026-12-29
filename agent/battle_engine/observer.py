from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Iterable

from .models import CardCatalog, ObservedCard


_IGNORED_NAME_CHARACTERS = re.compile(r"[^0-9A-Za-z\u3400-\u9fff]")


def normalize_card_name(value: str) -> str:
    return _IGNORED_NAME_CHARACTERS.sub("", value).lower()


def match_card_name(
    observed_name: str,
    catalog: CardCatalog,
    *,
    minimum_score: float = 0.52,
    minimum_margin: float = 0.0,
) -> tuple[str, float] | None:
    normalized = normalize_card_name(observed_name)
    if len(normalized) < 2:
        return None

    candidates: list[tuple[float, str]] = []
    for card_id, definition in catalog.cards.items():
        score = 0.0
        for candidate_name in (definition.name, *definition.aliases):
            expected = normalize_card_name(candidate_name)
            if normalized == expected:
                candidate_score = 1.0
            elif normalized in expected or expected in normalized:
                candidate_score = min(len(normalized), len(expected)) / max(
                    len(normalized), len(expected)
                )
            else:
                candidate_score = SequenceMatcher(
                    None, normalized, expected
                ).ratio()
            score = max(score, candidate_score)
        candidates.append((score, card_id))

    score, card_id = max(candidates, default=(0.0, ""))
    if score < minimum_score:
        return None
    if minimum_margin > 0 and len(candidates) > 1:
        runner_up = sorted(candidates, reverse=True)[1][0]
        if score - runner_up < minimum_margin:
            return None
    return card_id, score


@dataclass(frozen=True)
class HandText:
    text: str
    x: int
    y: int
    width: int
    height: int
    confidence: float = 1.0

    @property
    def center_x(self) -> int:
        return self.x + self.width // 2


@dataclass(frozen=True)
class ObservedHandCard:
    card: ObservedCard
    name: str
    source: tuple[int, int]
    score: float
    title: HandText | None = None
    cost_center: tuple[int, int] | None = None


def _overlap_ratio(left: HandText, right: HandText) -> float:
    """返回交集相对较小文本框面积的比例。"""
    intersection_width = max(
        0,
        min(left.x + left.width, right.x + right.width) - max(left.x, right.x),
    )
    intersection_height = max(
        0,
        min(left.y + left.height, right.y + right.height) - max(left.y, right.y),
    )
    intersection = intersection_width * intersection_height
    smaller_area = min(left.width * left.height, right.width * right.height)
    return intersection / smaller_area if smaller_area > 0 else 0.0


def recognition_results_to_hand_texts(results: Iterable[object]) -> tuple[HandText, ...]:
    """把 Maa OCR 结果转换为与具体玩法无关的卡名文本框。"""
    texts: list[HandText] = []
    for result in results:
        text = getattr(result, "text", "")
        box = getattr(result, "box", None)
        if not text or box is None:
            continue
        if isinstance(box, (list, tuple)) and len(box) == 4:
            x, y, width, height = (int(value) for value in box)
        else:
            x = int(getattr(box, "x"))
            y = int(getattr(box, "y"))
            width = int(getattr(box, "w"))
            height = int(getattr(box, "h"))
        score = getattr(result, "score", 1.0)
        texts.append(HandText(str(text), x, y, width, height, float(score) if isinstance(score, (int, float)) else 0.0))
    return tuple(texts)


def _crowded_prefixes(catalog: CardCatalog) -> dict[str, tuple[str, float] | None]:
    """A second card with the same prefix disqualifies it, including aliases."""
    prefixes: dict[str, tuple[str, float] | None] = {}
    for card_id, definition in catalog.cards.items():
        for title in (definition.name, *definition.aliases):
            name = normalize_card_name(title)
            for length in range(3, min(len(name), 6) + 1):
                key = name[:length]
                current = prefixes.get(key)
                if key not in prefixes or (current and current[0] == card_id):
                    prefixes[key] = (card_id, max(length / len(name), current[1] if current else 0.0))
                else:
                    prefixes[key] = None
    return prefixes


def parse_hand_texts(
    texts: Iterable[HandText],
    catalog: CardCatalog,
    energy: int,
    *,
    source_y: int = 665,
    minimum_score: float = 0.52,
    minimum_margin: float = 0.0,
    crowded: bool = False,
) -> tuple[ObservedHandCard, ...]:
    matches: list[tuple[HandText, str, float]] = []
    prefixes = _crowded_prefixes(catalog) if crowded else {}
    for text in texts:
        name = normalize_card_name(text.text)
        if name in prefixes:
            # Overlapping cards can reveal only the first few characters.
            # A partial read must be unambiguous across the entire catalog.
            matched = prefixes[name]
            if not matched or (matched[1] < 1.0 and text.confidence < 0.95):
                continue
        else:
            matched = match_card_name(text.text, catalog, minimum_score=minimum_score,
                                      minimum_margin=minimum_margin)
        if matched is None:
            continue
        card_id, score = matched
        matches.append((text, card_id, score))

    # Maa OCR 可能为同一段卡名返回两个高度重叠的文本框。按置信度保留
    # 一个框，但不能仅按卡牌 ID 去重，否则两张同名实体卡会被错误合并。
    deduplicated: list[tuple[HandText, str, float]] = []
    for candidate in sorted(matches, key=lambda item: item[2], reverse=True):
        overlap = next((accepted for accepted in deduplicated
                        if _overlap_ratio(candidate[0], accepted[0]) >= 0.5), None)
        if overlap is not None:
            # Two different titles occupying the same slot cannot authorize
            # a strict hand observation, even with a high score for each.
            if minimum_margin and candidate[1] != overlap[1]:
                return ()
            continue
        deduplicated.append(candidate)

    matches = deduplicated
    matches.sort(key=lambda item: item[0].center_x)
    return tuple(
        ObservedHandCard(
            card=ObservedCard(
                card_id=card_id,
                hand_index=index,
                playable=catalog.cards[card_id].base_cost <= energy,
                observed_cost=catalog.cards[card_id].base_cost,
            ),
            name=catalog.cards[card_id].name,
            source=(text.center_x, source_y),
            score=score,
            title=text,
        )
        for index, (text, card_id, score) in enumerate(matches, start=1)
    )
