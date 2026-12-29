from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import cached_property, lru_cache
from typing import Iterable

from .models import CardCatalog, ObservedCard


_IGNORED_NAME_CHARACTERS = re.compile(r"[^0-9A-Za-z\u3400-\u9fff]")


def normalize_card_name(value: str) -> str:
    return _IGNORED_NAME_CHARACTERS.sub("", value).lower()


class CardNameIndex:
    """One normalized name table and bounded text cache per catalog, never per frame."""

    def __init__(self, catalog: CardCatalog) -> None:
        self.catalog = catalog
        self.names: dict[str, set[str]] = {}
        for cid, card in catalog.cards.items():
            for title in (card.name, *card.aliases):
                self.names.setdefault(normalize_card_name(title), set()).add(cid)
        self.match = lru_cache(maxsize=512)(self._match)

    @cached_property
    def prefixes(self) -> dict[str, tuple[str, float] | None]:
        prefixes: dict[str, tuple[str, float] | None] = {}
        for name, ids in self.names.items():
            for length in range(3, min(len(name), 6) + 1):
                key = name[:length]
                for cid in ids:
                    current = prefixes.get(key)
                    if key not in prefixes or (current and current[0] == cid):
                        prefixes[key] = (cid, max(length / len(name), current[1] if current else 0.0))
                    else:
                        prefixes[key] = None
        return prefixes

    def _match(self, name: str, minimum_score: float, minimum_margin: float) -> tuple[str, float] | None:
        if len(name) < 2:
            return None
        exact = self.names.get(name)
        if exact:
            if len(exact) > 1 and minimum_margin > 0:
                return None
            # A different string of length n +/- 1 can match at most 2n/(2n+1).
            # Longer names still need the ambiguity check, even on exact hits.
            if minimum_margin <= 1 / (2 * len(name) + 1):
                return max(exact), 1.0
        scores: dict[str, float] = {}
        for expected, ids in self.names.items():
            shorter, longer = sorted((len(name), len(expected)))
            if 2 * shorter / (shorter + longer) < minimum_score - minimum_margin:
                continue
            if name in expected or expected in name:
                score = shorter / longer
            else:
                score = SequenceMatcher(None, name, expected).ratio()
            for cid in ids:
                scores[cid] = max(scores.get(cid, 0.0), score)
        score, cid = max(((score, cid) for cid, score in scores.items()), default=(0.0, ""))
        if score < minimum_score or any(score - v < minimum_margin for k, v in scores.items() if k != cid):
            return None
        return cid, score


def match_card_name(observed_name: str, catalog: CardCatalog, *, minimum_score: float = 0.52,
                    minimum_margin: float = 0.0) -> tuple[str, float] | None:
    return CardNameIndex(catalog).match(normalize_card_name(observed_name), minimum_score, minimum_margin)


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


def parse_hand_texts(
    texts: Iterable[HandText],
    catalog: CardCatalog,
    energy: int,
    *,
    source_y: int = 665,
    minimum_score: float = 0.52,
    minimum_margin: float = 0.0,
    crowded: bool = False,
    index: CardNameIndex | None = None,
) -> tuple[ObservedHandCard, ...]:
    matches: list[tuple[HandText, str, float]] = []
    names = index or CardNameIndex(catalog)
    prefixes = names.prefixes if crowded else {}
    for text in texts:
        name = normalize_card_name(text.text)
        if name in prefixes:
            # Overlapping cards can reveal only the first few characters.
            # A partial read must be unambiguous across the entire catalog.
            matched = prefixes[name]
            if not matched or (matched[1] < 1.0 and text.confidence < 0.95):
                continue
        else:
            matched = names.match(name, minimum_score, minimum_margin)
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
