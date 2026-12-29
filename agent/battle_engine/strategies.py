from __future__ import annotations

from dataclasses import replace

from .models import BattleState, CardCatalog, CardDefinition, Target


# These are observations of a physical hand slot, never deck entries. Their
# only usable cost is the gem read from that slot on this frame.
UNNAMED_FOLLOWER = "unnamed_follower"
UNNAMED_CARD = "unnamed_card"
UNNAMED = frozenset({UNNAMED_FOLLOWER, UNNAMED_CARD})


def midrange_catalog(catalog: CardCatalog) -> CardCatalog:
    cards = dict(catalog.cards)
    for key, kind, name in ((UNNAMED_FOLLOWER, "follower", "未识别随从"), (UNNAMED_CARD, "other", "未识别卡牌")):
        cards[key] = CardDefinition(
            id=key, name=name, type=kind, base_cost=0, templates=(), traits=frozenset(),
            default_target=Target("none"), allowed_targets=frozenset({"none"}),
        )
    return replace(catalog, cards=cards)


class GenericStrategy:
    use_extra_energy = False

    def allow_card(self, card_id: str, state: BattleState) -> bool:
        return True

    def setup_bonus(self, card_id: str, added_followers: int) -> int:
        return 0


class AggroNightmareStrategy(GenericStrategy):
    """Deck-specific choices, not card mechanics or device operations."""

    use_extra_energy = True

    def allow_card(self, card_id: str, state: BattleState) -> bool:
        if card_id == "10552310":  # 残虐的炸裂：快攻不主动用它只打自己。
            return (state.ally_health is not None and state.enemy_health is not None
                    and state.enemy_health <= state.ally_health)
        return True

    def setup_bonus(self, card_id: str, added_followers: int) -> int:
        return added_followers if card_id == "10253120" else 0  # 艾瑟拉
