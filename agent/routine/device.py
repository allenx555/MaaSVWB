"""One device lock per target, shared by the Runner and standalone Maa actions."""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
import sqlite3
from threading import Lock

from routine import digest


class Blocked(Exception):
    """There is no verified safe next action."""


class Transient(Blocked):
    """A temporary availability problem, never an ambiguous game action."""


class Cancelled(Exception):
    """The user requested a stop."""


class NotSubmitted(Cancelled):
    """The controller explicitly stopped before post_click was called."""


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
        self._active = True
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
            yield self.device
        finally:
            self._using.release()

    def close(self) -> None:
        with self._using:
            self._active = False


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
