"""Stage a sandbox copy for upstream MaaMCP, separate for each checkout."""
from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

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
    resource.mkdir(parents=True, exist_ok=True)
    for name in ("image", "model", "pipeline"):
        if (source / name).is_dir():
            shutil.copytree(source / name, resource / name, dirs_exist_ok=True)
    for old in (resource / "pipeline").glob("*.json"):
        if not (source / "pipeline" / old.name).exists():
            old.unlink()
    shutil.copy2(source / "default_pipeline.json", resource)
    interface = json.loads((root / "assets" / "interface.json").read_text(encoding="utf-8"))
    agent = root / "agent" / "main.py"
    if not agent.is_file():
        raise FileNotFoundError(agent)
    interface["agent"] = {"child_exec": sys.executable, "child_args": [str(agent)]}
    (target / "interface.json").write_text(json.dumps(interface, ensure_ascii=False, indent=2), encoding="utf-8")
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
