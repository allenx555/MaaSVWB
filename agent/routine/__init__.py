"""One-shot task queues and durable run records."""

from datetime import datetime, timedelta, timezone
from enum import StrEnum
from hashlib import sha256
from pathlib import Path


class Platform(StrEnum):
    ANDROID = "android"
    WINDOWS = "windows"
    STEAM = "steam"
    EPIC = "epic"

    @property
    def international(self) -> bool:
        return self in (Platform.STEAM, Platform.EPIC)

    @property
    def label(self) -> str:
        if self.international:
            return f"国际服-{self.value.title()}"
        return "高清版" if self.pc else "安卓"

    @property
    def pc(self) -> bool:
        return self != Platform.ANDROID

    @property
    def region(self) -> str:
        return "global" if self.international else "cn"

    def folder(self, root: Path) -> Path:
        return root / self.value if self.pc else root


def game_day() -> str:
    # Chinese client. The mission refresh counter changes over at 04:00 UTC+8.
    return (datetime.now(timezone(timedelta(hours=8))) - timedelta(hours=4)).date().isoformat()


def digest(value: str) -> str:
    return sha256(value.encode()).hexdigest()
