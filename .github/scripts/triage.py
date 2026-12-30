"""Apply a closed set of labels. No user text is executed or included in API paths."""

import json
import os
import re
import subprocess
from pathlib import Path
from urllib.parse import quote

PLATFORMS = {
    "国服安卓": "android", "CN Android": "android",
    "国服高清客户端": "windows-hd", "CN Windows HD": "windows-hd",
    "国际服 Steam（简体中文）": "steam", "Global Steam (Simplified Chinese)": "steam",
}
AREAS = {
    "连接与启动": "startup", "Connection and startup": "startup",
    "日常任务": "daily", "Daily tasks": "daily",
    "地城试炼": "dungeon", "Dungeon": "dungeon",
    "盘面解谜": "puzzle", "Puzzle": "puzzle",
    "对战教程": "tutorial", "Tutorial": "tutorial",
    "记牌器": "tracker", "Tracker": "tracker",
    "桌面界面": "gui", "Desktop GUI": "gui",
    "安装与更新": "install", "Installation and updates": "install",
}
NEEDS = "status: needs-info"
REQUIRED = {
    "bug": ["MaaSVWB 版本|MaaSVWB version", "复现步骤|Steps to reproduce",
            "预期结果|Expected result", "实际结果|Actual result", "出现频率|Frequency"],
    "content": ["MaaSVWB 版本|MaaSVWB version", "关卡名称或 ID|Stage name or ID",
                "失败步骤和盘面状态|Failing step and board state", "预期结果|Expected result", "实际结果|Actual result"],
    "question": ["想完成的操作和遇到的问题|Goal and question", "已经尝试的方法和结果|What you tried and what happened"],
    "task": ["任务目标和范围|Goal and scope", "验收条件|Acceptance criteria"],
    "enhancement": ["使用场景和遇到的困难|Use case and problem", "期望达到的效果|Desired outcome"],
}
PATHS = {
    "documentation": r"^docs/|\.md$",
    "area: gui": r"^gui/",
    "area: ci": r"^\.github/",
    "area: dungeon": r"battle_engine/|assets/battle/|dungeon|battle_runner",
    "area: puzzle": r"solution_engine/|resource/solutions/|puzzle",
    "area: tutorial": r"tutorial",
    "area: daily": r"^agent/(daily|routine)/|daily",
    "area: tracker": r"tracker|card_data/|^assets/cards/|cardresource|card_resource",
    "area: startup": r"windows_launcher|windows_login|windows_startup|mumu|adbservice",
    "area: install": r"^tools/(install|package|archive_release|smoke_release|build_runner)|releasecatalog",
    "platform: android": r"android_session|adbservice|mumu_discovery",
    "platform: windows-hd": r"windows_hd|windowshd|windows_login",
    "platform: steam": r"windows_steam",
}


def issue_labels(body: str, labels: set[str]) -> set[str]:
    parts = re.split(r"^### ([^\n]+)\n", body.replace("\r\n", "\n"), flags=re.MULTILINE)
    fields = {key.strip(): value.strip() for key, value in zip(parts[1::2], parts[2::2])}

    def answer(key: str) -> str:
        return next((fields[k] for k in key.split("|") if k in fields), "")

    result = set()
    if platform := PLATFORMS.get(answer("客户端|Client")):
        result.add("platform: " + platform)
    if area := AREAS.get(answer("功能模块|Area")):
        result.add("area: " + area)
    required = ["客户端|Client", "功能模块|Area"]
    for kind in REQUIRED.keys() & labels:
        required.extend(REQUIRED[kind])
    if any(answer(key) in {"", "_No response_", "None"} for key in required):
        result.add(NEEDS)
    return result


def pr_labels(files: list[str]) -> set[str]:
    return {label for label, pattern in PATHS.items()
            if any(re.search(pattern, path, re.IGNORECASE) for path in files)}


def main() -> None:
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
    item = event.get("issue") or event["pull_request"]
    number = int(item["number"])
    repo = "repos/" + os.environ["GITHUB_REPOSITORY"]
    current = {label["name"] for label in item["labels"]}
    if "issue" in event:
        # Maintainer indexes have their own format. Only trusted label metadata
        # can exempt them, never an Issue title or a marker in a user report.
        if current & {"announcement", "roadmap", "guide"}:
            return
        wanted = issue_labels(item.get("body") or "", current)
        # Reconcile only values coming from the original form, keeping manual labels.
        old = event.get("changes", {}).get("body", {}).get("from")
        previous = issue_labels(old, current) if old is not None else set()
    else:
        raw = subprocess.check_output(["gh", "api", "--paginate", "--slurp",
                                       f"{repo}/pulls/{number}/files?per_page=100"])
        wanted = pr_labels([f["filename"] for page in json.loads(raw) for f in page])
        previous = set(PATHS)
    endpoint = f"{repo}/issues/{number}/labels"
    if missing := wanted - current:
        subprocess.run(["gh", "api", endpoint, "--method", "POST", "--silent", "--input", "-"],
                       input=json.dumps({"labels": sorted(missing)}).encode(), check=True)
    for name in sorted((current & previous) - wanted):
        subprocess.run(["gh", "api", endpoint + "/" + quote(name, safe=""),
                        "--method", "DELETE", "--silent"], check=True)


if __name__ == "__main__":
    main()
