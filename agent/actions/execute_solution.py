from __future__ import annotations

import json
import logging
from functools import partial

from maa.context import Context
from maa.custom_action import CustomAction

from actions.device_action import DeviceAction
from routine.journal import interrupt_scheduled_retry
from runtime.i18n import tr
from runtime.runner import run_solution


LOGGER = logging.getLogger("maasvwb.solution")


class ExecuteSolution(DeviceAction):
    """加载并执行一个人工录入的教程或盘面解密方案。"""

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        try:
            params = json.loads(argv.custom_action_param or "{}")
            if not isinstance(params, dict) or params.keys() - {
                "solution", "category", "skip_completed", "reset_before_execute", "start_step", "puzzle_retries"
            }:
                raise ValueError("单关参数无效")
            if "category" in params and params["category"] not in ("puzzle", "tutorial"):
                raise ValueError("单关类别无效")
            solution_id = params["solution"]
            print(tr("runner.customActionStarted", solution_id), flush=True)
            with self.device(context) as device:
                run_solution(
                    context,
                    solution_id,
                    category=params.get("category"),
                    skip_completed=params.get("skip_completed", False),
                    reset_before_execute=params.get("reset_before_execute", False),
                    start_step=params.get("start_step", 1),
                    puzzle_retries=params.get("puzzle_retries", 0),
                    checkpoint=self.lease.checkpoint if self.lease else None,
                    before_first_input=partial(interrupt_scheduled_retry, device),
                )
            print(tr("runner.customActionFinished", solution_id), flush=True)
            return True
        except Exception:
            LOGGER.exception("解法执行失败，节点=%s", argv.node_name)
            return False
