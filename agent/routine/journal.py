from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from uuid import uuid4

from routine.config import Plan
from routine.schedule import Trigger


class Blocked(Exception):
    """There is no verified safe next action."""


class Transient(Blocked):
    """A temporary availability problem, never an ambiguous game action."""


class Cancelled(Exception):
    pass


def game_day() -> str:
    # Chinese client. The mission refresh counter changes over at 04:00 UTC+8.
    return (datetime.now(timezone(timedelta(hours=8))) - timedelta(hours=4)).date().isoformat()


def digest(value: str) -> str:
    return sha256(value.encode()).hexdigest()


@contextmanager
def device_lock(folder: Path, device: str):
    """An OS-backed lock released even on process termination. No stale PID cleanup."""
    folder.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(folder / f"device-{digest(device)}.lock", timeout=0)
    try:
        try:
            db.execute("BEGIN EXCLUSIVE")
        except sqlite3.OperationalError as error:
            if getattr(error, "sqlite_errorcode", None) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                raise Transient("设备正由其他任务使用") from error
            raise Blocked("设备已被其他任务占用或无法加锁") from error
        yield
    finally:
        db.close()


class Journal:
    def __init__(self, folder: Path, plan: Plan, device: str, trigger: Trigger | None = None) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        # Host prepares the run, the synchronous Maa callback takes over, then
        # the host finalises after wait(). There is only one writer at a time.
        self.db = sqlite3.connect(folder / "daily.sqlite3", check_same_thread=False)
        self.run_id = uuid4().hex
        self.folder = folder
        self.trigger = trigger
        self.started = datetime.now(timezone.utc).isoformat()
        self.plan = plan
        self.day = game_day()
        self.account = ""
        self.action_started = False
        self.device = digest(device)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS runs(
                id TEXT PRIMARY KEY, device TEXT, account TEXT, day TEXT, plan TEXT,
                state TEXT, started TEXT DEFAULT CURRENT_TIMESTAMP, result TEXT);
            CREATE TABLE IF NOT EXISTS items(
                run_id TEXT, item_id TEXT, state TEXT, detail TEXT, PRIMARY KEY(run_id,item_id));
            CREATE TABLE IF NOT EXISTS operations(
                scope TEXT, name TEXT, run_id TEXT, state TEXT, evidence TEXT,
                PRIMARY KEY(scope,name));
            CREATE TABLE IF NOT EXISTS matches(
                id TEXT PRIMARY KEY, run_id TEXT, scope TEXT, mode TEXT, state TEXT,
                targets TEXT, evidence TEXT);
            CREATE UNIQUE INDEX IF NOT EXISTS one_pending_match ON matches(scope) WHERE state='pending';
            CREATE TABLE IF NOT EXISTS triggers(
                schedule_id TEXT, scheduled_for TEXT, run_id TEXT,
                PRIMARY KEY(schedule_id, scheduled_for));
        """)
        with self.db:
            self.db.execute("""INSERT INTO runs(id,device,day,plan,state)
                VALUES (?,?,?,?,'running')""", (self.run_id, self.device, self.day, json.dumps(asdict(plan))))
            self.db.executemany("INSERT INTO items VALUES (?,?,'waiting','')",
                                ((self.run_id, name) for name in plan.tasks))

    def reserve_trigger(self) -> None:
        if not self.trigger:
            return
        if self.trigger.reason:
            raise Blocked(self.trigger.reason)
        with self.db:
            entry = self.db.execute("INSERT OR IGNORE INTO triggers VALUES (?,?,?)",
                                    (self.trigger.schedule_id, self.trigger.scheduled_for, self.run_id))
            if entry.rowcount != 1:
                raise Blocked("该计划时段已触发，未重复运行")

    def recover_interrupted(self) -> None:
        # Only the owner of the device lock can identify interrupted runs.
        with self.db:
            self.db.execute("""UPDATE items SET state='interrupted' WHERE
                state IN ('waiting','running') AND run_id IN
                (SELECT id FROM runs WHERE device=? AND id<>? AND state='running')""",
                            (self.device, self.run_id))
            self.db.execute("""UPDATE runs SET state='interrupted'
                WHERE device=? AND id<>? AND state='running'""", (self.device, self.run_id))

    def check_retry(self) -> None:
        self.check_day()
        active = self.db.execute("SELECT state FROM runs WHERE id=?", (self.run_id,)).fetchone()
        if not active or active[0] != "running":
            raise Blocked("等待期间设备已由其他任务接管，已取消补跑")
        if self.action_started or (self.account and (self.pending_match() or "pending" in self.operations().values())):
            raise Blocked("已有操作记录或待核对结果，未补跑")

    def bind(self, account: str) -> None:
        if not account or self.account and account != self.account:
            raise Blocked("账号标识缺失或已变化，停止输入")
        if not self.account:
            self.account = account
            with self.db:
                self.db.execute("UPDATE runs SET account=? WHERE id=?", (account, self.run_id))

    def check_day(self) -> None:
        if self.day != game_day():
            raise Blocked("已跨游戏日，请重新扫描")

    @property
    def scope(self) -> str:
        if not self.account:
            raise Blocked("账号尚未核对")
        return f"cn/{self.account}/{self.day}"

    def operations(self) -> dict[str, str]:
        return dict(self.db.execute("SELECT name,state FROM operations WHERE scope=?", (self.scope,)))

    def guild_emote_state(self, days_left: int | None) -> str | None:
        """Include old daily reservations, even after a disconnect or device change."""
        today = date.fromisoformat(self.day)
        first = today - timedelta(days=6)
        row = self.db.execute("""SELECT scope,state,evidence FROM operations
            WHERE scope BETWEEN ? AND ? AND name='park_guild_emote'
            ORDER BY scope DESC LIMIT 1""", (f"cn/{self.account}/{first}", self.scope)).fetchone()
        if not row:
            return None
        scope, state, raw = row
        elapsed = (today - date.fromisoformat(scope.rsplit("/", 1)[1])).days
        if elapsed and days_left is not None:
            try:
                previous = json.loads(raw).get("weekly_days_left")
            except (ValueError, TypeError, AttributeError):
                previous = None
            # The two projected reset dates must be a week apart. Missing
            # counters or legacy evidence fall back to seven game days.
            if isinstance(previous, int) and elapsed + days_left - previous == 7:
                return None
        return state

    def has_pending_receipt(self) -> bool:
        # A restarted Windows client can have a different PID/HWND. This hint
        # only requests a read. Recovery checks the bound account and evidence.
        pending = self.db.execute("""SELECT o.name FROM operations o JOIN runs r ON r.id=o.run_id
            WHERE o.state='pending' AND o.name IN ('free_pack','park_key','gift_box','free_pass')
            AND r.day=?""", (self.day,))
        return any(("daily_free_pack" if name == "free_pack" else name) in self.plan.tasks
                   for name, in pending)

    def pending_evidence(self, name: str) -> dict:
        row = self.db.execute("SELECT evidence FROM operations WHERE scope=? AND name=? AND state='pending'",
                              (self.scope, name)).fetchone()
        if not row:
            return {}
        try:
            evidence = json.loads(row[0])
        except (TypeError, ValueError):
            return {}  # Older reservations only had a frame number.
        return evidence if isinstance(evidence, dict) else {}

    def reserve(self, name: str, frame: int, *, evidence: dict | None = None) -> None:
        self.check_day()
        try:
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                if name == "park_guild_emote" and self.guild_emote_state((evidence or {}).get("weekly_days_left")):
                    raise Blocked("本周已有公会表情发送记录，未重复操作")
                if self.pending_match() or "pending" in self.operations().values():
                    raise Blocked("上次操作结果待核对，暂不执行其他领取或变更操作")
                self.db.execute("INSERT INTO operations VALUES (?,?,?,'pending',?)",
                                (self.scope, name, self.run_id, json.dumps(dict(evidence or {}, frame=frame))))
                self.action_started = True
        except sqlite3.IntegrityError as error:
            raise Blocked("已有同一操作记录，禁止重复操作") from error

    def mark_attempted(self, name: str) -> None:
        """A stable unchanged page permits other work, never a second attempt."""
        self.check_day()
        with self.db:
            updated = self.db.execute("""UPDATE operations SET state='attempted'
                WHERE scope=? AND run_id=? AND name=? AND state='pending'""",
                                      (self.scope, self.run_id, name))
            if updated.rowcount != 1:
                raise Blocked("操作记录与本次运行不一致")

    def confirm(self, name: str, evidence: str) -> None:
        self.check_day()
        with self.db:
            self.db.execute("""INSERT INTO operations VALUES (?,?,?,'confirmed',?)
                ON CONFLICT(scope,name) DO UPDATE SET state='confirmed',evidence=excluded.evidence""",
                            (self.scope, name, self.run_id, evidence))

    def pending_match(self) -> tuple[str, dict] | None:
        row = self.db.execute("SELECT id,targets FROM matches WHERE scope=? AND state='pending'",
                              (self.scope,)).fetchone()
        return (row[0], json.loads(row[1])) if row else None

    def dungeon_completed(self) -> bool:
        self.check_day()
        return self.db.execute("""SELECT 1 FROM matches WHERE scope=? AND mode='dungeon'
            AND state IN ('victory','defeat','settled') LIMIT 1""", (self.scope,)).fetchone() is not None

    def begin_match(self, mode: str, targets: dict) -> str:
        self.check_day()
        attempt = uuid4().hex
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if self.pending_match() or "pending" in self.operations().values():
                raise Blocked("上次操作结果待核对，禁止继续开局")
            if mode == "dungeon" and not targets and self.dungeon_completed():
                raise Blocked("今日地城已由其他任务完成，不重复开局")
            self.db.execute("INSERT INTO matches VALUES (?,?,?,?,'pending',?,'')",
                            (attempt, self.run_id, self.scope, mode, json.dumps(targets)))
            self.action_started = True
        return attempt

    def end_match(self, attempt: str, outcome: str, evidence: dict) -> None:
        self.check_day()
        with self.db:
            written = self.db.execute(
                "UPDATE matches SET state=?,evidence=? WHERE id=? AND scope=? AND state='pending'",
                (outcome, json.dumps(evidence), attempt, self.scope))
            if written.rowcount != 1:
                raise Blocked("单局记录与账号或游戏日不一致")

    def item(self, name: str, state: str, detail: dict) -> None:
        with self.db:
            self.db.execute("UPDATE items SET state=?, detail=? WHERE run_id=? AND item_id=?",
                            (state, json.dumps(detail, ensure_ascii=False), self.run_id, name))

    def finish(self, state: str, result: dict, *, export: bool = True) -> None:
        with self.db:
            self.db.execute("UPDATE runs SET state=?, result=? WHERE id=?",
                            (state, json.dumps(result, ensure_ascii=False), self.run_id))
        if export:
            results = self.folder / "results"
            results.mkdir(parents=True, exist_ok=True)
            document = dict(schema_version=1, run_id=self.run_id, started=self.started,
                            finished=datetime.now(timezone.utc).isoformat(), plan=asdict(self.plan),
                            schedule_id=self.trigger.schedule_id if self.trigger else None,
                            scheduled_for=self.trigger.scheduled_for if self.trigger else None, **result)
            temporary = results / f"{self.run_id}.tmp"
            temporary.write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8")
            temporary.replace(results / f"{self.run_id}.json")

    def close(self) -> None:
        self.db.close()
