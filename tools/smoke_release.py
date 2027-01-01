from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
from zipfile import ZipFile

from archive_release import executable_paths, validate_archive
from setup_ocr import valid_model


def extract_release(archive_path: Path, destination: Path) -> None:
    validate_archive(archive_path)
    destination = destination.resolve()
    with ZipFile(archive_path) as archive:
        for entry in archive.infolist():
            path = (destination / entry.filename).resolve()
            if not path.is_relative_to(destination):
                raise ValueError(f"Release entry escapes extraction directory: {entry.filename}")
            if stat.S_ISLNK(entry.external_attr >> 16):
                raise ValueError(f"Unexpected symlink in release: {entry.filename}")
        archive.extractall(destination)


def clean_environment() -> dict[str, str]:
    env = os.environ.copy()
    for key in ("MAASVWB_ROOT", "MAAFW_BINARY_PATH", "PYTHONPATH", "PYTHONHOME"):
        env.pop(key, None)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def check_ocr(package_root: Path, working_directory: Path) -> None:
    if not valid_model(package_root / "resource/model/ocr"):
        raise RuntimeError("Missing or changed OCR model in the final release archive")
    # Use checkout fixtures, but the extracted native libraries, models and pipelines.
    # A separate process releases the DLLs before Windows removes the temporary directory.
    env = clean_environment()
    env.update(PYTHONPATH=str(Path(__file__).resolve().parents[1] / "tests"),
               MAAFW_BINARY_PATH=str(package_root / "runtime/_runner/maa/bin"),
               MAASVWB_ROOT=str(package_root), MAASVWB_TEST_BUNDLE=str(package_root), MAASVWB_REQUIRE_OCR="1")
    subprocess.run([sys.executable, "-B", "-m", "unittest", "-v", "test_game_screens"],
                   env=env, cwd=working_directory, check=True, timeout=180)
    print("PASS extracted native OCR and game resources on offline screens")


def check_agent(package_root: Path, working_directory: Path) -> None:
    """Verify the public AgentServer protocol via loopback, without an input device."""
    from maa.agent_client import AgentClient
    from maa.resource import Resource
    from maa.toolkit import Toolkit

    if not Toolkit.init_option(str(working_directory), {"logging": False}):
        raise RuntimeError("Could not initialize the test AgentClient")
    resource = Resource()
    client = AgentClient.create_tcp(0)
    from runtime.paths import resource_bundles
    if not (all(resource.post_bundle(str(path)).wait().succeeded for path in resource_bundles(package_root))
            and client.bind(resource) and client.set_timeout(15000)):
        raise RuntimeError("Could not bind the extracted bundle to the test AgentClient")
    identifier = client.identifier
    if not identifier or not identifier.isdecimal():
        raise RuntimeError("AgentClient did not allocate a TCP port")
    process = subprocess.Popen(
        [str(package_root / executable_paths()[2]), identifier],
        cwd=working_directory, env=clean_environment(),
    )
    try:
        if not client.connect():
            raise RuntimeError("Agent failed to connect")
        actions = sorted(client.custom_action_list)
        if not client.disconnect() or process.wait(timeout=15) != 0:
            raise RuntimeError("Agent failed to disconnect cleanly")
        if actions != ["ExecuteDeckTracker", "ExecuteDungeon", "ExecuteRoutine", "ExecuteSolution"]:
            raise RuntimeError(f"Unexpected Agent actions: {actions}")
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)
    print("PASS extracted Agent: connected, registered all four actions and exited")


def check_executables(package_root: Path, working_directory: Path) -> None:
    env = clean_environment()
    desktop, runner, agent = executable_paths()
    for relative, role, native in (
        (runner, "runner", "resource_registration"),
        (agent, "agent", "agent_library_load"),
        (desktop, "desktop", None),
    ):
        completed = subprocess.run(
            [str(package_root / relative), "--check-runtime" if role == "desktop" else "--self-check"],
            cwd=working_directory,
            env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=120, check=False,
        )
        if completed.returncode != 0:
            raise RuntimeError(f"{relative} failed ({completed.returncode}):\n{completed.stdout}\n{completed.stderr}")
        if role == "desktop":
            print(f"PASS extracted {relative}: desktop located the bundled Runner and catalogs")
            continue
        events = [json.loads(line.removeprefix("@maasvwb-event "))
                  for line in completed.stdout.splitlines() if line.startswith("@maasvwb-event ")]
        checks = [event for event in events if event.get("event") == "self_check"]
        if (len(checks) != 1 or checks[0].get("state") != "succeeded"
                or checks[0].get("role") != role or checks[0].get("native_check") != native):
            raise RuntimeError(f"{relative} did not report a successful self-check")
        if Path(checks[0].get("project_root", "")).resolve() != package_root.resolve():
            raise RuntimeError(f"{relative} loaded resources outside the extracted package")
        print(f"PASS extracted {relative}: resources, imports and native runtime")


def smoke_release(archive_path: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="maasvwb-release-smoke-") as temporary:
        root = Path(temporary)
        package = root / "发布包 with spaces"
        working = root / "unrelated-working-directory"
        working.mkdir()
        extract_release(archive_path, package)
        expected = os.environ.get("MAASVWB_CARD_PACK")
        if expected:
            bundled = package / "cards/cards.zip"
            if not bundled.is_file() or bundled.read_bytes() != Path(expected).read_bytes():
                raise RuntimeError("Missing or changed tracker resource pack in the final release archive")
            print("PASS extracted cards/cards.zip matches the pinned tracker resource pack")
        check_executables(package, working)
        check_ocr(package, working)
        check_agent(package, working)


def main() -> None:
    parser = argparse.ArgumentParser(description="Smoke-test the downloaded final release ZIP without a device")
    parser.add_argument("--archive", type=Path, required=True)
    args = parser.parse_args()
    smoke_release(args.archive.resolve())


if __name__ == "__main__":
    main()
