from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np
from maa.controller import AdbController, Controller
from maa.custom_action import CustomAction
from maa.resource import Resource
from maa.tasker import Tasker
from maa.toolkit import Toolkit

from routine import Platform
from runtime.i18n import tr
from runtime.paths import resource_bundles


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
            raise RuntimeError(tr("runner.adbOffline"))
    if not devices:
        raise RuntimeError(tr("runner.noAdb"))
    if len(devices) > 1 and serial is None:
        if on_multiple is not None:
            for device in devices:
                on_multiple(f"  {device.name}: {device.address}")
        raise RuntimeError(tr("runner.multipleAdb"))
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
        raise RuntimeError(tr("runner.adbShortSide"))
    if not controller.post_connection().wait().succeeded:
        raise RuntimeError(tr("runner.adbFailed"))
    return controller


@dataclass(frozen=True)
class TaskSession:
    """Own one controller binding, including the Resource that keeps Python callbacks alive."""
    controller: Controller
    resource: Resource
    tasker: Tasker

    def register(self, actions: Mapping[str, CustomAction]) -> Tasker:
        for name, action in actions.items():
            if not self.resource.register_custom_action(name, action):
                raise RuntimeError(tr("runner.actionFailed", name))
        return self.tasker


def bind_tasker(project_root: Path, controller: Controller) -> TaskSession:
    resource = Resource()
    for folder in resource_bundles(project_root):
        if not resource.post_bundle(str(folder)).wait().succeeded:
            raise RuntimeError(tr("runner.resourceFailed"))
    tasker = Tasker()
    if not tasker.bind(resource, controller) or not tasker.inited:
        raise RuntimeError(tr("runner.taskerFailed"))
    return TaskSession(controller, resource, tasker)


def create_tasker(
    project_root: Path,
    controller: Controller,
    action: CustomAction | None = None,
    extra_actions: Mapping[str, CustomAction] | None = None,
) -> Tasker:
    if action is None and extra_actions is None:
        from actions.registry import instances
        extra_actions = instances()
    actions = dict(extra_actions or {})
    if action is not None:
        actions["ExecuteSolution"] = action
    return bind_tasker(project_root, controller).register(actions)
