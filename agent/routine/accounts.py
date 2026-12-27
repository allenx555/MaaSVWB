"""One account ledger per installation. Device histories remain platform-local."""
from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import sqlite3

from routine.device import Blocked


def _import_legacy(db: sqlite3.Connection, path: Path, platform: str) -> None:
    if not path.exists():
        return
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as old:
        old.execute("BEGIN")
        if old.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise Blocked("旧日常数据库检查失败，已停止迁移")
        tables = {row[0] for row in old.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for name, columns in (
            ("operations", "scope,name,run_id,state,evidence"),
            ("matches", "id,run_id,scope,mode,state,targets,evidence"),
        ):
            if name not in tables:
                continue
            for row in old.execute(f"SELECT {columns} FROM {name}"):
                scope, key = row[:2] if name == "operations" else (row[2], "match")
                required = row[:4] if name == "operations" else row[:6]
                if not all(required):
                    raise Blocked("旧日常记录缺少必要字段，已停止迁移")
                try:
                    values = ",".join("?" for _ in row)
                    db.execute(f"INSERT INTO {name}({columns}) VALUES ({values})", row)
                except sqlite3.IntegrityError:
                    # Primary key collision or two pending matches. Never silently
                    # replace unresolved evidence with a more optimistic outcome.
                    db.execute("INSERT INTO import_conflicts VALUES (?,?,?,?)",
                               (scope, key, platform, json.dumps(row)))


def _merge_confirmations(db: sqlite3.Connection) -> None:
    """Both v1 and fresh imports load Android first, then Windows."""
    db.execute("""CREATE TABLE merged_operations(
        scope TEXT, name TEXT, android_run_id TEXT, windows_run_id TEXT, evidence TEXT)""")
    collisions = db.execute("""SELECT c.rowid,c.record,o.scope,o.name,o.run_id,o.evidence
        FROM import_conflicts c JOIN operations o USING(scope,name)
        WHERE c.platform='windows' AND c.name!='match' AND o.state='confirmed'""").fetchall()
    for rowid, record, scope, name, android, evidence in collisions:
        try:
            other = json.loads(record)
        except (TypeError, ValueError):
            continue  # Unreadable evidence stays blocking.
        if not isinstance(other, list) or len(other) != 5:
            continue
        windows = other[2]
        if (not all(isinstance(value, str) and value.strip() for value in (android, windows, evidence))
                or evidence.strip().lower() in {"{}", "[]", "null", "unknown"}
                or other != [scope, name, windows, "confirmed", evidence]):
            continue
        db.execute("INSERT INTO merged_operations VALUES (?,?,?,?,?)", (scope, name, android, windows, evidence))
        db.execute("DELETE FROM import_conflicts WHERE rowid=?", (rowid,))


def open_accounts(root: Path) -> sqlite3.Connection:
    db = sqlite3.connect(root / "accounts.sqlite3", check_same_thread=False)
    try:
        with db:
            # Both launchers can be first after an update. Schema, both imports
            # and the version marker commit together or are retried together.
            db.execute("BEGIN IMMEDIATE")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 2:
                return db
            if version not in (0, 1):
                raise Blocked("账号记录版本不受支持，请使用匹配版本的程序")
            if version == 0:
                db.execute("""CREATE TABLE operations(
                    scope TEXT NOT NULL, name TEXT NOT NULL, run_id TEXT NOT NULL, state TEXT NOT NULL,
                    evidence TEXT, dispatch TEXT NOT NULL DEFAULT 'unknown', PRIMARY KEY(scope,name))""")
                db.execute("""CREATE TABLE matches(
                    id TEXT PRIMARY KEY, run_id TEXT NOT NULL, scope TEXT NOT NULL, mode TEXT NOT NULL,
                    state TEXT NOT NULL, targets TEXT, evidence TEXT, dispatch TEXT NOT NULL DEFAULT 'unknown')""")
                db.execute("CREATE UNIQUE INDEX one_pending_match ON matches(scope) WHERE state='pending'")
                db.execute("CREATE TABLE import_conflicts(scope TEXT, name TEXT, platform TEXT, record TEXT)")
                _import_legacy(db, root / "daily.sqlite3", "android")
                _import_legacy(db, root / "windows" / "daily.sqlite3", "windows")
            _merge_confirmations(db)
            db.execute("PRAGMA user_version = 2")
        return db
    except sqlite3.Error as error:
        db.close()
        raise Blocked("无法打开或迁移账号记录，请检查两端日常数据库和备份") from error
    except BaseException:
        db.close()
        raise
