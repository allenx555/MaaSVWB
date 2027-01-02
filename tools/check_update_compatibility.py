"""Run the v0.28.0 and previous stable installers against a real Windows ZIP."""
from __future__ import annotations

import argparse
from io import BytesIO
from pathlib import Path
import shutil
import subprocess
import sysconfig
import tempfile
import time
from zipfile import ZipFile

from archive_release import archive_release, validate_archive
from release_notes import STABLE_TAG, VERSION_TAG, git

ROOT = Path(__file__).resolve().parents[1]
BASELINE = "v0.28.0"
BASELINE_COMMIT = "13616fe30aec9ac63c3ade7c36f999c0ce25c085"


def stable_number(tag: str) -> tuple[int, ...]:
    if not STABLE_TAG.fullmatch(tag):
        raise ValueError(f"Expected a stable release tag, got {tag!r}")
    return tuple(map(int, tag[1:].split(".")))


def local_previous() -> str:
    if git("rev-parse", "--is-shallow-repository") != "false":
        raise ValueError("Update compatibility requires full Git history and release tags")
    tags = git("tag", "--list", "v*", "--merged", "HEAD").splitlines()
    stable = [tag for tag in tags if STABLE_TAG.fullmatch(tag)]
    if BASELINE not in stable:
        raise ValueError(f"Missing reachable {BASELINE} tag. Fetch the full release history before TagCI.")
    return max(stable, key=stable_number)


def installers(previous: str) -> dict[str, str]:
    if stable_number(previous) < stable_number(BASELINE):
        raise ValueError(f"Previous stable release {previous} predates {BASELINE}")
    revisions = {tag: git("rev-parse", "--verify", f"refs/tags/{tag}^{{commit}}")
                 for tag in dict.fromkeys((BASELINE, previous))}
    if revisions[BASELINE] != BASELINE_COMMIT:
        raise ValueError(f"Unexpected {BASELINE} commit: {revisions[BASELINE]}")
    return revisions


def build_local(work: Path, previous: str) -> tuple[Path, str]:
    # TagCI runs before creating a tag. Use an installable version only in this temporary package.
    major, minor, patch = stable_number(previous)
    target = f"v{major}.{minor}.{patch + 1}-ci.0"
    rid, arch = {"win-amd64": ("win-x64", "x86_64"), "win-arm64": ("win-arm64", "aarch64")}[sysconfig.get_platform()]
    output = work / "host"
    subprocess.run(["pwsh", "-NoProfile", "-File", str(ROOT / "tools/package.ps1"),
                    "-Version", target, "-RuntimeIdentifier", rid, "-StagingRoot", str(output)], check=True)
    path = work / f"MaaSVWB-win-{arch}-{target}.zip"
    archive_release(output / "install", path)
    return path, target


def check_installer(work: Path, tag: str, commit: str, target: str, archive: Path) -> None:
    print(f"[update] {tag} ({commit}) -> {target} with {archive.name}", flush=True)
    # Export the tagged project without switching the working tree. Only the
    # test driver comes from HEAD, including when the tag already has a driver.
    source = work / tag
    snapshot = subprocess.check_output(["git", "archive", "--format=zip", commit, "--",
                                        ".", ":(exclude)tools/UpdateCompatibility"])
    with ZipFile(BytesIO(snapshot)) as files:
        files.extractall(source)
    driver = Path("tools/UpdateCompatibility")
    (source / driver).mkdir()
    for name in ("UpdateCompatibility.csproj", "Program.cs"):
        shutil.copyfile(ROOT / driver / name, source / driver / name)
    sdk = ROOT / ".dotnet/dotnet.exe"
    # Keep the compiler and Avalonia statistics helper from holding open a
    # disposable project directory after the test process exits on Windows.
    subprocess.run([str(sdk) if sdk.is_file() else "dotnet", "run", "--disable-build-servers",
                    "-p:UsedAvaloniaProducts=", "--project", str(driver), "--no-launch-profile",
                    "--", tag, target, str(archive)], cwd=source, check=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--local", action="store_true", help="Build an isolated host package before tagging")
    mode.add_argument("--archive", type=Path, help="Downloaded release ZIP")
    parser.add_argument("--tag")
    parser.add_argument("--previous-stable")
    args = parser.parse_args()
    if args.local:
        if args.tag or args.previous_stable:
            parser.error("--local selects its own test versions")
        previous = local_previous()
    else:
        if not args.tag or not VERSION_TAG.fullmatch(args.tag) or not args.previous_stable:
            parser.error("--archive requires --tag and --previous-stable")
        previous = args.previous_stable
    revisions = installers(previous)
    build = ROOT / "build"
    build.mkdir(exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="upgrade-", dir=build))
    try:
        if args.local:
            archive, target = build_local(work, previous)
        else:
            archive, target = args.archive.resolve(), args.tag
            validate_archive(archive)
        for tag, commit in revisions.items():
            check_installer(work, tag, commit, target, archive)
    finally:
        # A Windows build helper may briefly keep its working directory open.
        for attempt in range(21):
            try:
                shutil.rmtree(work)
                break
            except PermissionError as error:
                if error.winerror not in (5, 32) or attempt == 20:
                    raise
                time.sleep(0.5)


if __name__ == "__main__":
    main()
