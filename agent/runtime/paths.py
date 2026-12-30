"""Project files live beside the installed runtime, outside PyInstaller's bundle."""
from __future__ import annotations

import os
from pathlib import Path
import sys

from solution_engine.layout import BoardLayout


def resolve_project_root() -> Path:
    configured = os.environ.get("MAASVWB_ROOT")
    if configured:
        return Path(configured).resolve()
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent.parent
    return Path(__file__).resolve().parents[2]


def find_resource_root(project_root: Path | None = None) -> Path:
    root = project_root or resolve_project_root()
    for candidate in (root / "assets" / "resource", root / "resource"):
        if candidate.is_dir():
            return candidate
    raise RuntimeError("找不到 MaaSVWB resource 目录")


def load_layout(project_root: Path) -> BoardLayout:
    # Each caller owns a snapshot. A long-lived MCP host must see edits between requests.
    return BoardLayout.load(find_resource_root(project_root) / "layouts" / "default.json")
