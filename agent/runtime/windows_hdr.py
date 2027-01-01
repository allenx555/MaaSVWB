"""Read Windows Auto HDR preferences for the selected game's actual display."""
from __future__ import annotations

import ctypes as ct
from ctypes import wintypes
from pathlib import PureWindowsPath
import sys

from routine.device import Blocked
from runtime import windows_hd as hd
from runtime.events import emit_event
from runtime.i18n import tr


class HdrBlocked(Blocked):
    """Keep an HDR safety stop distinguishable from a user cancellation."""


def _value(settings: str) -> int | None:
    for pair in settings.split(";"):
        key, _, raw = pair.partition("=")
        if key.strip().casefold() == "autohdrenable":
            raw = raw.strip()
            if raw.isascii() and raw.isdigit() and len(raw) <= 10 and int(raw) <= 0xffffffff:
                return int(raw)
    return None


def preference(app: str, default: str) -> tuple[bool, str]:
    # Windows stores additional flags alongside bit 0. In particular, 2096
    # disables Auto HDR and 2097 inherits the default, even on the same PC.
    flags = _value(app)
    if flags is not None:
        if not flags & 1:
            return False, tr("runner.hdrAppOff")
        if flags & 0x1000:
            return True, tr("runner.hdrAppOn")
    return _value(default) == 1, tr("runner.hdrInherited")


def _preferences(executable: str) -> tuple[bool, str]:
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\DirectX\UserGpuPreferences") as key:
        def read(name: str) -> str:
            try:
                value, _ = winreg.QueryValueEx(key, name)
                return value if isinstance(value, str) else ""
            except FileNotFoundError:
                return ""

        return preference(read(executable), read("DirectXUserGlobalSettings"))


class _MonitorInfo(ct.Structure):
    _fields_ = [("size", ct.c_uint), ("monitor", wintypes.RECT), ("work", wintypes.RECT),
                ("flags", ct.c_uint), ("name", ct.c_wchar * 32)]


# WinUser / WinGDI DISPLAYCONFIG structures. The unused mode data is opaque.
class _Endpoint(ct.Structure):
    _fields_ = [("adapter", ct.c_uint * 2), ("id", ct.c_uint)]


class _Path(ct.Structure):
    _fields_ = [("source", _Endpoint), ("source_mode_flags", ct.c_uint * 2),
                ("target", _Endpoint), ("target_details", ct.c_uint * 9), ("flags", ct.c_uint)]


class _Header(ct.Structure):
    _fields_ = [("type", ct.c_uint), ("size", ct.c_uint), ("endpoint", _Endpoint)]


class _Source(ct.Structure):
    _fields_ = [("header", _Header), ("name", ct.c_wchar * 32)]


class _Color(ct.Structure):
    _fields_ = [("header", _Header), ("flags", ct.c_uint), ("encoding", ct.c_uint), ("bits", ct.c_uint)]


class _Color2(_Color):
    _fields_ = [("mode", ct.c_uint)]


def display_hdr(hwnd: int) -> bool | None:
    """Match the window monitor to its active output. Ignore HDR on other screens."""
    user = ct.windll.user32
    user.MonitorFromWindow.restype = wintypes.HANDLE
    monitor = user.MonitorFromWindow(wintypes.HWND(hwnd), 0)
    info = _MonitorInfo(ct.sizeof(_MonitorInfo))
    if not monitor or not user.GetMonitorInfoW(wintypes.HANDLE(monitor), ct.byref(info)):
        return None
    count, modes = ct.c_uint(), ct.c_uint()
    active = 2  # QDC_ONLY_ACTIVE_PATHS
    if user.GetDisplayConfigBufferSizes(active, ct.byref(count), ct.byref(modes)):
        return None
    paths = (_Path * count.value)()
    buffer = (ct.c_uint64 * (8 * modes.value))()  # sizeof(DISPLAYCONFIG_MODE_INFO) == 64
    if user.QueryDisplayConfig(active, ct.byref(count), paths, ct.byref(modes), buffer, None):
        return None
    for path in paths[:count.value]:
        source = _Source(_Header(1, ct.sizeof(_Source), path.source))
        if user.DisplayConfigGetDeviceInfo(ct.byref(source)) or source.name != info.name:
            continue
        # Windows 11 distinguishes wide-gamut SDR (1) and active HDR (2).
        color2 = _Color2()
        color2.header = _Header(15, ct.sizeof(_Color2), path.target)
        if not user.DisplayConfigGetDeviceInfo(ct.byref(color2)):
            return color2.mode == 2
        color = _Color(_Header(9, ct.sizeof(_Color), path.target))
        if not user.DisplayConfigGetDeviceInfo(ct.byref(color)):
            return bool(color.flags & 2) and not bool(color.flags & 4)
    return None


def warning(window: hd.GameWindow, *, report: bool = False) -> str:
    if sys.platform != "win32":
        return ""
    try:
        path = hd.process_path(window.pid)
        if not path:
            raise OSError("无法读取游戏程序路径")
        enabled, source = _preferences(path)
        display = display_hdr(window.hwnd)
        if report or (enabled and display is True):
            screen = tr({True: "runner.hdrOn", False: "runner.hdrOff", None: "status.unknown"}[display])
            state = tr("runner.hdrOn") if enabled else tr("runner.hdrOff")
            status = ("unknown" if display is None else "display_off" if not display else
                      "enabled" if enabled else "auto_off")
            emit_event("windows_hdr", tr("runner.hdrDisplayHdrAutoHdr", screen, state, source),
                       state=status)
        if enabled and display is True:
            return tr("runner.hdrWarning", PureWindowsPath(path).name, source)
    except (OSError, AttributeError, ct.ArgumentError):
        # A missing preference or unavailable monitor isn't proof of HDR.
        if report:
            emit_event("windows_hdr", tr("runner.hdrCannotCheckGameHdr"), state="unknown")
    return ""


def require_sdr(window: hd.GameWindow, *, report: bool = False) -> None:
    if message := warning(window, report=report):
        print(tr("runner.warningTaskStopped", message), flush=True)
        raise HdrBlocked(message)
