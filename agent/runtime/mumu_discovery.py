"""Read local MuMu installation and instance metadata without starting MuMu or ADB."""
from __future__ import annotations

from collections.abc import Iterator
import json
from pathlib import Path
import re


_VERSION = r"[0-9]+(?:\.[0-9]+)+"
_INSTANCE = re.compile(rf"MuMuPlayer-({_VERSION})-(0|[1-9][0-9]{{0,9}})", re.IGNORECASE)
_CONFIG_ERRORS = (OSError, ValueError, TypeError, KeyError, RecursionError)


def _unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("Duplicate MuMu configuration key")
    return data


def _read_config(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique_keys)
    if not isinstance(data, dict):
        raise ValueError("Invalid MuMu configuration")
    return data


def _instances(root: Path) -> Iterator[tuple[int, str, dict]]:
    """Only live VM directories count. Exported logs also contain VM configs."""
    seen: set[int] = set()
    for folder in (root / "vms").iterdir():
        name = _INSTANCE.fullmatch(folder.name)
        if not name or not folder.is_dir():
            continue
        index = int(name[2])
        vm = _read_config(folder / "configs" / "vm_config.json")["vm"]
        if index > 2147483647 or index in seen or not isinstance(vm, dict) or not vm:
            raise ValueError("Invalid or ambiguous MuMu instance")
        seen.add(index)
        yield index, name[1], vm


def _local(path: Path) -> bool:
    return path.is_absolute() and not str(path).startswith(("\\\\", "//")) and ".." not in path.parts


def detect_mumu(adb: Path | None, serial: str) -> tuple[Path, int] | None:
    """Read the primary ADB forwarding rule only. Never execute either binary or infer an index."""
    if (not isinstance(adb, Path) or not _local(adb) or adb.name.lower() != "adb.exe" or not isinstance(serial, str)
            or not re.fullmatch(r"127\.0\.0\.1:[1-9][0-9]{0,4}", serial)):
        return None
    port = serial.split(":")[1]
    if int(port) > 65535:
        return None
    folder = adb.parent
    version = None
    if folder.name.lower() == "nx_main":
        root = folder.parent
    elif (folder.name.lower() == "shell" and folder.parent.parent.name.lower() == "nx_device"
          and re.fullmatch(_VERSION, folder.parent.name)):
        version = folder.parent.name
        root = folder.parent.parent.parent
    else:
        return None

    cli = root / "nx_main" / "mumu-cli.exe"
    match = None
    try:
        if not adb.is_file() or not cli.is_file():
            return None
        for index, vm_version, vm in _instances(root):
            rule = vm["nat"]["port_forward"]["adb"]
            if not isinstance(rule, dict) or rule.get("host_ip", "127.0.0.1") != "127.0.0.1":
                return None
            host = str(rule["host_port"])
            if not re.fullmatch(r"[1-9][0-9]{0,4}", host) or int(host) > 65535:
                return None
            if host == port:
                if match is not None or (version and vm_version != version):
                    return None
                match = cli, index
    except _CONFIG_ERRORS:
        return None
    return match
