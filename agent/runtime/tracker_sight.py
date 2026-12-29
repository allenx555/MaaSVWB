"""Read only visible card titles. A title alone never proves a play."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from dataclasses import replace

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
        self.titles: dict[str, set[str]] = {}
        for cid, card in catalog.cards.items():
            for title in (card.name, *card.aliases):
                key = normalize_card_name(title)
                if len(key) >= 2:
                    self.titles.setdefault(key, set()).add(cid)

    def exact_cards(self, texts: tuple[HandText, ...]) -> CardCatalog:
        ids: set[str] = set()
        for title in texts:
            candidates = self.titles.get(normalize_card_name(title.text))
            if title.confidence >= .8 and candidates and len(candidates) == 1:
                ids.update(candidates)
        return CardCatalog({cid: self.catalog.cards[cid] for cid in ids})

    def _reread_title(self, frame, title: HandText) -> HandText | None:
        # Restore a small margin around tightly detected glyphs without including
        # the cost gem. Keep the original box for overlap and conflict checks.
        roi = [title.x - 4, title.y - 3, title.width + 8, title.height + 6]
        node = BATTLE_MULLIGAN_NAMES
        result = self.backend.recognize(node, frame=frame, override={node: {"roi": roi, "only_rec": True}})
        if not result or not result.hit:
            return None
        hits = recognition_results_to_hand_texts(result.all_results)
        if len(hits) != 1 or hits[0].confidence < .9 or normalize_card_name(hits[0].text) not in self.titles:
            return None
        return replace(title, text=hits[0].text, confidence=hits[0].confidence)

    def opening(self, frame, initial_counts: Mapping[str, int]) -> dict[str, int]:
        result = self.backend.recognize(BATTLE_MULLIGAN_NAMES, frame=frame)
        if not result or not result.hit:
            return {}
        titles = []
        ids: set[str] = set()
        used_deck = False
        for title in recognition_results_to_hand_texts(result.all_results):
            key = normalize_card_name(title.text)
            if not (390 <= title.y < 470 and title.confidence >= .8) or len(key) < 2 or key.isdecimal():
                continue
            if key not in self.titles:
                reread = self._reread_title(frame, title)
                if reread is None:
                    continue
                title = reread
                key = normalize_card_name(title.text)
            candidates = self.titles[key]
            # Globally unique titles may identify a different saved deck. Only
            # use the selected deck to resolve collisions between distinct IDs.
            if len(candidates) > 1:
                candidates = candidates.intersection(initial_counts)
                if len(candidates) != 1:
                    return {}
                used_deck = True
            ids.update(candidates)
            titles.append(title)
        catalog = CardCatalog({cid: self.catalog.cards[cid] for cid in ids})
        cards = parse_hand_texts(titles, catalog, 20, minimum_score=1, minimum_margin=.01)
        if len(cards) != 4:
            return {}
        counts = Counter(item.card.card_id for item in cards if item.card.card_id is not None)
        if counts.total() != 4:
            return {}
        # Another card may rule out the deck we used to resolve a shared title.
        if used_deck and not counts <= Counter(initial_counts):
            return {}
        return dict(counts)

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
