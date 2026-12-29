"""Validate the title used for the squash commit and release notes."""

import json
import os
import re
from pathlib import Path

TITLE = re.compile(
    r"(?:feat|fix|doc|refactor|perf|test|style|ci|chore|revert)"
    r"(?:\([a-z0-9][a-z0-9._/-]*\))?!?: [a-z]+ [!-~][ -~]*"
)


def valid(title: str) -> bool:
    return bool(TITLE.fullmatch(title)) and not title.endswith((".", " "))


if __name__ == "__main__":
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
    if not valid(event["pull_request"]["title"]):
        raise SystemExit(
            "Use type(scope)!: verb object (scope and ! optional). "
            "Start with a lowercase English verb. Use doc for documentation. "
            "Omit the final period. Example: fix: stop tracking when the game closes\n"
            "See docs/zh_cn/develop/pull_request_guidelines.md."
        )
