from __future__ import annotations

import json
import logging
from contextlib import nullcontext

from maa.context import Context
from maa.custom_action import CustomAction
from actions.device_action import DeviceAction
from battle_engine.repository import CardCatalogRepository
from routine.device import Cancelled
from runtime.backend import MaaBackend
from runtime.paths import load_layout, resolve_project_root
from runtime.tracker_runner import TrackerRunner


class ExecuteDeckTracker(DeviceAction):
    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        try:
            params = json.loads(argv.custom_action_param or "{}")
            if not isinstance(params, dict) or params.keys() != {"deck_code"}:
                raise ValueError("独立记牌需要牌组码")
            root = resolve_project_root()
            # A hosted observer must finish before the host tears down its
            # controller. An independent read-only observer sends no inputs.
            with self.lease.borrow() if self.lease else nullcontext():
                backend = MaaBackend(context, load_layout(root), checkpoint=self.lease.checkpoint if self.lease else None)
                TrackerRunner(backend, CardCatalogRepository.for_project(root).load(), params["deck_code"]).run()
            return True
        except Cancelled:
            return False
        except Exception:
            logging.getLogger("maasvwb.tracker").exception("记牌器监听失败")
            return False
