"""Generate a worktree-local Codex configuration. Never edit the user's profile."""
from __future__ import annotations

import json
import tomllib
from pathlib import Path

from . import ROOT


def configuration(root: Path) -> str:
    lines = []
    for name, env, module in (("MaaSVWB", "maasvwb-mcp", "tools.maasvwb_mcp"),
                              ("MaaMCP", "maa-mcp", "maa_mcp")):
        python = root / ".ai-tools" / env / "Scripts" / "python.exe"
        if not python.is_file():
            raise FileNotFoundError(python)
        lines.extend([f"[mcp_servers.{name}]", f"command = {json.dumps(str(python))}",
                      f"cwd = {json.dumps(str(root))}", f'args = ["-X", "utf8", "-m", "{module}"]',
                      "startup_timeout_sec = 45"])
        if name == "MaaMCP":
            # Raw input and Pipeline execution do not participate in Runner's lock.
            allowed = ["get_pipeline_protocol", "load_pipeline", "find_adb_device_list",
                       "connect_adb_device", "ocr", "screencap"]
            data_root = root / ".ai-tools" / "maa-mcp-data"
            lines.append(f"env = {{ WIN_PD_OVERRIDE_LOCAL_APPDATA = {json.dumps(str(data_root))} }}")
            lines.append(f"enabled_tools = {json.dumps(allowed)}")
        lines.append("")
    return "\n".join(lines)


def configure(root: Path) -> None:
    path = root / ".codex" / "config.toml"
    content = configuration(root)
    tomllib.loads(content)
    if path.exists():
        if path.read_text(encoding="utf-8") != content:
            print("Existing configuration preserved. Merge these entries manually if needed:\n" + content)
            raise SystemExit(1)
    else:
        path.parent.mkdir(exist_ok=True)
        with path.open("x", encoding="utf-8", newline="\n") as file:
            file.write(content)
    print(f"MCP config: {path}")


if __name__ == "__main__":
    configure(ROOT)
