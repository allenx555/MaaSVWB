from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import sqlite3
import subprocess
import sys
from threading import Barrier, Event
from unittest.mock import Mock, patch

from test_daily import DailyReplayCase, ROOT, card, park_card, step, word
from daily.tasks import DailyTasks
from routine import digest, game_day
from routine.device import Blocked, Cancelled, Transient
from routine.journal import Journal
from routine.runner import RoutineRunner
from runtime.backend import MaaBackend
from runtime.navigation import LiveScreen, Navigator, Replay


class AccountTests(DailyReplayCase):
    def setUp(self):
        super().setUp()
        self.plan = self.catalog.queue({"tasks": ["park_key", "park_guild_emote", "dungeon_once"]})
        self.windows = self.folder / "windows"
        self.account = digest("000000000001")

    def journal(self, folder, account=None):
        journal = Journal(folder, self.plan, "win32:startup" if folder == self.windows else "adb")
        self.addCleanup(journal.close)
        journal.bind(account or self.account)
        return journal

    def test_both_platforms_see_one_weekly_emote_and_one_match(self):
        android = self.journal(self.folder)
        android.reserve("park_guild_emote", 1, evidence={"weekly_days_left": 2})
        android.mark_attempted("park_guild_emote")
        windows = self.journal(self.windows)
        self.assertEqual(windows.guild_emote_state(2), "attempted")
        with self.assertRaises(Blocked):
            windows.reserve("park_guild_emote", 2, evidence={"weekly_days_left": 2})
        attempt = windows.begin_match("dungeon", {})
        with self.assertRaises(Blocked):
            android.begin_match("dungeon", {})
        with self.assertRaises(Blocked):
            android.reserve("park_key", 3)
        windows.end_match(attempt, "victory", {})
        self.assertTrue(android.dungeon_completed())
        with self.assertRaises(Blocked):
            android.begin_match("dungeon", {})
        other = self.journal(self.windows, digest("another"))
        self.assertFalse(other.dungeon_completed())
        other.reserve("park_guild_emote", 2, evidence={"weekly_days_left": 2})
        self.assertEqual(android.db.execute("SELECT count(*) FROM runs").fetchone(), (1,))
        self.assertEqual(windows.db.execute("SELECT count(*) FROM runs").fetchone(), (2,))

    def test_two_simultaneous_claims_only_one_reserves(self):
        barrier = Barrier(2)

        def reserve(folder):
            with closing(Journal(folder, self.plan, "test")) as journal:
                journal.bind(self.account)
                barrier.wait(timeout=5)
                try:
                    journal.reserve("park_key", 1)
                    return True
                except Blocked:
                    return False

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(pool.map(reserve, [self.folder, self.windows]), [True, False])
        self.assertTrue(self.journal(self.windows).has_pending_receipt())
        self.assertTrue(self.journal(self.folder).has_pending_receipt())

    def test_other_platform_settles_while_mission_is_being_prepared(self):
        android = self.journal(self.folder)
        windows = self.journal(self.windows)
        targets = {"spell": 3}
        attempt = android.begin_match("dungeon", targets)
        android.end_match(attempt, "victory", {})
        with self.assertRaisesRegex(Blocked, "重新扫描"):
            windows.begin_match("dungeon", targets)
        self.journal(self.windows).begin_match("dungeon", {"spell": 5})

    def test_reconciled_progress_cannot_trigger_a_second_daily_dungeon(self):
        android = self.journal(self.folder)
        attempt = android.begin_match("dungeon", {"spell": 9})
        android.end_match(attempt, "reconciled", {"target": "spell"})
        android.close()
        windows = self.journal(self.windows)
        io = Replay(self.reader, [step("home", "solo")])
        nav = Navigator(io, self.reader, windows, self.plan, lambda: False)
        tasks = DailyTasks(RoutineRunner(self.plan, windows, nav.stopped, replay=True), nav)
        with self.assertRaisesRegex(Blocked, "进度"):
            tasks.dungeon_once()
        self.assertEqual(io.actions, [])
        with self.assertRaisesRegex(Blocked, "进度"):
            windows.begin_match("dungeon", {})

    def test_live_match_cannot_be_reconciled_by_another_platform(self):
        self.plan = self.catalog.queue({"tasks": ["advance_solo_missions"]})
        done = [word(779, 325, "完成"), word(1088, 325, "完成")]
        before = step("missions", extra=card(471, "使用10次法术", "9/10") + done)
        after = step("missions", extra=card(471, "使用10次法术", "10/10") + done)
        owner = self.journal(self.folder)
        source = Replay(self.reader, [before])
        screen = Navigator(source, self.reader, owner, self.plan, lambda: False).observe()
        targets = {screen.missions[0].target_id: 9}
        attempt = owner.begin_match("dungeon", targets)
        second = self.journal(self.windows)
        io = Replay(self.reader, [after])
        nav = Navigator(io, self.reader, second, self.plan, lambda: False)
        tasks = DailyTasks(RoutineRunner(self.plan, second, nav.stopped, replay=True), nav)
        with self.assertRaisesRegex(Blocked, "账号.*执行"):
            tasks.advance_solo_missions()
        self.assertEqual(io.actions, [])
        self.assertEqual(owner.pending_match(), (attempt, targets))
        owner.end_match(attempt, "victory", {})
        self.assertTrue(second.dungeon_completed())
        other = self.journal(self.windows, digest("000000000002"))
        other_io = Replay(self.reader, [step("home", account="000000000002")])
        Navigator(other_io, self.reader, other, self.plan, lambda: False).observe()
        owner.close()
        self.assertEqual(tasks.advance_solo_missions().state, "succeeded")

    def test_callback_thread_acquires_host_releases_and_other_process_can_retry(self):
        script = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from routine.device import Blocked
