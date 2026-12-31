"""Bounded normal-card dismantling for a locked, explicit CN Runner target."""
import json
import logging
from functools import partial

from maa.context import Context
from maa.custom_action import CustomAction

from actions.device_action import DeviceAction
from routine.device import Blocked, Cancelled
from routine.journal import interrupt_scheduled_retry
from runtime.backend import MaaBackend
from runtime.events import emit_event
from runtime.liquefy_runner import MAX_KINDS, LiquefyRunner
from runtime.paths import load_layout, resolve_project_root


class ExecuteLiquefy(DeviceAction):
    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        runner = None
        try:
            params = json.loads(argv.custom_action_param or "{}")
            keys = {"select_for_preview", "keep_three_normal", "automatic", "max_kinds", "max_copies", "max_batches"}
            if (not isinstance(params, dict) or params.keys() - keys
                    or type(params.get("select_for_preview")) is not bool
                    or type(params.get("keep_three_normal")) is not bool
                    or type(params.get("automatic", False)) is not bool):
                raise ValueError("普卡分解参数无效")
            automatic = params.get("automatic", False)
            preview = params["select_for_preview"]
            if ((preview and automatic) or ("max_batches" in params) != automatic
                    or (not (preview or automatic) and params.keys() & {"max_kinds", "max_copies"})
                    or ("max_copies" in params and type(params["max_copies"]) is not int)):
                raise ValueError("普卡分解模式无效")
            if self.lease is None or self.lease.platform.international:
                raise Blocked("需由国服 Runner 指定目标并持有设备锁")
            with self.device(context) as device:
                backend = MaaBackend(context, load_layout(resolve_project_root()), checkpoint=self.lease.checkpoint,
                                     before_first_input=partial(interrupt_scheduled_retry, device))
                runner = LiquefyRunner(backend, keep_three_normal=params["keep_three_normal"])
                runner.run(select=preview or automatic, automatic=automatic, max_kinds=params.get("max_kinds", MAX_KINDS),
                           max_batches=params.get("max_batches", 1), max_copies=params.get("max_copies"))
            return True
        except (Blocked, Cancelled) as error:
            stopped = isinstance(error, Cancelled)
            message = "已停止普卡分解，请核对当前选卡" if stopped else str(error)
            emit_event("liquefy", message, state="stopped" if stopped else "blocked")
        except Exception:
            logging.getLogger("maasvwb.liquefy").exception("普卡分解失败")
        finally:
            if runner is not None and runner.pending:
                emit_event("liquefy", "分解结果未核实，请在游戏内核对乙太和卡牌，勿重复提交", state="uncertain")
        return False
