from __future__ import annotations

from contextlib import closing
from dataclasses import asdict, replace
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "agent"), str(ROOT / "tools")]

from daily.observation import Reader
from daily.tasks import HANDLERS, execute_daily
from routine.batch import batch_plan, execute_batch
from routine.config import Catalog
from routine.device import Blocked, Cancelled, Transient, device_lock
from routine.journal import Journal
from routine.scheduled import _wait
from routine.runner import Outcome, RoutineRunner
from routine.schedule import Schedule, Trigger
from runtime.navigation import Navigator
from solution_engine.models import SolutionError
from test_daily import Simulation, battle, card, park_card, lobby, step, word
import run_android


class ScheduleTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.schedule = Schedule("schedule_" + "a" * 32, "solo", "private-device", 23, 50, [1],
                                 catch_up_minutes=20, adb="private-adb")
        self.catalog = Catalog(ROOT, set(HANDLERS))
        self.plan = self.catalog.resolve("solo")
        self.assertEqual(self.plan.allowed_modes, ("dungeon",))
        for mock in [patch("routine.runner.emit_event"), patch("run_android.data_directory", return_value=self.folder),
                     patch("run_android.configure_utf8_stdio")]:
            mock.start()
            self.addCleanup(mock.stop)

    def test_fixed_zone_midnight_weekday_and_late_window(self):
        monday = datetime(2026, 1, 5, 15, 50, tzinfo=timezone.utc)
        self.assertTrue(self.schedule.trigger(monday.replace(minute=49)).reason)
        self.assertFalse(self.schedule.trigger(monday).reason)
        next_date = monday.replace(hour=16, minute=10)
        self.assertEqual(self.schedule.trigger(next_date), Trigger(self.schedule.id, monday.isoformat()))
        self.assertTrue(self.schedule.trigger(next_date.replace(minute=11)).reason)
        self.assertTrue(replace(self.schedule, enabled=False).trigger(monday).reason)
        self.assertTrue(replace(self.schedule, weekdays=[2]).trigger(monday).reason)

    def test_extra_times_use_latest_due_slot_across_midnight_and_weekdays(self):
        plan = replace(self.schedule, extra_times=[1439, 0, 480])
        # In UTC+8 these are Monday 23:50, Monday 23:59 and Tuesday 00:00.
        primary = datetime(2026, 1, 5, 15, 50, tzinfo=timezone.utc)
        late = primary.replace(minute=59)
        midnight = primary.replace(hour=16, minute=0)
        self.assertEqual(plan.trigger(primary.replace(minute=58)), Trigger(plan.id, primary.isoformat()))
        self.assertEqual(plan.trigger(late), Trigger(plan.id, late.isoformat()))
        self.assertEqual(plan.trigger(midnight.replace(minute=19)), Trigger(plan.id, late.isoformat()))
        self.assertTrue(plan.trigger(midnight.replace(minute=20)).reason)
        both = replace(plan, weekdays=[1, 2])
        self.assertEqual(both.trigger(midnight), Trigger(plan.id, midnight.isoformat()))
        self.assertTrue(replace(both, enabled=False).trigger(midnight).reason)
        morning = datetime(2026, 1, 6, 0, 0, tzinfo=timezone.utc)
        self.assertEqual(both.trigger(morning), Trigger(plan.id, morning.isoformat()))

    def test_trigger_reservation_deduplicates_each_time_separately(self):
        plan = replace(self.schedule, extra_times=[1439])
        primary = datetime(2026, 1, 5, 15, 50, tzinfo=timezone.utc)
        for when in [primary, primary.replace(minute=59)]:
            with closing(Journal(self.folder, self.plan, plan.serial, plan.trigger(when))) as journal:
                journal.reserve_trigger()
            with closing(Journal(self.folder, self.plan, plan.serial, plan.trigger(when.replace(second=59)))) as again:
                self.assertRaisesRegex(Blocked, "已触发", again.reserve_trigger)

    def test_schedule_must_have_fixed_device_and_valid_selection(self):
        folder = self.folder / "schedules"
        folder.mkdir()
        path = folder / f"{self.schedule.id}.json"
        with self.assertRaises(ValueError):
            Schedule.load(self.folder, "../schedule")
        for bad in ({"serial": ""}, {"hour": 24}, {"weekdays": [True]}, {"weekdays": [1, 1]},
                    {"retry_count": -1}, {"retry_count": 3}, {"retry_count": False},
                    {"retry_delay_minutes": 0}, {"retry_delay_minutes": 11}, {"notify_result": 1},
                    {"enabled": "false"}, {"utc_offset_minutes": 880}, {"other": 1},
                    {"name": None}, {"name": "a" * 41}, {"name": "⏰" * 39 + "📅"}, {"extra_times": "09:00"},
                    {"extra_times": [True]}, {"extra_times": [42.5]}, {"extra_times": [-1]},
                    {"extra_times": [1440]}, {"extra_times": [1430]}, {"extra_times": [1, 1]},
                    {"extra_times": list(range(12))},
                    {"preset": "queue"}, {"queue": {"tasks": ["dungeon_once"]}}):
            path.write_text(json.dumps(dict(asdict(self.schedule), schema_version=1, **bad)), encoding="utf-8")
            with self.assertRaises(ValueError):
                Schedule.load(self.folder, self.schedule.id)
        for extra in (None, [], [1439, *range(10)]):
            plan = replace(self.schedule, name="日" * 40, extra_times=extra)
            path.write_text(json.dumps(dict(asdict(plan), schema_version=1)), encoding="utf-8")
            self.assertEqual(Schedule.load(self.folder, plan.id), plan)
        legacy = asdict(self.schedule)
        for key in ("notify_result", "retry_count", "retry_delay_minutes", "name", "extra_times"):
            legacy.pop(key)
        path.write_text(json.dumps(dict(legacy, schema_version=1)), encoding="utf-8")
        self.assertEqual(Schedule.load(self.folder, self.schedule.id), self.schedule)

    def test_schedule_uses_its_ordered_snapshot_and_never_falls_back_to_default(self):
        folder = self.folder / "schedules"
        folder.mkdir()
        path = folder / f"{self.schedule.id}.json"
        queue = dict(tasks=["park_key", "advance_solo_missions"], refresh_strategy="never",
                     max_matches=2, run_minutes=16, deck_format="ranked", deck_name="巫师(2)")
        plan = replace(self.schedule, preset="queue", queue=queue)
        path.write_text(json.dumps(dict(asdict(plan), schema_version=1)), encoding="utf-8")
        args = ["runner", "--task", "daily", "--execute", "--schedule", plan.id]
        with patch.object(sys, "argv", args), patch("run_android.run_scheduled", return_value=0) as launch:
            self.assertEqual(run_android.main(), 0)
            self.assertEqual(launch.call_args.args[1:], (plan, self.catalog.queue(queue)))
            self.assertEqual((launch.call_args.args[2].deck_format, launch.call_args.args[2].deck_name),
                             ("ranked", "巫师(2)"))
            queue["tasks"] = []
            path.write_text(json.dumps(dict(asdict(plan), schema_version=1)), encoding="utf-8")
            with self.assertRaises(ValueError):
                run_android.main()
            launch.assert_called_once()

    def test_scheduled_queue_replays_one_match_then_blocks_same_time_slot(self):
        schedule = replace(self.schedule, preset="queue", queue={
            "tasks": ["park_key", "advance_solo_missions", "dungeon_once"],
            "max_matches": 1, "run_minutes": 10, "refresh_strategy": "never",
        })
        done = [word(779, 325, "完成"), word(1087, 325, "完成")]
        reader = Reader(ROOT / "assets/resource/layouts/daily.json")
        io = Simulation(reader, [
            step("home", "park_lobby"), lobby("park_tasks"), park_card("leave_park_tasks"),
            lobby("home"), step("home", "missions"),
            battle(card(471, "使用10次法术", "9/10") + done, "victory"),
            step("missions", "home", [word(471, 325, "完成")] + done), step("home"),
        ])

        def simulate(_args, _device, _solution, _stop, run, *, lease):
            self.assertTrue(lease.matches(schedule.serial))
            nav = Navigator(io, reader, run.journal, run.plan, run.stopped)
            with patch("daily.tasks.play_one", io.play_one):
                return 0 if execute_daily(run, nav) else 1

        args = ["runner", "--task", "daily", "--execute", "--schedule", schedule.id]
        trigger = schedule.trigger(datetime(2026, 1, 5, 15, 50, tzinfo=timezone.utc))
        with (patch.object(sys, "argv", args), patch.object(Schedule, "load", return_value=schedule),
              patch.object(Schedule, "trigger", return_value=trigger), patch("run_android.Toolkit.init_option"),
              patch("run_android.choose_device") as choose, patch("run_android.run_device", side_effect=simulate)):
            self.assertEqual(run_android.main(), 0)
            self.assertEqual(run_android.main(), 3)
            choose.assert_called_once()
        self.assertEqual(io.actions.count("play_dungeon"), 1)
        self.assertEqual(io.actions[-1], "home")
        results = [json.loads(p.read_text(encoding="utf8")) for p in (self.folder / "results").glob("*.json")]
        success = next(r for r in results if r["state"] == "succeeded")
        self.assertEqual(success["items"]["dungeon_once"]["reason"], "dungeon_credited")
        self.assertEqual(success["matches"][0]["progress"][0]["after"], 10)
        self.assertEqual(success["scheduled_for"], trigger.scheduled_for)
        self.assertTrue(any("已触发" in r["reason"] for r in results))

    def test_trigger_is_reserved_before_device_lookup_and_result_is_atomic_private_json(self):
        args = ["runner", "--task", "daily", "--execute", "--schedule", self.schedule.id]
        trigger = Trigger(self.schedule.id, "2026-01-05T15:50:00+00:00")
        with patch.object(sys, "argv", args), patch.object(Schedule, "load", return_value=self.schedule), \
                patch.object(Schedule, "trigger", return_value=trigger), \
                patch("run_android.Toolkit.init_option") as init, \
                patch("run_android.choose_device", side_effect=RuntimeError("private-device")) as choose:
            self.assertEqual(run_android.main(), 3)
            self.assertEqual(run_android.main(), 3)
            init.assert_called_once()
            choose.assert_called_once_with(Path("private-adb"), "private-device")
        paths = list((self.folder / "results").iterdir())
        self.assertEqual(len(paths), 2)
        for path in paths:
            self.assertEqual(path.suffix, ".json")
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(data["run_id"], path.stem)
            self.assertNotIn("private-", str(data))
            self.assertEqual(data["state"], "blocked")
            self.assertEqual(data["scheduled_for"], trigger.scheduled_for)
            self.assertEqual(data["schedule_id"], trigger.schedule_id)
            self.assertEqual(list(data["items"]), list(self.plan.tasks))

    def test_busy_device_and_disabled_schedule_never_discover_device(self):
        args = Mock(stop_file=None)
        with patch("run_android.Toolkit.init_option") as init, device_lock(self.folder, self.schedule.serial):
            with patch.object(Schedule, "trigger", return_value=Trigger(self.schedule.id, "all")):
                self.assertEqual(run_android.run_scheduled(args, self.schedule, self.plan), 3)
            self.assertEqual(run_android.run_scheduled(args, replace(self.schedule, enabled=False), self.plan), 3)
            init.assert_not_called()

    def _prepare_retry(self):
        self.schedule = replace(self.schedule, notify_result=True, retry_count=2, retry_delay_minutes=1)
        self.trigger = Trigger(self.schedule.id, "2026-01-05T15:50:00+00:00")
        patches = [patch.object(Schedule, "load", return_value=self.schedule),
                   patch.object(Schedule, "trigger", return_value=self.trigger),
                   patch("routine.notifications.notify_windows"), patch("run_android.choose_device"),
                   patch("run_android.run_device"), patch("routine.scheduled._wait"),
                   patch("run_android.Toolkit.init_option")]
        self.load, self.slot, self.notify, self.choose, self.device, self.wait, _ = [p.start() for p in patches]
        for p in patches:
            self.addCleanup(p.stop)
        self.summary_file = self.folder / "schedule-results" / f"{self.schedule.id}.json"

    def _execute(self, expected=3):
        code = run_android.run_scheduled(Mock(stop_file=None), self.schedule, self.plan)
        self.assertEqual(code, expected)
        result = json.loads(self.summary_file.read_text(encoding="utf-8"))
        self.assertNotIn("private-", str(result))
        path = self.folder / "results" / (result["run_id"] + ".json")
        return json.loads(path.read_text(encoding="utf-8"))

    def test_missing_device_recovers_once_with_a_single_private_result(self):
        self._prepare_retry()
        self.choose.side_effect = [RuntimeError("private-error"), Mock()]

        def simulate(_args, _device, _solution, _stop, run, *, lease):
            self.assertTrue(lease.matches(self.schedule.serial))
            outcomes = {name: lambda: Outcome("succeeded", "完成", "ok") for name in run.plan.tasks}
            self.assertTrue(run.execute(outcomes, lambda: None, lambda: None))
            return 0

        def unlocked(_schedule, _run):
            with device_lock(self.folder, self.schedule.serial):
                pass

        self.device.side_effect = simulate
        self.wait.side_effect = unlocked
        result = self._execute(0)
        self.assertEqual(result["retry_count"], 1)
        self.assertEqual(result["retry_reasons"], ["找不到定时计划指定的设备"])
        self.assertNotIn("private-", str(result))
        self.assertEqual(len(list((self.folder / "results").glob("*.json"))), 1)
        self.assertEqual(self._execute(), result)  # Duplicates cannot overwrite the real outcome.
        self.notify.assert_called_once()
        self.assertIn("补跑 1 次", self.notify.call_args.args[0])
        self.assertNotIn("private-", self.notify.call_args.args[0])
        self.assertEqual(self.choose.call_count, 2)
        self.device.assert_called_once()

    def test_retry_count_is_bounded_and_notification_failure_preserves_result(self):
        self._prepare_retry()
        self.choose.side_effect = RuntimeError("private-error")
        self.notify.side_effect = OSError("private-error")
        with self.assertLogs(level="WARNING"):
            result = self._execute()
        self.assertEqual(self.choose.call_count, 3)
        self.assertEqual(self.wait.call_count, 2)
        self.assertEqual(result["state"], "blocked")
        self.assertEqual(result["retry_count"], 2)
        self.assertIn("通知请求失败", self.summary_file.read_text(encoding="utf-8"))
        self.notify.assert_called_once()

    def test_notification_uses_actual_local_slot_without_exposing_name_or_raw_trigger(self):
        self.schedule = replace(self.schedule, name="private-name", extra_times=[15])
        self._prepare_retry()
        self.choose.side_effect = RuntimeError("private-error")
        for scheduled_for, label in [("2026-01-04T16:15:00+00:00", "00:15"), ("private-slot", "23:50")]:
            self.slot.return_value = Trigger(self.schedule.id, scheduled_for)
            self._execute()
            message = self.notify.call_args.args[0]
            self.assertTrue(message.startswith(label))
            self.assertNotIn("private-", message)
            self.assertEqual(json.loads(self.summary_file.read_text(encoding="utf-8"))["summary"], message)

    def test_busy_device_retries_without_stealing_lock(self):
        self._prepare_retry()
        with device_lock(self.folder, self.schedule.serial):
            result = self._execute()
        self.assertEqual(result["retry_count"], 2)
        self.choose.assert_not_called()

    def test_disabled_or_changed_schedule_cancels_pending_retry(self):
        self._prepare_retry()
        self.choose.side_effect = RuntimeError()
        self.load.side_effect = [self.schedule, replace(self.schedule, enabled=False)]
        self.assertIn("停用", self._execute()["reason"])
        self.choose.assert_called_once()

    def test_disabled_while_acquiring_initial_lock_never_discovers_device(self):
        self._prepare_retry()
        self.load.return_value = replace(self.schedule, enabled=False)
        result = self._execute()
        self.choose.assert_not_called()
        self.device.assert_not_called()
        self.assertIn("停用", result["reason"])

    def test_new_slot_never_runs_an_old_queued_retry(self):
        self._prepare_retry()
        self.choose.side_effect = RuntimeError()
        self.slot.side_effect = [self.trigger, self.trigger, replace(self.trigger, scheduled_for="later")]
        self.assertIn("窗口", self._execute()["reason"])
        self.choose.assert_called_once()

    def test_retry_keeps_account_and_skips_completed_items(self):
        self._prepare_retry()
        first, second, third = self.plan.tasks
        success = Outcome("succeeded", "完成", "ok")
        done = Mock(return_value=success)
        resume = Mock(side_effect=[Transient("日常截图中断"), success])
        observed = []

        def simulate(_args, _device, _solution, _stop, run, *, lease):
            observed.append((run.journal.run_id, run.journal.account))
            run.journal.bind_active("digest")
            return 0 if run.execute({first: done, second: resume, third: lambda: success},
                                    lambda: None, lambda: None) else 1

        self.device.side_effect = simulate
        result = self._execute(0)
        self.assertEqual(result["retry_count"], 1)
        self.assertEqual(observed, [(result["run_id"], "")] * 2)
        done.assert_called_once()
        self.assertEqual(resume.call_count, 2)

    @staticmethod
    def _transient_after_binding(_args, _device, _solution, _stop, run, *, lease):
        with lease.borrow():
            run.journal.bind_active("digest")
            raise Transient("截图中断")

    def test_manual_takeover_gets_both_locks_and_preserves_interrupted_schedule(self):
        self._prepare_retry()
        self.device.side_effect = self._transient_after_binding
        acquired = []

        def manual(schedule, _run):
            with (device_lock(self.folder, schedule.serial),
                  closing(Journal(self.folder, self.plan, schedule.serial)) as other):
                other.recover_interrupted()
                other.bind_active("digest")
                other.finish("succeeded", {})
                acquired.append("manual")

        def notify(_summary):
            with (device_lock(self.folder, self.schedule.serial),
                  closing(Journal(self.folder / "windows", self.plan, "win32")) as other):
                other.bind_active("digest")
                acquired.append("report")

        self.wait.side_effect = manual
        self.notify.side_effect = notify
        result = self._execute()
        self.assertEqual(acquired, ["manual", "report"])
        self.assertIn("接管", result["reason"])
        self.device.assert_called_once()
        with closing(sqlite3.connect(self.folder / "daily.sqlite3")) as db:
            states = db.execute("""SELECT runs.state,items.state FROM runs JOIN items ON runs.id=items.run_id
                                  WHERE runs.id=?""", (result["run_id"],)).fetchall()
            self.assertEqual(states, [("interrupted", "interrupted")] * len(self.plan.tasks))
            self.assertEqual(db.execute("SELECT run_id FROM triggers").fetchall(), [(result["run_id"],)])

    def test_windows_progress_during_delay_stops_retry_before_device_lookup(self):
        self._prepare_retry()
        self.device.side_effect = self._transient_after_binding

        def play_elsewhere(_schedule, _run):
            with closing(Journal(self.folder / "windows", self.plan, "win32")) as other:
                other.bind_active("digest")
                match = other.begin_match("dungeon", {"spell": 3})
                other.end_match(match, "victory", {})

        self.wait.side_effect = play_elsewhere
        result = self._execute()
        self.assertIn("进度", result["reason"])
        self.choose.assert_called_once()
        self.device.assert_called_once()

    def test_retry_rechecks_account_day_and_ledger_at_rebinding(self):
        self._prepare_retry()
        for change, reason in (("account", "账号"), ("day", "游戏日"), ("claim", "待核对"),
                               ("match", "待核对"), ("confirmed", "进度"), ("settled", "进度")):
            with self.subTest(change=change):
                self.slot.return_value = replace(self.trigger, scheduled_for=change)
                resumed = Mock()

                def simulate(_args, _device, _solution, _stop, run, *, lease):
                    if not run.retries:
                        run.journal.bind_active(change)
                        raise Transient("截图中断")
                    # A different client can finish between the host's checks
                    # and the first stable account observation on this attempt.
                    if change not in ("account", "day"):
                        with closing(Journal(self.folder / "windows", self.plan, "win32")) as other:
                            other.bind_active(change)
                            if change in ("claim", "confirmed"):
                                other.reserve("park_key", 1)
                                if change == "confirmed":
                                    other.confirm("park_key", "receipt")
                            else:
                                match = other.begin_match("dungeon", {"spell": 3})
                                if change == "settled":
                                    other.end_match(match, "victory", {})
                    day = "tomorrow" if change == "day" else run.journal.day
                    with patch("routine.journal.game_day", return_value=day):
                        run.journal.bind_active("changed" if change == "account" else change)
                    resumed()
                    raise Blocked("未拦截")

                self.device.side_effect = simulate
                result = self._execute()
                self.assertEqual(result["retry_count"], 1)
                self.assertIn(reason, result["reason"])
                resumed.assert_not_called()

    def test_no_retry_after_a_claim_even_if_transport_fails(self):
        self._prepare_retry()

        def simulate(_args, _device, _solution, _stop, run, *, lease):
            run.journal.bind("digest")
            run.journal.reserve("free_pack", 1)
            raise Transient("截图中断")

        self.device.side_effect = simulate
        self.assertEqual(self._execute()["retry_count"], 0)
        self.wait.assert_not_called()
        self.device.assert_called_once()

    def test_check_wait_window_day_stop_and_handling_of_pending_operations(self):
        trigger = Trigger(self.schedule.id, "slot")
        stopped = False
        with (closing(Journal(self.folder, self.plan, "device", trigger)) as journal,
              patch.object(Schedule, "load", return_value=self.schedule),
              patch.object(Schedule, "trigger", return_value=trigger) as slot,
              patch("routine.scheduled.time.sleep") as sleep):
            run = RoutineRunner(self.plan, journal, lambda: stopped)
            journal.bind("digest")
            with patch("routine.journal.game_day", return_value="next day"):
                self.assertRaisesRegex(Blocked, "跨游戏日", _wait, self.schedule, run)
            slot.return_value = replace(trigger, reason="计划窗口已结束")
            self.assertRaisesRegex(Blocked, "窗口", _wait, self.schedule, run)
            sleep.assert_not_called()
            slot.return_value = trigger

            def stop(_interval):
                nonlocal stopped
                stopped = True

            sleep.side_effect = stop
            self.assertRaises(Cancelled, _wait, self.schedule, run)
            sleep.assert_called_once()
            stopped = False
            with closing(Journal(self.folder, self.plan, "another")) as other:
                other.bind("digest")
                other.reserve("park_key", 1)
                self.assertRaisesRegex(Blocked, "待核对", _wait, self.schedule, run)
                other.confirm("park_key", "seen")
            attempt = journal.begin_match("dungeon", {"goal": 1})
            journal.end_match(attempt, "defeat", {})
            self.assertRaisesRegex(Blocked, "操作记录", journal.check_retry)

    def test_user_stop_and_partial_results_do_not_retry(self):
        self._prepare_retry()
        self.device.return_value = 130
        self.assertEqual(self._execute(130)["retry_count"], 0)
        self.wait.assert_not_called()
        self.slot.return_value = replace(self.trigger, scheduled_for="new")

        def simulate(_args, _device, _solution, _stop, run, *, lease):
            run.record(run.plan.tasks[0], Outcome("partial", "未确认", "unknown"))
            raise Transient("截图中断")

        self.device.side_effect = simulate
        self.assertEqual(self._execute()["retry_count"], 0)
        self.wait.assert_not_called()

    def test_verification_required_is_not_a_transport_error(self):
        self._prepare_retry()
        self.device.side_effect = Blocked("需手动登录或验证")
        self.assertEqual(self._execute()["retry_count"], 0)
        self.wait.assert_not_called()

    def test_schedule_retains_command_failure_without_exporting_the_command(self):
        self._prepare_retry()
        self.device.side_effect = subprocess.CalledProcessError(23, ["private-adb", "-s", "private-device"])
        result = self._execute(1)
        self.assertIn("退出码 23", result["reason"])
        self.assertNotIn("private-", str(result))
        self.assertNotIn("退出码", self.notify.call_args.args[0])
        self.wait.assert_not_called()

    def test_late_host_failure_keeps_the_original_item_failure(self):
        plan = batch_plan(ROOT, "puzzle", "puzzle_001,puzzle_047")
        with closing(Journal(self.folder, plan, "device")) as journal:
            run = RoutineRunner(plan, journal, lambda: False)
            handlers = {"puzzle_001": lambda: Outcome("failed", "未识别到题名", "solution_failed")}
            self.assertFalse(run.execute(handlers, lambda: None, lambda: None))
            self.assertEqual(run.finish(False, error="任务轮询中断"), 1)
            self.assertEqual(run.reason, "未识别到题名 · 任务轮询中断")
            self.assertEqual(run.results["puzzle_047"].state, "skipped")

    def test_standalone_batch_skip_does_not_report_a_reward(self):
        name = "puzzle_047"
        plan = batch_plan(ROOT, "puzzle", name)
        context = Mock()
        context.tasker.stopping = False
        with closing(Journal(self.folder, plan, "device")) as journal, \
                patch("routine.batch.run_solution", return_value=False):
            run = RoutineRunner(plan, journal, lambda: False)
            self.assertTrue(execute_batch(context, run, run.stopped))
            self.assertEqual(run.results[name].reason, "already_completed")

    def test_one_validated_batch_callback_stops_between_solutions(self):
        first, second = "puzzle_001", "spec_amulet_bishop_1_01"
        for category, selection in [("tutorial", first), ("puzzle", first + "," + first), ("puzzle", "")]:
            with self.assertRaises(ValueError):
                batch_plan(ROOT, category, selection)
        plan = batch_plan(ROOT, "puzzle", first + "," + second)
        context = Mock()
        context.tasker.stopping = False

        def solved(_context, _name, **kwargs):
            self.assertTrue(kwargs["require_list"] and kwargs["skip_completed"])
            context.tasker.stopping = True
            return False

        with closing(Journal(self.folder, plan, "device")) as journal, \
                patch("routine.batch.run_solution", side_effect=solved) as solve:
            run = RoutineRunner(plan, journal, lambda: False)
            self.assertFalse(execute_batch(context, run, run.stopped))
            self.assertEqual(run.finish(False), 130)
            solve.assert_called_once()
            self.assertEqual(run.results[first].reason, "already_claimed")
            self.assertEqual(run.results[second].state, "skipped")

    def test_only_first_item_can_navigate_and_batch_reports_why_the_list_was_lost(self):
        plan = batch_plan(ROOT, "puzzle", "puzzle_001,spec_amulet_bishop_1_01,puzzle_047")
        context = Mock()
        context.tasker.stopping = False
        with (closing(Journal(self.folder, plan, "device")) as journal,
              patch("routine.batch.run_solution", side_effect=[False, SolutionError("未确认盘面解密列表")]) as solve):
            run = RoutineRunner(plan, journal, lambda: False)
            self.assertFalse(execute_batch(context, run, run.stopped))
            self.assertEqual(run.finish(False), 1)
            self.assertEqual([c.kwargs["allow_menu"] for c in solve.call_args_list], [True, False])
            self.assertEqual([r.state for r in run.results.values()], ["succeeded", "failed", "skipped"])
            self.assertEqual(run.reason, "未确认盘面解密列表")
