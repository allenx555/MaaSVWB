"""Use the shipped client, including its session, elevation and pipe owner checks."""
from __future__ import annotations

import asyncio
import hashlib
import json
import subprocess
from collections import deque
from typing import Any

from . import ROOT

TASKS = ("daily", "puzzle", "tutorial", "dungeon", "tracker", "liquefy")


async def request(command: str, pid: int | None = None, *, task: str | None = None,
                  tail: int = 50, follow_seconds: int = 0) -> dict:
    if command not in {"instances", "status", "devices", "logs", "history", "start", "stop", "refresh", "probe"}:
        raise ValueError("Unknown command")
    if command != "instances" and (pid is None or not 0 < pid < 2**31):
        raise ValueError("请从 list_instances 明确选择桌面助手 PID")
    if (command == "start" and task not in TASKS) or (command != "start" and task is not None):
        raise ValueError("无效的桌面任务")
    if not 0 <= tail <= 250 or not 0 <= follow_seconds <= 20:
        raise ValueError("日志上限 250 行，订阅上限 20 秒")
    args = ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-File", str(ROOT / "tools" / "control.ps1"), command]
    if task:
        args.append(task)
    if pid:
        args += ["-InstanceId", str(pid)]
    if command == "logs":
        args += ["-Tail", str(tail)]
        if follow_seconds:
            args.append("-Follow")
    proc = await asyncio.create_subprocess_exec(
        *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        limit=4 * 1024 * 1024, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    stdout = proc.stdout
    assert stdout is not None

    async def read() -> dict:
        raw = await stdout.readline()
        if not raw:
            raise RuntimeError("本机控制连接已断开。请重新查询状态，勿自动重发操作")
        result = json.loads(raw)
        if not result.get("ok"):
            raise RuntimeError(result.get("error", "桌面助手拒绝请求"))
        return result

    try:
        try:
            result = await asyncio.wait_for(read(), timeout=12)
        except TimeoutError:
            raise RuntimeError("本机控制超时。请先查状态，勿重复启动") from None
        if command == "status":
            result["snapshot"] = snapshot(result)
        if command == "logs" and follow_seconds:
            lines = deque(result["lines"], maxlen=250)
            try:
                async with asyncio.timeout(follow_seconds):
                    while True:
                        event = await read()
                        if event.get("reset"):
                            lines.clear()
                            result["reset"] = True
                        lines.extend(event["lines"])
            except TimeoutError:
                pass
            result["lines"] = list(lines)
        return result
    finally:
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
        await proc.communicate()


def snapshot(status: dict) -> str:
    fields = ("pid", "platform", "serial", "window", "selection", "busy", "task")
    value = json.dumps([status.get(k) for k in fields], sort_keys=True).encode()
    return hashlib.sha256(value).hexdigest()[:20]


async def control(pid: int, operation: str, expected_snapshot: str, task: str | None = None) -> dict:
    if operation not in {"start", "stop", "refresh", "probe"}:
        raise ValueError("无效命令")
    current = await request("status", pid)
    if current["snapshot"] != expected_snapshot:
        raise ValueError("窗口、运行状态或任务选择已变化，请重新检查状态")
    if current["busy"] != (operation == "stop"):
        raise ValueError("请核对当前任务忙闲状态")
    if task == "liquefy" and current.get("selection", {}).get("liquefy", {}).get("previewAvailable") is not True:
        raise ValueError("请先在国服小工具中选择仅预览，自动分解无法远程启动")
    return await request(operation, pid, task=task)
