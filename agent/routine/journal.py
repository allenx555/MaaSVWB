from __future__ import annotations

from contextlib import closing, contextmanager, nullcontext
from dataclasses import asdict
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from uuid import uuid4

from routine import Platform, digest, game_day
from routine.config import Plan, data_directory
from routine.device import Blocked, device_key
from routine.schedule import Trigger


def interrupt_scheduled_retry(device: str) -> None:
    """A standalone action owns the device lock but has no journal of its own."""
    path = data_directory() / "daily.sqlite3"
    if device.startswith("win32:") or not path.is_file():
        return
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True, timeout=0)) as db, db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='triggers'").fetchone():
                return
            # Avoid a write lock when only other devices are active.
            candidates = db.execute("""SELECT runs.id FROM runs JOIN triggers ON runs.id=triggers.run_id
                WHERE device=? AND state='running'""", (digest(device_key(device)),)).fetchall()
            for run in candidates:
                updated = db.execute("UPDATE runs SET state='interrupted' WHERE id=? AND state='running'", run)
                if updated.rowcount:
                    db.execute("""UPDATE items SET state='interrupted'
                        WHERE run_id=? AND state IN ('waiting','running')""", run)
    except sqlite3.Error as error:
        raise Blocked("无法核对同一设备的定时补跑，未发送操作") from error


