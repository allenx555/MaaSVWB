from __future__ import annotations

import argparse
from _thread import LockType
from contextlib import closing
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from PIL import Image

PROJECT_ROOT = (
    Path(os.environ["MAASVWB_ROOT"]).resolve()
    if os.environ.get("MAASVWB_ROOT")
    else (
        Path(sys.executable).resolve().parent.parent
        if getattr(sys, "frozen", False)
        else Path(__file__).resolve().parents[1]
    )
)
sys.path.insert(0, str(PROJECT_ROOT / "agent"))

from maa.tasker import Tasker  # noqa: E402
from maa.toolkit import Toolkit  # noqa: E402

from daily.observation import Reader  # noqa: E402
from routine.batch import batch_plan  # noqa: E402
from routine.schedule import Schedule  # noqa: E402
from routine.scheduled import execute_slot  # noqa: E402
from routine.config import REFRESH_STRATEGIES, Catalog, Plan, data_directory  # noqa: E402
from routine.device import Blocked, Cancelled, DeviceLease, Transient, device_lock  # noqa: E402
from routine.journal import Journal  # noqa: E402
from routine.runner import RoutineRunner  # noqa: E402
from runtime.game_display import connect_daily_controller, ensure_game  # noqa: E402
from runtime.navigation import Navigator, Replay  # noqa: E402
from runtime.paths import find_resource_root  # noqa: E402
from battle_engine.deck_tracker import DeckTracker  # noqa: E402
from battle_engine.repository import CardCatalogRepository  # noqa: E402
from runtime.events import JsonContextEventSink, JsonTaskEventSink, emit_event  # noqa: E402
from runtime.session import choose_device, connect_controller, create_tasker  # noqa: E402
from runtime import windows_launcher, windows_ready  # noqa: E402
from runtime.windows_hd import (  # noqa: E402
    GameWindow, check_window, choose_window, connect_windows, game_windows, input_allowed, input_restriction, valid_frame,
)


REFERENCE_RESOLUTION = (1280, 720)
STOP_WAIT_TIMEOUT_SECONDS = 5


