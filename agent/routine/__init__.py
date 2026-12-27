"""One-shot task queues and durable run records."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256


def game_day() -> str:
    # Chinese client. The mission refresh counter changes over at 04:00 UTC+8.
    return (datetime.now(timezone(timedelta(hours=8))) - timedelta(hours=4)).date().isoformat()


def digest(value: str) -> str:
    return sha256(value.encode()).hexdigest()
