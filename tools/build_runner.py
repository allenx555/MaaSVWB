from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import maa


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DIST_PATH = PROJECT_ROOT / "install" / "runtime"
BUILD_PATH = PROJECT_ROOT / "build" / "pyinstaller"
MAA_AGENT_BINARY_PATH = Path(maa.__file__).resolve().parent.parent / "MaaAgentBinary"


def build(name: str, entry: Path) -> None:
    if not MAA_AGENT_BINARY_PATH.is_dir():
        raise FileNotFoundError(
            f"MaaAgentBinary was not found next to the maa package: {MAA_AGENT_BINARY_PATH}"
        )
    runner = name == "MaaSVWB.Runner"
    dist = BUILD_PATH / "dist" if runner else DIST_PATH
    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        *(["--onedir", "--contents-directory", "_runner"] if runner else ["--onefile"]),
        "--paths",
        str(PROJECT_ROOT / "agent"),
        "--collect-all",
        "maa",
        *(["--hidden-import", "comtypes.client"] if runner and sys.platform == "win32" else []),
        "--add-data",
        f"{MAA_AGENT_BINARY_PATH}{os.pathsep}MaaAgentBinary",
        "--name",
        name,
        "--distpath",
        str(dist),
        "--workpath",
        str(BUILD_PATH / name),
        "--specpath",
        str(BUILD_PATH),
        str(entry),
    ]
    subprocess.run(command, cwd=PROJECT_ROOT, check=True)
    if runner:
        # Flatten PyInstaller's outer directory while keeping Runner DLLs private.
        shutil.copytree(dist / name, DIST_PATH, dirs_exist_ok=True)


def main() -> int:
    DIST_PATH.mkdir(parents=True, exist_ok=True)
    BUILD_PATH.mkdir(parents=True, exist_ok=True)
    build("MaaSVWB.Runner", PROJECT_ROOT / "tools" / "run_android.py")
    build("MaaSVWB.Agent", PROJECT_ROOT / "agent" / "main.py")
    print(f"Bundled runtime created in {DIST_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
