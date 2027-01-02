from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile, ZipInfo


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "tools"))

from archive_release import UPDATE_LAYOUT, archive_release, release_files, validate_archive, write_report  # noqa: E402
import setup_ocr  # noqa: E402


class ArchiveReleaseTests(unittest.TestCase):
    def test_staging_checks_resource_scope_before_copying(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "assets/resource"
            (source / "model").mkdir(parents=True)
            (source / "model/.gitignore").touch()
            model = source / "model/ocr/keys.txt"
            model.parent.mkdir()
            model.touch()
            self.assertEqual(release_files(source, prefix="resource"), [(model, "resource/model/ocr/keys.txt")])
            (source / "model/backup.bak").touch()
            with self.assertRaisesRegex(ValueError, "resource/model/backup.bak"):
                release_files(source, prefix="resource")

    def test_language_pack_files_can_be_staged_without_unrelated_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("i18n/ui/ja.json", "i18n/game/zh-Hans/ocr_aliases.json",
                         "i18n/game/zh-Hant/ocr_aliases.json", "i18n/game/zh-Hans/pipeline/tutorial.json"):
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("{}", encoding="utf-8")
                self.assertIn((path, name), release_files(root))
            (root / "i18n/game/zh-Hans/debug.json").touch()
            with self.assertRaisesRegex(ValueError, "debug.json"):
                release_files(root)

    def test_final_archive_survives_transport_and_keeps_package_layout(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "install"
            for name in (*UPDATE_LAYOUT["PackageRequired"], "resource/pipeline/test.json", "catalog/release_history.json"):
                path = source / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"release-content")
            output = root / "dist" / "release.zip"
            archive_release(source, output)
            with patch.dict("os.environ", GITHUB_STEP_SUMMARY=str(root / "summary.md")):
                write_report(output, output.stat().st_size + 2**20)
            report = json.loads(output.with_suffix(".manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(sum(report["groups"].values()), output.stat().st_size)
            self.assertEqual(len(report["files"]), len(UPDATE_LAYOUT["PackageRequired"]) + 2)
            self.assertIn("-1.00 MiB", (root / "summary.md").read_text(encoding="utf-8"))
            transported = root / "downloaded.zip"
            shutil.copyfile(output, transported)
            validate_archive(transported)
            with ZipFile(transported) as archive:
                self.assertEqual(archive.read("runtime/MaaSVWB.Runner.exe"), b"release-content")
                self.assertEqual(archive.read("resource/pipeline/test.json"), b"release-content")
                self.assertEqual(archive.read("catalog/release_history.json"), b"release-content")
                self.assertFalse(any(name.startswith("install/") for name in archive.namelist()))

    def test_unexpected_files_rejected_before_archive_and_after_transport(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source, output = root / "install", root / "dist.zip"
            for name in UPDATE_LAYOUT["PackageRequired"]:
                (source / name).parent.mkdir(parents=True, exist_ok=True)
                (source / name).write_bytes(b"content")
            for name in ("config/accounts.json", "resource/model/dummy.bak", "resource/image/battle/screenshot.png",
                         "battle/history.sqlite", "runtime/_runner/log.txt", "cards/art/debug.webp", "desktop.pdb",
                         "catalog/other.json"):
                with self.subTest(name=name):
                    extra = source / name
                    extra.parent.mkdir(parents=True, exist_ok=True)
                    extra.touch()
                    with self.assertRaisesRegex(ValueError, name):
                        archive_release(source, output)
                    self.assertFalse(output.exists())
                    extra.unlink()
            archive_release(source, output)
            with ZipFile(output, "a") as archive:
                archive.writestr("resource/model/dummy.bak", b"unexpected")
            with self.assertRaisesRegex(ValueError, "dummy.bak"):
                validate_archive(output)

    def test_update_zip_preserves_the_v0280_boundary(self):
        self.assertCountEqual(UPDATE_LAYOUT["ManagedFolders"],
                              ["runtime", "resource", "catalog", "battle", "cards", "licenses", "i18n"])
        self.assertCountEqual(UPDATE_LAYOUT["ManagedFiles"],
                              ["MaaSVWB.exe", "interface.json", "icon.png", "control.ps1", "README.md", "LICENSE"])
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "candidate.zip"
            required = "i18n/game/zh-Hans/pipeline/battle.json"
            for extra, reason in [("history/notes.json", "outside"), ("resource/", "directory"),
                                  ("cards/INDEX.json", "Duplicate"), ("catalog/release_history.json", "link"),
                                  ("", required), (None, required)]:
                with self.subTest(extra=extra):
                    with ZipFile(path, "w") as archive:
                        for name in UPDATE_LAYOUT["PackageRequired"]:
                            if name != required or extra:
                                archive.writestr(name, b"valid")
                        if extra:
                            entry = ZipInfo(extra)
                            if reason == "link":
                                entry.external_attr = 0x400
                            archive.writestr(entry, b"x")
                        elif extra == "":
                            archive.writestr(required, b"")
                    with self.assertRaisesRegex(ValueError, reason):
                        validate_archive(path)

    def test_bad_ocr_download_does_not_overwrite_an_existing_model(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            target = root / "assets/resource/model/ocr"
            target.mkdir(parents=True)
            (target / "det.onnx").write_bytes(b"old")
            pins = {name: hashlib.sha256(name.encode()).hexdigest() for name in ("det.onnx", "keys.txt")}

            def download(_url, path):
                with ZipFile(path, "w") as archive:
                    archive.writestr("det.onnx", b"det.onnx")
                    archive.writestr("keys.txt", b"wrong")

            with patch.object(setup_ocr, "OCR_SHA256", pins), patch("urllib.request.urlretrieve", download):
                with self.assertRaisesRegex(RuntimeError, "keys.txt"):
                    setup_ocr.ensure_ocr_model(root)
            self.assertEqual((target / "det.onnx").read_bytes(), b"old")

    def test_missing_runner_fails_before_packaging(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "install").mkdir()
            with self.assertRaisesRegex(ValueError, "Missing release executable"):
                archive_release(root / "install", root / "release.zip")


if __name__ == "__main__":
    unittest.main()
