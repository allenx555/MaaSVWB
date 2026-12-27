from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from uuid import uuid4

from routine.config import Plan


class Blocked(Exception):
    """There is no verified safe next action."""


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
            raise Blocked("设备已被其他任务占用或无法加锁") from error
        yield
    finally:
        db.close()


class Journal:
    def __init__(self, folder: Path, plan: Plan, device: str) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        # Host prepares the run, the synchronous Maa callback takes over, then
        # the host finalises after wait(). There is only one writer at a time.
        self.db = sqlite3.connect(folder / "daily.sqlite3", check_same_thread=False)
        self.run_id = uuid4().hex
        self.day = game_day()
        self.account = ""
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
        """)
        with self.db:
            self.db.execute("""INSERT INTO runs(id,device,day,plan,state)
                VALUES (?,?,?,?,'running')""", (self.run_id, self.device, self.day, json.dumps(asdict(plan))))
            self.db.executemany("INSERT INTO items VALUES (?,?,'waiting','')",
                                ((self.run_id, name) for name in plan.tasks))

    def recover_interrupted(self) -> None:
        # Only the owner of the device lock can identify interrupted runs.
        with self.db:
            self.db.execute("""UPDATE items SET state='interrupted' WHERE
                state IN ('waiting','running') AND run_id IN
                (SELECT id FROM runs WHERE device=? AND id<>? AND state='running')""",
                            (self.device, self.run_id))
            self.db.execute("""UPDATE runs SET state='interrupted'
                WHERE device=? AND id<>? AND state='running'""", (self.device, self.run_id))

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

    def reserve(self, name: str, frame: int) -> None:
        self.check_day()
        try:
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                if "pending" in self.operations().values():
                    raise Blocked("仍有奖励待核对，暂不执行其他领取操作")
                self.db.execute("INSERT INTO operations VALUES (?,?,?,'pending',?)",
                                (self.scope, name, self.run_id, f"frame={frame}"))
        except sqlite3.IntegrityError as error:
            raise Blocked("已有同一奖励记录，禁止重复操作") from error

    def confirm(self, name: str, evidence: str) -> None:
        self.check_day()
        with self.db:
            self.db.execute("""INSERT INTO operations VALUES (?,?,?,'confirmed',?)
                ON CONFLICT(scope,name) DO UPDATE SET state='confirmed',evidence=excluded.evidence""",
                            (self.scope, name, self.run_id, evidence))

    def item(self, name: str, state: str, detail: dict) -> None:
        with self.db:
            self.db.execute("UPDATE items SET state=?, detail=? WHERE run_id=? AND item_id=?",
                            (state, json.dumps(detail, ensure_ascii=False), self.run_id, name))

    def finish(self, state: str, result: dict) -> None:
        with self.db:
            self.db.execute("UPDATE runs SET state=?, result=? WHERE id=?",
                            (state, json.dumps(result, ensure_ascii=False), self.run_id))

    def close(self) -> None:
        self.db.close()
