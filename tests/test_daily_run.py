from __future__ import annotations

from contextlib import closing
import json
import os
import sqlite3
from unittest.mock import Mock, patch

from test_daily import DailyReplayCase, ROOT, Simulation, battle, card, park_card, step, word
from actions.execute_routine import ExecuteRoutine
from daily.observation import Reader
from daily.tasks import DailyTasks
from routine import Platform
from routine.config import REFRESH_OPTIONS
from routine.device import Blocked, Cancelled, Transient
from routine.journal import Journal
from routine.runner import RoutineRunner
from runtime.backend import MaaBackend
from runtime.navigation import LiveScreen, Navigator, Replay


class ProjectInterfaceTests(DailyReplayCase):
    def setUp(self):
        super().setUp()
        interface = json.loads((ROOT / "assets/interface.json").read_text(encoding="utf-8"))
        entries = {task["name"]: task for task in interface["task"]}
        self.assertNotIn("daily_dungeon_once", entries)
        self.assertEqual(entries["run_daily"]["entry"], "执行计划")
        self.options = interface["option"]
        mode, = entries["run_daily"]["option"]
        self.mode = self.options[mode]
        self.cases = {case["name"]: case for case in self.mode["cases"]}
        self.enterContext(patch("os.environ", dict(os.environ, APPDATA=str(self.folder), MAASVWB_ROOT=str(ROOT))))
        self.context = Mock()
        self.context.tasker.controller.info = {"type": "adb", "adb_serial": "offline"}
        self.context.tasker.stopping = False
        self.agent = ExecuteRoutine()

    def test_modes_submit_complete_queues_for_every_refresh_strategy(self):
        self.assertEqual(self.mode["default_case"], "missions")
        for mode, tasks in (("missions", ("advance_solo_missions",)),
                            ("missions_and_dungeon", ("advance_solo_missions", "dungeon_once"))):
            refresh, = self.cases[mode]["option"]
            choices = self.options[refresh]
            self.assertEqual(choices["default_case"], "random_only")
            self.assertEqual(tuple(c["name"] for c in choices["cases"]), REFRESH_OPTIONS)
            for choice in choices["cases"]:
                with self.subTest(mode=mode, strategy=choice["name"]):
                    plan = self.catalog.queue(choice["pipeline_override"]["执行计划"]["custom_action_param"])
                    self.assertEqual((plan.tasks, plan.refresh_strategy), (tasks, choice["name"]))
        dungeon = self.cases["dungeon"]
        self.assertNotIn("option", dungeon)
        payload = dungeon["pipeline_override"]["执行计划"]["custom_action_param"]
        self.assertEqual(self.catalog.queue(payload).tasks, ("dungeon_once",))

    def submit(self, mode, steps):
        case = self.cases[mode]
        if "option" in case:
            refresh, = case["option"]
            case = next(c for c in self.options[refresh]["cases"] if c["name"] == "never")
        payload = case["pipeline_override"]["执行计划"]["custom_action_param"]
        argv = Mock(custom_action_param=json.dumps(payload))
        argv.task_detail.task_id = len(self.events) + 1
        io = Simulation(self.reader, steps)
        with (patch("actions.execute_routine.LiveScreen", return_value=io),
              patch("daily.tasks.play_one", io.play_one)):
            self.assertTrue(self.agent.run(self.context, argv))
        self.assertEqual(self.events[-1]["event"], "run_finished")
        return io.actions.count("play_dungeon"), self.events[-1]["items"]

    def test_agent_credits_a_mission_win_only_in_the_combined_submission(self):
        done = [word(x, 325, "完成") for x in (471, 779, 1088)]
        spell = card(471, "使用10次法术", "9/10") + done[1:]
        pvp = card(471, "进行1次随机对战", "0/1") + done[1:]
        for mode, steps, expected, reason in (
            ("missions", [step("missions", "home", done), step("home")], 0, None),
            ("missions", [step("missions", "home", pvp), step("home")], 0, None),
            ("missions_and_dungeon", [battle(spell, "victory"), step("missions", "home", done), step("home")],
             1, "dungeon_credited"),
            ("dungeon", [battle(done, "victory"), step("home")], 1, "dungeon_played"),
            ("missions_and_dungeon", [battle(done, "victory"), step("home")], 1, "dungeon_played"),
            ("missions_and_dungeon", [battle(spell, "defeat"), battle(done, "victory"), step("home")],
             2, "dungeon_played"),
        ):
            with self.subTest(mode=mode, expected=expected, reason=reason):
                played, items = self.submit(mode, steps)
                self.assertEqual(played, expected)
                self.assertEqual(items.get("dungeon_once", {}).get("reason"), reason)