def configure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="连接安卓模拟器或 Windows 高清版并运行 MaaSVWB 任务")
    parser.add_argument("--self-check", action="store_true", help="检查运行依赖和资源，不发现或连接设备")
    parser.add_argument("--platform", choices=("android", "windows"), default="android")
    parser.add_argument("--list-windows", action="store_true", help="只列出正在运行的高清版游戏窗口")
    parser.add_argument("--probe-launcher", action="store_true", help="只读检查已经打开的官方启动器")
    parser.add_argument("--hwnd", type=lambda value: int(value, 0), help="高清版窗口句柄，支持十进制或 0x 前缀")
    parser.add_argument("--window-pid", type=int, help="核对已选择的高清版窗口进程")
    parser.add_argument("--windows-start", choices=windows_launcher.ROUTES,
                        help="选择 Windows 日常启动方式，或通过 launcher、mumu、sevo 启动到标题页")
    parser.add_argument("--windows-entry", type=Path, help="本机快捷方式、程序、mumu-cli.exe 或 sevo.exe 的完整路径")
    parser.add_argument("--mumu-index", type=int, help="仅用于明确选择的 MuMu 高清版入口")
    parser.add_argument("--launcher-foreground", action="store_true", help="允许官方启动器短暂使用前台鼠标")
    parser.add_argument("--windows-restart", action="store_true", help="允许确认游戏更新并重新连接一次")
    parser.add_argument("--windows-close", action="store_true", help="日常全部成功后正常关闭本次启动的游戏")
    parser.add_argument("--adb", type=Path, help="模拟器 adb.exe 的完整路径")
    parser.add_argument("--serial", help="设备地址/序列号；仅发现一台设备时可以省略")
    parser.add_argument(
        "--task",
        choices=("tutorial", "puzzle", "dungeon", "tracker", "daily", "launch"),
        default="puzzle",
        help="执行的任务类型",
    )
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--preset", help=argparse.SUPPRESS)
    selection.add_argument("--schedule", help="按已保存的定时计划触发一次日常")
    parser.add_argument("--batch", help="同类解法 ID 列表，逗号分隔，共用一个连接")
    selection.add_argument("--daily-tasks", help="按顺序选择日常任务 ID，逗号分隔")
    parser.add_argument("--refresh-strategy", choices=REFRESH_STRATEGIES, help="每日任务的变更策略")
    parser.add_argument("--max-matches", type=int, choices=range(1, 11), help="本轮地城对局上限")
    parser.add_argument("--run-minutes", type=int, choices=range(1, 31), help="日常时限（分钟）")
    parser.add_argument("--auto-start", action="store_true", help="在已连接的安卓设备上启动影之诗并沿用当前登录")
    parser.add_argument("--plan-only", type=Path, help="使用现有 OCR 回放文件推演日常，不连接设备")
    parser.add_argument("--solution", help="解法 ID；盘面解密默认使用 puzzle_001")
    parser.add_argument("--profile", help="地城对战策略 ID")
    parser.add_argument("--battle-count", type=int, help="地城目标胜利场数")
    parser.add_argument("--deck-code", type=str, default=None, help="记牌器初始牌组长码")
    parser.add_argument(
        "--execute",
        action="store_true",
        help="启动任务（tracker 仅截图识别）；不加此参数时只连接并截图",
    )
    parser.add_argument(
        "--skip-completed",
        action="store_true",
        help="从列表启动时，若目标题目同时显示完成和已领取则跳过",
    )
    parser.add_argument(
        "--reset-before-execute",
        action="store_true",
        help="调试用：当前在关卡内时先点击左侧重置按钮",
    )
    parser.add_argument(
        "--start-step",
        type=int,
        help="调试用：从解法的指定步骤开始执行（从 1 开始）",
    )
    parser.add_argument("--stop-file", type=Path, help="前端用于请求优雅停止的控制文件")
    parser.add_argument(
        "--save-draw",
        action="store_true",
        help="保存 Maa 识别绘制图到 debug/vision",
    )
    args = parser.parse_args()
    if args.execute or args.plan_only:
        single_options = (args.solution is not None or args.start_step is not None
                          or args.skip_completed or args.reset_before_execute)
        if single_options and (args.task not in ("puzzle", "tutorial") or args.batch is not None):
            parser.error("单关参数不能用于批量执行或其他任务")
        if args.task != "dungeon" and (args.profile is not None or args.battle_count is not None):
            parser.error("地城参数仅用于 --task dungeon")
        if args.task not in ("dungeon", "tracker") and args.deck_code is not None:
            parser.error("--deck-code 仅用于地城或记牌器")
    if args.start_step is None:
        args.start_step = 1
    if args.profile is None:
        args.profile = "aggro_nightmare"
    if args.battle_count is None:
        args.battle_count = 1
    if args.task == "launch" and (
            args.platform != "windows" or not args.execute or args.hwnd is not None or args.self_check
            or args.solution or args.deck_code or args.skip_completed or args.reset_before_execute):
        parser.error("只启动游戏需要 --platform windows --task launch --execute，不能指定任务或游戏窗口")
    if args.probe_launcher and (args.platform != "windows" or args.execute or args.list_windows
                                or args.hwnd is not None or args.self_check or args.plan_only or args.task != "puzzle"):
        parser.error("--probe-launcher 仅用于 --platform windows 的只读检查")
    if args.windows_start:
        title_launch = args.task == "launch" and args.windows_start in windows_launcher.TITLE_ROUTES
        if (args.platform != "windows" or (args.task != "daily" and not title_launch) or not args.execute
                or args.plan_only or args.self_check or args.list_windows or args.schedule is not None):
            parser.error("--windows-start 仅用于 Windows 日常执行或通过 launcher、mumu、sevo 启动到标题页")
        try:
            windows_launcher.Startup(args.windows_start, args.windows_entry, args.mumu_index,
                                     args.launcher_foreground).validate()
        except ValueError as error:
            parser.error(str(error))
        if args.windows_start == "running" and (args.windows_restart or args.windows_close):
            parser.error("仅接管运行中游戏时不支持重启或退出")
        if title_launch and (args.windows_restart or args.windows_close):
            parser.error("只启动到标题页时不支持重启或退出")
    elif (args.windows_entry is not None or args.mumu_index is not None
          or (args.launcher_foreground and args.task != "launch")
          or args.windows_restart or args.windows_close):
        parser.error("启动参数需要 --windows-start")
    if args.platform == "windows" and (args.adb is not None or args.serial is not None):
        parser.error("Windows 高清版不能使用 --adb 或 --serial")
    if args.platform != "windows" and (args.hwnd is not None or args.list_windows):
        parser.error("--hwnd 和 --list-windows 仅用于 --platform windows")
    if args.hwnd is not None and args.hwnd <= 0:
        parser.error("--hwnd 必须是正整数")
    if args.window_pid is not None and (args.hwnd is None or args.window_pid <= 0):
        parser.error("--window-pid 需要正整数和对应的 --hwnd")
    if args.list_windows and (args.execute or args.hwnd is not None or args.plan_only or args.self_check):
        parser.error("--list-windows 只能单独查询窗口")
    if args.batch is not None and (args.task not in {"puzzle", "tutorial"} or not args.execute
                                   or args.solution or args.start_step != 1 or args.reset_before_execute):
        parser.error("--batch 仅用于从列表执行同类解法，不能与单关参数混用")
    if args.schedule is not None and (not args.execute or args.platform != "android" or args.adb is not None
                                      or args.serial is not None or args.self_check):
        parser.error("定时运行需 --execute，设备由计划指定")
    if args.task != "daily" and any(v is not None for v in (args.plan_only, args.preset, args.daily_tasks, args.schedule)):
        parser.error("日常参数只能用于 --task daily")
    if any(v is not None for v in (args.refresh_strategy, args.max_matches, args.run_minutes)) and (
            args.task != "daily" or args.schedule is not None or args.preset is not None):
        parser.error("高级选项仅可用于手动日常队列")
    if args.plan_only and args.execute:
        parser.error("--plan-only 不允许同时传入 --execute")
    if args.auto_start and (args.task != "daily" or args.platform != "android" or args.schedule or args.preset
                            or not (args.execute or args.plan_only) or args.self_check):
        parser.error("--auto-start 仅适用于安卓日常执行或回放，定时运行使用保存的配置")
    return args


