"""Optional display and exit actions inside the Runner's existing device lock."""
from __future__ import annotations

from collections.abc import Callable
from functools import partial
import sqlite3

from routine.device import Blocked, Cancelled
from routine.runner import RoutineRunner, failure_reason
from runtime import android_session, windows_ready, windows_resolution
from runtime.i18n import tr


class DailyGameSession:
    def __init__(self, run: RoutineRunner, device, *, windows: bool):
        self.run = run
        self.device = device
        self.windows = windows
        self._undo_size: Callable[[], None] | None = None
        self.effective_size: tuple[int, int] | None = None
        self.close_target = None
        self.restarting = False
        self.game_closed = False

    def __enter__(self):
        self._recover_interrupted()
        if not self.windows and self.run.plan.close_game:
            self.close_target = android_session.capture_target(self.device, self.run.stopped)
        if size := self.run.plan.resolution:
            width, height = size.split("x")
            fallback = (int(width), int(height))
            self.run.event("window_state", tr("runner.checkingGameDisplaySize"))
            if self.windows:
                self.effective_size, original = windows_resolution.apply_resolution(self.device, fallback, self.run.stopped)
            else:
                self.effective_size, original = android_session.apply_resolution(
                    self.device, fallback, self.run.stopped, expected=self.close_target)
            if original is not None and self.run.plan.restore_resolution:
                api = windows_resolution if self.windows else android_session
                self._undo_size = partial(api.restore_resolution, self.device, original, self.effective_size, lambda: False)
                try:
                    info = (windows_resolution.recovery_info(self.device, original) if isinstance(original, tuple)
                            else android_session.recovery_info(self.device, original))
                    self.run.journal.remember_display(self.device.address, info)
                except (Exception, KeyboardInterrupt):
                    # __exit__ does not run if __enter__ fails.
                    self._undo_size()
                    raise
            key = "runner.displayChanged" if original is not None else "runner.displayKept"
            self.run.event("window_state", tr(key, *self.effective_size))
        return self

    def _recover_interrupted(self) -> None:
        journal = self.run.journal
        address = self.device.address
        try:
            pending = journal.pending_display(address)
            if pending is None:
                return
            if not self.run.plan.restore_resolution:
                raise Blocked("已关闭自动恢复，未修改显示设置")
            size, data = pending
            self.run.event("window_state", tr("runner.restoreUnconfirmedAfterSwitchingChecking", size))
            width, height = size.split("x")
            api = windows_resolution if self.windows else android_session
            api.recover_resolution(self.device, data, (int(width), int(height)))
        except (Blocked, KeyError, TypeError, ValueError, AttributeError, OSError, RuntimeError) as error:
            # A later coincidental match must never resurrect a stale recovery.
            journal.forget_display(address)
            raise Blocked(tr("runner.displayRecovery", error)) from error
        journal.forget_display(address)
        self.run.event("window_state", tr("runner.verifiedDisplaySizeBeforeLast"))

    def _restore(self) -> None:
        if not self.run.plan.restore_resolution or self._undo_size is None:
            return
        undo, self._undo_size = self._undo_size, None
        # Even after stop, finish undoing our size change while the host still
        # holds the SQLite device lock. The helpers check identity and size again.
        self.run.event("control", tr("runner.checkingRestoringDisplaySize"), state="cleaning")
        try:
            undo()
        except Blocked as error:
            # The user or device changed during this run. Do not try again later.
            self.run.journal.forget_display(self.device.address)
            # complete() can be restoring after an error already reported by the callback.
            if self.run.state in ("failed", "blocked") and self.run.reason:
                raise Blocked(f"{self.run.reason} · 未能恢复原分辨率，请手动核对。{failure_reason(error)}") from error
            raise
        self.run.journal.forget_display(self.device.address)
        self.run.event("window_state", tr("runner.originalResolutionRestored"))

    def complete(self, code: int, *, close: bool) -> None:
        run = self.run
        success = (code == 0 and run.state == "succeeded" and not run.stopped()
                   and all(name in run.results and run.results[name].state == "succeeded" for name in run.plan.tasks))
        self._restore()
        if not success:
            return
        if not close:
            if run.plan.close_game:
                run.event("window_state", tr("runner.reusedExistingWindowKeepingGame"))
            return
        if run.stopped():
            raise Cancelled()
        run.event("window_state", tr("runner.closingGameUsedRun"))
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
        run.event("game_closed", tr("runner.gameClosedVerified"))

    def __exit__(self, exc_type, exc, traceback):
        if self.restarting:
            if self._undo_size:
                self.run.journal.forget_display(self.device.address)
            return
        # Errors before complete() follow the same preference. apply_resolution
        # handles rollback of an unconfirmed size change separately.
        try:
            self._restore()
        except (Blocked, OSError, RuntimeError, sqlite3.Error) as error:
            warning = tr("runner.couldNotRestoreResolutionCheck", failure_reason(error))
            self.run.event("window_state", warning)
            self.run.retryable = False
            if not isinstance(exc, (Cancelled, KeyboardInterrupt)):
                reason = f"{failure_reason(exc)} · " if isinstance(exc, Exception) else ""
                raise Blocked(reason + warning) from error
