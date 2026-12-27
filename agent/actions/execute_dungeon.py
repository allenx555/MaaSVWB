from __future__ import annotations

import json
import logging

from maa.context import Context
from maa.custom_action import CustomAction

from actions.device_action import DeviceAction
from runtime.dungeon_runner import run_dungeon


LOGGER = logging.getLogger("maasvwb.dungeon")


class ExecuteDungeon(DeviceAction):
    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        try:
            params = json.loads(argv.custom_action_param or "{}")
            if not isinstance(params, dict) or params.keys() - {"profile", "battle_count", "deck_code"}:
                raise ValueError("地城参数无效")
            profile_id = params.get("profile", "aggro_nightmare")
            battle_count = params.get("battle_count", 1)
            if type(battle_count) is not int or not 1 <= battle_count <= 99:
                raise ValueError("战斗次数必须在 1 到 99 之间")
            deck_code = params.get("deck_code") or None
            print(
                f"自定义动作开始: dungeon / {profile_id} / {battle_count}",
                flush=True,
            )
            with self.device(context):
                run_dungeon(context, profile_id, battle_count, deck_code=deck_code)
            print("自定义动作结束: dungeon", flush=True)
            return True
        except Exception:
            LOGGER.exception("地城试炼执行失败，节点=%s", argv.node_name)
            return False