def save_screenshot(controller, *, save: bool = True, windows: bool = False) -> tuple[int, int]:
    if windows:
        # Reuse the same nonblank probe frame selected by connect_windows.
        image = controller.cached_image
        if not valid_frame(image):
            raise RuntimeError("高清版截图无效")
    else:
        screenshot = controller.post_screencap().wait()
        if not screenshot.succeeded:
            raise RuntimeError("模拟器截图失败")
        image = screenshot.get()
    height, width = image.shape[:2]
    print(f"截图成功: {width} x {height}；设备原始分辨率: {controller.resolution}")
    if not save:
        return width, height
    output_path = PROJECT_ROOT / "debug" / ("windows/smoke.png" if windows else "smoke.png")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if image.ndim == 3 and image.shape[2] >= 3:
        Image.fromarray(image[:, :, :3][:, :, ::-1]).save(output_path)
    else:
        Image.fromarray(image).save(output_path)
    print(f"截图已保存: {output_path}")
    if height > width:
        print("警告：当前是竖屏，请先把游戏切换为横屏。")
    return width, height


def probe_windows_ocr(controller) -> tuple[int, str]:
    tasker = create_tasker(PROJECT_ROOT, controller, extra_actions={})
    image = controller.cached_image
    words = windows_ready.words_on_screen(tasker, image)
    reader = Reader(find_resource_root(PROJECT_ROOT) / "layouts" / "daily.json")
    scene = windows_ready.classify(words, image, reader)
    # Keep raw identifiers, account names and login text out of the event stream.
    return len(words), scene.name


