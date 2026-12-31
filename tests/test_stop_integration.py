from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
from typing import Any, cast
import unittest
from unittest.mock import MagicMock, patch


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(PROJECT_ROOT / "agent"), str(PROJECT_ROOT / "tools")]

import run_android as runner  # noqa: E402
from run_android import start_stop_monitor  # noqa: E402
from routine import digest  # noqa: E402
from routine.device import Blocked, DeviceLease  # noqa: E402
from routine.journal import Journal  # noqa: E402
from test_daily import park_card  # noqa: E402
from runtime.backend import MaaBackend  # noqa: E402
from solution_engine.executor import SolutionExecutor  # noqa: E402
from solution_engine.layout import BoardLayout  # noqa: E402
from solution_engine.models import Solution, SolutionError  # noqa: E402


class _Job:
    job_id = 1
    done = True
    succeeded = True

    def wait(self):
        return self


class StopIntegrationTests(unittest.TestCase):
    def test_stop_timeout_drains_hosted_callback_before_reporting_and_releasing_account(self):
        for error, exit_code in ((KeyboardInterrupt, 130), (RuntimeError, 1)):
            with self.subTest(error=error):
                self._interrupt_during_recheck(error, exit_code)

    def _interrupt_during_recheck(self, error, exit_code):
        reading, draining = threading.Event(), threading.Event()
        events, input_log, borrowed = [], [], []
        close = DeviceLease.close

        def drain(owner):
            draining.set()
            close(owner)

        class Interrupted:
            job_id = 1

            @property
            def done(self):
                raise error("polling interrupted")

        class PausedReplay(runner.Replay):
            def read(self):
                if self.frame == 2:  # After reservation, before a controller post.
                    reading.set()
                    if not draining.wait(3):
                        raise TimeoutError("host did not drain")
                    with closing(Journal(folder / "windows", host.plan, "other")) as other:
                        try:
                            other.bind_active(digest("000000000001"))
                        except Blocked:
                            borrowed.append((host.finished, "exclusive"))
                        else:
                            borrowed.append((host.finished, "unlocked"))
                return super().read()

            def tap(self, action, point):
                input_log.append(action)
                return super().tap(action, point)

        def submit(*_):
            nonlocal host
            callback = create.call_args.kwargs["extra_actions"]["ExecuteRoutine"]
            host = callback.host
            worker.submit(callback.run, MagicMock(), MagicMock())
            self.assertTrue(reading.wait(3))
            return Interrupted()

        host = MagicMock()
        tasker = MagicMock()
        tasker.post_task.side_effect = submit
        tasker.post_stop.return_value = SimpleNamespace(job_id=2, done=False)
        device = SimpleNamespace(name="offline", address="test")
        with (tempfile.TemporaryDirectory() as root, ThreadPoolExecutor(max_workers=1) as worker,
              patch.object(sys, "argv", ["runner", "--execute", "--task", "daily", "--daily-tasks", "park_key"]),
              patch("run_android.data_directory", return_value=Path(root)),
              patch("run_android.configure_utf8_stdio"), patch("run_android.Toolkit.init_option"),
              patch("run_android.choose_device", return_value=device), patch("run_android.connect_daily_controller"),
              patch("run_android.save_screenshot", return_value=(1280, 720)),
              patch("run_android.create_tasker", return_value=tasker) as create,
              patch("run_android.STOP_WAIT_TIMEOUT_SECONDS", 0), patch("run_android.emit_event") as control,
              patch("routine.runner.emit_event", side_effect=lambda name, *a, **kw: events.append(name)),
              patch.object(DeviceLease, "close", drain),
              patch("actions.execute_routine.LiveScreen",
                    side_effect=lambda _, reader, *, client_account=None: PausedReplay(
                        reader, [park_card("park_key", "领取")]))):
            folder = Path(root)
            self.assertEqual(runner.main(), exit_code)
            self.assertEqual(borrowed, [(False, "exclusive")])
            self.assertFalse(input_log)
            self.assertEqual(events.count("run_finished"), 1)
            self.assertEqual(events[-1], "run_finished")
            self.assertTrue(any("未确认" in call.args[1] for call in control.call_args_list))
            with closing(Journal(folder, host.plan, "test")) as recovered:
                recovered.bind_active(digest("000000000001"))
                self.assertEqual(recovered.operations(), {})

    def test_running_solution_stops_posting_inputs_after_monitor_accepts_stop(self):
        following_steps = [
            {"action": "tap", "point": [2, 2]},
            {"action": "swipe", "from": [2, 2], "to": [3, 3]},
            {"action": "key", "keycode": 4},
        ]
        for following in following_steps:
            with self.subTest(action=following["action"]), tempfile.TemporaryDirectory() as temporary:
                marker = Path(temporary) / "run.stop"
                done, stopped, stop_accepted = (threading.Event() for _ in range(3))
                controller = SimpleNamespace(post_click=MagicMock(), post_swipe=MagicMock(), post_click_key=MagicMock())
                tasker = SimpleNamespace(controller=controller, stopping=False, post_stop=MagicMock())

                def stop():
                    tasker.stopping = True
                    stop_accepted.set()
                    return _Job()

                def first_click(*_args):
                    marker.write_text("stop", encoding="utf-8")
                    self.assertTrue(stop_accepted.wait(2), "Stop monitor did not accept the request")
                    return _Job()

                tasker.post_stop.side_effect = stop
                controller.post_click.side_effect = first_click
                layout = BoardLayout.load(PROJECT_ROOT / "assets/resource/layouts/default.json")
                backend = MaaBackend(cast(Any, SimpleNamespace(tasker=tasker)), layout)
                solution = Solution.from_dict({"id": "stop_test", "name": "停止集成测试", "category": "puzzle",
                                               "reference_resolution": [1280, 720],
                                               "steps": [{"action": "tap", "point": [1, 1]}, following]})
                with patch("run_android.emit_event"):
                    monitor = start_stop_monitor(cast(Any, tasker), marker, done, stopped)
                    assert monitor is not None
                    try:
                        with self.assertRaisesRegex(SolutionError, "执行失败"):
                            SolutionExecutor(backend, layout=layout).execute(solution)
                        self.assertTrue(stopped.is_set())
                        controller.post_click.assert_called_once_with(1, 1)
                        controller.post_swipe.assert_not_called()
                        controller.post_click_key.assert_not_called()
                    finally:
                        done.set()
                        monitor.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
