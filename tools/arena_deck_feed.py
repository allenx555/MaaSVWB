"""Build a validated, fast-forward-only deck update without any push credentials."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import prepare_arena_decks as arena  # noqa: E402


BRANCH = "refs/heads/deck-resources"
OUTPUT = arena.OUTPUT / "daily"


def git(*args: str, data: bytes | None = None) -> str:
    return subprocess.check_output(["git", *args], input=data).decode("utf-8").strip()


def baseline() -> tuple[str, bytes]:
    # Use the exact Git parent, never a possibly cached raw URL or a failed download.
    refs = git("ls-remote", "--refs", "origin", BRANCH, "refs/tags/decks-*")
    remote = {ref: sha for sha, ref in (line.split() for line in refs.splitlines())}
    parent = remote.get(BRANCH, "")
    if not parent:
        if remote:
            raise ValueError("存在牌组标签但找不到资源分支，请先核对线上库")
        return "", arena.BUNDLED.read_bytes()

    git("fetch", "--no-tags", "--no-write-fetch-head", "--depth=1", "origin", parent)
    if git("ls-tree", "--name-only", parent) != "library.json":
        raise ValueError("资源分支文件异常，停止更新")
    data = subprocess.check_output(["git", "show", f"{parent}:library.json"])
    version = json.loads(data)["version"]
    if any(int(ref.removeprefix("refs/tags/decks-")) > version for ref in remote if ref != BRANCH):
        raise ValueError("线上库落后于已发布标签，停止更新")
    return parent, data


def build_update() -> tuple[str, int, int]:
    parent, previous = baseline()
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    source = OUTPUT.parent / "baseline.json"
    source.write_bytes(previous)
    arena.run(None, source, None, OUTPUT)
    candidate = (OUTPUT / "library.json").read_bytes()
    catalog = json.loads(candidate)
    version = catalog["version"]
    before = json.loads(previous)["decks"]
    added = len(catalog["decks"]) - len(before)
    if candidate == previous and parent:
        return "", version, 0
    if candidate != previous and (added <= 0 or catalog["decks"][:len(before)] != before):
        raise ValueError("每日更新只能追加新牌组")

    # Single-file tree, independent of main and the runner's working index.
    blob = git("hash-object", "-w", "--stdin", data=candidate)
    tree = git("mktree", data=f"100644 blob {blob}\tlibrary.json\n".encode())
    parents = ["-p", parent] if parent else []
    commit = git("-c", "user.name=github-actions[bot]",
                 "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com",
                 "commit-tree", tree, *parents, "-m", f"chore: update deck library to {version}")
    return commit, version, added


def main() -> None:
    if not os.environ.get("GITHUB_OUTPUT") or not os.environ.get("GITHUB_STEP_SUMMARY"):
        raise SystemExit("此命令供 GitHub Actions 使用。本地请运行 tools/prepare_arena_decks.py")
    commit, version, added = build_update()
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        print(f"commit={commit}", f"version={version}", sep="\n", file=output)
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
        print(f"### SV AiRENA S{arena.SEASON} 前 {arena.LIMIT} 名\n", file=summary)
        print(f"新增 {added} 套，完整牌组库版本 `{version}`。", file=summary)
        if not commit:
            print("线上库已包含全部牌表，跳过提交。", file=summary)


if __name__ == "__main__":
    main()