from routine.journal import Journal
from routine.config import Plan
j = Journal(Path(sys.argv[2]), Plan('queue', ('park_key',)), 'win32:startup')
try:
    j.bind_active(sys.argv[3])
except Blocked:
    sys.exit(3)
finally:
    j.close()
"""
        args = [sys.executable, "-B", "-c", script, str(ROOT / "agent"), str(self.windows), self.account]
        with closing(Journal(self.folder, self.plan, "adb")) as owner:
            with ThreadPoolExecutor(max_workers=1) as callback:
                callback.submit(owner.bind_active, self.account).result(timeout=5)
            self.assertEqual(subprocess.run(args, timeout=10).returncode, 3)
        self.assertEqual(subprocess.run(args, timeout=10).returncode, 0)

    def legacy(self, folder, state, evidence: str | None = "receipt", *, match=False):
        folder.mkdir(exist_ok=True)
        scope = f"cn/{self.account}/{game_day()}"
        with closing(sqlite3.connect(folder / "daily.sqlite3")) as db, db:
            db.execute("CREATE TABLE operations(scope, name, run_id, state, evidence, PRIMARY KEY(scope, name))")
            db.execute("CREATE TABLE matches(id PRIMARY KEY, run_id, scope, mode, state, targets, evidence)")
            if state:
                db.execute("INSERT INTO operations VALUES (?, 'park_key', ?, ?, ?)",
                           (scope, folder.name, state, evidence))
            if match:
                db.execute("INSERT INTO matches VALUES (?, ?, ?, 'dungeon', 'pending', '{}', '')",
                           (folder.name, folder.name, scope))

    def test_import_is_idempotent_and_keeps_old_tables(self):
        self.legacy(self.windows, "pending", match=True)
        android = self.journal(self.folder)
        self.assertEqual(android.operations(), {"park_key": "pending"})
        self.assertEqual(android.pending_match(), ("windows", {}))
        android.confirm("park_key", "receipt")
        android.end_match("windows", "defeat", {})
        windows = self.journal(self.windows)
        self.assertEqual(windows.operations(), {"park_key": "confirmed"})
        self.assertFalse(windows.dungeon_completed())
        self.assertEqual(windows.db.execute("SELECT state FROM operations").fetchall(), [("pending",)])

    def test_equivalent_confirmations_keep_both_sources_and_only_block_the_same_claim(self):
        self.legacy(self.folder, "confirmed")
        self.legacy(self.windows, "confirmed")
        for folder in (self.folder, self.windows):
            journal = self.journal(folder)
            self.assertEqual(journal.operations(), {"park_key": "confirmed"})
            self.assertEqual(journal.accounts.execute(
                "SELECT scope,name,android_run_id,windows_run_id,evidence FROM merged_operations"
            ).fetchall(), [(journal.scope, "park_key", self.folder.name, "windows", "receipt")])
            with self.assertRaisesRegex(Blocked, "同一操作"):
                journal.reserve("park_key", 1)
        self.journal(self.windows).reserve("gift_box", 2)

    def test_only_equivalent_confirmations_are_merged(self):
        for i, (first, second, left, right) in enumerate((
            ("confirmed", "confirmed", "receipt", "different"),
            ("confirmed", "confirmed", None, None),
            ("confirmed", "confirmed", "", ""),
            ("confirmed", "confirmed", "unknown", "unknown"),
            ("confirmed", "confirmed", "{}", "{}"),
            ("confirmed", "pending", "receipt", "receipt"),
            ("pending", "pending", "receipt", "receipt"),
            ("unknown", "unknown", "receipt", "receipt"),
        )):
            with self.subTest(first=first, second=second, evidence=right):
                root = self.folder / str(i)
                self.legacy(root, first, left)
                self.legacy(root / "windows", second, right)
                for folder in (root, root / "windows"):
                    with self.assertRaisesRegex(Blocked, "冲突"):
                        self.journal(folder)
                self.journal(root, digest("other")).reserve("gift_box", 1)

    def test_two_pending_matches_block_even_with_equal_confirmed_operations(self):
        self.legacy(self.folder, "confirmed", match=True)
        self.legacy(self.windows, "confirmed", match=True)
        with self.assertRaisesRegex(Blocked, "冲突"):
            self.journal(self.windows)

    def test_version_one_repair_rolls_back_then_retries_without_legacy_files(self):
        scope = f"cn/{self.account}/{game_day()}"
        with closing(sqlite3.connect(self.folder / "accounts.sqlite3")) as db, db:
            db.executescript("""
                PRAGMA user_version=1;
                CREATE TABLE operations(scope,name,run_id,state,evidence,dispatch,PRIMARY KEY(scope,name));
                CREATE TABLE matches(id,run_id,scope,mode,state,targets,evidence,dispatch);
                CREATE TABLE import_conflicts(scope,name,platform,record);
                CREATE TRIGGER fail_repair BEFORE DELETE ON import_conflicts
                    BEGIN SELECT RAISE(ABORT, 'fixture'); END;
            """)
            db.execute("INSERT INTO operations VALUES (?, 'park_key', 'a', 'confirmed', 'receipt', 'unknown')",
                       (scope,))
            duplicate = json.dumps([scope, "park_key", "b", "confirmed", "receipt"])
            db.execute("INSERT INTO import_conflicts VALUES (?, 'park_key', 'windows', ?)", (scope, duplicate))
            db.execute("INSERT INTO import_conflicts VALUES ('cn/other/day', 'gift_box', 'windows', 'broken')")
        with self.assertRaisesRegex(Blocked, "迁移"):
            self.journal(self.folder)
        with closing(sqlite3.connect(self.folder / "accounts.sqlite3")) as db, db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM import_conflicts").fetchone()[0], 2)
            db.execute("DROP TRIGGER fail_repair")
        for folder in (self.windows, self.folder):
            journal = self.journal(folder)
            self.assertEqual(journal.operations(), {"park_key": "confirmed"})
            self.assertEqual(journal.accounts.execute("PRAGMA user_version").fetchone()[0], 2)
            self.assertEqual(journal.accounts.execute("SELECT count(*) FROM merged_operations").fetchone()[0], 1)
            self.assertEqual(journal.accounts.execute("SELECT record FROM import_conflicts").fetchall(), [("broken",)])

    def test_failed_second_import_rolls_back_both_and_can_resume(self):
        self.legacy(self.folder, "pending")
        self.windows.mkdir()
        with closing(sqlite3.connect(self.windows / "daily.sqlite3")) as db, db:
            db.execute("CREATE TABLE operations(bad_column)")
        with self.assertRaisesRegex(Blocked, "迁移"):
            self.journal(self.folder)
        with closing(sqlite3.connect(self.folder / "accounts.sqlite3")) as accounts:
            self.assertEqual(accounts.execute("PRAGMA user_version").fetchone(), (0,))
            self.assertFalse(accounts.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall())
        with closing(sqlite3.connect(self.windows / "daily.sqlite3")) as db, db:
            db.execute("ALTER TABLE operations RENAME TO bad_operations")
        journal = self.journal(self.windows)
        self.assertEqual(journal.operations(), {"park_key": "pending"})

    def test_crash_before_and_after_dispatch_boundary(self):
        script = """
