"""Shared MuMu startup for the two CN clients, with ADB handling for Android only."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import json
from pathlib import Path
import re
import subprocess
import time

from routine.device import Blocked, Cancelled, Transient, device_lock
from runtime.i18n import tr
from runtime.mumu_discovery import HD_PACKAGE


def instance_lock(folder: Path, index: int):
    # Keep the lock name used by existing Android runners and scheduled jobs.
    return device_lock(folder, f"mumu:android:{index}")


def validate_target(cli: Path, index: int) -> None:
    if (not cli.is_absolute() or str(cli).startswith(("\\\\", "//")) or ".." in cli.parts
            or cli.name.lower() != "mumu-cli.exe"):
        raise ValueError("请选择本机安装目录下的 mumu-cli.exe")
    if type(index) is not int or not 0 <= index <= 2147483647:
        raise ValueError("请检查 MuMu 实例编号")


@dataclass(frozen=True)
class AndroidEmulator:
    cli: str
    index: int
    timeout_seconds: int = 120
    close: bool = False
    auto_detect: bool = False

    @classmethod
    def parse(cls, data: dict, serial: str, *, auto_start: bool, close_game: bool) -> AndroidEmulator:
        if not isinstance(data, dict):
            raise ValueError("MuMu 模拟器启动参数无效")
        try:
            option = cls(**data)
        except TypeError as error:
            raise ValueError("请填写 MuMu 模拟器程序和实例编号") from error
        if type(option.auto_detect) is not bool or type(option.index) is not int:
            raise ValueError("请检查 MuMu 自动检测选项和实例编号")
        if option.auto_detect:
            if option.cli != "" or option.index != -1:
                raise ValueError("自动检测 MuMu 时不能同时指定程序和实例编号")
        elif not isinstance(option.cli, str):
            raise ValueError("请选择本机安装目录下的 mumu-cli.exe")
        else:
            validate_target(Path(option.cli), option.index)
        if (type(option.timeout_seconds) is not int or not 10 <= option.timeout_seconds <= 300
                or type(option.close) is not bool):
            raise ValueError("请检查 MuMu 实例编号和等待时间（10–300 秒）")
        if (not isinstance(serial, str) or not re.fullmatch(r"127\.0\.0\.1:[1-9][0-9]{0,4}", serial)
                or int(serial.split(":")[1]) > 65535):
            raise ValueError("请指定 MuMu 实例的设备序列号（127.0.0.1:端口）")
        if not auto_start or (option.close and not close_game):
            raise ValueError("启动模拟器需开启自动启动，关闭模拟器还需开启自动关闭游戏")
        return option


class MuMuInstance:
    """Boot one selected VM at most once, independently of the game client."""

    def __init__(self, cli: Path, index: int,
                 stopped: Callable[[], bool], status: Callable[[str], None]):
        validate_target(cli, index)
        self.cli = cli
        self.index = index
        self.stopped = stopped
        self.status = status
        self._started = False
        self._identity: tuple | None = None

    def _remaining(self, deadline: float) -> float:
        if self.stopped():
            raise Cancelled()
        seconds = deadline - time.monotonic()
        if seconds <= 0:
            raise Transient("等待 MuMu 设备就绪超时")
        return seconds

    def _run(self, deadline: float, *args: str) -> bytes:
        return subprocess.check_output(args, timeout=min(8, self._remaining(deadline)), stderr=subprocess.DEVNULL,
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def _cli(self, deadline: float, *action: str) -> dict:
        args = [str(self.cli), "control" if action else "info", "-v", str(self.index), *action]
        try:
            response = json.loads(self._run(deadline, *args))
        except (ValueError, OSError, subprocess.SubprocessError) as error:
            raise Blocked("MuMu 命令失败或返回内容无法识别，请检查程序路径和实例编号") from error
        if isinstance(response, dict) and set(response) == {str(self.index)}:
            response = response[str(self.index)]
        if not isinstance(response, dict) or str(response.get("index", self.index)) != str(self.index):
            raise Blocked("MuMu 未返回唯一实例信息")
        if action:
            code = response.get("errcode", response.get("error_code"))
            if type(code) is not int or code != 0:
                raise Blocked("MuMu 未确认模拟器操作成功")
        elif ("index" not in response or response.get("error_code", 0) != 0 or response.get("errcode", 0) != 0
              or type(response.get("is_process_started")) is not bool):
            raise Blocked("无法确认已选 MuMu 实例和运行状态")
        return response

    @staticmethod
    def _process(info: dict) -> tuple:
        return info.get("created_timestamp"), info.get("pid"), info.get("headless_pid")

    def _bound(self, info: dict) -> bool:
        if not info["is_process_started"]:
            if info.get("is_android_started") or info.get("pid") or info.get("headless_pid"):
                raise Blocked("MuMu 实例状态不一致，未尝试启动")
            return False
        if info.get("launch_err_code", 0) != 0:
            raise Blocked("MuMu 报告实例启动失败")
        if not (info.get("is_android_started") is True or info.get("player_state") == "start_finished"):
            return False
        if not any(type(pid) is int and pid > 0 for pid in self._process(info)[1:]):
            raise Blocked("无法核实 MuMu 实例进程")
        return True

    def ensure_started(self, deadline: float, *, initial: dict | None = None, connected: bool = False) -> dict:
        if not self.cli.is_file():
            raise Blocked("未找到本机 mumu-cli.exe，请检查 MuMu 安装目录")
        before = self._cli(deadline)
        if initial is not None and (initial.get("created_timestamp") != before.get("created_timestamp")
                                    or initial["is_process_started"] and not before["is_process_started"]):
            raise Blocked("连接期间 MuMu 实例已变化，未尝试启动")
        if self._bound(before):
            self._identity = self._process(before)
        if not before["is_process_started"]:
            if connected:
                raise Blocked("所选 ADB 地址已在线，但 MuMu 实例未运行，未尝试启动")
            self.status(tr("runner.mumuStart", self.index))
            self._cli(deadline, "launch")
            self._started = True
        else:
            self.status(tr("runner.mumuWait", self.index))
        while True:
            info = self._cli(deadline)
            if before.get("created_timestamp") != info.get("created_timestamp"):
                raise Blocked("MuMu 实例已变化，未操作游戏")
            if self._bound(info):
                process = self._process(info)
                if self._identity is not None and self._identity != process:
                    raise Blocked("MuMu 实例已重启，未操作游戏")
                self._identity = process
                self._remaining(deadline)
                return info
            time.sleep(min(1, self._remaining(deadline)))

    def verify(self, deadline: float | None = None) -> None:
        info = self._cli(time.monotonic() + 8 if deadline is None else deadline)
        if not self._bound(info) or self._process(info) != self._identity:
            raise Blocked("MuMu 实例或进程已变化，停止操作")

    def launch_hd(self) -> None:
        self.verify()
        self.status(tr("runner.mumuHd", self.index))
        self._cli(time.monotonic() + 8, "app", "launch", "-pkg", HD_PACKAGE)


class MuMuSession(MuMuInstance):
    """Android adds address validation, ADB boot checks and optional shutdown."""

    def __init__(self, config: AndroidEmulator, serial: str, adb: Path | None,
                 stopped: Callable[[], bool], status: Callable[[str], None]):
        super().__init__(Path(config.cli), config.index, stopped, status)
        self.config = config
        self.serial = serial
        self.adb = self.cli.with_name("adb.exe") if adb is None or str(adb) == "adb" else adb

    def _bound(self, info: dict) -> bool:
        ready = super()._bound(info)
        port = info.get("adb_port")
        if not info["is_process_started"]:
            if (info.get("adb_host_ip") not in (None, "", "127.0.0.1")
                    or port not in (None, 0, "0", "") and f"127.0.0.1:{port}" != self.serial):
                raise Blocked("MuMu 实例的 ADB 地址与所选设备不符，未尝试启动")
        elif ready and (info.get("adb_host_ip") != "127.0.0.1" or f"127.0.0.1:{port}" != self.serial):
            raise Blocked("MuMu 实例的 ADB 地址与所选设备不符，未操作游戏")
        return ready

    def _connect(self, deadline: float) -> bool:
        try:
            self._run(deadline, str(self.adb), "connect", self.serial)
            # 'adb connect' may return exit code 0 even when the connection was refused.
            return self._run(deadline, str(self.adb), "-s", self.serial, "get-state").strip() == b"device"
        except subprocess.SubprocessError:
            return False
        except OSError as error:
            raise Blocked("无法运行 MuMu 使用的 ADB，请检查路径") from error

    def _booted(self, deadline: float) -> bool:
        try:
            boot = self._run(deadline, str(self.adb), "-s", self.serial, "shell", "getprop", "sys.boot_completed")
            return boot.strip() == b"1"
        except subprocess.SubprocessError:
            return False
        except OSError as error:
            raise Blocked("无法运行 MuMu 使用的 ADB，请检查路径") from error

    def acquire(self, *, detected: bool = False) -> None:
        if not Path(self.config.cli).is_file() or not self.adb.is_absolute() or not self.adb.is_file():
            raise Blocked("请检查本机 mumu-cli.exe 和 adb.exe 的完整路径")
        deadline = time.monotonic() + self.config.timeout_seconds
        self.status(tr("runner.adbConnecting"))
        # For a manually supplied index, validate its live address before contacting ADB.
        initial = None if detected else self._cli(deadline)
        if initial is not None:
            self._bound(initial)
        connected = self._connect(deadline)
        self.ensure_started(deadline, initial=initial, connected=connected)
        while not ((connected or self._connect(deadline)) and self._booted(deadline)):
            connected = False
            time.sleep(min(1, self._remaining(deadline)))
            self.verify(deadline)
        self._remaining(deadline)

    def close_after_game(self) -> None:
        if not self.config.close:
            return
        if not self._started:
            self.status(tr("runner.keepMuMu"))
            return
        self.verify()
        self.status(tr("runner.closeMuMu"))
        deadline = time.monotonic() + 30
        try:
            self._cli(deadline, "shutdown")
            while True:
                info = self._cli(deadline)
                if not info["is_process_started"]:
                    self.status(tr("runner.closedMuMu"))
                    return
                time.sleep(min(1, self._remaining(deadline)))
        except Transient as error:
            # Never retry the task after sending a shutdown request.
            raise Blocked("未能确认 MuMu 实例关闭，请手动核对") from error
