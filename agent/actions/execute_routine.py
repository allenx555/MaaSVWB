from __future__ import annotations

import json
import logging
from pathlib import Path

from maa.context import Context
from maa.custom_action import CustomAction

from actions.device_action import DeviceAction
from daily.observation import Reader
from daily.tasks import HANDLERS, execute_daily
from routine import Platform
from routine.batch import execute_batch
from routine.config import Catalog, data_directory
from routine.device import DeviceLease, NotSubmitted
from routine.journal import Journal
from routine.runner import RoutineRunner, failure_reason
from runtime.backend import MaaBackend
from runtime.navigation import LiveScreen, Navigator
from runtime.paths import find_resource_root, resolve_project_root


def run_callback(root: Path, context: Context, argv: CustomAction.RunArg, run: RoutineRunner,
                 lease: DeviceLease | None = None) -> bool:
    def stopped() -> bool:
        return (lease is not None and lease.revoked) or run.stopped()

    run.task_id = argv.task_detail.task_id
    if run.plan.category != "daily":
        return execute_batch(context, run, stopped)
    layouts = find_resource_root(root) / "layouts"
    reader = Reader(layouts / "daily.json", platform=run.journal.platform)

    def before_input() -> None:
        # The host may have stopped even if Maa did not accept post_stop.
        if stopped():
            raise NotSubmitted()

    backend = MaaBackend(context, reader.layout, checkpoint=before_input)
    screen = LiveScreen(backend, reader, client_account=lease.client_account if lease else None)
    nav = Navigator(screen, reader, run.journal, run.plan, stopped)
    return execute_daily(run, nav)


class ExecuteRoutine(DeviceAction):
    def __init__(self, run: RoutineRunner | None = None):
        super().__init__()
        self.host = run

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        try:
            root = resolve_project_root()
            if self.host:
                with self.device(context):
                    return run_callback(root, context, argv, self.host, self.lease)
            # Generic Maa clients order independent daily items in their own task list.
            catalog = Catalog(root, set(HANDLERS))
            request = json.loads(argv.custom_action_param or "{}")
            plan = catalog.queue(request)
            folder = data_directory()
            with self.device(context) as device:
                journal = Journal(folder, plan, device, platform=Platform.ANDROID)
                try:
                    journal.recover_interrupted()
                    run = RoutineRunner(plan, journal, lambda: context.tasker.stopping)
                    ok = run_callback(root, context, argv, run)
                    return run.finish(ok) == 0
                finally:
                    journal.close()
        except Exception as error:
            logging.exception("执行计划失败")
            # The host finalizes the plan after Maa returns, even if setup failed before execute().
            if self.host is not None and self.host.state is None:
                self.host.state, self.host.reason = "failed", failure_reason(error)
            return False
