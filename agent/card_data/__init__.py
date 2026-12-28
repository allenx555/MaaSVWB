"""Shared display data for the standalone tracker. Battle policies keep their own catalog."""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import zipfile
import zlib
from dataclasses import replace
from pathlib import Path

from battle_engine.models import CardCatalog, CardDefinition, Target
from battle_engine.repository import CardCatalogRepository

_MAX_PACK_BYTES = 32 * 1024 * 1024
_MAX_INDEX_BYTES = 4 * 1024 * 1024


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


def _load_pack_index(path: Path, digest: str) -> dict:
    if not path.is_absolute() or str(path).startswith(("\\\\", "//")):
        raise ValueError("记牌器资源包必须使用本地绝对路径")
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("记牌器资源包 SHA-256 格式无效")

    # Hash and parse the same bytes even if the active pack changes during launch.
    try:
        with path.open("rb") as stream:
            data = stream.read(_MAX_PACK_BYTES + 1)
        if len(data) > _MAX_PACK_BYTES:
            raise ValueError("记牌器资源包超过 32 MiB 限制")
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("记牌器资源包 SHA-256 与桌面端不符")
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = [item for item in archive.infolist() if item.filename.casefold() == "index.json"]
            if len(entries) != 1 or entries[0].orig_filename != "index.json":
                raise ValueError("记牌器资源包根目录必须有且仅有一个 index.json")
            if entries[0].file_size > _MAX_INDEX_BYTES:
                raise ValueError("记牌器资源包 index.json 超过 4 MiB 限制")
            with archive.open(entries[0]) as entry:
                payload = entry.read(_MAX_INDEX_BYTES + 1)
            if len(payload) != entries[0].file_size:
                raise ValueError("记牌器资源包 index.json 长度与目录记录不符")
            return json.loads(payload.decode("utf-8"))
    except (OSError, EOFError, RuntimeError, zipfile.BadZipFile, zlib.error,
            UnicodeError, json.JSONDecodeError) as error:
        raise ValueError(f"无法读取记牌器资源包 {path} 中的 index.json: {error}") from error


def load_tracker_catalog(root: Path) -> CardCatalog:
    """Use the desktop's pinned pack, or the bundled index for a standalone launch."""
    battle = CardCatalogRepository.for_project(root)
    pack = os.environ.get("MAASVWB_TRACKER_PACK")
    digest = os.environ.get("MAASVWB_TRACKER_PACK_SHA256")
    if pack is not None or digest is not None:
        if not pack or not digest:
            raise ValueError("记牌器资源包路径和 SHA-256 必须同时提供")
        return build_tracker_catalog(_load_pack_index(Path(pack), digest), battle.load())

    path = battle.path.parent.parent / "cards" / "index.json"
    try:
        index = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"无法读取记牌器卡牌索引 {path}: {error}") from error
    return build_tracker_catalog(index, battle.load())
