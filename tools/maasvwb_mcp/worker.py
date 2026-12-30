"""One private Runner subprocess per session. stdout is never the MCP transport."""
from __future__ import annotations

import json
import os
import sys
import threading
from contextlib import nullcontext
from functools import partial
from pathlib import Path
from queue import Queue

from tools import run_android as runner
from actions.device_action import DeviceAction
from routine.device import Cancelled
from routine.journal import interrupt_scheduled_retry
from runtime.backend import MaaBackend
from runtime.paths import load_layout
from runtime.runner import run_solution

from . import ROOT, RUNS
from .content import validated
from .session import Session


def send(event: str, **fields) -> None:
    # One write per record, alongside ordinary Runner diagnostics.
    sys.stdout.write("@debug " + json.dumps(dict(event=event, **fields), ensure_ascii=False) + "\n")
    sys.stdout.flush()


def receive(commands: Queue, marker: Path, finished: threading.Event) -> None:
    try:
        # Avoid holding the interpreter's buffered stdin lock on process exit.
        with open(sys.stdin.fileno(), "rb", buffering=0, closefd=False) as stream:
            for line in stream:
                commands.put(json.loads(line))
    finally:
        if not finished.is_set():
            marker.touch()  # Host/IDE went away. The Runner stop monitor revokes the lease.


class DebugAction(DeviceAction):
    def __init__(self, session: Session, options: dict):
        super().__init__()
        self.session, self.options = session, options
        self.completed = False

    def run(self, context, argv) -> bool:
        assert self.lease
        session = self.session
        with self.device(context) as device:
            try:
                session.backend = MaaBackend(context, load_layout(ROOT), checkpoint=self.lease.checkpoint,
                                             before_first_input=partial(interrupt_scheduled_retry, device))
                if self.options["observe"]:
                    session.phase = "observe"
                    session.pause()
                    return False
                if self.options["battle"]:
                    session.run_battle()
                    self.completed = True
                    return True
                params = json.loads(argv.custom_action_param)
                if params.get("solution") != self.options["solution"]:
                    raise ValueError("Runner 与调试会话的关卡不一致")
                self.completed = run_solution(
                    context, params["solution"], category=params["category"], start_step=params["start_step"],
                    reset_before_execute=params["reset_before_execute"], checkpoint=self.lease.checkpoint,
                    before_first_input=partial(interrupt_scheduled_retry, device), on_ready=session.ready,
                )
                return self.completed
            except Cancelled:
                return False
            except Exception as error:
                session.failure(error)
                return False


def main() -> int:
    runner.configure_utf8_stdio()
    args = runner.parse_args()
    options = json.loads(os.environ.pop("MAASVWB_DEBUG_OPTIONS"))
    # A running stdio host can still launch new workers before it is restarted.
    options.setdefault("battle", False)
    folder = args.stop_file.parent.resolve()
    if folder.parent != RUNS.resolve() or args.stop_file.resolve() != folder / "stop":
        raise ValueError("无效的调试运行目录")
    platform = args.platform
    if (platform.pc and not (args.hwnd and args.window_pid)) or (not platform.pc and not args.serial):
        raise ValueError("必须指定完整设备标识")
    if options["battle"]:
        if options["observe"] or args.task != "dungeon" or args.solution or options["solution"] is not None:
            raise ValueError("对战回调与请求不一致")
    elif not options["observe"]:
        solution = validated(args.solution, args.start_step, args.reset_before_execute)
        if solution.category != args.task or solution.id != options["solution"]:
            raise ValueError("解法与请求不一致")
    commands, finished = Queue(), threading.Event()
    session = Session(folder, send, commands, until=options["until"], idle=options["idle"], start=args.start_step)
    action = DebugAction(session, options)
    threading.Thread(target=receive, args=(commands, args.stop_file, finished), daemon=True).start()
    try:
        for_input = not options["observe"]
        runner.prepare_platform(ROOT, platform, for_input=for_input)
        device = (runner.choose_window(args.hwnd, args.window_pid, steam=platform == runner.Platform.STEAM)
                  if platform.pc else runner.choose_device(args.adb, args.serial))
        mouse = runner.foreground_lock() if platform.pc and for_input else nullcontext()
        with mouse, runner.device_lock(platform.folder(runner.data_directory()), str(device.address)) as lease:
            if args.stop_file.exists():
                return 130
            code = runner.run_device(args, device, args.solution, threading.Event(), None, lease=lease,
                                     debug_action=action, observe_only=options["observe"])
        if code == 0 and action.completed and (session.solution or options["battle"]):
            send("completed", returned_to_list=True if session.solution and session.solution.navigation else None)
            return 0
        return code or 1
    finally:
        finished.set()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        send("error", error=str(exc) or type(exc).__name__)
        raise SystemExit(1) from None
