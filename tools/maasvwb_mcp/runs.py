"""Own one Runner, its command channel and bounded diagnostics. No shell commands."""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from collections import deque
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from uuid import uuid4

from PIL import Image, ImageChops, ImageStat

from . import ROOT, RUNS
from .content import validated
from runtime.paths import load_layout


@dataclass(frozen=True)
class Access:
    allow_control: bool = False
    allow_input: bool = False
    platform: str = "android"
    serial: str | None = None
    hwnd: int | None = None
    window_pid: int | None = None
    idle: int = 120
    allow_battle: bool = False

    @property
    def battle_input(self) -> bool:
        return self.allow_input and self.allow_battle

    def target(self) -> list[str]:
        if self.platform == "android":
            if not self.serial or not self.serial.strip() or self.hwnd or self.window_pid:
                raise ValueError("启动 MCP 时必须指定授权的 --serial")
            return ["--platform", "android", f"--serial={self.serial}"]
        if self.platform not in ("windows", "steam", "epic") or self.serial or not (
            self.hwnd and self.hwnd > 0 and self.window_pid and self.window_pid > 0
        ):
            raise ValueError("必须绑定游戏 --platform、--hwnd 和 --window-pid")
        return ["--platform", self.platform, "--hwnd", str(self.hwnd), "--window-pid", str(self.window_pid)]


class Run:
    def __init__(self, folder: Path, solution: str | None, proc: asyncio.subprocess.Process, *, battle: bool = False):
        self.folder, self.proc = folder, proc
        self.state: dict = {"run_id": folder.name, "solution": solution, "state": "starting",
                            "mode": "battle" if battle else "solution" if solution else "observe",
                            "completed_step": 0, "returned_to_list": None}
        self.failure: dict | None = None
        self.log: deque = deque(maxlen=100)
        self.pending: dict[str, asyncio.Future] = {}
        self.finished = asyncio.create_task(self.collect())

    def summary(self, tail: int = 0) -> dict:
        if not 0 <= tail <= 100:
            raise ValueError("tail 范围为 0 到 100")
        return dict(self.state, logs=list(self.log)[-tail:] if tail else [])

    def accept(self, event: dict) -> None:
        kind = event.pop("event")
        request = event.pop("request", "")
        if kind == "failure":
            self.failure = event
            self.state.update(error=event["error"], phase=event["phase"], completed_step=event["completed_step"])
            self.state.pop("pause_id", None)
            self.state.pop("can_resume", None)
        elif kind == "error":
            self.state.setdefault("error", event["error"])
        elif kind in ("paused", "resumed", "progress") and self.state["state"] != "stopping":
            self.state.update(event, state="paused" if kind == "paused" else "running")
            if kind != "paused":
                self.state.pop("pause_id", None)
                self.state.pop("can_resume", None)
        elif kind == "completed":
            self.state.update(event, acknowledged=True)
        future = self.pending.get(request)
        if future and not future.done():
            if event.get("error"):
                future.set_exception(ValueError(event["error"]))
            else:
                future.set_result(event.get("result", self.summary()))

    async def collect(self) -> None:
        assert self.proc.stdout
        try:
            async for line in self.proc.stdout:
                text = line.decode("utf-8", errors="replace").rstrip()
                if text.startswith("@debug "):
                    self.accept(json.loads(text[7:]))
                elif text:
                    self.log.append(text[:1500])
        except Exception as error:
            self.state["error"] = str(error)
            self.stop()
            await self.proc.stdout.read()
        finally:
            code = await self.proc.wait()
            if self.proc.stdin:
                self.proc.stdin.close()
            acknowledged = self.state.pop("acknowledged", False)
            success = code == 0 and acknowledged and not self.failure
            terminal = "succeeded" if success else "stopped" if code == 130 else "failed"
            self.state.update(state=terminal, exit_code=code)
            self.state.pop("pause_id", None)
            self.state.pop("can_resume", None)
            if terminal == "failed" and not self.failure:
                self.failure = {"error": self.state.get("error", "Runner 异常退出"), "phase": "runner",
                                "failed_step": self.state.get("step"), "images": {}}
            for future in self.pending.values():
                if not future.done():
                    future.set_exception(RuntimeError(self.state.get("error", "会话已结束，请查询运行结果")))
            record = {"summary": self.summary(), "failure": self.failure}
            (self.folder / "result.json").write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")

    def stop(self) -> dict:
        if self.proc.returncode is None:
            (self.folder / "stop").touch()
            self.state["state"] = "stopping"
        return self.summary()

    async def command(self, op: str, pause_id: str | None = None, **options) -> dict:
        if self.state["state"] != "paused" or self.pending or self.failure:
            raise ValueError("请等待暂停或上一条命令完成")
        token = self.state["pause_id"]
        if op in ("manual", "resume") and (pause_id != token or not self.state["solution"]):
            raise ValueError("需要可操作会话和最新 pause_id")
        if op in ("battle_state", "battle_action") and self.state["mode"] != "battle":
            raise ValueError("需要独立对战会话")
        if op == "battle_action" and pause_id != token:
            raise ValueError("请用最新对战盘面的 pause_id")
        request = uuid4().hex
        future = asyncio.get_running_loop().create_future()
        self.pending[request] = future
        try:
            assert self.proc.stdin
            message = dict(op=op, pause_id=token, request=request, **options)
            self.proc.stdin.write((json.dumps(message) + "\n").encode())
            await self.proc.stdin.drain()
            return await asyncio.wait_for(future, 40)
        except (TimeoutError, asyncio.CancelledError, OSError):
            self.stop()  # Unknown dispatch outcome. Never replay a timed-out action.
            raise
        finally:
            self.pending.pop(request, None)

    def image(self, name: str) -> bytes:
        if name not in ("failure_before", "failure_after", "manual_before", "manual_after",
                        "step_before", "step_after", "region"):
            raise ValueError("未知截图名称")
        path = self.folder / f"{name}.png"
        if path.resolve() != path or not path.is_file():
            raise ValueError("该截图不可用")
        return path.read_bytes()

    def verify(self, source: str, region: str, threshold: float) -> dict:
        if source not in ("manual", "failure", "step") or not 0 < threshold <= 255:
            raise ValueError("请选择截图来源并设置 0 到 255 之间的正阈值")
        if self.pending or self.state["state"] not in ("paused", "failed", "stopped", "succeeded"):
            raise ValueError("请等待动作、暂停或停止完成")
        x, y, w, h = load_layout(ROOT).region(region)
        box = (x, y, x + w, y + h)
        with (Image.open(BytesIO(self.image(source + "_before"))) as before,
              Image.open(BytesIO(self.image(source + "_after"))) as after):
            if before.size != (1280, 720) or after.size != before.size:
                raise ValueError("前后截图尺寸不符")
            delta = ImageChops.difference(before.crop(box), after.crop(box))
            score = sum(ImageStat.Stat(delta).mean) / 3
        return {"source": source, "region": region, "threshold": threshold, "image_delta": round(score, 3),
                "changed": score >= threshold}


