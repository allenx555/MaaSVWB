"""GUI stop marker, with a per-child Windows event if the marker cannot be written."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
from pathlib import Path


def stop_requested(marker: Path | None) -> bool:
    if marker is None:
        return False
    if marker.is_file():
        return True
    name = os.environ.get("MAASVWB_STOP_EVENT")
    if not name or os.name != "nt":
        return False
    kernel = ctypes.windll.kernel32
    kernel.OpenEventW.restype = wintypes.HANDLE
    handle = kernel.OpenEventW(0x00100000, False, name)  # SYNCHRONIZE
    if not handle:
        return True  # The owning GUI is gone or inaccessible.
    try:
        return kernel.WaitForSingleObject(wintypes.HANDLE(handle), 0) != 258  # WAIT_TIMEOUT
    finally:
        kernel.CloseHandle(wintypes.HANDLE(handle))
