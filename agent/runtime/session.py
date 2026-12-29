from __future__ import annotations

from pathlib import Path
from collections.abc import Mapping
from typing import Callable

import numpy as np
from maa.controller import AdbController, Controller
from maa.custom_action import CustomAction
from maa.resource import Resource
from maa.tasker import Tasker
from maa.toolkit import Toolkit

from routine import Platform


def prepare_platform(root: Path, platform: Platform, *, for_input: bool) -> None:
    if platform.pc and for_input:
        from runtime.windows_launcher import prepare_dpi
        prepare_dpi()
    Toolkit.init_option(str(platform.folder(root / "debug") if platform.pc else root))


def matches_input_area(frame: np.ndarray, size: tuple[int, int]) -> bool:
    """Reject a mismatched raw aspect ratio or clear opposing black bars. Never rescale input."""
    width, height = size
    if (width <= 0 or width * 9 != height * 16 or frame.ndim != 3 or frame.shape[2] < 3
            or frame.shape[:2] not in ((height, width), (720, 1280))):
        return False
    pixels = frame[:, :, :3]
    return not ((pixels[:8].max() <= 3 and pixels[-8:].max() <= 3)
                or (pixels[:, :8].max() <= 3 and pixels[:, -8:].max() <= 3))


def choose_device(
    adb_path: Path | None = None,
    serial: str | None = None,
    on_multiple: Callable[[str], None] | None = None,
):
    devices = Toolkit.find_adb_devices(adb_path) if adb_path else Toolkit.find_adb_devices()
    if serial is not None:
        devices = [device for device in devices if device.address == serial]
        if not serial.strip() or not devices:
            raise RuntimeError("指定的 ADB 设备已离线或序列号无效，请重新选择设备。")
    if not devices:
        raise RuntimeError(
            "未找到 ADB 设备。请启动模拟器、开启 ADB，并通过 --adb 指定 adb.exe。"
        )
    if len(devices) > 1 and serial is None:
        if on_multiple is not None:
            for device in devices:
                on_multiple(f"  {device.name}: {device.address}")
        raise RuntimeError("发现多台 ADB 设备，请用 --serial 明确指定目标。")
    return devices[0]


def connect_controller(device, short_side: int = 720) -> AdbController:
    controller = AdbController(
        adb_path=device.adb_path,
        address=device.address,
        screencap_methods=device.screencap_methods,
        input_methods=device.input_methods,
        config=device.config,
    )
    if not controller.set_screenshot_target_short_side(short_side):
        raise RuntimeError("无法设置安卓截图短边")
    if not controller.post_connection().wait().succeeded:
        raise RuntimeError("ADB Controller 连接失败，请检查 debug 日志")
    return controller


def create_tasker(
    project_root: Path,
    controller: Controller,
    action: CustomAction | None = None,
    extra_actions: Mapping[str, CustomAction] | None = None,
) -> Tasker:
    resource_root = next(
        (
            candidate
            for candidate in (
                project_root / "assets" / "resource",
                project_root / "resource",
            )
            if candidate.is_dir()
        ),
        None,
    )
    if resource_root is None:
        raise RuntimeError("找不到 MaaSVWB resource 目录")
    resource = Resource()
    bundle = resource.post_bundle(str(resource_root)).wait()
    if not bundle.succeeded:
        raise RuntimeError("资源加载失败，请检查 Pipeline 和 debug 日志")
    if action is None and extra_actions is None:
        from actions.registry import instances
        extra_actions = instances()
    actions = dict(extra_actions or {})
    if action is not None:
        actions["ExecuteSolution"] = action
    for name, extra_action in actions.items():
        if not resource.register_custom_action(name, extra_action):
            raise RuntimeError(f"注册 {name} 自定义动作失败")

    tasker = Tasker()
    tasker.bind(resource, controller)
    if not tasker.inited:
        raise RuntimeError("MaaFramework Tasker 初始化失败")
    return tasker
