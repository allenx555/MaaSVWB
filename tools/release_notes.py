"""Select published-release boundaries and verify the rendered GitHub release notes."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
from typing import Any
from urllib.request import Request, urlopen


STABLE_TAG = re.compile(r"v[0-9]+\.[0-9]+\.[0-9]+")
VERSION_TAG = re.compile(
    rf"({STABLE_TAG.pattern})(?:-(?:alpha|beta|rc|preview|dev|ci)[0-9]*(?:\.[0-9A-Za-z]+)*)?"
)


def is_prerelease(tag: str) -> bool:
    if VERSION_TAG.fullmatch(tag) is None:
        raise ValueError(f"Invalid version tag: {tag!r}")
    return STABLE_TAG.fullmatch(tag) is None


def checked_tag_ref(tag: str) -> str:
    is_prerelease(tag)
    ref = f"refs/tags/{tag}"
    if git("rev-parse", "--verify", f"{ref}^{{commit}}") != git("rev-parse", "HEAD"):
        raise ValueError("Release tag does not point to the checked-out commit")
    return ref


def build_metadata(ref_type: str, ref_name: str) -> dict[str, str]:
    if ref_type == "tag":
        tag = ref_name
        checked_tag_ref(tag)
    elif ref_type == "branch":
        # A branch at a tagged commit is still a development build. Never
        # interpolate the branch name into a shell, filename or job output.
        description = git("describe", "--tags", "--long", "--always", "--match", "v[0-9]*", "HEAD")
        previous = VERSION_TAG.fullmatch(description.rsplit("-", 2)[0])
        base = previous[1] if previous else "v0.0.0"
        tag = f"{base}-ci.{git('rev-list', '--count', 'HEAD')}.g{git('rev-parse', '--short', 'HEAD')}"
    else:
        raise ValueError("Expected a tag or branch ref")
    return {"tag": tag, "is_release": str(ref_type == "tag").lower(),
            "is_prerelease": str(is_prerelease(tag)).lower()}


def fetch_releases(repository: str) -> list[dict[str, Any]]:
    if re.fullmatch(r"[\w.-]+/[\w.-]+", repository) is None:
        raise ValueError("Expected repository in owner/name form")
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "MaaSVWB-release-notes"}
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    releases: list[dict[str, Any]] = []
    page = 1
    while True:
        request = Request(
            f"https://api.github.com/repos/{repository}/releases?per_page=100&page={page}",
            headers=headers,
        )
        # API errors must fail the job rather than silently choosing all history.
        with urlopen(request, timeout=30) as response:
            batch = json.load(response)
        if not isinstance(batch, list):
            raise ValueError("Expected a GitHub release list")
        releases.extend(batch)
        if len(batch) < 100:
            return releases
        page += 1


def git(*arguments: str) -> str:
    return subprocess.check_output(["git", *arguments], text=True, encoding="utf-8").strip()


def verify_changelog(tag: str, body: str) -> None:
    """Reject git-cliff's commit-only fallback before publishing a tag build."""
    ref = checked_tag_ref(tag)
    if git("cat-file", "-t", ref) != "tag":
        raise ValueError(f"Expected an annotated release tag for {tag}")

    # Section headings and commit categories can contain Chinese even without any notes.
    notes = git("for-each-ref", "--format=%(contents:body)", ref)
    lines = (line for line in notes.splitlines() if not line.lstrip().startswith("#"))
    if not any(re.search(r"[\u3400-\u9fff]", line) for line in lines):
        raise ValueError(f"Missing Chinese summary in the annotation for {tag}")

    heading, _, content = body.partition("\n")
    summary, divider, _ = content.partition("\n## 详细变更")
    if not heading.startswith(f"## {tag} ") or not divider or notes not in summary:
        raise ValueError(f"Generated release notes do not contain the Chinese summary for {tag}")


