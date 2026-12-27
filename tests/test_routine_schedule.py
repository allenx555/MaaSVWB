from __future__ import annotations

from contextlib import closing
from dataclasses import asdict, replace
from datetime import datetime, timezone
import json
from pathlib import Path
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
from routine.journal import Journal, device_lock
from routine.runner import RoutineRunner
from routine.schedule import Schedule, Trigger
from runtime.navigation import Navigator, Replay
from test_daily import battle, card, park_card, lobby, step, word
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

    def test_schedule_must_have_fixed_device_and_valid_selection(self):
        folder = self.folder / "schedules"
        folder.mkdir()
        path = folder / f"{self.schedule.id}.json"
        with self.assertRaises(ValueError):
            Schedule.load(self.folder, "../schedule")
        for bad in ({"serial": ""}, {"hour": 24}, {"weekdays": [True]}, {"weekdays": [1, 1]},
                    {"enabled": "false"}, {"utc_offset_minutes": 880}, {"other": 1},
                    {"preset": "queue"}, {"queue": {"tasks": ["dungeon_once"]}}):
            path.write_text(json.dumps(dict(asdict(self.schedule), schema_version=1, **bad)), encoding="utf-8")
            with self.assertRaises(ValueError):
                Schedule.load(self.folder, self.schedule.id)
        path.write_text(json.dumps(dict(asdict(self.schedule), schema_version=1)), encoding="utf-8")
        self.assertEqual(Schedule.load(self.folder, self.schedule.id), self.schedule)

    def test_schedule_uses_its_ordered_snapshot_and_never_falls_back_to_default(self):
        folder = self.folder / "schedules"
        folder.mkdir()
        path = folder / f"{self.schedule.id}.json"
        queue = dict(tasks=["park_key", "advance_solo_missions"], refresh_strategy="never",
                     max_matches=2, run_minutes=16)
        plan = replace(self.schedule, preset="queue", queue=queue)
        path.write_text(json.dumps(dict(asdict(plan), schema_version=1)), encoding="utf-8")
        args = ["runner", "--task", "daily", "--execute", "--schedule", plan.id]
        with patch.object(sys, "argv", args), patch("run_android.run_scheduled", return_value=0) as launch:
            self.assertEqual(run_android.main(), 0)
            self.assertEqual(launch.call_args.args[1:], (plan, self.catalog.queue(queue)))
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
        io = Replay(reader, [
            step("home", "park_lobby"), lobby("park_tasks"), park_card("leave_park_tasks"),
            lobby("home"), step("home", "missions"),
            battle(card(471, "使用10次法术", "9/10") + done, "defeat"),
            step("missions", "home", [word(471, 325, "完成")] + done), step("home"),
        ])

        def simulate(_args, _device, _solution, _stop, run):
            nav = Navigator(io, reader, run.journal, run.plan, run.stopped)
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
            self.assertFalse(execute_batch(context, run))
            self.assertEqual(run.finish(False), 130)
            solve.assert_called_once()
            self.assertEqual(run.results[first].reason, "already_claimed")
            self.assertEqual(run.results[second].state, "skipped")
