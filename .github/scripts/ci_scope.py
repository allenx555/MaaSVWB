"""Select Windows checks and validate local Markdown targets without network access."""

import os
import re
import subprocess
from pathlib import Path
from urllib.parse import unquote


def scope(paths: list[str] | None) -> tuple[bool, bool, bool]:
    # A release, manual run or unknown diff must never silently lose coverage.
    if paths is None:
        return True, True, True
    code = [
        p for p in paths
        if not (p.endswith(".md") or p.startswith((".github/ISSUE_TEMPLATE/", ".github/DISCUSSION_TEMPLATE/",
                                                  ".github/scripts/"))
                or p in {".github/CODEOWNERS", ".github/workflows/pr-title.yml",
                         ".github/workflows/triage.yml"})
    ]
    resource = any(not p.startswith("gui/") for p in code)
    desktop = any(not p.startswith(("assets/resource/", "deps/tools/")) for p in code)
    maa = any(not p.startswith(("agent/", "tests/", "gui/")) for p in code)
    return resource, desktop, maa


def check_links(doc: Path) -> None:
    """Check relative inline links and images. Ignore fragments, URLs and fenced examples."""
    fence = None
    for number, line in enumerate(doc.read_text(encoding="utf-8").splitlines(), 1):
        if fence:
            if line.strip().startswith(fence):
                fence = None
            continue
        if start := re.match(r"^\s*(`{3,}|~{3,})", line):
            fence = start[1]
            continue
        for raw in re.findall(r"\]\(([^ )]+)", line):
            if re.match(r"^(?:[a-zA-Z][\w+.-]*:|/|#)", raw):
                continue
            target = unquote(raw.split("#")[0].split("?")[0])
            if target and not (doc.parent / target).exists():
                raise ValueError(f"{doc}:{number}: missing local link target {target!r}")


def main() -> None:
    base = os.environ.get("BASE_SHA", "")
    paths = None
    if (re.fullmatch("[0-9a-f]{40}", base) and base != "0" * 40
            and subprocess.run(["git", "cat-file", "-e", base + "^{commit}"]).returncode == 0):
        subprocess.run(["git", "diff", "--check", base, "HEAD"], check=True)
        diff = subprocess.check_output(["git", "diff", "--name-only", "-z", "--no-renames", base, "HEAD"])
        paths = [os.fsdecode(path) for path in diff.split(b"\0") if path]
        for path in paths:
            if path.endswith(".md") and Path(path).is_file():
                check_links(Path(path))
    resource, desktop, maa = scope(paths)
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        for key, enabled in (("resource", resource), ("desktop", desktop), ("maa", maa)):
            print(f"{key}={str(enabled).lower()}", file=output)


if __name__ == "__main__":
    main()
