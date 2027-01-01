"""Stage a sandbox copy for upstream MaaMCP, separate for each checkout."""
from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from runtime.languages import DEFAULT
from tools.setup_ocr import OCR_SHA256, valid_model

from . import ROOT


def stage(root: Path, sandbox: Path) -> Path:
    sandbox = sandbox.resolve()
    target = sandbox / "MaaSVWB"
    source = root / "assets" / "resource"
    resource = target / "resource"
    for directory in (target, resource, *(resource / n for n in ("pipeline", "image", "model"))):
        if directory.resolve() != directory:
            raise ValueError(f"Unsafe staging directory: {directory}")
    interface = json.loads((root / "assets" / "interface.json").read_text(encoding="utf-8"))
    agent = root / "agent" / "main.py"
    if not agent.is_file():
        raise FileNotFoundError(agent)
    interface["agent"] = {"child_exec": sys.executable, "child_args": [str(agent)]}
    sandbox.mkdir(parents=True, exist_ok=True)
    # Build the entire generated project on the same volume before touching the live copy.
    with TemporaryDirectory(dir=sandbox, prefix=".maasvwb-") as directory:
        staging = Path(directory)
        candidate = staging / target.name
        fresh = candidate / "resource"
        fresh.mkdir(parents=True)
        for name in ("image", "model", "pipeline"):
            if name == "pipeline" or (source / name).is_dir():
                shutil.copytree(source / name, fresh / name)
        # Upstream MaaMCP opens a single resource directory. Flatten the two bundles
        # in the sandbox only, keeping the original node definitions separate.
        localized = root / "assets" / "i18n" / "game" / DEFAULT / "pipeline"
        if interface.get("resource"):
            shutil.copytree(localized, fresh / "pipeline" / DEFAULT)
            interface["resource"][0]["path"] = ["./resource"]
        if interface.get("languages"):
            shutil.copytree(root / "assets/i18n/ui", candidate / "i18n/ui")
        shutil.copy2(source / "default_pipeline.json", fresh)
        (candidate / "interface.json").write_text(
            json.dumps(interface, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        # Keep the backup outside automatic cleanup until replacement succeeds.
        backup = staging.with_name(staging.name + "-previous")
        had_target = target.exists()
        if had_target:
            target.rename(backup)
        try:
            candidate.rename(target)
        except OSError:
            if had_target:
                backup.rename(target)
            raise
        if had_target:
            backup.rename(staging / "previous")
    return resource


def sync() -> Path:
    base = ROOT / ".ai-tools" / "maa-mcp-data"
    os.environ["WIN_PD_OVERRIDE_LOCAL_APPDATA"] = str(base)
    from maa_mcp.paths import get_data_dir, get_ocr_dir  # pyright: ignore[reportMissingImports]

    target = get_ocr_dir()
    sandbox = get_data_dir() / "pipelines"
    for path in (target, sandbox, *(target / name for name in OCR_SHA256)):
        if not path.resolve().is_relative_to(base):
            raise ValueError(f"Unexpected MaaMCP data path: {path}")
    source = ROOT / "assets/resource/model/ocr"
    if not valid_model(source):
        raise ValueError("Run tools/setup_ocr.py first")
    if not valid_model(target):
        target.mkdir(parents=True, exist_ok=True)
        for name in OCR_SHA256:
            shutil.copy2(source / name, target / name)
    print(f"ocr_path: {target}")
    return stage(ROOT, sandbox)


if __name__ == "__main__":
    resource = sync()
    print(f"resource_path: {resource}\npipeline_path: {resource / 'pipeline'}")