def start_stop_monitor(
    tasker: Tasker,
    stop_file: Path | None,
    done_event: threading.Event,
    stop_event: threading.Event,
    submission_lock: LockType | None = None,
    lease: DeviceLease | None = None,
) -> threading.Thread | None:
    if stop_file is None:
        return None
    stop_file = stop_file.resolve()
    stop_file.parent.mkdir(parents=True, exist_ok=True)
    gate = submission_lock if submission_lock is not None else threading.Lock()

    def monitor() -> None:
        while not done_event.is_set():
            with gate:
                if done_event.is_set():
                    return
                requested = stop_file.is_file()
                if requested:
                    if lease:
                        lease.revoke()
                    stop_event.set()
            if requested:
                request_task_stop(tasker, "收到停止请求，正在停止 Maa 任务", STOP_WAIT_TIMEOUT_SECONDS)
                return
            done_event.wait(0.2)

    thread = threading.Thread(target=monitor, name="maasvwb-stop-monitor", daemon=True)
    thread.start()
    return thread


def request_task_stop(
    tasker: Tasker,
    message: str,
    timeout_seconds: float | None = None,
) -> bool:
    """发送统一的 Maa 停止请求，并可选地限制等待时间。"""
    emit_event("control", message, state="stopping")
    try:
        stop_job = tasker.post_stop()
        if timeout_seconds is None:
            stop_job.wait()
        else:
            deadline = time.monotonic() + timeout_seconds
            while not stop_job.done and time.monotonic() < deadline:
                time.sleep(0.05)
            if not stop_job.done:
                emit_event("control", "Maa 停止超时，未确认停止，等待回调退出", state="failed")
                return False
        if not stop_job.succeeded:
            emit_event("control", "Maa 停止作业失败，未确认停止，等待回调退出", state="failed")
            return False
        return True
    except Exception as error:
        emit_event("control", f"Maa 停止请求失败，未确认停止：{error}", state="failed")
        return False


def wait_task_interruptibly(tasker: Tasker, task, poll_interval: float = 0.1,
                            stop_event: threading.Event | None = None,
                            window: GameWindow | None = None, lease: DeviceLease | None = None) -> bool:
    """等待 Maa 任务，同时让 Windows 主线程能够及时处理 Ctrl+C。"""
    try:
        while not task.done:
            if stop_event and stop_event.is_set():
                return False
            if window is not None:
                try:
                    check_window(window)
                except RuntimeError as error:
                    if lease:
                        lease.revoke()
                    if stop_event:
                        stop_event.set()
                    if not request_task_stop(tasker, str(error), STOP_WAIT_TIMEOUT_SECONDS):
                        raise RuntimeError(f"{error}，未确认 Maa 停止") from error
                    raise
            time.sleep(poll_interval)
        return True
    except KeyboardInterrupt:
        if lease:
            lease.revoke()
        if stop_event:
            stop_event.set()
        print("\n[停止] 收到 Ctrl+C，正在停止 Maa 任务", flush=True)
        request_task_stop(
            tasker,
            "收到 Ctrl+C，正在停止 Maa 任务",
            STOP_WAIT_TIMEOUT_SECONDS,
        )
        return False


def replay_daily(plan: Plan, path: Path) -> int:
    from daily.tasks import execute_daily

    reader = Reader(find_resource_root(PROJECT_ROOT) / "layouts" / "daily.json")
    io = Replay.load(reader, path)
    with tempfile.TemporaryDirectory() as directory, closing(Journal(Path(directory), plan, "replay")) as journal:
        run = RoutineRunner(plan, journal, lambda: False, replay=True)
        nav = Navigator(io, reader, journal, plan, run.stopped)
        ok = execute_daily(run, nav)
        if run.state == "succeeded" and (len(io.steps) != 1 or io.steps[0].get("expect")):
            run.state, run.reason = "failed", "离线回放未消费全部预期输入"
        return run.finish(ok)


