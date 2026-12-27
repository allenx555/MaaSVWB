"""Rebuild the standalone tracker index from an SVWBData snapshot and its Wizard2 CSV.

Run tools/sync_cards.py --svwb-data ../SVWBData --variants <decoded/card_variants.csv>
with --check to compare against the committed file without changing it. Neither source
directory nor any card artwork is needed at runtime.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "agent"))

from battle_engine.models import CardCatalog  # noqa: E402
from battle_engine.repository import CardCatalogRepository  # noqa: E402
from card_data import build_tracker_catalog  # noqa: E402

MAPPING_PATH = "data/cards/hash-id-name-map.json"
INDEX = PROJECT_ROOT / "assets" / "cards" / "index.json"
# Both regular and countdown amulets are displayed as amulets. Other records
# include emblems and special rules, which must not be labelled as followers.
CARD_TYPES = {1: "follower", 2: "amulet", 3: "amulet", 4: "spell"}


def _load_variants(path: Path, mapping: dict[str, dict]) -> dict[str, dict]:
    normal: dict[str, dict] = {}
    with path.open(encoding="utf-8-sig", newline="") as source:
        for variant in csv.DictReader(source):
            code = variant["HashId"]
            card = mapping.get(code)
            if card is None or variant["BaseCardId"] != card["base_card_id"]:
                raise ValueError(f"主数据的短码与基础卡 ID 不匹配: {code} / {variant['BaseCardId']}")
            if (variant["Name"] or None) != card["name"] or variant["NameKey"] not in card["name_keys"]:
                raise ValueError(f"主数据与 SVWBData 名称不符: {code}")
            if variant["FoilType"] != "0":
                continue
            image_id = variant["CardResourceId"]
            if not image_id.isascii() or not image_id.isdigit():
                raise ValueError(f"卡图 ID 无效: {code}")
            record = {
                "base_cost": int(variant["BaseCost"]),
                "type": CARD_TYPES.get(int(variant["BaseType"]), "other"),
                "image_id": image_id,
            }
            if normal.setdefault(code, record) != record:
                raise ValueError(f"主数据中同一短码有多组普通卡信息: {code}")
    missing = mapping.keys() - normal.keys()
    if missing:
        raise ValueError(f"主数据缺少 {len(missing)} 个短码的普通卡数据，例如 {min(missing)}")
    return normal


def generate_index(source: Path, variants: Path, battle: CardCatalog) -> dict:
    manifest = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
    entries = [f for f in manifest["files"] if f["path"] == MAPPING_PATH and f["kind"] == "card_name_map"]
    raw = (source / MAPPING_PATH).read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if len(entries) != 1 or entries[0]["sha256"] != digest:
        raise ValueError("SVWBData 短码映射与 manifest.json 的 SHA-256 不一致")
    data = json.loads(raw)
    mapping = {c["hash_id"]: c for c in data["cards"]}
    if len(mapping) != len(data["cards"]):
        raise ValueError("SVWBData 包含重复短码")
    if (data["schema_version"] != 1 or data["language"] != "Chs"
            or len(mapping) != data["record_count"] or len(mapping) != entries[0]["record_count"]):
        raise ValueError("SVWBData 短码映射版本、语言或数量不正确")
    metadata = _load_variants(variants, mapping)
    cards = []
    for code, card in mapping.items():
        cid, name = card["base_card_id"], card["name"]
        old = battle.cards.get(cid)
        aliases = []
        if old:
            aliases.extend(t for t in old.aliases if t != name)
            if name and old.name != name and not old.name.startswith("未识别（"):
                aliases.append(old.name)
        cards.append({
            "id": cid, "deck_code_id": code, "name": name, "aliases": aliases,
            **metadata[code],
        })
    result = {
        "schema_version": 1,
        "snapshot": manifest["snapshot"]["id"],
        "source": "https://github.com/allenx555/SVWBData",
        "mapping_sha256": digest,
        "variants_sha256": hashlib.sha256(variants.read_bytes()).hexdigest(),
        "cards": cards,
    }
    build_tracker_catalog(result, battle)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="同步 SVWBData 简中短码与同版 Wizard2 卡牌费用")
    parser.add_argument("--svwb-data", type=Path,
                        default=Path(os.environ.get("SVWB_DATA_ROOT") or PROJECT_ROOT.parent / "SVWBData"))
    parser.add_argument("--variants", type=Path, required=True, help="同一快照 decoded/card_variants.csv")
    parser.add_argument("--check", action="store_true", help="只校验，不写入文件")
    args = parser.parse_args()
    try:
        battle = CardCatalogRepository.for_project(PROJECT_ROOT).load()
        index = generate_index(args.svwb_data, args.variants, battle)
        content = json.dumps(index, ensure_ascii=False, indent=4) + "\n"
        if args.check:
            if INDEX.read_text(encoding="utf-8") != content:
                parser.error(f"卡牌索引与数据快照不一致: {INDEX}")
        else:
            INDEX.parent.mkdir(parents=True, exist_ok=True)
            INDEX.write_text(content, encoding="utf-8", newline="\n")
    except (OSError, KeyError, ValueError, csv.Error) as error:
        parser.error(str(error))
    print(f"{index['snapshot']}: {len(index['cards'])} 个短码，{len({c['id'] for c in index['cards']})} 个基础 ID")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
