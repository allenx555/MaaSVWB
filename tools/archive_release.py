from __future__ import annotations

import argparse
import json
import os
from pathlib import Path, PurePosixPath
import stat
import sys
from zipfile import ZIP_DEFLATED, ZipFile

from setup_ocr import OCR_SHA256

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent"))
from runtime.languages import LOCALE  # noqa: E402

# Also embedded in the desktop updater. New resources belong inside a managed
# directory and still need an explicit release_group rule.
UPDATE_LAYOUT: dict[str, list[str]] = json.loads(Path(__file__).with_name("update_layout.json").read_text("utf-8"))


def executable_paths() -> tuple[str, ...]:
    return (
        "MaaSVWB.exe",
        "runtime/MaaSVWB.Runner.exe",
        "runtime/MaaSVWB.Agent.exe",
    )


def release_group(name: str) -> str:
    """Classify the outer ZIP only. Keep user data and build products out of releases."""
    path = PurePosixPath(name)
    if (not path.parts or path.is_absolute() or ".." in path.parts or "\\" in name or ":" in name
            or path.as_posix() != name or any(part.endswith((" ", ".")) for part in path.parts)):
        raise ValueError(f"Release entry escapes extraction directory: {name}")
    allowed = UPDATE_LAYOUT["ManagedFiles" if len(path.parts) == 1 else "ManagedFolders"]
    if path.parts[0] not in allowed:
        raise ValueError(f"Unexpected release file outside the v0.28.0 update layout: {name}")
    if name in executable_paths():
        return path.stem
    if name in ("README.md", "LICENSE", "interface.json", "control.ps1", "icon.png", "catalog/release_history.json"):
        return "Desktop assets"
    if path.parent == PurePosixPath("licenses") and path.suffix in (".md", ".txt"):
        return "Licenses"
    if path.parent == PurePosixPath("i18n/ui") and path.suffix == ".json" and LOCALE.fullmatch(path.stem):
        return "Desktop assets"
    if path.parts[:2] == ("i18n", "game") and len(path.parts) >= 4 and LOCALE.fullmatch(path.parts[2]):
        if len(path.parts) == 4 and path.name in {
                "pack.json", "recognition.json", "solutions.json", "ocr_aliases.json"}:
            return "Game resources"
        if (len(path.parts) == 5 and path.parts[3] == "pipeline"
                and path.suffix == ".json" and path.stem.isidentifier()):
            return "Game resources"
    if name in ("cards/index.json", "cards/cards.zip"):
        return "Cards"
    if path.parent == PurePosixPath("resource/model/ocr") and path.name in OCR_SHA256:
        return "OCR"
    if name in ("catalog/puzzle_catalog.json", "catalog/tutorial_catalog.json", "catalog/automation_tasks.json",
                "battle/card_catalog.json", "resource/default_pipeline.json", "resource/image/battle/extra_energy_available.png"):
        return "Game resources"
    if (path.parent.as_posix() in ("resource/solutions", "resource/pipeline", "resource/layouts", "battle/profiles")
            and path.suffix == ".json" and path.stem.isidentifier()):
        return "Game resources"
    if path.parent == PurePosixPath("resource/recordings") and path.suffix == ".mmor":
        return "Game resources"
    if name.startswith("runtime/_runner/") and len(path.parts) >= 3:
        package = path.parts[2]
        if package == "MaaAgentBinary" and path.name in {
            "LICENSE", "README.md", "maatouch", "minicap", "minicap-nopie", "minicap.so", "minitouch", "minitouch-nopie",
        }:
            return "Android helpers"
        if path.suffix in (".pyd", ".dll") or name == "runtime/_runner/base_library.zip":
            return "Shared runtime"
        if package.endswith(".dist-info") and path.suffix in ("", ".md", ".txt"):
            return "Shared runtime"
    raise ValueError(f"Unexpected release file: {name}")


