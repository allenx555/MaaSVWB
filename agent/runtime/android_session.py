"""Opt-in Android session changes, while the caller holds the device lease."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass
import re
import subprocess
import time

from routine.config import RESOLUTIONS as ANDROID_RESOLUTIONS
from routine.device import Blocked, Cancelled
from runtime.game_display import _adb, locate_display


Size = tuple[int, int]
Stop = Callable[[], bool]
PACKAGE = "com.netease.yzs"
RESOLUTIONS = tuple((int(w), int(h)) for w, h in (size.split("x") for size in ANDROID_RESOLUTIONS))


@dataclass(frozen=True)
class _Target:
    serial: str
    user: str
    display: int
    unique_id: str
    rotated: bool

    def wm_size(self, size: Size) -> Size:
        # Android's wm uses natural orientation, dumpsys "real" follows rotation.
        return (size[1], size[0]) if self.rotated else size


@dataclass(frozen=True)
class Resolution:
    target: _Target
    physical: Size
    override: Size | None
    requested: Size


def _shell(device, stopped: Stop, *args: str) -> str:
    if stopped():
        raise Cancelled()
    if not device.address or not str(device.address).strip():
        raise Blocked("未选择安卓设备")
    try:
        return _adb(device, "shell", *args).decode(errors="replace").strip()
    except subprocess.CalledProcessError as error:
        # Some Android builds print valid help and return -1. The caller still
        # requires explicit per-display size support before issuing a write.
        if args == ("wm", "help") and error.returncode == 255 and error.output:
            return error.output.decode(errors="replace").strip()
        raise Blocked("无法确认所选设备的安卓命令执行结果") from error
    except (OSError, subprocess.SubprocessError) as error:
        raise Blocked("无法确认所选设备的安卓命令执行结果") from error


def _game(device, stopped: Stop) -> tuple[_Target, Size | None]:
    """Match the foreground package, Android user and local display before any write."""
    displays = _shell(device, stopped, "dumpsys", "display")
    activities = _shell(device, stopped, "dumpsys", "activity", "activities")
    located = locate_display(activities, displays)
    logical = located[0] if located else 0
    sections = re.split(r"(?m)^Display #(\d+) \(activities", activities)
    if len(sections) > 1:
        matches = []
        for key, section in zip(sections[1::2], sections[2::2]):
            if key == str(logical):
                matches.append(section)
            elif re.search(r"(?m)^[ \t]*(?:topResumedActivity|mResumedActivity)\b[^\n]*\scom\.netease\.yzs/", section):
                raise Blocked("多个安卓显示屏同时运行影之诗，未操作")
        if len(matches) != 1:
            raise Blocked("无法确认影之诗所在的安卓显示屏")
        activities = matches[0]
    resumed = re.findall(r"(?m)^[ \t]*(?:topResumedActivity|mResumedActivity|ResumedActivity)"
                         r"[ \t]*[:=][ \t]*(.+)$", activities)
    users = set()
    for line in resumed:
        match = re.search(r"\bActivityRecord\{[^}]*\bu([0-9]+)\s+com\.netease\.yzs/", line)
        if not match:
            raise Blocked("请保持影之诗独占目标屏幕前台，未操作其他应用")
        users.add(match[1])
    if len(users) != 1:
        raise Blocked("无法唯一确认影之诗的安卓用户和前台状态")

    records = re.findall(r"(?m)^[ \t]*mOverrideDisplayInfo=(.+)$", displays)
    if located is None and len(records) != 1:
        raise Blocked("无法确认安卓显示屏，未使用默认屏幕")
    active = [s for s in records if re.search(rf"\bdisplayId {logical}\b", s)]
    identity = re.search(r'\buniqueId "local:([0-9]+)"', active[0]) if len(active) == 1 else None
    if not identity or (located and identity[1] != located[1]):
        raise Blocked("无法核实游戏显示屏的物理标识")
    if sum(identity[0] in record for record in records) != 1:
        raise Blocked("多个安卓显示屏指向同一物理屏幕，未操作")
    dimensions = re.search(r"\breal (\d+) x (\d+)\b", active[0])
    real = (int(dimensions[1]), int(dimensions[2])) if dimensions else None
    rotated = bool(re.search(r"\brotation [13]\b", active[0]))
    return _Target(str(device.address), users.pop(), logical, identity[1], rotated), real


def _read_size(device, target: _Target, stopped: Stop) -> tuple[Size, Size | None]:
    result = _shell(device, stopped, "wm", "size", "-d", str(target.display))
    match = re.fullmatch(r"Physical size: ([1-9][0-9]{0,4})x([1-9][0-9]{0,4})"
                         r"(?:\s+Override size: ([1-9][0-9]{0,4})x([1-9][0-9]{0,4}))?", result)
    if not match:
        raise Blocked("无法读取游戏屏幕的物理分辨率和覆盖设置")
    return (int(match[1]), int(match[2])), (int(match[3]), int(match[4])) if match[3] else None


def _write_size(device, target: _Target, override: Size | None, stopped: Stop) -> None:
    # 'wm reset' would also change density and rotation. Scope only the size override.
    value = f"{override[0]}x{override[1]}" if override else "reset"
    result = _shell(device, stopped, "wm", "size", value, "-d", str(target.display))
    if result:
        raise Blocked("安卓未确认分辨率设置，请检查模拟器权限")


def _verify(device, target: _Target, size: Size, stopped: Stop) -> None:
    # A resize can recreate the activity. Never issue another write while it is settling.
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        time.sleep(0.2)
        try:
            current, real = _game(device, stopped)
        except Blocked:
            continue
        if current != target:
            raise Blocked("游戏所在设备、用户或显示屏已变化")
        if real == size:
            return
    raise Blocked("未能核实影之诗所在屏幕的实际分辨率")


def capture_target(device, stopped: Stop) -> _Target:
    target, _ = _game(device, stopped)
    return target


def apply_resolution(device, size: Size, stopped: Stop, *,
                     expected: _Target | None = None) -> tuple[Size, Resolution | None]:
    """Keep a supported display intact and remember only overrides we applied."""
    if size not in RESOLUTIONS or any(type(n) is not int for n in size):
        raise Blocked("请选择 1280×720、1600×900 或 1920×1080")
    target, real = _game(device, stopped)
    if expected is not None and target != expected:
        raise Blocked("游戏所在设备、用户或显示屏已变化，未修改分辨率")
    if real is not None and real in RESOLUTIONS:
        return real, None
    # Some older builds silently ignore an extra argument and change display 0.
    help_text = _shell(device, stopped, "wm", "help")
    if not re.search(r"(?m)^[ \t]*size\s+[^\n]*\[-d DISPLAY_ID\]", help_text):
        raise Blocked("模拟器不支持按显示屏指定分辨率，未修改默认屏幕")
    physical, override = _read_size(device, target, stopped)
    if not real or target.wm_size(real) != (override or physical):
        raise Blocked("游戏画面与安卓显示尺寸不一致，未修改分辨率")
    original = Resolution(target, physical, override, size)
    if _game(device, stopped) != (target, real):
        raise Blocked("游戏屏幕已变化，未修改分辨率")
    desired = None if target.wm_size(size) == physical else target.wm_size(size)
    try:
        _write_size(device, target, desired, stopped)
        if _read_size(device, target, stopped) != (physical, desired):
            raise Blocked("模拟器未应用所选分辨率")
        _verify(device, target, size, stopped)
        return size, original
    except (Blocked, Cancelled, KeyboardInterrupt):
        # A stop or lost ADB response can arrive after Android has already applied the size.
        restore_resolution(device, original, size, lambda: False)
        raise


def _boot_id(device) -> str:
    # An emulator may reuse the same loopback port and local display number.
    try:
        value = _shell(device, lambda: False, "cat", "/proc/sys/kernel/random/boot_id")
    except Blocked:
        return ""
    return value if re.fullmatch(r"[a-fA-F0-9-]{36}", value) else ""


def recovery_info(device, original: Resolution) -> dict:
    data = asdict(original)
    data["boot"] = _boot_id(device)
    return data


def recover_resolution(device, data: dict, requested: Size) -> None:
    target, real = _game(device, lambda: False)
    if (not data.get("boot") or data["boot"] != _boot_id(device) or data["target"] != asdict(target)
            or requested not in RESOLUTIONS or list(requested) != data["requested"]):
        raise Blocked("无法确认上次调整的安卓设备、用户或显示屏")
    physical = tuple(data["physical"])
    override = None if data["override"] is None else tuple(data["override"])
    for size in (physical, override):
        if size is not None and (len(size) != 2 or any(type(n) is not int or not 0 < n < 100000 for n in size)):
            raise Blocked("上次安卓分辨率记录无效")
    original = Resolution(target, physical, override, requested)
    if real != requested and (real != target.wm_size(override or physical)
                              or _read_size(device, target, lambda: False) != (physical, override)):
        raise Blocked("安卓显示尺寸已变化，未覆盖当前设置")
    restore_resolution(device, original, requested, lambda: False)


def restore_resolution(device, original: Resolution | None, requested: Size, stopped: Stop) -> None:
    """Compare before restoring. Never replace a newer setting or a reused display ID."""
    if original is None:
        return
    target = original.target
    if str(device.address) != target.serial or requested != original.requested:
        raise Blocked("设备或本轮目标分辨率不匹配，未覆盖当前设置")
    physical, override = _read_size(device, target, stopped)
    if (physical, override) == (original.physical, original.override):
        return
    desired = None if target.wm_size(requested) == original.physical else target.wm_size(requested)
    if physical != original.physical or override != desired:
        raise Blocked("分辨率已被另外修改，未覆盖当前设置")
    current, real = _game(device, stopped)
    previous = target.wm_size(original.override or original.physical)
    if current != target or real not in (requested, previous):
        raise Blocked("游戏显示屏已变化，未覆盖当前设置")
    _write_size(device, target, original.override, stopped)
    if _read_size(device, target, stopped) != (original.physical, original.override):
        raise Blocked("未能恢复本轮修改前的安卓分辨率，请手动核对")
    _verify(device, target, previous, stopped)


def close_game(device, stopped: Stop, *, expected: _Target) -> bool:
    """Force-stop only the foreground CN package for its verified Android user."""
    target = capture_target(device, stopped)
    if target != expected:
        raise Blocked("游戏所在设备、用户或显示屏已变化，未关闭游戏")
    if _shell(device, stopped, "am", "force-stop", "--user", target.user, PACKAGE):
        return False
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        info = _shell(device, stopped, "dumpsys", "package", PACKAGE)
        states = re.findall(rf"(?m)^[ \t]*User {target.user}:[^\n]*\bstopped=(true|false)\b", info)
        if f"Package [{PACKAGE}]" in info and states == ["true"]:
            return True
        time.sleep(0.2)
    return False
