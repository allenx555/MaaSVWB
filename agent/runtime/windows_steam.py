"""Steam-specific account evidence for the daily ledger. Never read login files."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import PureWindowsPath

from routine import digest
from routine.device import Blocked
from runtime import windows_hd as hd

APP_ID = 2584990


def _active_session() -> tuple[int, str]:
    """Require a live signed-in Steam process and this game's running marker."""
    import winreg

    def number(subkey: str, name: str) -> int:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey) as key:
            value, kind = winreg.QueryValueEx(key, name)
            return value if kind == winreg.REG_DWORD and isinstance(value, int) else 0

    root = r"Software\Valve\Steam"
    process = root + r"\ActiveProcess"
    try:
        pid = number(process, "pid")
        account = number(process, "ActiveUser")
        if (pid and account and PureWindowsPath(hd.process_path(pid)).name.casefold() == "steam.exe"
                and number(root + rf"\Apps\{APP_ID}", "Running") == 1
                and number(root, "RunningAppID") == APP_ID):
            return pid, digest(f"steam/{account}")
    except OSError:
        pass
    raise Blocked("无法核对 Steam 登录状态和影之诗运行标记。请用当前账号从 Steam 启动游戏。")


@dataclass
class SteamSession:
    """The international client lacks NetEase's persistent ID badge.

    The game account is tied to the Steam account. Re-read both process and
    account before daily observations and foreground input, including after a restart.
    """
    _identity: tuple[int, str] | None = None

    def check(self) -> str:
        current = _active_session()
        if self._identity is not None and self._identity != current:
            raise Blocked("Steam 登录账号或进程已变化，已停止任务。")
        self._identity = current
        return current[1]
