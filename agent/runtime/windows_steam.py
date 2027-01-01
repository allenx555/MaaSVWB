"""Check the Steam process and game running markers before foreground input."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import PureWindowsPath

from routine.device import Blocked
from runtime import windows_hd as hd

APP_ID = 2584990


def _steam_pid() -> int:
    import winreg

    def number(subkey: str, name: str) -> int:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey) as key:
            value, kind = winreg.QueryValueEx(key, name)
            return value if kind == winreg.REG_DWORD and isinstance(value, int) else 0

    root = r"Software\Valve\Steam"
    process = root + r"\ActiveProcess"
    try:
        pid = number(process, "pid")
        if (pid and PureWindowsPath(hd.process_path(pid)).name.casefold() == "steam.exe"
                and number(root + rf"\Apps\{APP_ID}", "Running") == 1
                and number(root, "RunningAppID") == APP_ID):
            return pid
    except OSError:
        pass
    raise Blocked("无法核对 Steam 进程和影之诗运行标记。请从 Steam 启动游戏。")


@dataclass
class SteamSession:
    """Keep the same Steam process across a game restart."""
    _pid: int | None = None

    def check(self) -> None:
        current = _steam_pid()
        if self._pid is not None and self._pid != current:
            raise Blocked("Steam 进程已变化，已停止任务。")
        self._pid = current