def launch_windows_game(config: windows_launcher.Startup, stop_file: Path | None = None) -> int:
    """Stop at the title screen without sending any input to the game."""
    if config.route not in windows_launcher.TITLE_ROUTES:
        raise ValueError("只启动到标题页仅支持官方启动器、指定的 MuMu 实例或 SEVO。")

    def stopped() -> bool:
        return stop_file is not None and stop_file.is_file()

    windows_launcher.prepare_dpi()
    Toolkit.init_option(str(PROJECT_ROOT / "debug" / "windows"))
    folder = data_directory() / "windows"
    try:
        with device_lock(folder, "win32:startup"):
            window, started = windows_launcher.acquire(PROJECT_ROOT, config, None, None, stopped)
            if config.invoke_only and not started:
                raise Blocked("游戏已运行，未调用 Invoke，无法验证本次启动。")
            print(f"{'新启动' if started else '已复用'} · {window.name}", flush=True)
            with device_lock(folder, window.address):
                controller = windows_ready.connect_for_start(window, stopped)
                observe = windows_ready.scene_reader(PROJECT_ROOT, window, controller)
                scene = windows_ready.wait_for_title(observe, stopped)
                check_window(window)
                emit_event("window_probe", f"高清版 · {scene.name} · 未向游戏发送输入", scene=scene.name)
                return 0 if scene.name == windows_ready.TITLE else 3
    except Cancelled:
        return 130
    except (Blocked, RuntimeError) as error:
        emit_event("window_probe", str(error))
        return 3


def main() -> int:
    configure_utf8_stdio()
    args = parse_args()
    if args.stop_file is not None and args.stop_file.is_file():
        emit_event("run", "启动前已收到停止请求", state="stopped")
        return 130
    if args.task == "launch":
        config = windows_launcher.Startup(args.windows_start or "launcher", args.windows_entry, args.mumu_index,
                                          args.launcher_foreground)
        return launch_windows_game(config, args.stop_file)
    if args.self_check:
        from runtime.self_check import check_runtime
        check_runtime(PROJECT_ROOT, "runner")
        return 0
    solution_id = "puzzle_001" if args.solution is None and args.task == "puzzle" else args.solution
    if args.battle_count < 1 or args.battle_count > 99:
        raise RuntimeError("战斗次数必须在 1 到 99 之间。")
    if args.execute and args.task in ("puzzle", "tutorial") and args.batch is None:
        from solution_engine.repository import validate_solution

        if not solution_id:
            raise RuntimeError("执行单关需要有效的 --solution 解法 ID。")
        validate_solution(PROJECT_ROOT, solution_id, category=args.task, start_step=args.start_step,
                          skip_completed=args.skip_completed, reset_before_execute=args.reset_before_execute)
    if args.execute and args.task == "tracker":
        catalog = CardCatalogRepository.for_project(PROJECT_ROOT).load()
        tracker = DeckTracker.from_deck_code(args.deck_code or "", catalog)
        if tracker.total_remaining != 40 or set(tracker.initial_counts) - set(catalog.cards):
            raise RuntimeError("独立记牌需要完整的 40 张牌组码，且所有卡牌须在目录中。")

    plan = batch_plan(PROJECT_ROOT, args.task, args.batch) if args.batch is not None else None
    if args.task == "daily" and (args.platform != "windows" or args.execute or args.plan_only):
        from daily.tasks import HANDLERS

        catalog = Catalog(PROJECT_ROOT, set(HANDLERS))
        if args.schedule is not None:
            schedule = Schedule.load(data_directory(), args.schedule)
            plan = catalog.queue(schedule.queue) if schedule.queue is not None else catalog.resolve(schedule.preset)
            return run_scheduled(args, schedule, plan)
        if args.preset is not None:
            plan = catalog.resolve(args.preset)
        else:
            tasks = args.daily_tasks.split(",") if args.daily_tasks is not None else list(catalog.defaults)
            options = {k: v for k, v in vars(args).items()
                       if k in {"refresh_strategy", "max_matches", "run_minutes", "auto_start"} and v is not None}
            plan = catalog.queue({"tasks": tasks, **options})
        if args.plan_only:
            return replay_daily(plan, args.plan_only)

    windows = args.platform == "windows"
    if args.windows_start:
        windows_launcher.prepare_dpi()
    Toolkit.init_option(str(PROJECT_ROOT / "debug" / "windows" if windows else PROJECT_ROOT))
    if args.probe_launcher:
        target = windows_launcher.find_launcher()
        if target is None:
            raise RuntimeError("未找到官方启动器。若已打开游戏，请刷新窗口。")
        windows_launcher.start_once(PROJECT_ROOT, target, click=False, foreground=False, stopped=lambda: False)
        hint = input_restriction(target)
        emit_event("window_probe", f"启动器 · 已识别开始游戏按钮{hint}", scene="启动器")
        return 0
    if args.list_windows:
        matches = game_windows()
        if not matches:
            print("未发现影之诗高清版游戏窗口。")
        for window in matches:
            emit_event("game_window", window.name, hwnd=window.hwnd, pid=window.pid)
        return 0
    if args.save_draw:
        Tasker.set_save_draw(True)
        Tasker.set_debug_mode(True)
    stop_event = threading.Event()
    def stopped() -> bool:
        return stop_event.is_set() or (args.stop_file is not None and args.stop_file.is_file())

    folder = data_directory() / "windows" if windows else data_directory()
    if args.windows_start and plan:
        return run_windows_daily(args, plan, folder, stop_event, stopped)
    try:
        device = choose_window(args.hwnd, args.window_pid) if windows else choose_device(args.adb, args.serial, print)
    except RuntimeError as error:
        if not plan or not args.execute:
            raise
        with closing(Journal(folder, plan, "win32:unavailable" if windows else args.serial or "unavailable")) as journal:
            run = RoutineRunner(plan, journal, stopped)
            run.state, run.reason = "blocked", str(error)
            return run.finish(False)
    if not args.execute:
        return run_device(args, device, solution_id, stop_event, None)
    try:
        with device_lock(folder, str(device.address)) as lease:
            if plan is None:
                return run_device(args, device, solution_id, stop_event, None, lease=lease)
            with closing(Journal(folder, plan, str(device.address))) as journal:
                journal.recover_interrupted()
                run = RoutineRunner(plan, journal, stopped)
                try:
                    code = run_device(args, device, solution_id, stop_event, run, lease=lease)
                    return run.finish(code == 0, cancelled=code == 130)
                except Blocked as error:
                    run.state, run.reason = "blocked", str(error)
                    return run.finish(False)
                except (Cancelled, KeyboardInterrupt):
                    return run.finish(False, cancelled=True)
                except Exception:
                    return run.finish(False, error="设备或执行器异常，请检查本地日志")
    except Blocked as error:
        if plan is None:
            raise
        with closing(Journal(folder, plan, str(device.address))) as journal:
            run = RoutineRunner(plan, journal, stopped)
            run.state, run.reason = "blocked", str(error)
            return run.finish(False)


