from __future__ import annotations

import hashlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import install  # noqa: E402
from build_card_resources import build_pack, main, manifest_for_pack  # noqa: E402


class CardResourceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.index = self.root / "assets/cards/index.json"
        self.index.parent.mkdir(parents=True)
        rows = [
            dict(id=str(n), deck_code_id=f"ab{n:02}", name=f"卡{n}", type="spell",
                 aliases=[], base_cost=1, image_id=image_id)
            for n, image_id in enumerate(["123", "123", "456", "789", "12", "999"], 1)
        ]
        self.index.write_text(json.dumps(dict(schema_version=1, snapshot="snapshot", cards=rows)), "utf-8")
        self.art = self.root / "png"
        (self.art / "wizard2").mkdir(parents=True)
        image = Image.new("RGB", (120, 120), "red")
        image.paste("blue", (0, 25, 120, 95))
        for name in ("123_123.png", "456.png", "wizard2/789_789.png", "wizard2/12.png", "000.png"):
            image.save(self.art / name)
        self.output = self.root / "resources"
        self.pack = self.output / "cards.zip"
        self.manifest = self.output / "version.json"

    def build(self, version: int = 2026122801, art_version: str = "11.9.0") -> tuple[dict, int]:
        return build_pack(self.index, self.art, art_version, version, self.output)

    def test_cli_accepts_independent_index_and_reports_unique_missing_ids(self) -> None:
        args = ["build_card_resources.py", "--index", str(self.index), "--art-dir", str(self.art),
                "--art-version", "11.9.0", "--version", "2026122801", "--output-dir", str(self.output)]
        with patch.object(sys, "argv", args), patch.object(sys, "stdout", io.StringIO()) as output:
            main()
        self.assertIn("已打包 4 张，缺失 1 个图片 ID", output.getvalue())
        self.assertEqual(json.loads(self.manifest.read_bytes())["snapshot"], "snapshot")

    def test_svwb_data_export_resolves_shared_art_without_changing_index(self) -> None:
        data = json.loads(self.index.read_bytes())
        variants = self.root / "decoded/card_variants.csv"
        master = variants.parent / "tables/CardResourceMaster.json"
        master.parent.mkdir(parents=True)
        # 123 has its own PNG which must win. 999 reuses 456 without duplicating its thumbnail.
        master.write_text(json.dumps([[n, n, 456] for n in (123, 456, 789, 12, 999)]), "utf-8")
        args = ["build_card_resources.py", "--svwb-data", str(self.root), "--variants", str(variants),
                "--art-dir", str(self.art), "--art-version", "11.11.0", "--version", "2",
                "--output-dir", str(self.output)]
        with (patch.object(sys, "argv", args), patch.object(sys, "stdout", io.StringIO()) as output,
              patch("build_card_resources.generate_index", return_value=data) as generate):
            main()
        self.assertEqual(generate.call_args.args[:2], (self.root, variants))
        self.assertIn("已打包 4 张，缺失 0 个图片 ID", output.getvalue())
        with ZipFile(self.pack) as archive:
            self.assertEqual(json.loads(archive.read("index.json")), data)
            self.assertEqual(json.loads(archive.read("art-map.json")), {"999": "456"})
            self.assertNotIn("art/999.webp", archive.namelist())
        self.assertEqual(manifest_for_pack(self.pack), json.loads(self.manifest.read_bytes()))
        master.write_text("[[999,999,456]]", "utf-8")
        with self.assertRaisesRegex(ValueError, "未覆盖当前索引"):
            build_pack(self.index, self.art, "11.11.0", 3, self.output, resource_master=master)

    def test_deterministic_zip_preserves_index_crops_once_per_id_and_skips_missing(self) -> None:
        metadata, missing = self.build()
        self.assertEqual(missing, 1)
        raw = self.pack.read_bytes()
        resource = dict(schema_version=1, snapshot="snapshot", version=2026122801,
                        art_version="11.9.0", image_count=4)
        self.assertEqual(metadata, dict(
            resource, bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest(),
            url="https://raw.githubusercontent.com/allenx555/MaaSVWB/refs/tags/cards-2026122801/cards.zip",
        ))
        self.assertEqual(json.loads(self.manifest.read_bytes()), metadata)
        self.assertEqual(manifest_for_pack(self.pack), metadata)
        with ZipFile(self.pack) as archive:
            self.assertCountEqual(archive.namelist(), ["index.json", "resource.json", "art/123.webp",
                                                      "art/456.webp", "art/789.webp", "art/12.webp"])
            self.assertEqual(archive.read("index.json"), self.index.read_bytes())
            self.assertEqual(json.loads(archive.read("resource.json")), resource)
            with Image.open(io.BytesIO(archive.read("art/123.webp"))) as image:
                self.assertEqual((image.format, image.size), ("WEBP", (120, 65)))
                self.assertGreater(min(image.getchannel("B").tobytes()), 230)
        (self.art / "456.png").touch()
        self.assertEqual(self.build(), (metadata, missing))
        self.assertEqual(self.pack.read_bytes(), raw)

    def test_invalid_versions_empty_set_or_invalid_image_id_are_rejected(self) -> None:
        for version in (0, -1, True, 2**63):
            with self.subTest(version=version), self.assertRaises(ValueError):
                self.build(version)
        for art_version in (" ", "a" * 129, "v1\n"):
            with self.subTest(art_version=art_version), self.assertRaises(ValueError):
                self.build(art_version=art_version)
        with self.assertRaisesRegex(ValueError, "卡图数量"):
            build_pack(self.index, self.index.parent, "11.9.0", 1, self.output)
        data = json.loads(self.index.read_bytes())
        for unsafe in ("../123", "１２３", "9" * 17, None):
            data["cards"][0]["image_id"] = unsafe
            self.index.write_text(json.dumps(data), "utf-8")
            with self.subTest(image_id=unsafe), self.assertRaisesRegex(ValueError, "image_id"):
                self.build()
        self.assertFalse(self.pack.exists())

    def test_corrupt_png_does_not_replace_previous_pack(self) -> None:
        self.build()
        previous = self.pack.read_bytes(), self.manifest.read_bytes()
        (self.art / "456.png").write_bytes(b"broken")
        with self.assertRaises(OSError):
            self.build(version=2026122802)
        self.assertEqual(previous, (self.pack.read_bytes(), self.manifest.read_bytes()))

    def test_pack_validation_rejects_unexpected_entries_wrong_counts_and_bad_webp(self) -> None:
        self.build()
        with ZipFile(self.pack) as archive:
            entries = {name: archive.read(name) for name in archive.namelist()}
        wrong_count = dict(json.loads(entries["resource.json"]), image_count=100)
        duplicate_key = entries["resource.json"].replace(b"{", b'{"schema_version": 1,', 1)
        for name, value in (("../unwanted", b""), ("art/42.webp", b""), ("art/456.webp", b"broken"),
                            ("art-map.json", b'{"999":"321"}'), ("art-map.json", b'{"123":"456"}'),
                            ("art-map.json", b'{"not-in-index":"456"}'),
                            ("resource.json", duplicate_key),
                            ("resource.json", json.dumps(wrong_count).encode())):
            with ZipFile(self.pack, "w") as invalid:
                for path, data in {**entries, name: value}.items():
                    invalid.writestr(path, data)
            with self.subTest(name=name), self.assertRaises((ValueError, OSError)):
                manifest_for_pack(self.pack)
        self.pack.write_bytes(b"not a zip")
        with self.assertRaises(ValueError):
            manifest_for_pack(self.pack)

    def test_install_uses_only_explicit_matching_pack_and_removes_stale_copy(self) -> None:
        self.build()
        package = self.root / "install"
        cards = package / "cards"
        (self.index.parent / "cards.zip").write_bytes(b"unrequested pack")
        (self.index.parent / "123.png").write_bytes(b"unrequested artwork")
        with (patch.object(install, "working_dir", self.root), patch.object(install, "install_path", package),
              patch.dict(os.environ, MAASVWB_CARD_PACK=str(self.pack))):
            install.install_cards()
            self.assertEqual((cards / "cards.zip").read_bytes(), self.pack.read_bytes())
            del os.environ["MAASVWB_CARD_PACK"]
            install.install_cards()
            self.assertEqual([p.name for p in cards.iterdir()], ["index.json"])
            os.environ["MAASVWB_CARD_PACK"] = str(self.pack)
            self.index.write_bytes(self.index.read_bytes() + b"\n")
            with self.assertRaisesRegex(ValueError, "index.json"):
                install.install_cards()
            self.assertFalse((cards / "cards.zip").exists())


if __name__ == "__main__":
    unittest.main()
