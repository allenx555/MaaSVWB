"""Epic Games Store launch and game-process identity. Never log the command line."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import re

from routine import digest
from routine.device import Blocked


# Namespace, catalog item and artifact from the game's Epic desktop shortcut.
NAMESPACE = "2b2b785298f64e27b58d0c39adf86f56"
ITEM = "3369e04c5f3f455699761e57585c55f4"
ARTIFACT = "273e4c1bb4be4b41b11d23aa575c2167"
URI = f"com.epicgames.launcher://apps/{NAMESPACE}:{ITEM}:{ARTIFACT}?action=launch"


class _UnicodeString(ctypes.Structure):
    _fields_ = [("length", wintypes.USHORT), ("maximum", wintypes.USHORT), ("buffer", ctypes.c_void_p)]


def _identity(command: str) -> str:
    """Keep only an account digest for a unique, matching Epic launch."""
    def field(key: str) -> str:
        values = re.findall(rf"(?i)(?<!\S)-{key}=(\S*)", command)
        if len(values) != 1:
            return ""
        match = re.fullmatch(r'("?)([a-fA-F0-9]{32})\1', values[0])
        return match[2].lower() if match else ""

    if (field("epicapp") != ARTIFACT or field("epicsandboxid") != NAMESPACE
            or not re.search(r"(?i)(?<!\S)-EpicPortal(?!\S)", command)):
        return ""
    account = field("epicuserid")
    if not account or account == "0" * 32:
        return ""
    return digest(f"epic/{account}")


def _active_account(pid: int) -> str:
    # Query only the selected game's launch metadata with limited query rights.
    # It also contains transient auth parameters. Never pass it to a subprocess,
    # exception, trace or journal. Do not read the launcher's login files.
    kernel = ctypes.windll.kernel32
    kernel.OpenProcess.restype = wintypes.HANDLE
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        return ""
    data = ctypes.create_string_buffer(65536 + ctypes.sizeof(_UnicodeString))
    try:
        used = wintypes.ULONG()
        status = ctypes.windll.ntdll.NtQueryInformationProcess(
            wintypes.HANDLE(handle), 60, data, len(data), ctypes.byref(used))  # ProcessCommandLineInformation
        if status != 0 or not ctypes.sizeof(_UnicodeString) <= used.value <= len(data):
            return ""
        value = _UnicodeString.from_buffer(data)
        start = ctypes.addressof(data)
        if (not value.buffer or value.length % 2 or value.buffer < start + ctypes.sizeof(value)
                or value.buffer + value.length > start + used.value):
            return ""
        return _identity(ctypes.wstring_at(value.buffer, value.length // 2))
    finally:
        ctypes.memset(data, 0, len(data))
        kernel.CloseHandle(wintypes.HANDLE(handle))


@dataclass
class EpicSession:
    """A game update can replace the process but must retain the same Epic account."""
    _account: str = ""

    def check(self, pid: int) -> str:
        account = _active_account(pid)
        if not account:
            raise Blocked("无法核对 Epic 游戏和账号，请从 Epic 游戏启动器启动游戏。")
        if self._account and account != self._account:
            raise Blocked("Epic 登录账号已变化，已停止任务。")
        self._account = account
        return account
