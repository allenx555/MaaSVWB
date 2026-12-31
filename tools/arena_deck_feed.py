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

    git("fetch", "--no-tags", "--no-write-fetch-head", "origin", parent)
    if git("ls-tree", "--name-only", parent) != "library.json":
        raise ValueError("资源分支文件异常，停止更新")
    data = subprocess.check_output(["git", "show", f"{parent}:library.json"])
    version = json.loads(data)["version"]
    if any(int(ref.removeprefix("refs/tags/decks-")) > version for ref in remote if ref != BRANCH):
        raise ValueError("线上库落后于已发布标签，停止更新")
    return parent, data


def highest_published_id(parent: str) -> int:
    """Reserve withdrawn IDs, including untagged daily snapshots skipped by a client."""
    highest = arena.highest_id(json.loads(arena.BUNDLED.read_bytes())["decks"])
    if not parent:
        return highest
    commits = git("rev-list", parent).splitlines()
    shallow = Path(git("rev-parse", "--git-path", "shallow"))
    if shallow.exists() and set(commits).intersection(shallow.read_text(encoding="ascii").splitlines()):
        raise ValueError("牌组资源分支历史不完整，无法确认已分配的编号")

    # Read one snapshot at a time through a single Git process. The public
    # branch remains a single library.json with no extra catalog fields.
    with subprocess.Popen(["git", "cat-file", "--batch"], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as batch:
        assert batch.stdin and batch.stdout
        for commit in commits:
            batch.stdin.write(f"{commit}:library.json\n".encode("ascii"))
            batch.stdin.flush()
            header = batch.stdout.readline().split()
            if len(header) != 3 or header[1] != b"blob" or not 0 < int(header[2]) <= 2 * 1024 * 1024:
                raise ValueError(f"无法读取历史牌组库 {commit}")
            data = batch.stdout.read(int(header[2]))
            if batch.stdout.read(1) != b"\n":
                raise ValueError(f"历史牌组库不完整 {commit}")
            highest = max(highest, arena.highest_id(json.loads(data)["decks"]))
        batch.stdin.close()
        if batch.wait():
            raise ValueError("读取牌组库历史失败")
    return highest


def build_update() -> tuple[str, int, int]:
    parent, previous = baseline()
    highest = highest_published_id(parent)
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    source = OUTPUT.parent / "baseline.json"
    source.write_bytes(previous)
    arena.run(None, source, None, OUTPUT, highest_used=highest)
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
