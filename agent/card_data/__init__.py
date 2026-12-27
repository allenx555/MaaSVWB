"""Shared display data for the standalone tracker. Battle policies keep their own catalog."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from pathlib import Path

from battle_engine.models import CardCatalog, CardDefinition, Target
from battle_engine.repository import CardCatalogRepository


def build_tracker_catalog(index: dict, battle: CardCatalog) -> CardCatalog:
    """Validate the shared index and group printings before matching OCR titles."""
    if (not isinstance(index, dict) or index.get("schema_version") != 1
            or not isinstance(index.get("snapshot"), str) or not index["snapshot"]
            or not isinstance(index.get("cards"), list) or not index["cards"]):
        raise ValueError("记牌器卡牌索引缺少有效的版本、快照或卡牌数据")
    cards: dict[str, CardDefinition] = {}
    short_ids: dict[str, str] = {}
    aliases: dict[str, str] = {}
    for row in index["cards"]:
        if not isinstance(row, dict):
            raise ValueError("记牌器卡牌索引包含非对象记录")
        cid, code = row.get("id"), row.get("deck_code_id")
        if not isinstance(cid, str) or not re.fullmatch(r"[0-9]+", cid):
            raise ValueError(f"卡牌 ID 无效: {cid!r}")
        if not isinstance(code, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{4,5}", code):
            raise ValueError(f"{cid} 的短码无效: {code!r}")
        if code in short_ids:
            raise ValueError(f"记牌器卡牌索引包含重复短码: {code}")
        short_ids[code] = cid
        cost, kind = row.get("base_cost"), row.get("type")
        if type(cost) is not int or cost < 0 or kind not in ("follower", "amulet", "spell", "other"):
            raise ValueError(f"{code} 的基础费用或卡牌类型无效")
        name, titles = row.get("name"), row.get("aliases")
        if ("name" not in row or (name is not None and (not isinstance(name, str) or not name.strip()))
                or not isinstance(titles, list) or any(not isinstance(t, str) or not t.strip() for t in titles)
                or len(set(titles)) != len(titles) or name in titles):
            raise ValueError(f"{code} 的名称或别名无效")
        if cid in cards:
            existing = cards[cid]
            if ((existing.name, existing.aliases, existing.type, existing.base_cost)
                    != (name or f"未识别（{existing.deck_code_id}）", tuple(titles), kind, cost)):
                raise ValueError(f"同一基础卡 {cid} 的多个短码对应的数据不一致")
            aliases[code] = cid
            continue
        old = battle.cards.get(cid)
        display_name = name or f"未识别（{code}）"
        if old:
            cards[cid] = replace(old, name=display_name, aliases=tuple(titles), deck_code_id=code,
                                 type=kind, base_cost=cost)
        else:
            cards[cid] = CardDefinition(
                id=cid, name=display_name, aliases=tuple(titles), deck_code_id=code,
                base_cost=cost, type=kind, templates=(), traits=frozenset(),
                default_target=Target("none"), allowed_targets=frozenset({"none"}),
            )
    for cid, card in battle.cards.items():
        if cid not in cards or (card.deck_code_id and short_ids.get(card.deck_code_id) != cid):
            raise ValueError(f"记牌器索引与战斗卡牌 ID 不符: {cid} / {card.deck_code_id}")
    return CardCatalog(cards=cards, deck_code_aliases=aliases)


def load_tracker_catalog(root: Path) -> CardCatalog:
    """Resolve index.json alongside the selected development or packaged battle catalog."""
    battle = CardCatalogRepository.for_project(root)
    path = battle.path.parent.parent / "cards" / "index.json"
    try:
        index = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"无法读取记牌器卡牌索引 {path}: {error}") from error
    return build_tracker_catalog(index, battle.load())
