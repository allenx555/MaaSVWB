"""Optional MaaMCP integration check using a fixture instead of device discovery."""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["WIN_PD_OVERRIDE_LOCAL_APPDATA"] = str(ROOT / ".ai-tools/maa-mcp-data")

from test_game_screens import ReadOnlyController
from runtime.session import bind_tasker
from tools.setup_ocr import valid_model
from maa_mcp import agent_supervisor  # pyright: ignore[reportMissingImports]
from maa_mcp.core import object_registry  # pyright: ignore[reportMissingImports]
from maa_mcp.paths import get_data_dir, get_ocr_dir  # pyright: ignore[reportMissingImports]
from maa_mcp.vision import ocr  # pyright: ignore[reportMissingImports]


def main() -> None:
    assert get_data_dir().resolve().is_relative_to(ROOT / ".ai-tools/maa-mcp-data")
    assert valid_model(get_ocr_dir())
    controller = ReadOnlyController()
    assert controller.post_connection().wait().succeeded
    key = object_registry.register(controller)
    try:
        words = ocr(key)
        assert isinstance(words, list) and words, words
        print(f"OK MaaMCP OCR: {len(words)} results")
    finally:
        object_registry.unregister(key)
    assert controller.inputs == 0

    resource = get_data_dir() / "pipelines/MaaSVWB/resource"
    controller = ReadOnlyController()
    assert controller.post_connection().wait().succeeded
    session = bind_tasker(resource.parent, controller)
    try:
        agent = agent_supervisor.start(str(resource), "offline", session.resource, controller, session.tasker)
        assert agent and agent.client.connected
        print("OK MaaMCP connected to the project Agent")
    finally:
        agent_supervisor.stop("offline")
    assert controller.inputs == 0


if __name__ == "__main__":
    main()
