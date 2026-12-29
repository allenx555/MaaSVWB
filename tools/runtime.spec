"""One dependency graph and two independent entry points, each with its own runtime hooks."""
from pathlib import Path
import sys

import maa
from PyInstaller.utils.hooks import collect_all


root = Path(SPECPATH).parent
scripts = [root / "tools/run_android.py", root / "agent/main.py"]
auxiliary = Path(maa.__file__).resolve().parent.parent / "MaaAgentBinary"
if not auxiliary.is_dir():
    raise FileNotFoundError(auxiliary)

data, binaries, imports = collect_all("maa", include_py_files=False)
analysis = Analysis(
    [str(script) for script in scripts],
    pathex=[str(root / "agent")],
    datas=[*data, (str(auxiliary), "MaaAgentBinary")],
    binaries=binaries,
    hiddenimports=imports + (["comtypes.client"] if sys.platform == "win32" else []),
    # ADB captures and diagnostic output use PNG. Card art is decoded by Avalonia.
    excludes=["PIL.AvifImagePlugin", "PIL._avif"],
)
modules = PYZ(analysis.pure)
# PyInstaller prepends runtime hooks. Never run the other entry point as a hook.
hooks = [item for item in analysis.scripts if Path(item[1]) not in scripts]
entries = {Path(item[1]): item for item in analysis.scripts if Path(item[1]) in scripts}
if set(entries) != set(scripts):
    raise RuntimeError("Missing Runner or Agent script in PyInstaller analysis")


def executable(name, script):
    return EXE(modules, [*hooks, entries[script]], [], name=name, console=True,
               exclude_binaries=True, contents_directory="_runner")


COLLECT(executable("MaaSVWB.Runner", scripts[0]), executable("MaaSVWB.Agent", scripts[1]),
        analysis.binaries, analysis.datas, name="runtime")
