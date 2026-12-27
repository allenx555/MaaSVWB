from contextlib import contextmanager

from maa.context import Context
from maa.custom_action import CustomAction

from routine.config import data_directory
from routine.device import Blocked, DeviceLease, device_lock


class DeviceAction(CustomAction):
    """The Runner lends its lock. AgentServer constructs actions without one."""

    lease: DeviceLease | None = None

    @contextmanager
    def device(self, context: Context):
        if self.lease is not None:
            with self.lease.borrow() as device:
                yield device
            return
        # Maa's UUID can differ from the ADB serial. Only the latter identifies
        # the same target that the desktop and scheduled Runner locked.
        info = context.tasker.controller.info
        if info.get("type") != "adb" or not isinstance(info.get("adb_serial"), str):
            raise Blocked("无法确认通用客户端的 ADB 设备序列号")
        with device_lock(data_directory(), info["adb_serial"]) as owner:
            yield owner.device