def validate_archive(path: Path) -> None:
    """Fail before extraction if the final ZIP exceeds the v0.28.0 updater limits."""
    if path.stat().st_size > 512 * 1024**2:
        raise ValueError("Update ZIP exceeds 512 MiB")
    with ZipFile(path) as archive:
        entries = archive.infolist()
        if len(entries) > 20_000 or sum(item.file_size for item in entries) > 2 * 1024**3:
            raise ValueError("Update ZIP exceeds 20,000 entries or 2 GiB extracted")
        seen: set[str] = set()
        for item in entries:
            name = item.filename
            if item.is_dir() or stat.S_ISLNK(item.external_attr >> 16) or item.external_attr & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError(f"Unexpected directory or link in update ZIP: {name}")
            if name.casefold() in seen:
                raise ValueError(f"Duplicate update ZIP entry: {name}")
            seen.add(name.casefold())
            release_group(name)
        nonempty = {item.filename for item in entries if item.file_size}
        for name in UPDATE_LAYOUT["PackageRequired"]:
            if name not in nonempty:
                raise ValueError(f"Missing or empty v0.28.0 update file: {name}")
        damaged = archive.testzip()
        if damaged is not None:
            raise ValueError(f"Corrupt release entry: {damaged}")


def release_files(source: Path, *, prefix: str = "") -> list[tuple[Path, str]]:
    """Apply the same scope before staging assets and before creating a ZIP."""
    files = []
    if not source.is_dir():
        raise ValueError(f"Release directory does not exist: {source}")
    for path in (source, *sorted(source.rglob("*"))):
        name = (PurePosixPath(prefix) / path.relative_to(source).as_posix()).as_posix()
        if path.is_symlink() or getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError(f"Unexpected release link: {name}")
        if prefix and name == "resource/model/.gitignore":
            continue
        if path.is_file():
            release_group(name)
            files.append((path, name))
    return files


def archive_release(source: Path, output: Path) -> None:
    source = source.resolve()
    output = output.resolve()
    if not source.is_dir():
        raise ValueError(f"Release directory does not exist: {source}")
    if output.is_relative_to(source):
        raise ValueError("Release archive must be outside the source directory")
    for name in executable_paths():
        if not (source / name).is_file():
            raise ValueError(f"Missing release executable: {name}")
    files = release_files(source)
    output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(output, "w", compression=ZIP_DEFLATED) as archive:
        for path, name in files:
            archive.write(path, name)
    validate_archive(output)


def write_report(path: Path, previous_bytes: int = 0) -> None:
    files = []
    groups: dict[str, int] = {}
    with ZipFile(path) as archive:
        for item in archive.infolist():
            if item.is_dir():
                continue
            group = release_group(item.filename)
            groups[group] = groups.get(group, 0) + item.compress_size
            files.append(dict(path=item.filename, group=group, bytes=item.file_size, zip_bytes=item.compress_size))
    size = path.stat().st_size
    groups["ZIP headers"] = size - sum(groups.values())
    report = dict(archive=path.name, zip_bytes=size, previous_bytes=previous_bytes or None, groups=groups, files=files)
    path.with_suffix(".manifest.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    mib = 1024 ** 2
    delta = f" ({(size - previous_bytes) / mib:+.2f} MiB vs previous release)" if previous_bytes else ""
    lines = [f"### {path.name}", f"{size / mib:.2f} MiB{delta}, {len(files)} files", "",
             "| Component | MiB |", "| --- | ---: |"]
    lines.extend(f"| {group} | {amount / mib:.2f} |" for group, amount in
                 sorted(groups.items(), key=lambda pair: -pair[1]))
    summary = "\n".join(lines) + "\n"
    print(summary)
    if output := os.environ.get("GITHUB_STEP_SUMMARY"):
        with Path(output).open("a", encoding="utf-8") as stream:
            stream.write(summary)


def main() -> None:
    parser = argparse.ArgumentParser(description="Archive a release before Artifact upload")
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--previous-bytes", type=int, default=0)
    args = parser.parse_args()
    archive_release(args.source, args.output)
    write_report(args.output, args.previous_bytes)
    print(f"Release archive verified: {args.output}")


if __name__ == "__main__":
    main()
