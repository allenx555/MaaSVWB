from __future__ import annotations

import sys
import tempfile
import threading
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import MagicMock, PropertyMock, patch


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "tools"))

from run_android import main, request_task_stop, start_stop_monitor, wait_task_interruptibly  # noqa: E402
from routine.device import Blocked, Cancelled, DeviceLease  # noqa: E402


class _PollingJob:
    job_id = 1
    succeeded = True

    def __init__(self, done_after: int) -> None:
        self.done_after = done_after
        self.polls = 0

    @property
    def done(self) -> bool:
        self.polls += 1
        return self.polls >= self.done_after


class RunAndroidTests(unittest.TestCase):
    def test_reject_conflicts_before_discovery_or_business_side_effects(self):
        windows = ["--platform", "windows"]
        daily = ["--task", "daily"]
        for options in (["--ex"], ["--execute", "--self-check"], ["--self-check", "--serial", "x"],
                        [*windows, "--list-windows", *daily], [*windows, "--probe-launcher", "--save-draw"],
                        ["--stop-file", "ignored"], ["--serial", "  ", "--execute"],
                        ["--execute", "--stop-file", ""], ["--adb", ""],
                        ["--execute", "--stop-file", str(PROJECT_ROOT)],
                        ["--task", "daily", "--task", "puzzle", "--execute"],
                        [*windows, *daily, "--execute", "--windows-start", "entry", "--windows-entry", "relative.cmd"],
                        ["--solution", "puzzle_001"], ["--task", "tracker", "--deck-code", "x"],
                        [*daily, "--max-matches", "1"], [*daily, "--daily-tasks", "park_key"],
                        [*daily, "--plan-only", "fixture.json", "--adb", "ignored"],
                        [*windows, *daily, "--plan-only", "fixture.json", "--hwnd", "100"],
                        [*daily, "--execute", "--schedule", "a", "--max-matches", "1"],
                        [*daily, "--execute", "--schedule", "a", "--deck-name=快梦"],
                        [*daily, "--plan-only", "fixture.json", "--deck-format", "basic"],
                        ["--task", "dungeon", "--execute", "--deck-name=快梦", "--profile", "default_midrange"],
                        ["--task", "dungeon", "--execute", "--deck-format", "ranked", "--deck-code", "a"],
                        ["--task", "dungeon", "--execute", "--deck-name", "a" * 33],
                        ["--task", "dungeon", "--execute", "--deck-name=a\nb"],
                        [*windows, "--task", "launch", "--execute", "--save-draw"],
                        ["--task", "dungeon", "--execute", "--profile", "unknown"],
                        ["--task", "dungeon", "--execute", "--deck-code", ""],
                        ["--task", "dungeon", "--execute", "--deck-code", "2.5.e3ls"],
                        ["--task", "tracker", "--execute", "--deck-code", "invalid"]):
            with self.subTest(options=options), ExitStack() as stack:
                stack.enter_context(patch("sys.argv", ["runner", *options]))
                stack.enter_context(patch("sys.stderr"))
                stack.enter_context(patch("run_android.configure_utf8_stdio"))
                for name in ("Toolkit.init_option", "choose_device", "choose_window", "Journal", "run_device",
                             "replay_daily", "launch_windows_game", "Schedule.load", "runtime.self_check.check_runtime"):
                    target = name if name.startswith("runtime.") else "run_android." + name
                    stack.enter_context(patch(target, side_effect=AssertionError(name)))
                with self.assertRaises((SystemExit, ValueError, RuntimeError)):
                    main()

    def test_existing_marker_stops_before_discovery_and_is_not_deleted(self):
        with tempfile.TemporaryDirectory() as folder:
            marker = Path(folder) / "existing"
            marker.write_text("stop")
            with (patch("sys.argv", ["runner", "--execute", "--stop-file", str(marker)]),
                  patch("run_android.configure_utf8_stdio"), patch("run_android.emit_event"),
                  patch("run_android.Toolkit.init_option", side_effect=AssertionError("unexpected initialization"))):
                self.assertEqual(main(), 130)
            self.assertEqual(marker.read_text(), "stop")

    @patch("run_android.emit_event")
    @patch("run_android.check_window", side_effect=RuntimeError("窗口失效"))
    def test_invalid_window_revokes_callback_even_if_native_stop_fails(self, _check, _emit):
        tasker = MagicMock()
        tasker.post_stop.return_value.succeeded = False
        lease = DeviceLease("test")
        with lease.borrow(), self.assertRaisesRegex(Blocked, "窗口失效.*未确认"):
            wait_task_interruptibly(tasker, _PollingJob(2), window=MagicMock(), lease=lease)
        with self.assertRaises(Cancelled):
            lease.checkpoint()
        with self.assertRaises(Blocked), lease.borrow():
            self.fail("late callback admitted")

    @patch("run_android.emit_event")
    def test_monitor_consumes_an_existing_stop_without_deleting_it(self, _emit) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            stop_file = Path(temporary) / "run.stop"
            stop_file.write_text("stop", encoding="utf-8")
            done, stopped = threading.Event(), threading.Event()
            tasker = MagicMock()
            monitor = start_stop_monitor(tasker, stop_file, done, stopped)
            assert monitor is not None
            try:
                self.assertTrue(stopped.wait(1))
                monitor.join(timeout=1)
                self.assertTrue(stop_file.is_file())
                tasker.post_stop.assert_called_once_with()
            finally:
                done.set()
                monitor.join(timeout=1)

    def test_main_does_not_submit_after_stop_during_connection_or_startup(self) -> None:
        for phase in ("connection", "submission"):
            with self.subTest(phase=phase), tempfile.TemporaryDirectory() as temporary:
                stop_file = Path(temporary) / "run.stop"
                tasker = MagicMock()

                def connect(_device, _stopped):
                    if phase == "connection":
                        stop_file.write_text("stop", encoding="utf-8")
                    return MagicMock()

                def event(category, _message, **fields):
                    if phase == "submission" and category == "run" and fields.get("state") == "starting":
                        stop_file.write_text("stop", encoding="utf-8")

                with ExitStack() as stack:
                    stack.enter_context(patch("sys.argv", ["run_android", "--execute", "--stop-file", str(stop_file)]))
                    stack.enter_context(patch("run_android.data_directory", return_value=Path(temporary)))
                    stack.enter_context(patch("run_android.configure_utf8_stdio"))
                    stack.enter_context(patch("run_android.Toolkit.init_option"))
                    stack.enter_context(patch("run_android.choose_device"))
                    stack.enter_context(patch("run_android.connect_daily_controller", side_effect=connect))
                    stack.enter_context(patch("run_android.save_screenshot", return_value=(1280, 720)))
                    stack.enter_context(patch("run_android.create_tasker", return_value=tasker))
                    stack.enter_context(patch("run_android.emit_event", side_effect=event))
                    self.assertEqual(main(), 130)
                tasker.post_task.assert_not_called()
                self.assertFalse(stop_file.exists())

    def test_rejected_task_is_not_polled_or_stopped_again(self):
        tasker = MagicMock()
        tasker.post_task.return_value.job_id = 0
        with (tempfile.TemporaryDirectory() as root,
              patch("sys.argv", ["runner", "--execute"]),
              patch("run_android.data_directory", return_value=Path(root)),
              patch("run_android.configure_utf8_stdio"), patch("run_android.Toolkit.init_option"),
              patch("run_android.choose_device"), patch("run_android.connect_daily_controller"),
              patch("run_android.save_screenshot", return_value=(1280, 720)),
              patch("run_android.create_tasker", return_value=tasker), patch("run_android.emit_event"),
              patch("run_android.wait_task_interruptibly") as wait):
            with self.assertRaisesRegex(RuntimeError, "任务提交失败"):
                main()
        wait.assert_not_called()
        tasker.post_stop.assert_not_called()

    def test_stop_arriving_during_submission_stops_the_submitted_task(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            stop_file = Path(temporary) / "run.stop"
            stop_received = threading.Event()
            tasker = MagicMock()

            def submit(*_args):
                stop_file.write_text("stop", encoding="utf-8")
                return MagicMock()

            def stop():
                stop_received.set()
                return MagicMock()

            def wait(*_args):
                self.assertTrue(stop_received.wait(2))
                return True

            tasker.post_task.side_effect = submit
            tasker.post_stop.side_effect = stop
            with ExitStack() as stack:
                stack.enter_context(patch("sys.argv", ["run_android", "--execute", "--stop-file", str(stop_file)]))
                stack.enter_context(patch("run_android.data_directory", return_value=Path(temporary)))
                for name in ("configure_utf8_stdio", "Toolkit.init_option", "choose_device",
                             "connect_daily_controller", "emit_event"):
                    stack.enter_context(patch("run_android." + name))
                stack.enter_context(patch("run_android.save_screenshot", return_value=(1280, 720)))
                stack.enter_context(patch("run_android.create_tasker", return_value=tasker))
                stack.enter_context(patch("run_android.wait_task_interruptibly", side_effect=wait))
                self.assertEqual(main(), 130)
            tasker.post_task.assert_called_once()
            tasker.post_stop.assert_called_once()
            self.assertFalse(stop_file.exists())

    @patch("run_android.time.sleep")
    def test_task_wait_uses_interruptible_status_polling(self, _sleep: MagicMock) -> None:
        task = _PollingJob(done_after=3)

        completed = wait_task_interruptibly(MagicMock(), task)

        self.assertTrue(completed)
        self.assertEqual(task.polls, 3)

    @patch("run_android.emit_event")
    @patch("run_android.time.sleep", side_effect=KeyboardInterrupt)
    def test_ctrl_c_requests_tasker_stop(
        self, _sleep: MagicMock, emit_event: MagicMock
    ) -> None:
        tasker = MagicMock()
        tasker.post_stop.return_value = _PollingJob(done_after=1)

        completed = wait_task_interruptibly(tasker, _PollingJob(done_after=2))

        self.assertFalse(completed)
        tasker.post_stop.assert_called_once_with()
        emit_event.assert_called_once_with(
            "control", "收到 Ctrl+C，正在停止 Maa 任务", state="stopping"
        )

    @patch("run_android.emit_event")
    def test_completed_but_failed_stop_is_never_reported_as_confirmed(self, emit):
        tasker = MagicMock()
        tasker.post_stop.return_value.succeeded = False
        self.assertFalse(request_task_stop(tasker, "停止测试", 0))
        self.assertIn("未确认", emit.call_args.args[1])

    def test_invalid_stop_id_is_never_queried_or_waited_on(self):
        for timeout in (None, 5):
            with self.subTest(timeout=timeout), patch("run_android.emit_event") as emit:
                tasker = MagicMock()
                job = tasker.post_stop.return_value
                job.job_id = 0
                query = PropertyMock(return_value=True)
                type(job).done = type(job).succeeded = query

                self.assertFalse(request_task_stop(tasker, "窗口失效", timeout))

                tasker.post_stop.assert_called_once_with()
                query.assert_not_called()
                job.wait.assert_not_called()
                self.assertEqual([call.kwargs["state"] for call in emit.call_args_list], ["stopping", "failed"])
                self.assertIn("未确认", emit.call_args.args[1])

    @patch("run_android.emit_event")
    def test_shared_stop_request_waits_for_completion(
        self, emit_event: MagicMock
    ) -> None:
        tasker = MagicMock()
        stop_job = MagicMock()
        tasker.post_stop.return_value = stop_job

        self.assertTrue(request_task_stop(tasker, "停止测试"))

        tasker.post_stop.assert_called_once_with()
        stop_job.wait.assert_called_once_with()
        emit_event.assert_called_once_with(
            "control", "停止测试", state="stopping"
        )


if __name__ == "__main__":
    unittest.main()
