from __future__ import annotations

import json
import logging
from functools import partial

from maa.context import Context
from maa.custom_action import CustomAction

from actions.device_action import DeviceAction
from battle_engine.deck_tracker import DeckTracker
from battle_engine.models import DEFAULT_DUNGEON_PROFILE
from battle_engine.repository import CardCatalogRepository
from routine.config import DungeonDeck
from routine.journal import interrupt_scheduled_retry
from runtime.dungeon_runner import run_dungeon
from runtime.paths import resolve_project_root


LOGGER = logging.getLogger("maasvwb.dungeon")


class ExecuteDungeon(DeviceAction):
    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        try:
            params = json.loads(argv.custom_action_param or "{}")
            if not isinstance(params, dict) or params.keys() - {
                "profile", "battle_count", "deck_code", "deck_format", "deck_name"
            }:
                raise ValueError("地城参数无效")
            deck = None
            if "deck_format" in params or "deck_name" in params:
                if "profile" in params or "deck_code" in params:
                    raise ValueError("自动选牌不能同时指定策略或牌组码")
                deck = DungeonDeck(params.get("deck_format", "unlimited"), params.get("deck_name", ""))
            profile_id = None if deck else params.get("profile", DEFAULT_DUNGEON_PROFILE)
            battle_count = params.get("battle_count", 1)
            if type(battle_count) is not int or not 1 <= battle_count <= 99:
                raise ValueError("战斗次数必须在 1 到 99 之间")
            deck_code = params.get("deck_code")
            if deck_code is not None:
                catalog = CardCatalogRepository.for_project(resolve_project_root()).load()
                DeckTracker.from_validated_code(deck_code, catalog)
            print(
                f"自定义动作开始: dungeon / {profile_id or '自动选牌'} / {battle_count}",
                flush=True,
            )
            with self.device(context) as device:
                run_dungeon(context, profile_id, battle_count, deck_code=deck_code, deck=deck,
                            client_account=self.lease.client_account if self.lease else None,
                            checkpoint=self.lease.checkpoint if self.lease else None,
                            before_first_input=partial(interrupt_scheduled_retry, device))
            print("自定义动作结束: dungeon", flush=True)
            return True
        except Exception:
            LOGGER.exception("地城试炼执行失败，节点=%s", argv.node_name)
            return False
