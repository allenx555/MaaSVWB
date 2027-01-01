from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent"))
sys.path.insert(0, str(ROOT / "tools"))

import install  # noqa: E402
from battle_engine.models import CardCatalog  # noqa: E402
from battle_engine.repository import CardCatalogRepository  # noqa: E402
from card_data import build_tracker_catalog, load_tracker_catalog  # noqa: E402
from runtime.i18n import UI_LOCALES  # noqa: E402
from sync_cards import INDEX, MAPPING_PATH, generate_index  # noqa: E402
from tracker import DeckTracker  # noqa: E402


class TrackerIndexTests(unittest.TestCase):
    def test_full_index_preserves_distinct_short_codes_and_real_costs(self) -> None:
        index = json.loads(INDEX.read_text(encoding="utf-8"))
        catalog = load_tracker_catalog(ROOT)
        codes = catalog.by_deck_code
        self.assertEqual(len(index["cards"]), len(codes))
        self.assertGreaterEqual(len(codes), 2178)
        self.assertEqual(codes["cfTu"], "10131320")
        self.assertEqual(codes["fKNE"], "10131320")
        self.assertNotIn("fknE", codes)
        self.assertEqual(catalog.cards[codes["f-3-"]].name, "信仰天使·迪纳梅斯")
        self.assertEqual(catalog.cards["10134310"].base_cost, 18)
        self.assertEqual(catalog.cards["10001110"].base_cost, 2)
        self.assertEqual(catalog.cards["10131320"].type, "spell")
        self.assertEqual(catalog.cards[codes["55SrU"]].name, "未识别（55SrU）")

    def test_battle_catalog_stays_separate_and_keeps_ocr_aliases(self) -> None:
        battle = CardCatalogRepository.for_project(ROOT).load()
        tracker = load_tracker_catalog(ROOT)
        self.assertTrue(battle.cards.keys() <= tracker.cards.keys())
        self.assertTrue(battle.by_deck_code.items() <= tracker.by_deck_code.items())
        self.assertIn("新的旅途", tracker.cards["10503210"].aliases)
        self.assertIn("服从魔法", tracker.cards["10552310"].aliases)
        self.assertIn("generated", tracker.cards["90051130"].traits)
        self.assertNotIn("fKNE", battle.by_deck_code)

    def test_two_printings_use_one_counter_in_a_complete_deck(self) -> None:
        codes = "cH06 cH1g cH3E cH3O cHFk cHFu cHIs cfQc cfQm cfQw cfR4 cfTk".split() * 3
        codes += ["cfTu", "fKNE", "cfgE", "cfgE"]
        tracker = DeckTracker.from_validated_code("1.3." + ".".join(codes), load_tracker_catalog(ROOT))
        self.assertEqual(tracker.total_remaining, 40)
        self.assertEqual(tracker.initial_counts["10131320"], 2)
        self.assertEqual(len(tracker.initial_counts), 14)

    def test_conflicting_printings_and_duplicate_short_codes_fail(self) -> None:
        row = {"id": "123", "name": "甲", "deck_code_id": "abcD", "type": "spell",
               "base_cost": 1, "aliases": [], "image_id": "1230"}
        for change in ({"id": "124"}, {"deck_code_id": "abcd", "base_cost": 0},
                       {"deck_code_id": "@@@@"}, {"base_cost": True}, {"base_cost": -1}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                build_tracker_catalog({"schema_version": 1, "snapshot": "test",
                                       "cards": [row, {**row, **change}]}, CardCatalog({}))

    def test_install_includes_only_card_metadata_and_loads_without_external_sources(self) -> None:
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for sub in ("catalog", "resource", "battle", "cards", "i18n/ui"):
            (root / "assets" / sub).mkdir(parents=True)
        translations = [f"i18n/ui/{locale}.json" for locale in UI_LOCALES]
        for file in ("battle/card_catalog.json", "cards/index.json", *translations):
            shutil.copyfile(ROOT / "assets" / file, root / "assets" / file)
        (root / "assets/cards/art.png").write_bytes(b"private artwork")
        package = root / "install"
        with (patch.object(install, "working_dir", root), patch.object(install, "install_path", package),
              patch.object(install, "ensure_ocr_model"), patch.object(install, "build_interface", return_value={})):
            install.install_resource()
        for file in translations:
            self.assertEqual((package / file).read_bytes(), (ROOT / "assets" / file).read_bytes())
        self.assertEqual([p.name for p in (package / "cards").iterdir()], ["index.json"])
        self.assertEqual(load_tracker_catalog(package).by_deck_code, load_tracker_catalog(ROOT).by_deck_code)


class TrackerPackTests(unittest.TestCase):
    def setUp(self) -> None:
        self.pack = Path(self.enterContext(tempfile.TemporaryDirectory())) / "记牌器.zip"
        self.enterContext(patch.dict(os.environ))
        os.environ["MAASVWB_TRACKER_PACK"] = str(self.pack)
        os.environ.pop("MAASVWB_TRACKER_PACK_SHA256", None)

    def write_pack(self, index: bytes, name: str = "index.json", duplicate: bool = False) -> None:
        with ZipFile(self.pack, "w", compression=ZIP_DEFLATED) as archive:
            archive.writestr(name, index)
            if duplicate:
                with self.assertWarns(UserWarning):
                    archive.writestr(name, index)
        os.environ["MAASVWB_TRACKER_PACK_SHA256"] = hashlib.sha256(self.pack.read_bytes()).hexdigest()

    def test_desktop_pack_overrides_embedded_names_and_keeps_battle_metadata(self) -> None:
        index = json.loads(INDEX.read_text(encoding="utf-8"))
        next(row for row in index["cards"] if row["id"] == "90051130")["name"] = "资源包卡名"
        self.write_pack(json.dumps(index, ensure_ascii=False).encode())
        card = load_tracker_catalog(ROOT).cards["90051130"]
        self.assertEqual(card.name, "资源包卡名")
        self.assertIn("generated", card.traits)
        self.assertEqual(list(self.pack.parent.iterdir()), [self.pack])

    def test_pack_settings_must_be_complete_and_local(self) -> None:
        with self.assertRaisesRegex(ValueError, "同时提供"):
            load_tracker_catalog(ROOT)
        os.environ["MAASVWB_TRACKER_PACK_SHA256"] = "0" * 64
        del os.environ["MAASVWB_TRACKER_PACK"]
        with self.assertRaisesRegex(ValueError, "同时提供"):
            load_tracker_catalog(ROOT)
        for path in ("relative.zip", r"\\server\share\pack.zip", "//server/share/pack.zip"):
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, "本地绝对路径"):
                os.environ["MAASVWB_TRACKER_PACK"] = path
                load_tracker_catalog(ROOT)

    def test_missing_modified_or_corrupt_pack_never_falls_back(self) -> None:
        os.environ["MAASVWB_TRACKER_PACK_SHA256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "无法读取记牌器资源包"):
            load_tracker_catalog(ROOT)
        self.write_pack(INDEX.read_bytes())
        self.pack.write_bytes(b"broken")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            load_tracker_catalog(ROOT)
        os.environ["MAASVWB_TRACKER_PACK_SHA256"] = hashlib.sha256(b"broken").hexdigest()
        with self.assertRaisesRegex(ValueError, "无法读取记牌器资源包"):
            load_tracker_catalog(ROOT)

    def test_pack_limits_and_index_validation(self) -> None:
        self.write_pack(b"{}", name="cards/index.json")
        with self.assertRaisesRegex(ValueError, "有且仅有"):
            load_tracker_catalog(ROOT)
        self.write_pack(b"{}", duplicate=True)
        with self.assertRaisesRegex(ValueError, "有且仅有"):
            load_tracker_catalog(ROOT)
        self.write_pack(b" " * (4 * 1024 * 1024 + 1))
        with self.assertRaisesRegex(ValueError, "4 MiB"):
            load_tracker_catalog(ROOT)
        self.write_pack(b"not JSON")
        with self.assertRaisesRegex(ValueError, "无法读取记牌器资源包"):
            load_tracker_catalog(ROOT)
        self.write_pack(b"{}")
        with self.assertRaisesRegex(ValueError, "卡牌索引缺少"):
            load_tracker_catalog(ROOT)
        with patch("card_data._MAX_PACK_BYTES", 10), self.assertRaisesRegex(ValueError, "32 MiB"):
            load_tracker_catalog(ROOT)


class CardSyncTests(unittest.TestCase):
    def setUp(self) -> None:
        self.source = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.mapping = self.source / MAPPING_PATH
        self.mapping.parent.mkdir(parents=True)
        self.mapping.write_text(json.dumps({
            "schema_version": 1, "language": "Chs", "record_count": 1,
            "cards": [{"hash_id": "c9hM", "base_card_id": "10001110",
                       "name_keys": ["CN_10001110"], "name": "不屈的剑斗士"}],
        }), encoding="utf-8")
        (self.source / "manifest.json").write_text(json.dumps({
            "snapshot": {"id": "fixture"}, "files": [{"path": MAPPING_PATH, "kind": "card_name_map",
                "record_count": 1, "sha256": hashlib.sha256(self.mapping.read_bytes()).hexdigest()}],
        }), encoding="utf-8")
        self.variants = self.source / "card_variants.csv"
        self.variants.write_text(
            "HashId,BaseCardId,Name,NameKey,FoilType,BaseCost,BaseType,CardResourceId\n"
            "c9hM,10001110,不屈的剑斗士,CN_10001110,1,2,1,100011110\n"
            "c9hM,10001110,不屈的剑斗士,CN_10001110,0,2,1,100011100\n", encoding="utf-8")

    def test_normal_art_and_cost_are_derived_from_verified_rows(self) -> None:
        index = generate_index(self.source, self.variants, CardCatalog({}))
        self.assertEqual(index["snapshot"], "fixture")
        self.assertEqual(index["cards"][0]["image_id"], "100011100")
        self.assertEqual(index["cards"][0]["base_cost"], 2)
        self.assertNotIn(str(self.source), json.dumps(index, ensure_ascii=False))

    def test_wrong_master_or_missing_rows_cannot_create_a_partial_index(self) -> None:
        text = self.variants.read_text(encoding="utf-8")
        for content in (text.replace("10001110,", "10001120,"), text.replace("剑斗士", "剑士"),
                        text.replace(",0,2,1,", ",1,2,1,")):
            self.variants.write_text(content, encoding="utf-8")
            with self.assertRaises(ValueError):
                generate_index(self.source, self.variants, CardCatalog({}))

    def test_manifest_digest_is_checked(self) -> None:
        self.mapping.write_text("{}", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            generate_index(self.source, self.variants, CardCatalog({}))


if __name__ == "__main__":
    unittest.main()