class RunHistoryTests(DailyReplayCase):
    def test_history_is_durable_but_actions_only_last_one_run(self):
        for platform in Platform:
            with self.subTest(platform=platform):
                self.check_run(platform)

    def check_run(self, platform):
        folder = platform.folder(self.folder)
        plan = self.catalog.queue({"tasks": ["park_key", "park_guild_emote", "dungeon_once"]}, platform=platform)
        for attempt in range(2):
            with closing(Journal(folder, plan, "offline", platform=platform)) as journal:
                self.assertEqual(journal.platform, platform)
                self.assertEqual(journal.operations(), {})
                self.assertFalse(journal.dungeon_completed())
                self.assertEqual(journal.actions.execute("PRAGMA database_list").fetchone()[2], "")
                journal.reserve("park_guild_emote", 1)
                journal.mark_attempted("park_guild_emote")
                with self.assertRaises(Blocked):
                    journal.reserve("park_guild_emote", 2)
                match = journal.begin_match("dungeon", {})
                journal.end_match(match, "victory", {})
                self.assertTrue(journal.dungeon_completed())
                with self.assertRaises(Blocked):
                    journal.begin_match("dungeon", {})
                journal.reserve("park_key", 3)
                with self.assertRaisesRegex(Blocked, "待核对"):
                    journal.reserve("gift_box", 4)
                journal.finish("blocked", {}, export=False)
                self.assertEqual(journal.db.execute("SELECT state FROM runs").fetchall(),
                                 [("blocked",)] * (attempt + 1))
        self.assertFalse(list(self.folder.rglob("account*")))

    def test_old_databases_are_ignored_and_history_is_preserved(self):
        for platform in Platform:
            folder = platform.folder(self.folder)
            folder.mkdir(parents=True, exist_ok=True)
            old = folder / "accounts.sqlite3"
            old.write_bytes(b"unreadable legacy database")
            with closing(sqlite3.connect(folder / "daily.sqlite3")) as db, db:
                db.execute("""CREATE TABLE runs(id TEXT PRIMARY KEY, device TEXT, account TEXT, day TEXT,
                               plan TEXT, state TEXT, started TEXT DEFAULT CURRENT_TIMESTAMP, result TEXT)""")
                db.execute("INSERT INTO runs(id,account,state) VALUES ('old','legacy','succeeded')")
            plan = self.catalog.queue({"tasks": ["park_key"]}, platform=platform)
            with (self.subTest(platform=platform), closing(Journal(folder, plan, "device", platform=platform)) as first,
                  closing(Journal(folder, plan, "other", platform=platform)) as second):
                first.reserve("park_key", 1)
                self.assertFalse(second.operations())
                second.reserve("park_key", 2)
                second.confirm("park_key", "receipt")
                self.assertEqual(first.operations(), {"park_key": "pending"})
                self.assertEqual(second.operations(), {"park_key": "confirmed"})
                rows = first.db.execute("SELECT id,account FROM runs WHERE account IS NOT NULL").fetchall()
                self.assertEqual(rows, [("old", "legacy")])
            self.assertEqual(old.read_bytes(), b"unreadable legacy database")
        self.assertFalse(list(self.folder.rglob("account-*.lock")))


