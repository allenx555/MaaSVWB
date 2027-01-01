from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, replace
from pathlib import Path

from routine import Platform

SOLO_MODES = ("practice", "quest", "dungeon")
DEFAULT_MODES = ("dungeon",)
DECK_FORMATS = ("unlimited", "ranked")
PUZZLE_RETRY_COUNTS = range(4)
REFRESH_OPTIONS = ("random_only", "low_coins", "never")
# Saved queues and schedules keep their original behavior until explicitly edited.
REFRESH_STRATEGIES = (*REFRESH_OPTIONS, "random_then_win", "random_then_low")
RESOLUTIONS = ("1280x720", "1600x900", "1920x1080")
WINDOWS_RESOLUTIONS = ("1280x720", "1920x1080", "2560x1440")
RETIRED_TASKS = ("park_scan", "bingo_reminder", "event_reminder")


def data_directory() -> Path:
    return Path(os.environ.get("APPDATA") or Path.home() / ".config") / "MaaSVWB"


def read_json(path: Path) -> dict:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict) or value.get("schema_version") != 1:
        raise ValueError(f"不支持的日常配置版本 {path.name}")
    return value


@dataclass(frozen=True)
class DungeonDeck:
    format: str = "unlimited"
    name: str = ""

    def __post_init__(self) -> None:
        if (self.format not in DECK_FORMATS or not isinstance(self.name, str) or len(self.name) > 32
                or re.search(r"[\x00-\x1f\x7f-\x9f]", self.name)):
            raise ValueError("地城牌组的赛制或名称无效")


@dataclass(frozen=True)
class Plan:
    id: str
    tasks: tuple[str, ...]
    run_minutes: int = 5
    recovery_attempts: int = 2
    finish: str = "home"
    allowed_modes: tuple[str, ...] = DEFAULT_MODES
    max_matches: int = 3
    category: str = "daily"
    open_login_pack: bool = False
    refresh_strategy: str = "random_only"
    auto_start: bool = False
    resolution: str | None = None
    close_game: bool = False
    restore_resolution: bool = False
    # The desktop's all-incomplete puzzle mode follows the live list order.
    # Explicit --batch ID lists retain their caller-supplied order.
    scan_puzzle_list: bool = False
    deck_format: str = "unlimited"
    deck_name: str = ""
    puzzle_retries: int = 0
    skip_failed_puzzles: bool = False


