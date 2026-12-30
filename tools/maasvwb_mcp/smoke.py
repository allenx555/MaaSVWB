"""Run both stdio transports without discovery, GUI access, screenshots or input."""
from __future__ import annotations

import asyncio
import json
import os
import tomllib

from mcp import ClientSession, StdioServerParameters  # pyright: ignore[reportMissingImports]
from mcp.client.stdio import stdio_client  # pyright: ignore[reportMissingImports]

from . import ROOT
from .configure import configuration


async def check(name: str, config: dict) -> None:
    env = {key: os.environ[key] for key in ("APPDATA", "LOCALAPPDATA", "SYSTEMROOT") if key in os.environ}
    env.update(config.get("env", {}))
    params = StdioServerParameters(command=config["command"], args=config["args"], cwd=config["cwd"], env=env)
    async with stdio_client(params) as (reader, writer):
        async with ClientSession(reader, writer) as client:
            info = await client.initialize()
            names = {tool.name for tool in (await client.list_tools()).tools}
            if name == "MaaMCP":
                required = {"run_pipeline", "benchmark_node", "stop_pipeline", *config["enabled_tools"]}
                lock = json.loads((ROOT / "tools/ai-tools.lock.json").read_text(encoding="utf-8"))
                version = next(x["version"] for x in lock["mcp_servers"] if x["name"] == name)
                assert info.serverInfo.version == version, info.serverInfo
                protocol = await client.call_tool("get_pipeline_protocol", {})
                assert not protocol.isError and protocol.content
                loaded = await client.call_tool("load_pipeline", {
                    "pipeline_path": "MaaSVWB/resource/pipeline/entry.json",
                })
                assert not loaded.isError and "ExecuteSolution" in str(loaded.content), loaded
            else:
                required = {"get_devices", "get_logs", "control_desktop", "get_history", "run_solution",
                            "run_until_step", "get_failure_context", "execute_step", "resume_solution",
                            "observe_game", "get_board_state", "verify_step", "stop_run",
                            "start_battle", "get_battle_state", "battle_action"}
                for tool, arguments, success in (
                    ("capabilities", {}, True),
                    ("inspect_layout", {}, True),
                    ("get_solution", {"solution_id": "puzzle_001"}, True),
                    ("list_solutions", {"search": "puzzle_001"}, True),
                    ("validate_solution", {"solution_id": "puzzle_001"}, True),
                    ("validate_solution", {"solution_id": "puzzle_001", "start_step": 5}, False),
                    ("get_solution", {"solution_id": "../bad"}, False),
                    ("run_solution", {"solution_id": "puzzle_001"}, False),
                    ("observe_game", {}, False),
                    ("start_battle", {}, False),
                    ("battle_action", {"run_id": "fake", "pause_id": "fake", "action": "end_turn"}, False),
                    ("control_desktop", {"pid": 123, "operation": "stop", "snapshot": "fake"}, False),
                ):
                    result = await client.call_tool(tool, arguments)
                    assert bool(result.isError) != success, (tool, result)
                    if success:
                        assert isinstance(result.structuredContent, dict), (tool, result)
                        if tool == "validate_solution":
                            assert result.structuredContent["steps"] == 4
                        if tool == "capabilities":
                            assert result.structuredContent["battle_input"] is False
            assert required <= names, required - names
            print(f"OK {name} {info.serverInfo.version}: {len(names)} tools", flush=True)


async def main() -> None:
    # Generate known read-only arguments even if the local developer enabled input.
    for name, cfg in tomllib.loads(configuration(ROOT))["mcp_servers"].items():
        async with asyncio.timeout(60):
            await check(name, cfg)


if __name__ == "__main__":
    asyncio.run(main())
