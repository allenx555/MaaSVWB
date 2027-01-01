from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "agent"))
from runtime.languages import DEFAULT, game_packs, interface_languages  # noqa: E402

BASE_PATH = PROJECT_ROOT / "assets" / "interface.base.json"
OUTPUT_PATH = PROJECT_ROOT / "assets" / "interface.json"
CATEGORY_CONFIG = {
    "puzzle": ("$pi.runPuzzle", "$pi.choosePuzzle"),
    "tutorial": ("$pi.runTutorial", "$pi.chooseTutorial"),
}


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def daily_override(tasks: list[str], **settings: str) -> dict[str, Any]:
    return {"执行计划": {"custom_action_param": {"tasks": tasks, **settings}}}


def refresh_option(strategies: list[dict], tasks: list[str]) -> dict[str, Any]:
    # Each leaf supplies the whole request even if the client replaces custom_action_param.
    return {
        "type": "select", "label": "$pi.refresh", "default_case": "random_only",
        "cases": [{
            "name": choice["id"], "label": choice["label"],
            "pipeline_override": daily_override(tasks, refresh_strategy=choice["id"]),
        } for choice in strategies],
    }


def daily_mode() -> dict[str, Any]:
    return {
        "type": "select", "label": "$pi.dailyMode", "default_case": "missions",
        "cases": [
            {"name": "missions", "label": "$pi.missions", "option": ["daily_refresh"],
             "description": "$pi.missionsHint"},
            {"name": "missions_and_dungeon", "label": "$pi.missionsDungeon",
             "option": ["daily_refresh_with_dungeon"],
             "description": "$pi.missionsDungeonHint"},
            {"name": "dungeon", "label": "$pi.onlyDungeon", "pipeline_override": daily_override(["dungeon_once"])},
        ],
    }


def build_interface() -> dict[str, Any]:
    interface = load_json(BASE_PATH)
    i18n = PROJECT_ROOT / "assets" / "i18n"
    interface["languages"] = interface_languages(i18n)
    if DEFAULT not in game_packs(i18n):
        raise ValueError(f"Missing game language resource: {DEFAULT}")
    interface["resource"][0]["path"].append(f"./i18n/game/{DEFAULT}")
    solution_dir = PROJECT_ROOT / "assets" / "resource" / "solutions"
    solution_ids = {path.stem for path in solution_dir.glob("*.json")}

    tasks: list[dict[str, Any]] = []
    options: dict[str, Any] = {}
    for category, (task_label, option_label) in CATEGORY_CONFIG.items():
        catalog_path = PROJECT_ROOT / "assets" / "catalog" / f"{category}_catalog.json"
        catalog = load_json(catalog_path)
        scripted = [item for item in catalog["items"] if item["id"] in solution_ids]
        if not scripted:
            continue

        option_name = f"{category}_solution"
        cases = [
            {
                "name": item["id"],
                "label": item["name"],
                "pipeline_override": {
                    "执行解法": {
                        "custom_action_param": {
                            "solution": item["id"],
                            "category": category,
                        }
                    }
                },
            }
            for item in scripted
        ]
        tasks.append(
            {
                "name": f"run_{category}",
                "label": task_label,
                "entry": "执行解法",
                "controller": ["安卓模拟器"],
                "resource": ["默认资源"],
                "option": [option_name],
            }
        )
        options[option_name] = {
            "type": "select",
            "label": option_label,
            "default_case": cases[0]["name"],
            "cases": cases,
        }

    daily = load_json(PROJECT_ROOT / "assets" / "catalog" / "automation_tasks.json")
    available = {item["id"]: item for item in daily["tasks"] if item.get("available", True)}
    paired = "advance_solo_missions" in available and "dungeon_once" in available
    for key, item in available.items():
        # Each top-level task starts a new run. Keep shared win credit inside one submission.
        if paired and key == "dungeon_once":
            continue
        mission = key == "advance_solo_missions"
        task = {
            "name": "run_daily" if mission else f"daily_{key}",
            "label": item["label"], "description": item["description"],
            "entry": "执行计划", "controller": ["安卓模拟器"],
            "resource": ["默认资源"],
        }
        if mission:
            options["daily_refresh"] = refresh_option(daily["refresh_strategies"], [key])
            task["option"] = ["daily_mode" if paired else "daily_refresh"]
            if paired:
                task["label"] = "$pi.dailyDungeon"
                options["daily_mode"] = daily_mode()
                options["daily_refresh_with_dungeon"] = refresh_option(
                    daily["refresh_strategies"], [key, "dungeon_once"])
        else:
            task["pipeline_override"] = daily_override([key])
        if item.get("default_check"):
            task["default_check"] = True
        tasks.append(task)
    interface["task"] = tasks
    interface["option"] = options
    return interface


def serialize(data: dict[str, Any]) -> str:
    return json.dumps(data, ensure_ascii=False, indent=4) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="从目录和解法生成 Maa Project Interface")
    parser.add_argument("--check", action="store_true", help="只检查文件是否已同步")
    args = parser.parse_args()
    expected = serialize(build_interface())

    if args.check:
        actual = OUTPUT_PATH.read_text(encoding="utf-8") if OUTPUT_PATH.exists() else ""
        if actual != expected:
            raise ValueError("assets/interface.json 已过期，请运行 tools/generate_interface.py")
        print("OK  assets/interface.json is generated from catalogs and solutions")
        return 0

    OUTPUT_PATH.write_text(expected, encoding="utf-8", newline="\n")
    print(f"Generated {OUTPUT_PATH}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (KeyError, OSError, ValueError, json.JSONDecodeError) as error:
        print(f"ERROR  {error}")
        raise SystemExit(1) from error