class Catalog:
    def __init__(self, root: Path, handlers: set[str]) -> None:
        folder = root / "assets" / "catalog"
        if not folder.is_dir():
            folder = root / "catalog"
        catalog = read_json(folder / "automation_tasks.json")
        definitions = [task for task in catalog["tasks"] if task.get("available", True)]
        self.tasks = {task["id"]: task for task in definitions}
        # scan_missions remains a read-only compatibility command for existing
        # schedules and diagnostics. It is not selectable in the new UI.
        if set(self.tasks) | {"scan_missions"} != handlers or len(self.tasks) != len(definitions):
            raise ValueError("日常任务目录和处理器不一致")
        if tuple(option["id"] for option in catalog["refresh_strategies"]) != REFRESH_OPTIONS:
            raise ValueError("刷新策略配置不一致")
        self.defaults = tuple(t["id"] for t in definitions if t["enabled"])

    def parse(self, raw: dict) -> Plan:
        if set(raw) - {"schema_version", "id", "label", "tasks", "run_minutes", "recovery_attempts", "finish",
                       "allowed_modes", "max_matches", "open_login_pack", "refresh_strategy", "auto_start",
                       "deck_format", "deck_name"}:
            raise ValueError("日常队列包含未知选项")
        tasks = raw.get("tasks")
        if isinstance(tasks, list):
            # Old schedules can contain retired read-only items. Never replace
            # them with actions or fall back to the defaults for an empty list.
            tasks = [t for t in tasks if t not in RETIRED_TASKS]
        if not isinstance(tasks, list) or not tasks or any(
            not isinstance(t, str) or t not in self.tasks and t != "scan_missions" for t in tasks
        ) or len(set(tasks)) != len(tasks):
            raise ValueError("请选择非空、无重复、已注册的日常任务")
        if "scan_missions" in tasks and "advance_solo_missions" in tasks:
            raise ValueError("完成每日任务已包含扫描")
        solo = any(t in tasks for t in ("advance_solo_missions", "dungeon_once"))
        modes = raw.get("allowed_modes", list(DEFAULT_MODES))
        if (not isinstance(modes, list) or not modes or any(m not in SOLO_MODES for m in modes)
                or len(set(modes)) != len(modes)):
            raise ValueError("请选择不重复的单人玩法")
        deck = DungeonDeck(raw.get("deck_format", "unlimited"), raw.get("deck_name", ""))
        plan = Plan(raw["id"], tuple(tasks), raw.get("run_minutes", 10 if solo else 5),
                    raw.get("recovery_attempts", 2), raw.get("finish", "home"),
                    tuple(modes), raw.get("max_matches", 3),
                    open_login_pack=raw.get("open_login_pack", "daily_free_pack" in tasks),
                    refresh_strategy=raw.get("refresh_strategy", "random_only"),
                    auto_start=raw.get("auto_start", False), deck_format=deck.format, deck_name=deck.name.strip())
        if (type(plan.run_minutes) is not int or not 1 <= plan.run_minutes <= 30
                or type(plan.recovery_attempts) is not int or not 0 <= plan.recovery_attempts <= 5
                or type(plan.auto_start) is not bool or plan.finish not in ("home", "stay")
                or plan.refresh_strategy not in REFRESH_STRATEGIES
                or type(plan.max_matches) is not int or not 1 <= plan.max_matches <= 10
                or type(plan.open_login_pack) is not bool or plan.open_login_pack and "daily_free_pack" not in tasks):
            raise ValueError("日常运行限制或刷新策略无效")
        return plan

    def manual_defaults(self, platform: str) -> list[str]:
        """Only used when a manual run or replay omits its task list."""
        client = Platform(platform)
        if client.international:
            return ["scan_missions"]
        return list(self.defaults) if not client.pc else ["login_rewards", "free_pass"]

    def queue(self, raw: dict, *, platform: str = "android") -> Plan:
        if not isinstance(raw, dict) or set(raw) - {"tasks", "refresh_strategy", "max_matches", "run_minutes",
                                                   "recovery_attempts", "finish", "deck_format", "deck_name",
                                                   "auto_start", "resolution", "close_game", "restore_resolution"}:
            raise ValueError("日常任务参数无效")
        options = dict(raw)
        size = options.pop("resolution", None)
        close = options.pop("close_game", False)
        restore = options.pop("restore_resolution", False)
        sizes = WINDOWS_RESOLUTIONS if Platform(platform).pc else RESOLUTIONS
        if ((size is not None and size not in sizes) or type(close) is not bool or type(restore) is not bool
                or (restore and size is None)):
            raise ValueError("日常分辨率或关闭选项无效")
        return replace(self.parse({"id": "queue", **options}), resolution=size, close_game=close,
                       restore_resolution=restore)

    def resolve(self, preset: str, selected: str | None = None) -> Plan:
        if selected is not None:
            return self.queue({"tasks": selected.split(",")})
        if preset == "queue":
            return self.queue({"tasks": list(self.defaults)})
        # Older commands and stored schedules retain their original privileges.
        if preset == "scan":
            return self.parse({"id": preset, "tasks": ["scan_missions"]})
        if preset in ("quick", "solo"):
            task = "advance_solo_missions" if preset == "solo" else "scan_missions"
            return self.parse({"id": preset, "tasks": ["login_rewards", task, "daily_free_pack"],
                               "open_login_pack": preset == "solo"})
        if not re.fullmatch(r"user_[0-9a-f]{32}", preset):
            raise ValueError("未知旧版日常配置")
        raw = read_json(data_directory() / "routines" / f"{preset}.json")
        if raw.get("id") != preset or not isinstance(raw.get("tasks"), list):
            raise ValueError("用户配置 ID 或任务列表无效")
        obsolete = ["claim_missions"]
        if "advance_solo_missions" in raw["tasks"]:
            obsolete.append("scan_missions")
        raw["tasks"] = [name for name in raw["tasks"] if name not in obsolete]
        raw.setdefault("open_login_pack", False)
        return self.parse(raw)
