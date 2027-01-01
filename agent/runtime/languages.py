"""Discover installed language packs without importing the game runtime or Maa."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sys

DEFAULT = "zh-Hans"
TUTORIAL_TAB_IDS = ("rotation", "unlimited", "basic")
# One canonical file name per locale. Never turn a CLI or settings value into a path.
LOCALE = re.compile(r"[a-z]{2,3}(?:-[A-Z][a-z]{3})?(?:-(?:[A-Z]{2}|[0-9]{3}))?")
_UI_METADATA = {"locale.name", "locale.maa"}


def language_root(project: Path | None = None) -> Path:
    if project is None:
        if configured := os.environ.get("MAASVWB_ROOT"):
            project = Path(configured)
        elif getattr(sys, "frozen", False):
            project = Path(sys.executable).resolve().parent.parent
        else:
            project = Path(__file__).resolve().parents[2]
    assets = project / "assets"
    return (assets if (assets / "i18n").is_dir() else project) / "i18n"


def read_strings(path: Path) -> dict[str, str]:
    def unique(pairs):
        data = dict(pairs)
        if len(data) != len(pairs):
            raise ValueError(f"Duplicate translation in {path}")
        return data

    data = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)
    if not isinstance(data, dict) or any(not isinstance(v, str) or not v.strip() for v in data.values()):
        raise ValueError(f"Invalid language resource: {path}")
    return data


def ui_packs(root: Path, *, strict: bool = False) -> dict[str, dict[str, str]]:
    """Metadata-only files reserve a locale without advertising a translation."""
    packs = {}
    for path in sorted((root / "ui").glob("*.json")):
        if not LOCALE.fullmatch(path.stem):
            continue
        try:
            strings = read_strings(path)
        except (OSError, ValueError):
            if strict:
                raise
            continue
        if strings.keys() - _UI_METADATA:
            packs[path.stem] = strings
    return packs


def interface_languages(root: Path) -> dict[str, str]:
    packs = ui_packs(root, strict=True)
    if DEFAULT not in packs:
        raise ValueError(f"Missing default UI language: {DEFAULT}")
    result = {}
    for locale in sorted(packs, key=lambda tag: (tag != DEFAULT, tag)):
        code = packs[locale].get("locale.maa", locale.lower().replace("-", "_"))
        if not re.fullmatch(r"[a-z]{2,3}(?:_[a-z0-9]{2,4})*", code) or code in result:
            raise ValueError(f"Invalid or duplicate Maa language code: {code}")
        result[code] = f"./i18n/ui/{locale}.json"
    return result


def game_packs(root: Path) -> dict[str, Path]:
    """Incomplete or reserved game packs cannot authorize input."""
    result = {}
    for path in sorted((root / "game").glob("*/pack.json")):
        folder = path.parent
        if not LOCALE.fullmatch(folder.name):
            continue
        try:
            descriptor = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        if not isinstance(descriptor, dict) or descriptor.get("enabled") is not True:
            continue
        files = descriptor.get("pipelines")
        if (isinstance(files, list) and files and all(isinstance(name, str) for name in files)
                and set(files) == {p.name for p in (folder / "pipeline").glob("*.json") if p.is_file()}
                and (folder / "solutions.json").is_file() and (folder / "recognition.json").is_file()):
            result[folder.name] = folder
    return result


def system_locale(tag: str, locales: tuple[str, ...]) -> str:
    tag = tag.replace("_", "-")
    language, _, region = tag.partition("-")
    if language == "zh" and region in ("TW", "HK", "MO"):
        return next((key for key in (f"zh-{region}", "zh-Hant") if key in locales), DEFAULT)
    while tag:
        if tag in locales:
            return tag
        tag = tag.rpartition("-")[0]
    return DEFAULT
