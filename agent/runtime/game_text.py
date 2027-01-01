"""Game recognition never falls back to another language or to UI strings."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import json
from pathlib import Path
import re

from .i18n import game_folder
from .languages import TUTORIAL_TAB_IDS, read_strings


@dataclass(frozen=True)
class Recognition:
    patterns: dict[str, re.Pattern[str]]
    labels: dict[str, set[str]]
    tutorial_tabs: dict[str, dict[str, str]]
    ocr_aliases: dict[str, str]


def load_ocr_aliases(folder: Path) -> dict[str, str]:
    """Optional pack data only. Keep the OCR engine's output and matching unchanged."""
    path = folder / "ocr_aliases.json"
    if not path.is_file():
        return {}
    aliases = read_strings(path)
    if any(not source.strip() or target in aliases for source, target in aliases.items()):
        raise ValueError(f"Empty or chained OCR alias in {path}")
    return aliases


@lru_cache(maxsize=4)
def recognition(folder: Path) -> Recognition:
    data = json.loads((folder / "recognition.json").read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError(f"Invalid recognition resource in {folder}")
    patterns, labels, tabs = data.get("patterns"), data.get("labels"), data.get("tutorial_tabs")
    if (not isinstance(patterns, dict) or not patterns or not isinstance(labels, dict) or not labels
            or any(not isinstance(v, str) or not v.strip() for v in patterns.values())):
        raise ValueError(f"Invalid recognition patterns in {folder}")
    if any(not isinstance(v, list) or not v or any(not isinstance(s, str) or not s for s in v)
           for v in labels.values()):
        raise ValueError(f"Invalid recognition labels in {folder}")
    if not isinstance(tabs, dict) or set(tabs) != set(TUTORIAL_TAB_IDS):
        raise ValueError(f"Invalid tutorial tab IDs in {folder}")
    for tab in tabs.values():
        if not isinstance(tab, dict) or any(not isinstance(tab.get(k), str) or not tab[k].strip()
                                            for k in ("display_name", "pattern")):
            raise ValueError(f"Invalid tutorial tab in {folder}")
        re.compile(tab["pattern"])
    return Recognition({k: re.compile(v) for k, v in patterns.items()}, {k: set(v) for k, v in labels.items()},
                       tabs, load_ocr_aliases(folder))


def tutorial_tabs(root: Path | None = None) -> dict[str, dict[str, str]]:
    return recognition(game_folder(root)).tutorial_tabs


def game_pattern(key: str) -> re.Pattern[str]:
    return recognition(game_folder()).patterns[key]


def game_labels(key: str) -> set[str]:
    return recognition(game_folder()).labels[key]


@lru_cache(maxsize=4)
def _solutions(path: Path, modified: int) -> dict[str, dict[str, str]]:
    # Long-lived offline tools can see edits without re-reading every solution for each step.
    return json.loads(path.read_text(encoding="utf-8"))


def solution_text(root: Path, solution_id: str) -> dict[str, str]:
    path = game_folder(root) / "solutions.json"
    strings = _solutions(path, path.stat().st_mtime_ns).get(solution_id)
    if not isinstance(strings, dict):
        raise ValueError(f"Missing game strings for {solution_id}")
    return strings
