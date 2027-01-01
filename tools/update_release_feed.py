"""Build the desktop version catalog on its own fast-forward-only branch."""

from __future__ import annotations

import json
import os
import re
import subprocess

from release_notes import VERSION_TAG, fetch_releases, is_prerelease

REPOSITORY = "allenx555/MaaSVWB"
BRANCH = "refs/heads/update-resources"


def package(release: dict, arch: str) -> dict:
    name = f"MaaSVWB-win-{arch}-{release['tag_name']}.zip"
    matches = [asset for asset in release["assets"] if asset["name"] == name]
    if len(matches) != 1:
        raise ValueError(f"Expected exactly one {name}")
    asset = matches[0]
    if (asset["state"] != "uploaded" or type(asset["size"]) is not int
            or not 0 < asset["size"] <= 512 * 1024 * 1024
            or not re.fullmatch(r"sha256:[a-fA-F0-9]{64}", asset.get("digest") or "")):
        raise ValueError(f"Incomplete or unverified release asset: {name}")
    # The desktop derives every download URL from its own repository and the validated tag.
    return {key: asset[key] for key in ("name", "state", "size", "digest")}


def build_feed(releases: list[dict], published_tag: str) -> bytes:
    """Rebuild from published releases, even when rerunning an older release job."""
    versions = {}
    published = {}
    for release in releases:
        tag = release["tag_name"]
        match = VERSION_TAG.fullmatch(tag)
        if (not match or len(tag) > 128 or release["draft"] is not False or not release["published_at"]
                or release["prerelease"] is not is_prerelease(tag)):
            continue
        versions[tag] = tuple(map(int, match[1][1:].split(".")))
        published[tag] = release

    stable = [tag for tag in published if not published[tag]["prerelease"]]
    if published_tag not in published or not stable:
        raise ValueError("Expected the new release and a published stable version")
    latest = max(stable, key=versions.__getitem__)
    newest = max(versions.values())
    tags = [latest]
    if newest > versions[latest]:
        # The client already compares suffixes such as beta10, beta.2 and rc.1.
        tags.extend(sorted(tag for tag in published if versions[tag] == newest))

    entries = []
    for tag in tags:
        release = published[tag]
        entries.append({
            "tag_name": tag, "draft": False, "prerelease": release["prerelease"],
            # One character beyond the desktop display limit preserves its truncation notice.
            "body": (release.get("body") or "").strip()[:4001],
            "assets": [package(release, arch) for arch in ("x86_64", "aarch64")],
        })
    data = json.dumps({"schema_version": 1, "releases": entries}, ensure_ascii=False, indent=2)
    encoded = (data + "\n").encode("utf-8")
    if len(encoded) > 1024 * 1024:
        raise ValueError("Update catalog exceeds the desktop download limit")
    return encoded


def git(*args: str, data: bytes | None = None) -> str:
    return subprocess.check_output(["git", *args], input=data).decode("utf-8").strip()


def prepare_commit(tag: str) -> str:
    # Resolve the parent before fetching metadata so a concurrent push cannot be overwritten.
    ref = git("ls-remote", "--refs", "origin", BRANCH)
    parent = ref.split()[0] if ref else ""
    if parent:
        git("fetch", "--no-tags", "--no-write-fetch-head", "origin", parent)
        if git("ls-tree", "--name-only", parent) != "version.json":
            raise ValueError("Unexpected files on the update branch")

    data = build_feed(fetch_releases(REPOSITORY), tag)
    blob = git("hash-object", "-w", "--stdin", data=data)
    tree = git("mktree", data=f"100644 blob {blob}\tversion.json\n".encode())
    if parent and git("rev-parse", f"{parent}^{{tree}}") == tree:
        return ""
    parents = ["-p", parent] if parent else []
    return git("-c", "user.name=github-actions[bot]",
               "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com",
               "commit-tree", tree, *parents, "-m", "chore: refresh desktop update catalog")


def main() -> None:
    if os.environ["GITHUB_REPOSITORY"] != REPOSITORY or os.environ["GITHUB_REF_TYPE"] != "tag":
        raise ValueError("Run only on a MaaSVWB release tag")
    commit = prepare_commit(os.environ["GITHUB_REF_NAME"])
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        print(f"commit={commit}", file=output)


if __name__ == "__main__":
    main()
