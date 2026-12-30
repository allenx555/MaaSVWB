"""Single-threaded debugger. All game calls stay on the borrowed Maa callback."""
from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from queue import Empty, Queue
from uuid import uuid4

from routine.device import Cancelled
from runtime.backend import MaaBackend
from solution_engine.executor import SolutionExecutor
from solution_engine.models import Solution

from .battle import Battle
from .content import validate_manual
from .observation import PauseBoard, board_state, difference, frame_from, observe, png, require_current


class Session:
    def __init__(self, folder: Path, send: Callable[..., None], commands: Queue,
                 *, until: int | None, idle: int, start: int = 1):
        self.folder, self.send, self.commands = folder, send, commands
        self.until, self.idle, self.start = until, idle, start
        self.done = 0  # Only checked steps from this session count as completed.
        self.backend: MaaBackend | None = None
        self.solution: Solution | None = None
        self.phase = "navigation"
        self.index: int | None = None
        self.step: dict | None = None
        self.before = None
        self.diverged = False
        self.executor: SolutionExecutor | None = None

    @property
    def next_step(self) -> int:
        return self.done + 1 if self.done else self.start

    def ready(self, backend: MaaBackend, solution: Solution, executor: SolutionExecutor) -> None:
        self.backend, self.solution = backend, solution
        self.executor = executor
        executor.step_boundary = self.boundary
        if self.until == self.next_step - 1:
            self.pause()

    def boundary(self, index: int, finished: bool) -> None:
        assert self.backend and self.solution
        if self.backend.is_stopping():
            raise Cancelled()
        if not finished:
            self.phase, self.index, self.step = "step", index, self.solution.steps[index - 1]
            self.before = frame_from(self.backend)
            self.send("progress", phase="step", step=index, action=self.step["action"])
            return
        self.done = index
        self.send("progress", phase="checked", completed_step=index)
        if self.until == index:
            self.pause()
        self.phase, self.index, self.step, self.before = "finish", None, None, None
        if index == len(self.solution.steps):
            self.send("progress", phase="finish", step=None, action=None)

    def failure(self, error: Exception) -> None:
        images = {}
        observed = None
        if self.backend and self.phase not in ("observe", "paused"):
            for key in ("before", "after"):
                try:
                    frame = self.before if key == "before" else frame_from(self.backend)
                    if frame is not None:
                        images[key] = png(frame, self.folder / f"failure_{key}.png")
                        if key == "after" and self.phase in ("step", "manual", "battle_action"):
                            observed = board_state(self.backend, frame)
                except Exception:
                    # Evidence is best-effort, never hide the original failure.
                    continue
        self.send("failure", phase=self.phase, failed_step=self.index, action=self.step,
                  completed_step=self.done, error=str(error) or type(error).__name__, images=images,
                  observed=observed)

    def _next_command(self, deadline: float) -> dict:
        assert self.backend
        while True:
            if self.backend.is_stopping():
                raise Cancelled()
            if time.monotonic() >= deadline:
                raise TimeoutError("调试会话空闲超时，已结束等待")
            try:
                return self.commands.get(timeout=.15)
            except Empty:
                continue

    def run_battle(self) -> None:
        assert self.backend
        self.phase = "battle"
        battle = Battle(self.backend)
        view = battle.read()
        request = ""
        last = None
        while True:
            self.phase, self.index, self.step, self.before = "battle", None, None, None
            state = battle.describe(view)
            if view.phase == "ended":
                self.send("progress", request=request, phase="settlement", battle=state,
                          last_action=last, completed_step=self.done)
                return
            token = uuid4().hex
            self.send("paused", request=request, phase="battle", battle=state, last_action=last,
                      pause_id=token, completed_step=self.done, can_resume=False, idle_seconds=self.idle)
            deadline = time.monotonic() + self.idle
            while True:
                command = self._next_command(deadline)
                request, op = command["request"], command["op"]
                try:
                    if command.get("pause_id") != token:
                        raise ValueError("对战盘面已变化，请重新获取状态")
                    deadline = time.monotonic() + self.idle
                    if op == "battle_state":
                        view = battle.read(command.get("wait_seconds", 0))
                        break
                    if op != "battle_action":
                        result = observe(self.backend, self.folder, op, command.get("name", ""))
                        self.send("reply", request=request, result=result)
                        continue
                    step = command["step"]
                    current = battle.prepare(view, step)
                    if current.phase == "ended":
                        view = current
                        break
                except (ValueError, KeyError) as error:
                    self.send("reply", request=request, error=str(error))
                    continue
                self.phase, self.index, self.step, self.before = "battle_action", self.done + 1, step, current.frame
                self.send("progress", phase=self.phase)
                view, evidence = battle.dispatch(current, step)
                self.done += 1
                last = {"action": step, "evidence": evidence, "image_delta": difference(current.frame, view.frame),
                        "before": png(current.frame, self.folder / "manual_before.png"),
                        "after": png(view.frame, self.folder / "manual_after.png")}
                break

    def pause(self) -> None:
        assert self.backend
        backend = self.backend
        anchor = frame_from(backend)
        if self.before is not None:
            png(self.before, self.folder / "step_before.png")
            png(anchor, self.folder / "step_after.png")
        deadline = time.monotonic() + self.idle
        manual_reply = None
        manual_step = self.next_step
        while True:
            baseline = PauseBoard.read(backend, anchor) if self.solution else None
            token = uuid4().hex
            self.phase = "paused" if self.solution else "observe"
            self.index, self.step, self.before = None, None, None
            self.send("paused", phase=self.phase, pause_id=token, completed_step=self.done, step=None, action=None,
                      can_resume=bool(self.solution) and not self.diverged, idle_seconds=self.idle)
            if manual_reply is not None:
                request, result = manual_reply
                self.send("reply", request=request, result=dict(result, pause_id=token, can_resume=False))
                manual_reply = None
            while True:
                command = self._next_command(deadline)
                op = command["op"]
                try:
                    if command.get("pause_id") != token:
                        raise ValueError("暂停位置已变化，请重新获取状态")
                    deadline = time.monotonic() + self.idle
                    if op not in ("resume", "manual"):
                        result = observe(backend, self.folder, op, command.get("name", ""))
                        self.send("reply", request=command["request"], result=result)
                        continue
                    if self.solution is None or baseline is None:
                        raise ValueError("只读会话拒绝输入")
                    solution = self.solution
                    current = frame_from(backend)
                    if op == "resume":
                        target = command.get("until")
                        if self.diverged:
                            raise ValueError("已执行自定义动作，请重置或重新启动解法")
                        if target is not None and not self.next_step <= target <= len(solution.steps):
                            raise ValueError("断点应位于后续步骤")
                        require_current(backend, solution, anchor, current, baseline=baseline,
                                        next_step=self.next_step)
                        self.until = target
                        self.send("resumed", request=command["request"])
                        return
                    step = command["step"]
                    validate_manual(step, solution.category, backend.layout)
                    require_current(backend, solution, anchor, current, baseline=baseline,
                                    next_step=manual_step, manual=step)
                except (ValueError, RuntimeError, KeyError) as error:
                    self.send("reply", request=command["request"], error=str(error))
                    continue
                # After dispatch an error is indeterminate. End the session, never retry.
                self.phase, self.index, self.step, self.before = "manual", None, step, current
                self.diverged = True
                assert self.executor
                self.executor.execute_checked_step(solution, step, manual_step)
                manual_step += 1
                anchor = frame_from(backend)
                result = {"action": step, "image_delta": difference(current, anchor),
                          "postcondition_checked": bool(step.get("change_roi")),
                          "before": png(current, self.folder / "manual_before.png"),
                          "after": png(anchor, self.folder / "manual_after.png")}
                manual_reply = command["request"], result
                break
