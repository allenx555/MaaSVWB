"""One device lock per target, shared by the Runner and standalone Maa actions."""
from __future__ import annotations

from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
import sqlite3
from threading import Lock

from battle_controls import controls
from routine import Platform, digest


class Blocked(Exception):
    """There is no verified safe next action."""


class ItemBlocked(Blocked):
    """The current task cannot proceed, but a fresh navigation check is safe."""


class Transient(Blocked):
    """A temporary availability problem, never an ambiguous game action."""


class Cancelled(Exception):
    """The user requested a stop."""


class NotSubmitted(Cancelled):
    """The controller explicitly stopped before post_click was called."""


class InputBlocked(Blocked):
    """A pointer check failed before the action was submitted to Maa."""


PointerGuard = Callable[..., None]
_pointer_guard: ContextVar[PointerGuard | None] = ContextVar("pointer_guard", default=None)
_platform: ContextVar[Platform] = ContextVar("device_platform", default=Platform.ANDROID)


def current_platform() -> Platform:
    """Client of this Maa callback, independent of whether it can send input."""
    return _platform.get()


def uses_pc_mouse() -> bool:
    """PC clients lend GameMouse.check. Android uses touch even on a PC."""
    return _pointer_guard.get() is not None


def check_pointer(*points: tuple[int, int]) -> None:
    guard = _pointer_guard.get()
    if guard is not None:
        try:
            guard(*points)
        except Cancelled as error:
            raise NotSubmitted() from error
        except (Blocked, RuntimeError) as error:
            raise InputBlocked(str(error)) from error


def device_key(device: str) -> str:
    if not isinstance(device, str) or not device.strip():
        raise Blocked("无法确定设备标识")
    address = device.strip()
    host, _, port = address.rpartition(":")
    if host.lower() in ("localhost", "127.0.0.1", "[::1]") and port.isdecimal():
        return f"127.0.0.1:{int(port)}"
    return address


class DeviceLease:
    """Only a host holding the SQLite lock can lend this object to its callbacks."""

    def __init__(self, device: str):
        self.device = device
        self.platform = Platform.ANDROID
        self.pointer_guard: PointerGuard | None = None
        self.check_store: Callable[[], None] | None = None
        self._active = True
        self._revocation = Lock()
        self._using = Lock()

    def matches(self, device: str) -> bool:
        return self._active and self.device == device_key(device)

    @contextmanager
    def borrow(self):
        if not self._using.acquire(blocking=False):
            raise Blocked("同一会话已有任务正在操作设备")
        try:
            if not self._active:
                raise Blocked("设备会话已结束")
            # Maa may run callbacks on another thread. Scope settings to the loan.
            client = _platform.set(self.platform)
            token = _pointer_guard.set(self.pointer_guard)
            settings = controls.set(None)
            try:
                yield self.device
            finally:
                controls.reset(settings)
                _pointer_guard.reset(token)
                _platform.reset(client)
        finally:
            self._using.release()

    def revoke(self) -> bool:
        """Only the first stop source owns the stop request. Never wait for a callback here."""
        with self._revocation:
            if not self._active:
                return False
            self._active = False
            return True

    @property
    def revoked(self) -> bool:
        return not self._active

    def checkpoint(self) -> None:
        if not self._active:
            raise Cancelled()

    def close(self) -> None:
        self.revoke()
        # The callback may still need the journal to undo an unsent reservation.
        # A second Ctrl+C must not unwind its owner while it is doing so.
        interrupted = False
        while True:
            try:
                with self._using:
                    break
            except KeyboardInterrupt:
                interrupted = True
        if interrupted:
            raise KeyboardInterrupt


@contextmanager
def device_lock(folder: Path, device: str):
    device = device_key(device)
    folder.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(folder / f"device-{digest(device)}.lock", timeout=0)
    try:
        try:
            db.execute("BEGIN EXCLUSIVE")
        except sqlite3.OperationalError as error:
            if getattr(error, "sqlite_errorcode", None) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                raise Transient("设备正由其他任务使用") from error
            raise Blocked("设备已被其他任务占用或无法加锁") from error
        owner = DeviceLease(device)
        try:
            yield owner
        finally:
            owner.close()
    finally:
        db.close()