def published_ancestors(releases: list[dict[str, Any]], tag: str, prerelease: bool,
                        target: str) -> list[dict[str, Any]]:
    """Return eligible releases in the same order used to select the changelog base."""
    candidates: dict[str, dict[str, Any]] = {}
    # For two published tags on the same commit, prefer the later publication.
    for release in sorted(releases, key=lambda item: item.get("published_at") or "", reverse=True):
        previous = release["tag_name"]
        if previous == tag or release.get("draft") or not release.get("published_at"):
            continue
        if VERSION_TAG.fullmatch(previous) is None:
            continue
        if not prerelease and (release.get("prerelease") or STABLE_TAG.fullmatch(previous) is None):
            continue
        # Full tag history is required. Missing refs must not silently omit notes.
        commit = git("rev-parse", "--verify", f"refs/tags/{previous}^{{commit}}")
        candidates.setdefault(commit, release)
    # A sibling tag at the target itself would produce an empty changelog.
    return [candidates[commit] for commit in git("rev-list", "--topo-order", target).splitlines()[1:]
            if commit in candidates]


def prepare(releases: list[dict[str, Any]], tag: str, prerelease: bool,
            target: str = "HEAD", *, history: Path | None = None) -> dict[str, str]:
    if is_prerelease(tag) != prerelease:
        raise ValueError("Prerelease flag does not match tag")
    # Resolve the endpoint so a moving branch cannot change the selected history.
    target_commit = git("rev-parse", "--verify", f"{target}^{{commit}}")
    ancestors = published_ancestors(releases, tag, prerelease, target_commit)
    # A preview can follow another preview in the changelog. Update testing
    # always starts from the last published stable ancestor, even on that path.
    stable = published_ancestors(releases, tag, False, target_commit) if prerelease else ancestors
    if history is not None:
        notes = {item["tag_name"]: (item.get("body") or "").strip() for item in ancestors}
        history.write_text(json.dumps(notes, ensure_ascii=False), encoding="utf-8")
    base = ancestors[0]["tag_name"] if ancestors else None
    assets = ancestors[0].get("assets", []) if ancestors else []
    sizes = {arch: next((asset["size"] for asset in assets
                         if asset["name"] == f"MaaSVWB-win-{arch}-{base}.zip"), 0)
             for arch in ("x86_64", "aarch64")}
    return {
        "base": base or "",
        "previous_stable": stable[0]["tag_name"] if stable else "",
        "previous_sizes": json.dumps(sizes),
        "range": f"{base}..{target_commit}" if base else target_commit,
        # Only the current version divides history into a changelog section.
        "tag_pattern": f"^{re.escape(tag)}$",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", default=os.environ.get("GITHUB_REPOSITORY", "allenx555/MaaSVWB"))
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--tag")
    mode.add_argument("--metadata", action="store_true")
    mode.add_argument("--verify-changelog", action="store_true")
    parser.add_argument("--prerelease", choices=("true", "false"))
    parser.add_argument("--history", type=Path,
                        help="Write prior release bodies on --tag, add this release after verification")
    args = parser.parse_args()
    if args.verify_changelog:
        tag, body = os.environ["GITHUB_REF_NAME"], os.environ["RELEASE_BODY"]
        verify_changelog(tag, body)
        if args.history is not None:
            notes = json.loads(args.history.read_text(encoding="utf-8"))
            notes[tag] = body.strip()
            args.history.write_text(json.dumps(notes, ensure_ascii=False), encoding="utf-8")
        return
    if args.metadata:
        result = build_metadata(os.environ["GITHUB_REF_TYPE"], os.environ["GITHUB_REF_NAME"])
    else:
        pre = is_prerelease(args.tag)
        if args.prerelease is not None and pre != (args.prerelease == "true"):
            parser.error("Prerelease flag does not match tag")
        result = prepare(fetch_releases(args.repository), args.tag, pre, history=args.history)
    if output := os.environ.get("GITHUB_OUTPUT"):
        with Path(output).open("a", encoding="utf-8") as stream:
            for key, value in result.items():
                stream.write(f"{key}={value}\n")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
