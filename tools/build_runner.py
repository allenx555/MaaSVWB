from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DIST_PATH = PROJECT_ROOT / "install" / "runtime"
BUILD_PATH = PROJECT_ROOT / "build" / "pyinstaller"


def main() -> int:
    # Never overlay a previous distribution. package.ps1 creates a fresh staging tree.
    if DIST_PATH.exists():
        raise FileExistsError(f"Refusing to mix runtime versions in {DIST_PATH}. Run tools/package.ps1.")
    dist = BUILD_PATH / "dist"
    subprocess.run([
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
        "--distpath", str(dist), "--workpath", str(BUILD_PATH),
        str(PROJECT_ROOT / "tools" / "runtime.spec"),
    ], cwd=PROJECT_ROOT, check=True)
    shutil.copytree(dist / "runtime", DIST_PATH)
    print(f"Bundled runtime created in {DIST_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
