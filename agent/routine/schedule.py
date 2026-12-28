"""Resolve a Windows Task Scheduler trigger before discovering any device."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re

from routine.config import read_json


@dataclass(frozen=True)
class Trigger:
    schedule_id: str
    scheduled_for: str
    reason: str = ""


@dataclass(frozen=True)
class Schedule:
    id: str
    preset: str
    serial: str
    hour: int
    minute: int
    weekdays: list[int]
    utc_offset_minutes: int = 480
    catch_up_minutes: int = 60
    enabled: bool = True
    adb: str = ""
    queue: dict | None = None
    notify_result: bool = False
    retry_count: int = 0
    retry_delay_minutes: int = 3
    name: str = ""
    extra_times: list[int] | None = None

    @property
    def zone(self) -> timezone:
        return timezone(timedelta(minutes=self.utc_offset_minutes))

    @classmethod
    def load(cls, folder: Path, key: str) -> Schedule:
        if not re.fullmatch(r"schedule_[0-9a-f]{32}", key):
            raise ValueError("定时计划 ID 无效")
        raw = read_json(folder / "schedules" / f"{key}.json")
        raw.pop("schema_version")
        try:
            schedule = cls(**raw)
        except TypeError as error:
            raise ValueError("定时计划字段无效") from error
        # The desktop editor counts UTF-16 code units, including surrogate pairs.
        if not isinstance(schedule.name, str) or len(schedule.name.encode("utf-16-le")) > 40 * 2:
            raise ValueError("计划名称最多 40 个字符")
        if (schedule.id != key or type(schedule.enabled) is not bool or type(schedule.notify_result) is not bool
                or not isinstance(schedule.serial, str) or not schedule.serial.strip()
                or not isinstance(schedule.preset, str) or not isinstance(schedule.adb, str)
                or (schedule.preset == "queue") != (schedule.queue is not None)
                or not isinstance(schedule.weekdays, list) or not schedule.weekdays
                or any(type(d) is not int or not 1 <= d <= 7 for d in schedule.weekdays)
                or len(set(schedule.weekdays)) != len(schedule.weekdays)
                or any(type(value) is not int or not lo <= value <= hi for value, lo, hi in (
                    (schedule.hour, 0, 23), (schedule.minute, 0, 59),
                    (schedule.retry_count, 0, 2), (schedule.retry_delay_minutes, 1, 10),
                    (schedule.utc_offset_minutes, -720, 840), (schedule.catch_up_minutes, 0, 1439)))):
            raise ValueError("定时计划的时间、星期、设备或通知补跑选项无效")
        extra = schedule.extra_times
        if extra is not None and (not isinstance(extra, list) or len(extra) > 11
                                  or any(type(t) is not int or not 0 <= t < 1440 for t in extra)
                                  or len(set(extra)) != len(extra) or schedule.hour * 60 + schedule.minute in extra):
            raise ValueError("计划最多设置 12 个不重复的有效时间")
        return schedule

    def trigger(self, now: datetime | None = None) -> Trigger:
        local = (now or datetime.now(timezone.utc)).astimezone(self.zone)

        def latest(minutes: int) -> datetime:
            hour, minute = divmod(minutes, 60)
            at = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
            while at > local or at.isoweekday() not in self.weekdays:
                at -= timedelta(days=1)
            return at

        # Overlapping catch-up windows belong to the most recent occurrence.
        times = [self.hour * 60 + self.minute, *(self.extra_times or [])]
        at = max(latest(t) for t in times)
        reason = ""
        if not self.enabled:
            reason = "计划已停用"
        elif local - at >= timedelta(minutes=self.catch_up_minutes + 1):
            reason = "不在计划补跑窗口内"
        return Trigger(self.id, at.astimezone(timezone.utc).isoformat(), reason)
