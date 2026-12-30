"""Local development tools. Neither the Agent nor the release depends on MCP."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUNS = ROOT / "artifacts" / "maasvwb-mcp"

# The Agent exposes top-level modules (runtime, routine, solution_engine).
sys.path.insert(0, str(ROOT / "agent"))
