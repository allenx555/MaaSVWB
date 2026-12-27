from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path


def data_directory() -> Path:
    return Path(os.environ.get("APPDATA") or Path.home() / ".config") / "MaaSVWB"


def read_json(path: Path) -> dict:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict) or value.get("schema_version") != 1:
        raise ValueError(f"不支持的日常配置版本 {path.name}")
    return value


@dataclass(frozen=True)
class Plan:
    id: str
    tasks: tuple[str, ...]
    run_minutes: int = 5
    recovery_attempts: int = 2
    finish: str = "home"


class Catalog:
    def __init__(self, root: Path, handlers: set[str]) -> None:
        folder = root / "assets" / "catalog"
        if not folder.is_dir():
            folder = root / "catalog"
        definitions = read_json(folder / "automation_tasks.json")["tasks"]
        self.tasks = {task["id"]: task for task in definitions}
        if set(self.tasks) != handlers or len(self.tasks) != len(definitions):
            raise ValueError("日常任务目录和处理器不一致")
        self.presets: dict[str, Plan] = {}
        for definition in read_json(folder / "routine_presets.json")["presets"]:
            plan = self.parse(definition)
            if plan.id in self.presets:
                raise ValueError("预设 ID 重复")
            self.presets[plan.id] = plan

    def parse(self, raw: dict) -> Plan:
        if set(raw) - {"schema_version", "id", "label", "tasks", "run_minutes", "recovery_attempts", "finish"}:
            raise ValueError("日常预设包含未知选项")
        tasks = raw.get("tasks")
        if not isinstance(tasks, list) or not tasks or any(
            not isinstance(t, str) or t not in self.tasks for t in tasks
        ) or len(set(tasks)) != len(tasks):
            raise ValueError("请选择非空、无重复、已注册的日常任务")
        for index, task in enumerate(tasks):
            if not set(self.tasks[task]["requires"]).issubset(tasks[:index]):
                raise ValueError(f"{task} 缺少前置任务或顺序错误")
        if "login_rewards" in tasks and tasks[0] != "login_rewards":
            raise ValueError("登录奖励只可放在首项")
        plan = Plan(raw["id"], tuple(tasks), raw.get("run_minutes", 5),
                    raw.get("recovery_attempts", 2), raw.get("finish", "home"))
        if (type(plan.run_minutes) is not int or not 1 <= plan.run_minutes <= 30
                or type(plan.recovery_attempts) is not int or not 0 <= plan.recovery_attempts <= 5
                or plan.finish not in ("home", "stay")):
            raise ValueError("日常运行限制无效")
        return plan

    def resolve(self, preset: str, selected: str | None = None) -> Plan:
        if selected is not None:
            tasks: list[str] = []
            for name in selected.split(","):
                if name not in self.tasks:
                    raise ValueError(f"未知任务 {name}")
                tasks.extend(t for t in self.tasks[name]["requires"] if t not in tasks)
                tasks.append(name)
            return self.parse({"id": "selection", "tasks": tasks})
        if preset in self.presets:
            return self.presets[preset]
        if not re.fullmatch(r"user_[0-9a-f]{32}", preset):
            raise ValueError("未知日常预设")
        raw = read_json(data_directory() / "routines" / f"{preset}.json")
        if raw.get("id") != preset:
            raise ValueError("用户预设 ID 与文件不符")
        return self.parse(raw)
