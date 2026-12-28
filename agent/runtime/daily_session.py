"""Optional display and exit actions inside the Runner's existing device lock."""
from __future__ import annotations

from collections.abc import Callable
from functools import partial

from routine.device import Blocked, Cancelled
from routine.runner import RoutineRunner
from runtime import android_session, windows_ready, windows_resolution


class DailyGameSession:
    def __init__(self, run: RoutineRunner, device, *, windows: bool):
        self.run = run
        self.device = device
        self.windows = windows
        self._undo_size: Callable[[], None] | None = None
        self.requested = None
        self.close_target = None
        self.restarting = False
        self.completed = False
        self.game_closed = False

    def __enter__(self):
        if not self.windows and self.run.plan.close_game:
            self.close_target = android_session.capture_target(self.device, self.run.stopped)
        if size := self.run.plan.resolution:
            width, height = size.split("x")
            self.requested = (int(width), int(height))
            self.run.event("window_state", f"正在设置游戏显示尺寸 {width}×{height}")
            if self.windows:
                client = windows_resolution.apply_resolution(self.device, self.requested, self.run.stopped)
                if client is not None:
                    self._undo_size = partial(
                        windows_resolution.restore_resolution, self.device, client, self.requested, lambda: False)
            else:
                display = android_session.apply_resolution(
                    self.device, self.requested, self.run.stopped, expected=self.close_target)
                if display is not None:
                    self._undo_size = partial(
                        android_session.restore_resolution, self.device, display, self.requested, lambda: False)
            self.run.event("window_state", "已调整游戏显示尺寸" if self._undo_size else "游戏已使用目标尺寸")
        return self

    def _restore(self) -> None:
        if self._undo_size is None:
            return
        undo, self._undo_size = self._undo_size, None
        # Even after stop, finish undoing our size change while the host still
        # holds the SQLite device lock. The helpers check identity and size again.
        undo()
        self.run.event("window_state", "已恢复本轮调整前的分辨率")

    def complete(self, code: int, *, close: bool) -> None:
        run = self.run
        success = (code == 0 and run.state == "succeeded" and not run.stopped()
                   and all(name in run.results and run.results[name].state == "succeeded" for name in run.plan.tasks))
        if run.plan.restore_resolution or run.retryable or not success:
            self._restore()
        self.completed = True
        if not success:
            return
        if not close:
            if run.plan.close_game:
                run.event("window_state", "复用了原有游戏窗口，按设置保留游戏")
            return
        if run.stopped():
            raise Cancelled()
        run.event("window_state", "正在关闭本轮使用的影之诗")
        if self.windows:
            closed = windows_ready.close_started_game(self.device, run.stopped)
        elif self.close_target is not None:
            closed = android_session.close_game(self.device, run.stopped, expected=self.close_target)
        else:
            raise Blocked("未记录本轮安卓游戏所在的显示屏，未关闭游戏")
        if run.stopped():
            raise Cancelled()
        if not closed:
            raise Blocked("日常任务已完成，但未能确认游戏退出，请手动核对")
        self.game_closed = True
        run.event("game_closed", "已确认影之诗关闭")

    def __exit__(self, exc_type, exc, traceback):
        if self.restarting or self.completed or self._undo_size is None:
            return
        # The requested setup never completed, e.g. the raw screenshot still
        # has the old size. Do not leave a partial resize for the next attempt.
        try:
            self._restore()
        except (Blocked, OSError, RuntimeError) as error:
            self.run.event("window_state", f"未能恢复原分辨率，请手动核对。{error}")
            self.run.retryable = False
            if not isinstance(exc, (Cancelled, KeyboardInterrupt)):
                reason = f"{exc} · " if isinstance(exc, Blocked) else ""
                raise Blocked(f"{reason}未能恢复原分辨率，请手动核对") from error
