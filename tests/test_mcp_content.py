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
from runtime.paths import load_layout
from solution_engine.repository import SolutionRepository


def write_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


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
