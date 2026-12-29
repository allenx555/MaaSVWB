from __future__ import annotations

from contextlib import closing, contextmanager, nullcontext
from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
from uuid import uuid4

from routine import Platform, digest, game_day
from routine.accounts import open_accounts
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
        self.account = ""
        self.action_started = False
        self.device = digest(device_key(device))
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS runs(
                id TEXT PRIMARY KEY, device TEXT, account TEXT, day TEXT, plan TEXT,
                state TEXT, started TEXT DEFAULT CURRENT_TIMESTAMP, result TEXT);
            CREATE TABLE IF NOT EXISTS items(
                run_id TEXT, item_id TEXT, state TEXT, detail TEXT, PRIMARY KEY(run_id,item_id));
            CREATE TABLE IF NOT EXISTS triggers(
                schedule_id TEXT, scheduled_for TEXT, run_id TEXT,
                PRIMARY KEY(schedule_id, scheduled_for));
            CREATE TABLE IF NOT EXISTS display_changes(
                device TEXT PRIMARY KEY, run_id TEXT NOT NULL, original TEXT NOT NULL);
        """)
        # Only the two NetEase clients share account identities and legacy imports.
        # Older direct callers only supplied the storage directory.
        self.platform = platform or {"windows": Platform.WINDOWS, "steam": Platform.STEAM}.get(
            folder.name.lower(), Platform.ANDROID)
        self.region = self.platform.region
        self._account_root = folder.parent if self.platform == Platform.WINDOWS else folder
        self._accounts: sqlite3.Connection | None = None
        self._account_lock: sqlite3.Connection | None = None
        self._retry_account = ""
        self._retry_operations: dict[str, str] = {}
        self._other_matches = 0
        with self.db:
            self.db.execute("""INSERT INTO runs(id,device,day,plan,state)
                VALUES (?,?,?,?,'running')""", (self.run_id, self.device, self.day, json.dumps(asdict(plan))))
            self.db.executemany("INSERT INTO items VALUES (?,?,'waiting','')",
                                ((self.run_id, name) for name in plan.tasks))

    @property
    def accounts(self) -> sqlite3.Connection:
        # Batch solutions, connection failures and schedule diagnostics have no
        # account actions. They never need to open or migrate the shared ledger.
        if self._accounts is None:
            self._accounts = open_accounts(self._account_root)
        return self._accounts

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
        account = self._retry_account or self.account
        if account:
            scope = f"{self.region}/{account}/{self.day}"
            operations = self._operations(scope)
            if "pending" in operations.values() or self._pending_match(scope):
                raise Blocked("已有操作记录或待核对结果，未补跑")
            if self._retry_account and (operations != self._retry_operations
                                        or self._completed_elsewhere(scope) != self._other_matches):
                raise Blocked("等待期间其他任务已更新账号进度，请重新扫描，未补跑")

    def _check_account(self, account: str) -> None:
        expected = self._retry_account or self.account
        if not account or expected and account != expected:
            raise Blocked("账号标识缺失或已变化，停止输入")

    def bind(self, account: str) -> None:
        self._check_account(account)
        if not self.account and not self._retry_account:
            scope = f"{self.region}/{account}/{self.day}"
            first = date.fromisoformat(self.day) - timedelta(days=6)
            if self.accounts.execute("""SELECT 1 FROM import_conflicts WHERE scope=? OR
                    (name='park_guild_emote' AND scope BETWEEN ? AND ?) LIMIT 1""",
                    (scope, f"{self.region}/{account}/{first}", scope)).fetchone():
                raise Blocked("旧版账号记录冲突，请先核对两端日常记录")
            self._other_matches = self._completed_elsewhere(scope)
            with self.db:
                self.db.execute("UPDATE runs SET account=? WHERE id=?", (account, self.run_id))
        self.account = account

    def bind_active(self, account: str) -> None:
        """Hold the account across observations, controller calls and settlement.

        The ledger transaction only serializes individual writes. A second
        navigator must not interpret a live session's progress as crash recovery.
        The host releases this lock after draining the attempt's callbacks.
        Process termination also releases the OS lock.
        """
        self._check_account(account)
        if self._account_lock is not None:
            return
        path = self._account_root / f"account-{digest(self.region + '/' + account)}.lock"
        lock = sqlite3.connect(path, timeout=0, check_same_thread=False)
        try:
            lock.execute("BEGIN EXCLUSIVE")
        except sqlite3.Error as error:
            lock.close()
            raise Blocked("该账号正在其他任务中执行或无法加锁，已停止") from error
        try:
            # Progress may have changed between device lookup and the first
            # stable observation. Only publish an account after rechecking it.
            if self._retry_account:
                self.check_retry()
            self.bind(account)
        except BaseException:
            lock.close()
            raise
        self._account_lock = lock

    def release_account(self, *, retry: bool = False) -> None:
        """An old identity constrains a retry but cannot authorize any input."""
        try:
            if retry and self.account and not self.action_started:
                self._retry_account = self.account
                self._retry_operations = self.operations()
        finally:
            self.account = ""
            if self._account_lock is not None:
                self._account_lock.close()
                self._account_lock = None

    def check_day(self) -> None:
        if self.day != game_day():
            raise Blocked("已跨游戏日，请重新扫描")

    @property
    def scope(self) -> str:
        if not self.account:
            raise Blocked("账号尚未核对")
        return f"{self.region}/{self.account}/{self.day}"

    def operations(self) -> dict[str, str]:
        return self._operations(self.scope)

    def _operations(self, scope: str) -> dict[str, str]:
        return dict(self.accounts.execute("SELECT name,state FROM operations WHERE scope=?", (scope,)))

    def guild_emote_state(self, days_left: int | None) -> str | None:
        """Include old daily reservations, even after a disconnect or device change."""
        today = date.fromisoformat(self.day)
        first = today - timedelta(days=6)
        row = self.accounts.execute("""SELECT scope,state,evidence FROM operations
            WHERE scope BETWEEN ? AND ? AND name='park_guild_emote'
            ORDER BY scope DESC LIMIT 1""", (f"{self.region}/{self.account}/{first}", self.scope)).fetchone()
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
        pending = self.accounts.execute("""SELECT o.name FROM operations o
            WHERE o.state='pending' AND o.name IN ('free_pack','park_key','gift_box','free_pass')
            AND o.scope LIKE ?""", (f"{self.region}/%/{self.day}",))
        return any(("daily_free_pack" if name == "free_pack" else name) in self.plan.tasks
                   for name, in pending)

    def pending_evidence(self, name: str) -> dict:
        row = self.accounts.execute("SELECT evidence FROM operations WHERE scope=? AND name=? AND state='pending'",
                                    (self.scope, name)).fetchone()
        if not row:
            return {}
        try:
            evidence = json.loads(row[0])
        except (TypeError, ValueError):
            return {}  # Older reservations only had a frame number.
        return evidence if isinstance(evidence, dict) else {}

    @contextmanager
    def preparing(self):
        """An interruption before commit rolls back only this reservation."""
        previous = self.action_started
        try:
            with self.accounts:
                self.accounts.execute("BEGIN IMMEDIATE")
                self.check_day()
                yield
        except BaseException:
            self.action_started = previous
            raise

    def finish_dispatch(self, operation: str | None, attempt: str | None, *, sent: bool) -> None:
        """Only undo a reservation if the caller knows the request was never sent."""
        table, column, key = ("operations", "name", operation) if operation else ("matches", "id", attempt)
        statement = f"UPDATE {table} SET dispatch='sent'" if sent else f"DELETE FROM {table}"
        with self.accounts:
            updated = self.accounts.execute(
                f"{statement} WHERE scope=? AND run_id=? AND {column}=? AND state='pending' AND dispatch='unknown'",
                (self.scope, self.run_id, key))
            if updated.rowcount != 1:
                raise Blocked("派发记录与本次操作不一致")

    def reserve(self, name: str, frame: int, *, evidence: dict | None = None) -> None:
        try:
            with nullcontext() if self.accounts.in_transaction else self.preparing():
                if name == "park_guild_emote" and self.guild_emote_state((evidence or {}).get("weekly_days_left")):
                    raise Blocked("本周已有公会表情发送记录，未重复操作")
                if self.pending_match() or "pending" in self.operations().values():
                    raise Blocked("上次操作结果待核对，暂不执行其他领取或变更操作")
                self.accounts.execute("""INSERT INTO operations(scope,name,run_id,state,evidence)
                    VALUES (?,?,?,'pending',?)""",
                    (self.scope, name, self.run_id, json.dumps(dict(evidence or {}, frame=frame))))
                self.action_started = True
        except sqlite3.IntegrityError as error:
            raise Blocked("已有同一操作记录，禁止重复操作") from error

    def mark_attempted(self, name: str) -> None:
        """A stable unchanged page permits other work, never a second attempt."""
        self.check_day()
        with self.accounts:
            updated = self.accounts.execute("""UPDATE operations SET state='attempted'
                WHERE scope=? AND run_id=? AND name=? AND state='pending'""",
                (self.scope, self.run_id, name))
            if updated.rowcount != 1:
                raise Blocked("操作记录与本次运行不一致")

    def confirm(self, name: str, evidence: str) -> None:
        self.check_day()
        with self.accounts:
            self.accounts.execute("""INSERT INTO operations(scope,name,run_id,state,evidence) VALUES (?,?,?,'confirmed',?)
                ON CONFLICT(scope,name) DO UPDATE SET state='confirmed',evidence=excluded.evidence""",
                (self.scope, name, self.run_id, evidence))

    def pending_match(self) -> tuple[str, dict] | None:
        return self._pending_match(self.scope)

    def _pending_match(self, scope: str) -> tuple[str, dict] | None:
        row = self.accounts.execute("SELECT id,targets FROM matches WHERE scope=? AND state='pending'",
                                    (scope,)).fetchone()
        return (row[0], json.loads(row[1])) if row else None

    def dungeon_completed(self) -> bool:
        self.check_day()
        states = {row[0] for row in self.accounts.execute(
            "SELECT DISTINCT state FROM matches WHERE scope=? AND mode='dungeon'", (self.scope,))}
        if "victory" in states:
            return True
        # Mission progress allows planning the remaining goals, but cannot
        # establish a settlement or a fresh entitlement to the daily match.
        if "reconciled" in states:
            raise Blocked("仅核实了任务进度，未确认地城胜利，今日不重复开局")
        return False

    def _completed_elsewhere(self, scope: str) -> int:
        return self.accounts.execute("""SELECT COUNT(*) FROM matches
            WHERE scope=? AND run_id<>? AND state<>'pending'""", (scope, self.run_id)).fetchone()[0]

    def begin_match(self, mode: str, targets: dict) -> str:
        attempt = uuid4().hex
        with nullcontext() if self.accounts.in_transaction else self.preparing():
            if self.pending_match() or "pending" in self.operations().values():
                raise Blocked("上次操作结果待核对，禁止继续开局")
            if mode == "dungeon" and not targets and self.dungeon_completed():
                raise Blocked("今日地城已由其他任务完成，不重复开局")
            if self._completed_elsewhere(self.scope) != self._other_matches:
                raise Blocked("其他任务已更新本账号的对局记录，请重新扫描后再开局")
            self.accounts.execute("""INSERT INTO matches(id,run_id,scope,mode,state,targets,evidence)
                VALUES (?,?,?,?,'pending',?,'')""",
                (attempt, self.run_id, self.scope, mode, json.dumps(targets)))
            self.action_started = True
        return attempt

    def end_match(self, attempt: str, outcome: str, evidence: dict) -> None:
        self.check_day()
        with self.accounts:
            written = self.accounts.execute(
                "UPDATE matches SET state=?,evidence=? WHERE id=? AND scope=? AND state='pending'",
                (outcome, json.dumps(evidence), attempt, self.scope))
            if written.rowcount != 1:
                raise Blocked("单局记录与账号或游戏日不一致")
            if outcome == "reconciled":
                self._other_matches = self._completed_elsewhere(self.scope)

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
        self.release_account()
        if self._accounts is not None:
            self._accounts.close()
        self.db.close()