class Journal:
    def __init__(self, folder: Path, plan: Plan, device: str, trigger: Trigger | None = None, *,
                 platform: Platform | None = None) -> None:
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
        self.action_started = False
        self.device = digest(device_key(device))
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS runs(
                id TEXT PRIMARY KEY, device TEXT, day TEXT, plan TEXT,
                state TEXT, started TEXT DEFAULT CURRENT_TIMESTAMP, result TEXT);
            CREATE TABLE IF NOT EXISTS items(
                run_id TEXT, item_id TEXT, state TEXT, detail TEXT, PRIMARY KEY(run_id,item_id));
            CREATE TABLE IF NOT EXISTS triggers(
                schedule_id TEXT, scheduled_for TEXT, run_id TEXT,
                PRIMARY KEY(schedule_id, scheduled_for));
            CREATE TABLE IF NOT EXISTS display_changes(
                device TEXT PRIMARY KEY, run_id TEXT NOT NULL, original TEXT NOT NULL);
        """)
        # Older direct callers only supplied the storage directory.
        self.platform = platform or {p.value: p for p in Platform}.get(
            folder.name.lower(), Platform.ANDROID)
        self.region = self.platform.region
        self._actions: sqlite3.Connection | None = None
        with self.db:
            self.db.execute("""INSERT INTO runs(id,device,day,plan,state)
                VALUES (?,?,?,?,'running')""", (self.run_id, self.device, self.day, json.dumps(asdict(plan))))
            self.db.executemany("INSERT INTO items VALUES (?,?,'waiting','')",
                                ((self.run_id, name) for name in plan.tasks))

    @property
    def actions(self) -> sqlite3.Connection:
        """One private transaction space per run, shared only with its Maa callback."""
        if self._actions is None:
            db = sqlite3.connect(":memory:", check_same_thread=False)
            db.executescript("""
                CREATE TABLE operations(
                    name TEXT PRIMARY KEY, state TEXT NOT NULL, evidence TEXT,
                    dispatch TEXT NOT NULL DEFAULT 'unknown');
                CREATE TABLE matches(
                    id TEXT PRIMARY KEY, mode TEXT NOT NULL, state TEXT NOT NULL, targets TEXT, evidence TEXT,
                    dispatch TEXT NOT NULL DEFAULT 'unknown');
                CREATE UNIQUE INDEX one_pending_match ON matches(state) WHERE state='pending';
            """)
            self._actions = db
        return self._actions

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

    # The startup journal may cover more than one window. Key the change by
    # the actual leased device, and keep the requested size in its original plan.
    def remember_display(self, device: str, original: dict) -> None:
        with self.db:
            self.db.execute("INSERT INTO display_changes VALUES (?,?,?)",
                            (digest(device_key(device)), self.run_id, json.dumps(original)))

    def pending_display(self, device: str) -> tuple[str, dict] | None:
        row = self.db.execute("""SELECT plan, original FROM display_changes d
                                 JOIN runs r ON r.id=d.run_id WHERE d.device=?""",
                              (digest(device_key(device)),)).fetchone()
        if not row:
            return None
        plan, original = map(json.loads, row)
        if not isinstance(plan, dict) or plan.get("restore_resolution") is not True or not isinstance(original, dict):
            raise Blocked("上次分辨率恢复记录无效，请手动核对")
        return plan["resolution"], original

    def forget_display(self, device: str) -> None:
        with self.db:
            self.db.execute("DELETE FROM display_changes WHERE device=?", (digest(device_key(device)),))

    def check_retry(self) -> None:
        self.check_day()
        active = self.db.execute("SELECT state FROM runs WHERE id=?", (self.run_id,)).fetchone()
        if not active or active[0] != "running":
            raise Blocked("等待期间设备已由其他任务接管，已取消补跑")
        if self.action_started:
            raise Blocked("已有操作记录或待核对结果，未补跑")

    def check_day(self) -> None:
        if self.day != game_day():
            raise Blocked("已跨游戏日，请重新扫描")

    def operations(self) -> dict[str, str]:
        return dict(self.actions.execute("SELECT name,state FROM operations"))

    def pending_evidence(self, name: str) -> dict:
        row = self.actions.execute(
            "SELECT evidence FROM operations WHERE name=? AND state='pending'", (name,)).fetchone()
        return json.loads(row[0]) if row else {}

    @contextmanager
    def preparing(self):
        """An interruption before commit rolls back only this reservation."""
        previous = self.action_started
        try:
            with self.actions:
                self.actions.execute("BEGIN IMMEDIATE")
                self.check_day()
                yield
        except BaseException:
            self.action_started = previous
            raise

    def finish_dispatch(self, operation: str | None, attempt: str | None, *, sent: bool) -> None:
        """Only undo a reservation if the caller knows the request was never sent."""
        table, column, key = ("operations", "name", operation) if operation else ("matches", "id", attempt)
        statement = f"UPDATE {table} SET dispatch='sent'" if sent else f"DELETE FROM {table}"
        with self.actions:
            updated = self.actions.execute(
                f"{statement} WHERE {column}=? AND state='pending' AND dispatch='unknown'",
                (key,))
            if updated.rowcount != 1:
                raise Blocked("派发记录与本次操作不一致")

    def reserve(self, name: str, frame: int, *, evidence: dict | None = None) -> None:
        try:
            with nullcontext() if self.actions.in_transaction else self.preparing():
                if self.pending_match() or "pending" in self.operations().values():
                    raise Blocked("上次操作结果待核对，暂不执行其他领取或变更操作")
                self.actions.execute("""INSERT INTO operations(name,state,evidence)
                    VALUES (?,'pending',?)""",
                    (name, json.dumps(dict(evidence or {}, frame=frame))))
                self.action_started = True
        except sqlite3.IntegrityError as error:
            raise Blocked("已有同一操作记录，禁止重复操作") from error

    def mark_attempted(self, name: str) -> None:
        """A stable unchanged page permits other work, never a second attempt."""
        self.check_day()
        with self.actions:
            updated = self.actions.execute("""UPDATE operations SET state='attempted'
                WHERE name=? AND state='pending'""",
                (name,))
            if updated.rowcount != 1:
                raise Blocked("操作记录与本次运行不一致")

    def confirm(self, name: str, evidence: str) -> None:
        self.check_day()
        with self.actions:
            self.actions.execute("""INSERT INTO operations(name,state,evidence) VALUES (?,'confirmed',?)
                ON CONFLICT(name) DO UPDATE SET state='confirmed',evidence=excluded.evidence""",
                (name, evidence))

    def pending_match(self) -> tuple[str, dict] | None:
        row = self.actions.execute("SELECT id,targets FROM matches WHERE state='pending'").fetchone()
        return (row[0], json.loads(row[1])) if row else None

    def dungeon_completed(self) -> bool:
        self.check_day()
        states = {row[0] for row in self.actions.execute(
            "SELECT DISTINCT state FROM matches WHERE mode='dungeon'")}
        if "victory" in states:
            return True
        # Mission progress allows planning the remaining goals, but cannot
        # establish a settlement or justify another attempt in this run.
        if "reconciled" in states:
            raise Blocked("仅核实了任务进度，未确认地城胜利，本轮不重复开局")
        return False

    def begin_match(self, mode: str, targets: dict) -> str:
        attempt = uuid4().hex
        with nullcontext() if self.actions.in_transaction else self.preparing():
            if self.pending_match() or "pending" in self.operations().values():
                raise Blocked("上次操作结果待核对，禁止继续开局")
            if mode == "dungeon" and not targets and self.dungeon_completed():
                raise Blocked("本轮已有地城胜场，不重复开局")
            self.actions.execute("""INSERT INTO matches(id,mode,state,targets,evidence)
                VALUES (?,?,'pending',?,'')""", (attempt, mode, json.dumps(targets)))
            self.action_started = True
        return attempt

    def end_match(self, attempt: str, outcome: str, evidence: dict) -> None:
        self.check_day()
        with self.actions:
            written = self.actions.execute(
                "UPDATE matches SET state=?,evidence=? WHERE id=? AND state='pending'",
                (outcome, json.dumps(evidence), attempt))
            if written.rowcount != 1:
                raise Blocked("未找到与本次结算匹配的待确认对局")

    def item(self, name: str, state: str, detail: dict) -> None:
        with self.db:
            self.db.execute("UPDATE items SET state=?, detail=? WHERE run_id=? AND item_id=? AND state<>'interrupted'",
                            (state, json.dumps(detail, ensure_ascii=False), self.run_id, name))

    def finish(self, state: str, result: dict, *, export: bool = True) -> None:
        with self.db:
            self.db.execute("UPDATE runs SET state=?, result=? WHERE id=? AND state='running'",
                            (state, json.dumps(result, ensure_ascii=False), self.run_id))
        if export:
            results = self.folder / "results"
            results.mkdir(parents=True, exist_ok=True)
            document = dict(schema_version=1, run_id=self.run_id, started=self.started, platform=self.platform,
                            finished=datetime.now(timezone.utc).isoformat(), plan=asdict(self.plan),
                            schedule_id=self.trigger.schedule_id if self.trigger else None,
                            scheduled_for=self.trigger.scheduled_for if self.trigger else None, **result)
            temporary = results / f"{self.run_id}.tmp"
            temporary.write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8")
            temporary.replace(results / f"{self.run_id}.json")

    def close(self) -> None:
        if self._actions is not None:
            self._actions.close()
        self.db.close()
