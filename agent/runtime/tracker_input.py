"""Private, one-way stdin channel used only by the desktop's standalone observer."""

from __future__ import annotations

import json
import os
from queue import Empty, Queue
from threading import Thread
from typing import Any


class TrackerInput:
    def __init__(self) -> None:
        self._commands: Queue[dict[str, Any]] = Queue(maxsize=64)

    def start(self) -> None:
        if os.environ.get("MAASVWB_TRACKER_INPUT") == "1":
            Thread(target=self._read, daemon=True, name="deck-edits").start()

    def _read(self) -> None:
        # Raw reads do not hold Python's buffered stdin lock during shutdown.
        pending = b""
        try:
            while chunk := os.read(0, 4096):
                lines = (pending + chunk).split(b"\n")
                pending = lines.pop()
                if len(pending) > 8192:
                    return
                for line in lines:
                    try:
                        value = json.loads(line)
                    except (ValueError, RecursionError):
                        continue
                    if isinstance(value, dict) and isinstance(value.get("kind"), str):
                        self._commands.put(value)
        except OSError:
            return

    def poll(self) -> dict[str, Any] | None:
        try:
            return self._commands.get_nowait()
        except Empty:
            return None
