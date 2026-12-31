"""Device-free runtime check shared by the CLI Runner and Agent executable."""
from __future__ import annotations

import json
from io import BytesIO
from pathlib import Path

from maa.resource import Resource
from PIL import Image

from actions.registry import instances
from daily.observation import Reader
from daily.tasks import HANDLERS
from routine import Platform
from routine.config import Catalog
from battle_engine.repository import BattleProfileRepository, CardCatalogRepository
from solution_engine.layout import BoardLayout
from solution_engine.repository import SolutionRepository
from .backend import MaaBackend
from .events import emit_event
from .paths import find_resource_root


def check_runtime(project_root: Path, role: str) -> dict:
    root = project_root.resolve()
    # Exercise the packaged PNG decoder and encoder used for ADB and diagnostics.
    with BytesIO() as stream:
        Image.new("RGB", (1, 1), (1, 2, 3)).save(stream, format="PNG")
        with Image.open(stream) as image:
            if image.convert("RGB").getpixel((0, 0)) != (1, 2, 3):
                raise RuntimeError("PNG round trip failed")
    resource_root = find_resource_root(root)
    for name in ("det.onnx", "rec.onnx", "keys.txt"):
        path = resource_root / "model" / "ocr" / name
        if not path.is_file() or path.stat().st_size == 0:
            raise RuntimeError(f"OCR model is missing or empty: {path}")
    BoardLayout.load(resource_root / "layouts" / "default.json")
    BoardLayout.load(resource_root / "layouts" / "liquefy.json")
    catalog = CardCatalogRepository.for_project(root).load()
    profiles = BattleProfileRepository.for_project(root, catalog)
    profile_files = sorted(profiles.root.glob("*.json"))
    if not profile_files:
        raise RuntimeError("No battle profiles were packaged")
    for path in profile_files:
        profiles.load(path.stem)
    solutions = SolutionRepository.for_project(root)
    solution_files = sorted(solutions.root.glob("*.json"))
    if not solution_files:
        raise RuntimeError("No solutions were packaged")
    for path in solution_files:
        solution = solutions.load(path.stem)
        for step in solution.steps:
            if step["action"] == "replay_mumu_script":
                name = step.get("script_name", "")
                try:
                    MaaBackend.load_mumu_recording(name, root)
                except (OSError, ValueError) as exc:
                    raise RuntimeError(f"Invalid recording {name!r} in {solution.id}: {exc}") from exc
    interface_path = root / "interface.json"
    if not interface_path.is_file():
        interface_path = root / "assets" / "interface.json"
    interface = json.loads(interface_path.read_text(encoding="utf-8"))
    if not interface.get("task"):
        raise RuntimeError("Project Interface contains no tasks")
    catalog_root = root / "catalog" if (root / "catalog").is_dir() else root / "assets" / "catalog"
    for category in ("puzzle", "tutorial"):
        data = json.loads((catalog_root / f"{category}_catalog.json").read_text(encoding="utf-8"))
        if not data.get("items"):
            raise RuntimeError(f"Empty catalog: {category}")

    Catalog(root, set(HANDLERS))
    Reader(resource_root / "layouts" / "daily.json")
    Reader(resource_root / "layouts" / "daily.json", platform=Platform.WINDOWS)
    actions = instances()
    if role == "runner":
        resource = Resource()
        if not resource.post_bundle(str(resource_root)).wait().succeeded:
            raise RuntimeError("MaaFramework could not load the resource bundle")
        for name, action in actions.items():
            if not resource.register_custom_action(name, action):
                raise RuntimeError(f"Could not register resource action: {name}")
    elif role == "agent":
        # Importing AgentServer switches maa.Library into Agent mode. It must
        # not be imported by the Runner or used to create a local Resource.
        from maa.library import Library
        from maa.agent.agent_server import AgentServer
        # Loading the native server validates packaging without creating its
        # ZeroMQ singleton or opening a socket. Registration belongs to startup.
        if Library.agent_server() is None:
            raise RuntimeError("Could not load MaaAgentServer")
    else:
        raise ValueError(f"Unknown runtime role: {role}")
    result = {"state": "succeeded", "role": role, "project_root": str(root),
              "profiles": len(profile_files), "solutions": len(solution_files),
              "cards": len(catalog.cards), "actions": sorted(actions),
              "native_check": "resource_registration" if role == "runner" else "agent_library_load"}
    emit_event("self_check", "Runtime self-check passed (no device operations)", **result)
    return result