def run_windows_daily(args: argparse.Namespace, plan: Plan, folder: Path, stop_event: threading.Event,
                      stopped) -> int:
    """Hold the startup lock through launch, any one restart, and task handoff."""
    config = windows_launcher.Startup(args.windows_start, args.windows_entry, args.mumu_index,
                                      args.launcher_foreground)
    with closing(Journal(folder, plan, "win32:startup")) as journal:
        run = RoutineRunner(plan, journal, stopped)

        def status(message: str) -> None:
            run.event("window_state", message)

        try:
            with device_lock(folder, "win32:startup"):
                journal.recover_interrupted()
                status("正在查找高清版游戏窗口")
                window, started = windows_launcher.acquire(PROJECT_ROOT, config, args.hwnd, args.window_pid, stopped)
                for attempt in range(2):
                    with device_lock(folder, window.address) as lease:
                        windows_launcher.check_stop(stopped)
                        if not input_allowed(window):
                            raise Blocked("高清版输入权限不足或未知，未操作游戏。请使用测试连接进行只读检查。")
                        controller = windows_ready.connect_for_start(window, stopped)
                        restarting = windows_ready.prepare_game(
                            PROJECT_ROOT, window, controller, stopped, status, args.windows_restart and attempt == 0)
                        if not restarting:
                            windows_launcher.check_stop(stopped)
                            code = run_device(args, window, None, stop_event, run, lease=lease, prepared=controller)
                            if code == 0 and run.state == "succeeded" and args.windows_close and started and not stopped():
                                closed = windows_ready.close_started_game(window, stopped)
                                status("已关闭本次启动的游戏" if closed else "未确认游戏已退出，未强制关闭")
                            return run.finish(code == 0, cancelled=code == 130)
                        if attempt or not windows_ready.wait_closed(window, stopped):
                            raise Blocked("无法确认已退出旧窗口，未再次启动。")
                    status("更新后重新查找高清版窗口")
                    window = windows_launcher.after_update(PROJECT_ROOT, config, stopped)
                raise Blocked("游戏更新后仍未就绪。")
        except (Cancelled, KeyboardInterrupt):
            return run.finish(False, cancelled=True)
        except (Blocked, RuntimeError) as error:
            run.state, run.reason = "blocked", str(error)
            return run.finish(False)
        except Exception:
            return run.finish(False, error="高清版启动或执行异常，请检查本地日志")


