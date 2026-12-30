"""Refresh the release links in the pinned community announcement."""

from __future__ import annotations

import json
import os
from urllib.request import Request, urlopen

from release_notes import STABLE_TAG, VERSION_TAG, fetch_releases

REPOSITORY = "allenx555/MaaSVWB"
ISSUE = 5
START = "<!-- maasvwb:releases:start -->"
END = "<!-- maasvwb:releases:end -->"


def release_summary(releases: list[dict], published_tag: str) -> str:
    """Rebuild from the published catalog so rerunning an old tag cannot roll back the pin."""
    stable = []
    previews = []
    for release in releases:
        tag = release["tag_name"]
        match = VERSION_TAG.fullmatch(tag)
        if not match or release["draft"] or not release["published_at"]:
            continue
        version = tuple(map(int, match[1][1:].split(".")))
        entry = (version, release["published_at"], tag)
        if STABLE_TAG.fullmatch(tag) and not release["prerelease"]:
            stable.append(entry)
        elif release["prerelease"] and tag.startswith((match[1] + "-beta", match[1] + "-rc")):
            previews.append(entry)

    if not stable or not any(tag == published_tag for _, _, tag in stable + previews):
        raise ValueError("Expected the published release and a stable version in the release list")
    latest = max(stable)
    preview = max(previews, default=None)

    def link(tag: str) -> str:
        return f"[{tag}](https://github.com/{REPOSITORY}/releases/tag/{tag})"

    testing = link(preview[2]) if preview and preview[0] > latest[0] else "暂无比正式版更新的 Beta 或 RC。"
    return f"- **最新正式版**　{link(latest[2])}\n- **公开测试版**　{testing}"


def update_body(issue: dict, summary: str) -> str:
    if (issue["number"] != ISSUE or issue["state"] != "open" or "pull_request" in issue
            or issue["user"]["login"] != REPOSITORY.split("/")[0]
            or not any(label["name"] == "announcement" for label in issue["labels"])):
        raise ValueError("Expected the maintainer's open announcement issue")
    body = issue["body"]
    before, _, rest = body.partition(START)
    _, end, after = rest.partition(END)
    if body.count(START) != 1 or body.count(END) != 1 or not end:
        raise ValueError("Expected one ordered pair of release markers")
    newline = "\r\n" if rest.startswith("\r\n") else "\n"
    return before + newline.join([START, *summary.splitlines(), END]) + after


def announcement(body: str | None = None) -> dict:
    request = Request(
        f"https://api.github.com/repos/{REPOSITORY}/issues/{ISSUE}",
        method="GET" if body is None else "PATCH",
        headers={"Accept": "application/vnd.github+json", "Content-Type": "application/json",
                 "Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}"},
        data=None if body is None else json.dumps({"body": body}).encode(),
    )
    with urlopen(request, timeout=30) as response:
        return json.load(response)


def main() -> None:
    if os.environ["GITHUB_REPOSITORY"] != REPOSITORY or os.environ["GITHUB_REF_TYPE"] != "tag":
        raise ValueError("Run only on a MaaSVWB release tag")
    summary = release_summary(fetch_releases(REPOSITORY), os.environ["GITHUB_REF_NAME"])
    issue = announcement()
    updated = update_body(issue, summary)
    if updated == issue["body"]:
        print("Announcement already up to date")
        return
    # Refuse to overwrite a concurrent edit detected before the PATCH.
    current = announcement()
    if current["body"] != issue["body"] or update_body(current, summary) != updated:
        raise RuntimeError("Announcement changed during refresh. Retry this job.")
    if announcement(updated)["body"] != updated:
        raise RuntimeError("GitHub returned unexpected announcement content")
    print(f"Updated announcement #{ISSUE}")


if __name__ == "__main__":
    main()