import os, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from routine.journal import Journal
from routine.config import Plan
j = Journal(Path(sys.argv[2]), Plan('queue', ('park_key',)), 'offline')
j.bind_active(sys.argv[3])
with j.preparing():
    j.reserve('park_key', 1)
    if sys.argv[4] == 'before':
        os._exit(31)
os._exit(32)
"""
        for boundary, code, expected in (("before", 31, {}), ("after", 32, {"park_key": "pending"})):
            result = subprocess.run([sys.executable, "-B", "-c", script, str(ROOT / "agent"),
                                     str(self.folder), self.account, boundary], timeout=10)
            self.assertEqual(result.returncode, code)
            with closing(self.journal(self.windows)) as recovered:
                recovered.bind_active(self.account)
                self.assertEqual(recovered.operations(), expected)

    def test_cancel_after_reserve_or_delayed_frame_rolls_back_without_input(self):
        for reason, refusal in (
            ("stop", self.assertRaises(Cancelled)),
            ("stale", self.assertRaisesRegex(Blocked, "缺少有效的新画面或账号已变化")),
            ("changed", self.assertRaisesRegex(Blocked, "登记后画面、按钮或账号已变化")),
        ):
            folder = self.folder / reason
            with self.subTest(reason=reason), closing(self.journal(folder)) as journal:
                io = Replay(self.reader, [park_card("park_key", "领取")])
                stopped = False
                nav = Navigator(io, self.reader, journal, self.plan, lambda: stopped)
                screen = nav.observe()
                now = screen.captured
                reserve = journal.reserve

                def delayed(*args, **kwargs):
                    nonlocal stopped, now
                    reserve(*args, **kwargs)
                    if reason == "stop":
                        stopped = True
                    elif reason == "stale":
                        now += 4.9
                    else:
                        io.steps = [step("home", account="000000000002")]

                with (patch.object(journal, "reserve", side_effect=delayed) as reservation,
                      patch.object(io, "tap", wraps=io.tap) as tap,
                      patch("runtime.navigation.time.monotonic", side_effect=lambda: now),
                      refusal):
                    nav.input(screen, "park_key", screen.button, "park_key")
                reservation.assert_called_once()
                tap.assert_not_called()
                self.assertEqual(journal.operations(), {})
                self.assertFalse(journal.action_started)
                self.assertEqual(self.journal(folder / "windows").operations(), {})

    def test_dispatch_without_receipt_blocks_even_on_other_platform(self):
        journal = self.journal(self.windows)
        io = Replay(self.reader, [park_card("park_key", "领取")])
        nav = Navigator(io, self.reader, journal, self.plan, lambda: False)
        screen = nav.observe()
        with patch.object(io, "tap", side_effect=RuntimeError("lost ACK")), self.assertRaises(RuntimeError):
            nav.input(screen, "park_key", screen.button, "park_key")
        android = self.journal(self.folder)
        self.assertEqual(android.operations(), {"park_key": "pending"})
        with self.assertRaises(Blocked):
            android.reserve("park_key", 2)
        with self.assertRaises(Blocked):
            android.begin_match("dungeon", {})

    def test_stop_expiry_or_failure_during_recheck_releases_only_the_unsent_claim(self):
        for reason, refusal in (
            ("stop", self.assertRaises(Cancelled)),
            ("stale", self.assertRaisesRegex(Blocked, "缺少有效的新画面")),
            ("capture", self.assertRaisesRegex(Transient, "截图中断")),
        ):
            with self.subTest(reason=reason), closing(self.journal(self.folder / reason)) as journal:
                journal.reserve("gift_box", 1)
                journal.confirm("gift_box", "receipt")
                io = Replay(self.reader, [park_card("park_key", "领取")])
                stopped = False
                nav = Navigator(io, self.reader, journal, self.plan, lambda: stopped)
                screen = nav.observe()
                now = screen.captured
                read = io.read

                def recheck():
                    nonlocal now, stopped
                    self.assertEqual(journal.operations()["park_key"], "pending")
                    if reason == "capture":
                        raise Transient("截图中断")
                    stopped = reason == "stop"
                    if reason == "stale":
                        now += 4.9
                    return read()

                with (patch.object(io, "read", side_effect=recheck),
                      patch("runtime.navigation.time.monotonic", side_effect=lambda: now), refusal):
                    nav.input(screen, "park_key", screen.button, "park_key")
                self.assertFalse(io.actions)
                self.assertEqual(journal.operations(), {"gift_box": "confirmed"})
                self.assertTrue(journal.action_started)

    def test_slow_screen_recheck_does_not_lock_another_accounts_writes(self):
        owner = self.journal(self.folder)
        other = self.journal(self.windows, digest("another"))
        other.bind_active(other.account)
        other.accounts.execute("PRAGMA busy_timeout=0")
        io = Replay(self.reader, [park_card("park_key", "领取")])
        nav = Navigator(io, self.reader, owner, self.plan, lambda: False)
        screen = nav.observe()
        reading, release = Event(), Event()
        read = io.read

        def slow_read():
            reading.set()
            self.assertTrue(release.wait(timeout=5))
            return read()

        with patch.object(io, "read", side_effect=slow_read), ThreadPoolExecutor(max_workers=1) as pool:
            work = pool.submit(nav.input, screen, "park_key", screen.button, "park_key")
            try:
                self.assertTrue(reading.wait(timeout=5))
                other.reserve("gift_box", 1)
                self.assertEqual(other.operations(), {"gift_box": "pending"})
                self.assertFalse(owner.accounts.in_transaction)
                self.assertEqual(io.actions, [])
            finally:
                release.set()
            work.result(timeout=5)
        self.assertEqual(io.actions, ["park_key"])

    def test_controller_stops_before_post_or_acknowledges_without_confirming(self):
        journal = self.journal(self.folder)
        context = Mock()
        context.tasker.stopping = False
        backend = MaaBackend(context, self.reader.layout)
        source = Replay(self.reader, [park_card("park_key", "领取")])
        io = LiveScreen(backend, self.reader)
        io.read = source.read
        io.wait = source.wait
        nav = Navigator(io, self.reader, journal, self.plan, lambda: False)
        screen = nav.observe()
        original = backend.tap

        def final_stop(*args, **kwargs):
            context.tasker.stopping = True
            return original(*args, **kwargs)

        with patch.object(backend, "tap", side_effect=final_stop), self.assertRaises(Cancelled):
            nav.input(screen, "park_key", screen.button, "park_key")
        context.tasker.controller.post_click.assert_not_called()
        self.assertFalse(journal.operations())
        self.assertFalse(journal.action_started)
        context.tasker.stopping = False
        nav.input(nav.observe(), "park_key", screen.button, "park_key")
        context.tasker.controller.post_click.assert_called_once_with(1060, 362)
        self.assertEqual(journal.accounts.execute("SELECT dispatch,state FROM operations").fetchone(),
                         ("sent", "pending"))
        journal.confirm("park_key", "verified")
        self.assertEqual(journal.operations(), {"park_key": "confirmed"})