class DispatchTests(DailyReplayCase):
    def setUp(self):
        super().setUp()
        self.plan = self.catalog.queue({"tasks": ["park_key", "park_guild_emote", "dungeon_once"]})
        self.folder = self.folder / "steam"
        self.folder.mkdir()
        self.reader = Reader(ROOT / "assets/resource/layouts/daily.json", platform=Platform.STEAM)

    def journal(self, folder, *, device="device-a"):
        journal = Journal(folder, self.plan, device, platform=Platform.STEAM)
        self.addCleanup(journal.close)
        return journal

    def test_reconciled_progress_cannot_trigger_a_second_daily_dungeon(self):
        first = self.journal(self.folder)
        attempt = first.begin_match("dungeon", {"spell": 9})
        first.end_match(attempt, "reconciled", {"target": "spell"})
        io = Replay(self.reader, [step("home", "solo")])
        nav = Navigator(io, self.reader, first, self.plan, lambda: False)
        tasks = DailyTasks(RoutineRunner(self.plan, first, nav.stopped, replay=True), nav)
        with self.assertRaisesRegex(Blocked, "进度"):
            tasks.dungeon_once()
        self.assertEqual(io.actions, [])
        with self.assertRaisesRegex(Blocked, "进度"):
            first.begin_match("dungeon", {})

    def test_unsent_reservation_rolls_back_but_a_pending_match_blocks_this_run(self):
        journal = self.journal(self.folder)
        with self.assertRaises(Cancelled), journal.preparing():
            journal.reserve("park_key", 1)
            raise Cancelled()
        self.assertFalse(journal.operations())
        self.assertFalse(journal.action_started)
        journal.begin_match("dungeon", {})
        with self.assertRaises(Blocked):
            journal.reserve("park_key", 2)
        self.assertIsNone(self.journal(self.folder).pending_match())

    def test_cancel_after_reserve_or_delayed_frame_rolls_back_without_input(self):
        for reason, refusal in (
            ("stop", self.assertRaises(Cancelled)),
            ("stale", self.assertRaisesRegex(Blocked, "缺少有效的新画面")),
            ("changed", self.assertRaisesRegex(Blocked, "登记后画面或按钮已变化")),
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
                        io.steps[0] = step("home")

                with (patch.object(journal, "reserve", side_effect=delayed) as reservation,
                      patch.object(io, "tap", wraps=io.tap) as tap,
                      patch("runtime.navigation.time.monotonic", side_effect=lambda: now),
                      refusal):
                    nav.input(screen, "park_key", screen.button, "park_key")
                reservation.assert_called_once()
                tap.assert_not_called()
                self.assertEqual(journal.operations(), {})
                self.assertFalse(journal.action_started)
                self.assertEqual(self.journal(folder, device="device-b").operations(), {})

    def test_dispatch_without_receipt_blocks_only_this_run(self):
        journal = self.journal(self.folder, device="device-b")
        io = Replay(self.reader, [park_card("park_key", "领取")])
        nav = Navigator(io, self.reader, journal, self.plan, lambda: False)
        screen = nav.observe()
        with patch.object(io, "tap", side_effect=RuntimeError("lost ACK")), self.assertRaises(RuntimeError):
            nav.input(screen, "park_key", screen.button, "park_key")
        self.assertEqual(journal.operations(), {"park_key": "pending"})
        with self.assertRaises(Blocked):
            journal.reserve("park_key", 2)
        with self.assertRaises(Blocked):
            journal.begin_match("dungeon", {})
        self.assertEqual(self.journal(self.folder).operations(), {})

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
        self.assertEqual(journal.actions.execute("SELECT dispatch,state FROM operations").fetchone(),
                         ("sent", "pending"))
        journal.confirm("park_key", "verified")
        self.assertEqual(journal.operations(), {"park_key": "confirmed"})
