"""Read only visible card titles. A title alone never proves a play."""

from __future__ import annotations

from collections import Counter

from battle_engine.models import CardCatalog
from battle_engine.observer import (
    HandText, normalize_card_name, parse_hand_texts, recognition_results_to_hand_texts,
)
from pipeline_nodes import BATTLE_HAND_NAMES, BATTLE_MULLIGAN_NAMES

from .backend import MaaBackend


class TrackerSight:
    def __init__(self, backend: MaaBackend, catalog: CardCatalog):
        self.backend = backend
        self.catalog = catalog
        self.titles: dict[str, str | None] = {}
        for cid, card in catalog.cards.items():
            for title in (card.name, *card.aliases):
                key = normalize_card_name(title)
                if len(key) >= 2 and self.titles.setdefault(key, cid) != cid:
                    self.titles[key] = None

    def exact_cards(self, texts: tuple[HandText, ...]) -> CardCatalog:
        ids = {self.titles.get(normalize_card_name(t.text)) for t in texts if t.confidence >= .8}
        return CardCatalog({cid: self.catalog.cards[cid] for cid in ids if cid})

    def opening(self, frame) -> dict[str, int]:
        result = self.backend.recognize(BATTLE_MULLIGAN_NAMES, frame=frame)
        if not result or not result.hit:
            return {}
        titles = tuple(t for t in recognition_results_to_hand_texts(result.all_results)
                       if 390 <= t.y < 470 and t.confidence >= .8)
        cards = parse_hand_texts(titles, self.exact_cards(titles), 20, minimum_score=1, minimum_margin=.01)
        if len(cards) != 4:
            return {}
        return dict(Counter(item.card.card_id for item in cards))

    def public_title(self, frame) -> str:
        # Exclude the hand strip. Tooltip text can look like a play, so require
        # a single exact match and confirmation by the player even after debounce.
        result = self.backend.recognize(BATTLE_HAND_NAMES, frame=frame, override={
            BATTLE_HAND_NAMES: {"roi": [0, 60, 1080, 455], "threshold": .90},
        })
        if not result or not result.hit:
            return ""
        titles = tuple(t for t in recognition_results_to_hand_texts(result.all_results)
                       if 60 <= t.y <= 515 and t.height >= 14 and t.confidence >= .9)
        ids = self.exact_cards(titles).cards
        return next(iter(ids)) if len(ids) == 1 else ""