class Manager:
    def __init__(self, access: Access):
        self.access = access
        self.runs: dict[str, Run] = {}
        self.lock = asyncio.Lock()

    def get(self, run_id: str) -> Run:
        if run_id not in self.runs:
            raise ValueError("未知 run_id，请使用本次 MCP 会话返回的编号")
        return self.runs[run_id]

    @property
    def busy(self) -> bool:
        return self.lock.locked() or any(not run.finished.done() for run in self.runs.values())

    async def start(self, solution_id: str | None, until: int | None = None,
                    start: int = 1, reset: bool = False, *, battle: bool = False) -> dict:
        if self.busy:
            raise ValueError("已有调试会话，须先等待结束或请求停止")
        async with self.lock:
            observe = solution_id is None and not battle
            if battle:
                if not self.access.battle_input:
                    raise ValueError("对战需要绑定目标并在启动时授权 --allow-input --allow-battle")
                if solution_id is not None or until is not None or start != 1 or reset:
                    raise ValueError("对战会话不能混用解法参数")
            if not observe and not self.access.allow_input:
                raise ValueError("只读模式。启动服务时明确授权 --allow-input 和目标设备")
            args = self.access.target()
            if battle:
                args += ["--task", "dungeon"]
            if solution_id is not None:
                solution = validated(solution_id, start, reset)
                if until is not None and not start - 1 <= until <= len(solution.steps):
                    raise ValueError("断点超出解法范围")
                args += ["--task", solution.category, "--solution", solution_id, "--start-step", str(start)]
                if reset:
                    if solution.category != "puzzle":
                        raise ValueError("只有盘面解密可以重置")
                    args += ["--reset-before-execute"]
            folder = RUNS.resolve() / uuid4().hex
            folder.mkdir(parents=True)
            options = dict(solution=solution_id, observe=observe, battle=battle, until=until, idle=self.access.idle)
            env = dict(os.environ, MAASVWB_ROOT=str(ROOT), MAASVWB_DEBUG_OPTIONS=json.dumps(options))
            env.pop("MAASVWB_STOP_EVENT", None)
            proc = await asyncio.create_subprocess_exec(
                sys.executable, "-X", "utf8", "-u", "-m", "tools.maasvwb_mcp.worker",
                *args, "--execute", "--stop-file", str(folder / "stop"),
                cwd=ROOT, env=env, creationflags=subprocess.CREATE_NO_WINDOW, stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, limit=1024 * 1024,
            )
            run = Run(folder, solution_id, proc, battle=battle)
            run.state["start_step"] = start if solution_id else None
            if len(self.runs) >= 32:
                self.runs.pop(next(iter(self.runs)))
            self.runs[folder.name] = run
            return run.summary()

    async def close(self) -> None:
        for run in self.runs.values():
            if not run.finished.done():
                run.stop()
                if run.proc.stdin:
                    run.proc.stdin.close()
                await asyncio.shield(run.finished)
