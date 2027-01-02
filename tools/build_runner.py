from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    output = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else PROJECT_ROOT
    runtime = output / "install" / "runtime"
    build = output / "build" / "pyinstaller"
    # Never overlay a previous distribution. package.ps1 creates a fresh staging tree.
    if runtime.exists():
        raise FileExistsError(f"Refusing to mix runtime versions in {runtime}. Run tools/package.ps1.")
    dist = build / "dist"
    subprocess.run([
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
        "--distpath", str(dist), "--workpath", str(build),
        str(PROJECT_ROOT / "tools" / "runtime.spec"),
    ], cwd=PROJECT_ROOT, check=True)
    shutil.copytree(dist / "runtime", runtime)
    print(f"Bundled runtime created in {runtime}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