def run_scheduled(args: argparse.Namespace, schedule: Schedule, plan: Plan) -> int:
    folder = data_directory()
    stop_event = threading.Event()

    def stopped() -> bool:
        return stop_event.is_set() or (args.stop_file is not None and args.stop_file.is_file())

    with closing(Journal(folder, plan, schedule.serial, schedule.trigger())) as journal:
        run = RoutineRunner(plan, journal, stopped)

        def attempt(lease: DeviceLease) -> int:
            Toolkit.init_option(str(PROJECT_ROOT))
            try:
                device = choose_device(Path(schedule.adb) if schedule.adb else None, schedule.serial)
            except RuntimeError as error:
                raise Transient("找不到定时计划指定的设备") from error
            return run_device(args, device, None, stop_event, run, lease=lease)

        return execute_slot(schedule, run, attempt)


def run_device(args: argparse.Namespace, device, solution_id: str | None, stop_event: threading.Event,
               run: RoutineRunner | None, *, lease: DeviceLease | None = None, prepared=None) -> int:
    if args.execute and (lease is None or not lease.matches(str(device.address))):
        raise Blocked("当前任务未持有目标设备锁")
    print(f"连接设备: {device.name} ({device.address})")
    window = device if args.platform == "windows" else None
    if args.platform == "windows" and not isinstance(window, GameWindow):
        raise RuntimeError("未选择有效的高清版窗口。")
    if window is not None:
        controller = prepared if prepared is not None else connect_windows(window)
        check_window(window)
        screenshot_size = save_screenshot(controller, save=run is None, windows=True)
    elif run and args.task == "daily":
        try:
            if run.plan.auto_start:
                run.event("window_state", "正在确认安卓游戏前台和登录状态")
                if ensure_game(device, run.stopped):
                    run.event("window_state", "已请求启动影之诗，等待游戏就绪")
            controller = connect_daily_controller(device, run.stopped)
            screenshot_size = save_screenshot(controller, save=False)
        except (RuntimeError, OSError, subprocess.SubprocessError) as error:
            raise Transient("模拟器连接或截图失败") from error
    else:
        controller = connect_daily_controller(device) if args.task == "daily" else connect_controller(device)
        screenshot_size = save_screenshot(controller, save=run is None)

    if not args.execute:
        if window is not None:
            count, scene = probe_windows_ocr(controller)
            check_window(window)
            width, height = screenshot_size
            hint = "，请调整为 16:9" if screenshot_size != REFERENCE_RESOLUTION else ""
            hint += input_restriction(window)
            emit_event("window_probe", f"{scene} · {width}×{height} · OCR {count} 处文字{hint}",
                       text_count=count, scene=scene)
        print("只读连接测试完成。")
        return 0

    if screenshot_size != REFERENCE_RESOLUTION:
        if window is not None:
            raise RuntimeError(f"高清版截图为 {screenshot_size}，请调整游戏客户区为 16:9，使截图为 1280×720")
        if run:
            raise Blocked("日常仅支持 1280×720 横屏")
        raise RuntimeError(
            "当前 Maa 截图为 "
            f"{screenshot_size[0]}x{screenshot_size[1]}，必须将模拟器设为 1280x720 后再执行"
        )

    if window is not None and args.task != "tracker" and not input_allowed(window):
        raise RuntimeError("无法确认高清版窗口输入权限，请检查 Runner 和游戏进程的权限级别。")
    from actions.registry import instances

    tasker = create_tasker(PROJECT_ROOT, controller, extra_actions=instances(run, lease=lease))
    tasker.add_sink(JsonTaskEventSink())
    tasker.add_context_sink(JsonContextEventSink())
    if run:
        entry = "执行计划"
        display_target = run.plan.id
        override = {entry: {"custom_action_param": {"tasks": list(run.plan.tasks)}}}
    elif args.task == "tracker":
        entry = "运行记牌器"
        display_target = "独立只读记牌"
        override = {entry: {"custom_action_param": {"deck_code": args.deck_code}}}
    elif args.task == "dungeon":
        entry = "执行地城试炼"
        display_target = f"{args.profile} / {args.battle_count} 场胜利"
        override = {
            entry: {
                "custom_action_param": {
                    "profile": args.profile,
                    "battle_count": args.battle_count,
                    "deck_code": args.deck_code,
                }
            }
        }
    else:
        entry = "执行解法"
        display_target = str(solution_id)
        override = {
            entry: {
                "custom_action_param": {
                    "solution": solution_id,
                    "category": args.task,
                    "skip_completed": args.skip_completed,
                    "reset_before_execute": args.reset_before_execute,
                    "start_step": args.start_step,
                }
            }
        }
    done_event = threading.Event()
    submission_lock = threading.Lock()
    assert lease is not None
    monitor = start_stop_monitor(tasker, args.stop_file, done_event, stop_event, submission_lock, lease)
    try:
        print(f"即将执行: {args.task} / {display_target}")
        emit_event("run", f"即将执行：{args.task} / {display_target}", state="starting")
        # Do not let a stop be consumed before submission and then start a new
        # task behind it. Requests arriving during post_task are handled next.
        with submission_lock:
            if stop_event.is_set() or (args.stop_file is not None and args.stop_file.is_file()):
                stop_event.set()
                emit_event("run", "任务已由用户停止", state="stopped")
                return 130
            if window is not None:
                check_window(window)
            task = tasker.post_task(entry, override)
        completed = wait_task_interruptibly(tasker, task, 0.1, stop_event, window, lease)
    except KeyboardInterrupt:
        # Ctrl+C can also arrive in post_task, before the polling loop starts.
        lease.revoke()
        stop_event.set()
        request_task_stop(tasker, "提交期间收到 Ctrl+C，正在停止 Maa 任务", STOP_WAIT_TIMEOUT_SECONDS)
        completed = False
    except Exception:
        # A broken submission or status poll can leave Maa executing. Abort the
        # loan without classifying a host failure as a user cancellation.
        if not lease.revoked:
            lease.revoke()
            request_task_stop(tasker, "Maa 任务提交或轮询异常，正在停止", STOP_WAIT_TIMEOUT_SECONDS)
        raise
    finally:
        done_event.set()
        # Even when the native stop timed out, no host may finish or close
        # its journal until the last admitted action has returned.
        lease.close()
        if monitor is not None:
            monitor.join(timeout=STOP_WAIT_TIMEOUT_SECONDS + 1)
        if args.stop_file is not None and args.stop_file.is_file():
            stop_event.set()
        if args.stop_file is not None:
            args.stop_file.unlink(missing_ok=True)
    if not completed or stop_event.is_set():
        emit_event("run", "任务已取消", state="stopped")
        return 130
    if not task.succeeded:
        if run:
            return 1
        raise RuntimeError("任务执行失败，请检查 debug/maafw.log")
    detail = task.get()
    if detail is None:
        raise RuntimeError("任务成功但未能读取任务详情，请检查 debug/maafw.log")
    print(f"任务执行完成: task_id={detail.task_id}, entry={detail.entry}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (RuntimeError, Blocked, ValueError) as error:
        print(error, file=sys.stderr)
        raise SystemExit(1) from None
