"""MCP authoring tests using private copies of the project resources."""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.maasvwb_mcp import content
from tools.maasvwb_mcp.sync import stage
from runtime.paths import load_layout
from solution_engine.repository import SolutionRepository


def write_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


class UpstreamSyncTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.sandbox = self.root / "pipelines"
        self.sandbox.mkdir()
        self.source = self.root / "assets/resource"
        (self.root / "agent").mkdir()
        (self.root / "agent/main.py").touch()
        self.files = ("pipeline/nested/old.json", "model/ocr/old.onnx", "image/old.png")
        for name in self.files:
            path = self.source / name
            path.parent.mkdir(parents=True)
            path.write_bytes(b"{}")
        write_json(self.source / "default_pipeline.json", {})
        write_json(self.root / "assets/interface.json", {})
        self.copy = stage(self.root, self.sandbox)

    def test_sync_mirrors_nested_resources_and_preserves_other_projects(self):
        other = self.sandbox / "other.json"
        other.write_bytes(b"other")
        for name in self.files:
            (self.source / name).rename(self.source / name.replace("old", "new"))
        self.assertEqual(stage(self.root, self.sandbox), self.copy)
        for name in self.files:
            self.assertFalse((self.copy / name).exists())
            self.assertTrue((self.copy / name.replace("old", "new")).is_file())
        self.assertEqual(other.read_bytes(), b"other")
        interface = json.loads((self.copy.parent / "interface.json").read_text(encoding="utf-8"))
        self.assertEqual(interface["agent"]["child_args"], [str(self.root / "agent/main.py")])

    def test_failed_copy_leaves_previous_resources_intact(self):
        (self.source / "image/old.png").write_bytes(b"replacement")
        with patch("shutil.copy2", side_effect=OSError("failed copy")), self.assertRaises(OSError):
            stage(self.root, self.sandbox)
        self.assertEqual((self.copy / "image/old.png").read_bytes(), b"{}")
        self.assertEqual(list(self.sandbox.iterdir()), [self.copy.parent])

    def test_failed_publish_restores_previous_resources(self):
        rename = Path.rename

        def fail_publish(path, dest):
            if path.name == "MaaSVWB" and dest == self.copy.parent:
                raise PermissionError("busy")
            return rename(path, dest)

        with patch.object(Path, "rename", fail_publish), self.assertRaises(PermissionError):
            stage(self.root, self.sandbox)
        self.assertTrue((self.copy / self.files[0]).is_file())
        self.assertEqual(list(self.sandbox.iterdir()), [self.copy.parent])


class ContentTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / "project"
        self.resource = self.root / "assets" / "resource"
        self.solutions = self.resource / "solutions"
        self.solutions.mkdir(parents=True)
        shutil.copytree(ROOT / "assets/catalog", self.root / "assets/catalog")
        shutil.copytree(ROOT / "assets/resource/layouts", self.resource / "layouts")
        self.puzzle = content.get_solution("puzzle_001")
        write_json(self.solutions / "puzzle_001.json", self.puzzle)
        self.enterContext(patch.dict(os.environ, MAASVWB_ROOT=str(self.root)))
        self.enterContext(patch.object(content, "ROOT", self.root))
        self.enterContext(patch.object(content, "SOLUTIONS", SolutionRepository.for_project(self.root)))

    def test_new_catalog_entry_validates_without_restarting(self):
        content.validated("puzzle_001")
        path = self.root / "assets/catalog/puzzle_catalog.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        original = next(item for item in data["items"] if item["id"] == "puzzle_001")
        data["items"].append(dict(original, id="new_puzzle", name="New puzzle"))
        write_json(path, data)
        self.puzzle.update(id="new_puzzle", name="New puzzle")
        self.puzzle["navigation"].update(display_name="New puzzle", name_pattern="New puzzle")
        write_json(self.solutions / "new_puzzle.json", self.puzzle)
        self.assertTrue(content.catalog("puzzle")["new_puzzle"]["has_solution"])
        self.assertEqual(content.validated("new_puzzle").id, "new_puzzle")

    def test_layout_reloads_between_requests_and_keeps_the_running_copy(self):
        previous = load_layout(self.root)
        path = self.resource / "layouts/default.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["fixed"]["play_area"] = [660, 445]
        data["regions"]["new_area"] = [10, 10, 50, 50]
        write_json(path, data)
        self.assertEqual(load_layout(self.root).fixed_point("play_area"), (660, 445))
        self.assertNotIn("new_area", previous.regions)
        content.validate_manual({"action": "play_card", "hand_count": 1, "hand_index": 1,
                                 "change_roi": "new_area"}, "puzzle")
