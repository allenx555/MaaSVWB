from __future__ import annotations

from dataclasses import dataclass, replace

from battle_engine.models import CardCatalog, ObservedCard
from battle_engine.strategies import UNNAMED_CARD, UNNAMED_FOLLOWER
from battle_engine.observer import (
    HandText, ObservedHandCard, normalize_card_name, parse_hand_texts,
    recognition_results_to_hand_texts,
)
from pipeline_nodes import BATTLE_HAND_COST, BATTLE_HAND_NAMES
from .backend import MaaBackend
from .tracker_sight import TrackerSight


def hand_is_expanded(texts: tuple[HandText, ...]) -> bool:
    # A folded card can produce a faint OCR box just touching the title strip.
    # Require a reliable read if the box's center is below that strip.
    bottom = 610
    return any(
        len(normalize_card_name(t.text)) >= 2
        and not normalize_card_name(t.text).isdigit()
        and 560 <= t.y <= bottom and t.height >= 14
        and (t.y + t.height // 2 <= bottom or t.confidence >= 0.8)
        for t in texts
    )


@dataclass(frozen=True)
class HandObservation:
    cards: tuple[ObservedHandCard, ...] = ()
    complete: bool = False
    reason: str = "等待展开手牌"
    deck_count: int | None = None
    hand_count: int | None = None


class HandObserver:
    """Read-only hand recognition; never taps or changes the device state."""

    def __init__(self, backend: MaaBackend, catalog: CardCatalog, *, sight: TrackerSight | None = None) -> None:
        self.sight = sight
        self.backend = backend
        self.catalog = catalog

    def parse_battle_cards(self, texts: tuple[HandText, ...], energy: int) -> tuple[ObservedHandCard, ...]:
        titles = tuple(t for t in texts if 560 <= t.y <= 610 and t.height >= 14 and not t.text.isdigit())
        crowded = sum(len(t.text) >= 2 and t.confidence >= 0.5 for t in titles) >= 7
        return parse_hand_texts(
            (t for t in titles if t.confidence >= 0.8), self.catalog, energy,
            minimum_score=0.72, minimum_margin=0.08, crowded=crowded,
        )

    def read_titles(self, frame) -> tuple[HandText, ...] | None:
        detail = self.backend.recognize(BATTLE_HAND_NAMES, frame=frame)
        if detail is None:
            return None
        return recognition_results_to_hand_texts(detail.all_results if detail.hit else ())

    def battle_cards(self, frame, energy: int) -> tuple[ObservedHandCard, ...] | None:
        """None means failed or undecipherable OCR. A folded hand has no visible titles."""
        texts = self.read_titles(frame)
        if texts is None:
            return None
        if not hand_is_expanded(texts):
            return ()
        return self.parse_battle_cards(texts, energy) or None

    def card_cost(self, frame, card: ObservedHandCard) -> int | None:
        """The cost gem is left of the expanded title, even in an overlapping hand."""
        if card.cost_center:
            return self._cost_at(frame, *card.cost_center)
        title = card.title
        if title is None:
            return None
        return self._cost_at(frame, title.x - 30, title.y + title.height // 2)

    def _cost_at(self, frame, x: int, y: int) -> int | None:
        roi = [x - 12, y - 12, 24, 24]
        detail = self.backend.recognize(BATTLE_HAND_COST, override={BATTLE_HAND_COST: {"roi": roi}}, frame=frame)
        text = getattr(detail.best_result, "text", "") if detail and detail.hit else ""
        if not text.isascii() or not text.isdecimal() or len(text) > 2:
            return None
        return int(text) if int(text) <= 20 else None

    def observe(self, frame) -> HandObservation:
        observation = self._observe_hand(frame)
        if frame is None:
            return observation
        return replace(observation, deck_count=self.backend.read_deck_count(frame=frame))

    def _observe_hand(self, frame) -> HandObservation:
        if frame is None:
            return HandObservation(reason="截图失败，保留上次结果")
        count = self.backend.read_hand_count(frame=frame)
        if count is None:
            return HandObservation(reason="手牌数量未识别，保留上次结果")
        if count == 0:
            return HandObservation(complete=True, reason="空手牌")
        texts = self.read_titles(frame)
        if texts is None:
            return HandObservation(reason="手牌识别失败，保留上次结果")
        if not hand_is_expanded(texts):
            return HandObservation(reason="请在游戏中展开手牌；当前保留上次结果")
        texts = tuple(t for t in texts if 560 <= t.y <= 610 and t.height >= 14)
        # A single glyph error in a four-character name scores 0.75 (live OCR:
        # 幽冥中尉 -> 幽其中尉). Candidates are deck-scoped, with an ambiguity
        # margin, full-hand count and consecutive-frame checks applied as well.
        # An exact visible name outside the selected deck can be a generated
        # card, or evidence for another saved deck. Never fuzzy-match all cards.
        candidates = self.catalog
        if self.sight:
            extra = self.sight.exact_cards(texts)
            candidates = CardCatalog({**candidates.cards, **extra.cards})
        cards = parse_hand_texts(texts, candidates, energy=20, minimum_score=0.72,
                                 minimum_margin=0.08)
        complete = len(cards) == count
        return HandObservation(cards, complete,
                               "手牌已识别" if complete else f"只识别到 {len(cards)}/{count} 张，等待完整手牌",
                               hand_count=count)


class CostHandObserver(HandObserver):
    """The gem supplies position and live cost. A title can add known effects."""

    def battle_cards(self, frame, energy: int) -> tuple[ObservedHandCard, ...] | None:
        gems = self.backend.hand_cost_gems(frame)
        if not gems:
            return ()
        if len(gems) != self.backend.read_hand_count(frame=frame):
            return None
        names = self.parse_battle_cards(self.read_titles(frame) or (), energy)
        result: list[ObservedHandCard] = []
        for index, (x, y, follower) in enumerate(gems, 1):
            cost = self._cost_at(frame, x, y)
            hits = [item for item in names if item.title and 8 <= item.title.x - x <= 64
                    and abs(item.title.y + item.title.height // 2 - y) <= 16]
            hit = hits[0] if len(hits) == 1 else None
            cid = hit.card.card_id if hit else None
            # A zero in the name-only catalog is not evidence of a free
            # follower. Use the two stat badges for cards without mechanics.
            if cid is None or self.catalog.cards[cid].base_cost == 0:
                cid = UNNAMED_FOLLOWER if follower else UNNAMED_CARD
            result.append(ObservedHandCard(
                card=ObservedCard(cid, index, cost is not None and cost <= energy, cost),
                name=hit.name if hit else self.catalog.cards[cid].name,
                source=(x + 48, 665), score=hit.score if hit else 0.0,
                title=hit.title if hit else None, cost_center=(x, y),
            ))
        return tuple(result)
