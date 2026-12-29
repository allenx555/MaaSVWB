from __future__ import annotations

import argparse
from _thread import LockType
from contextlib import closing, nullcontext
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

from maa.define import MaaInvalidId  # noqa: E402
from maa.tasker import Tasker  # noqa: E402
from maa.toolkit import Toolkit  # noqa: E402

from daily.observation import Reader  # noqa: E402
from routine.batch import batch_plan  # noqa: E402
from routine import Platform, digest  # noqa: E402
from routine.schedule import Schedule  # noqa: E402
from routine.scheduled import execute_slot  # noqa: E402
from routine.config import (  # noqa: E402
    REFRESH_STRATEGIES, RESOLUTIONS, WINDOWS_RESOLUTIONS, Catalog, Plan, data_directory,
)
from routine.device import Blocked, Cancelled, DeviceLease, Transient, device_lock  # noqa: E402
from routine.journal import Journal  # noqa: E402
from routine.runner import RoutineRunner  # noqa: E402
from runtime.game_display import connect_daily_controller, ensure_game  # noqa: E402
from runtime.daily_session import DailyGameSession  # noqa: E402
from runtime.mumu import AndroidEmulator, MuMuSession  # noqa: E402
from runtime.mumu_discovery import detect_mumu  # noqa: E402
from runtime.navigation import Navigator, Replay  # noqa: E402
from runtime.paths import find_resource_root  # noqa: E402
from runtime.stop import stop_requested  # noqa: E402
from battle_engine.deck_tracker import DeckTracker  # noqa: E402
from card_data import load_tracker_catalog  # noqa: E402
from battle_engine.repository import BattleProfileRepository, CardCatalogRepository  # noqa: E402
from runtime.events import JsonContextEventSink, JsonTaskEventSink, emit_event  # noqa: E402
from runtime.session import choose_device, connect_controller, create_tasker, matches_input_area  # noqa: E402
from runtime.windows_resolution import check_client_size, verify_input_area  # noqa: E402
from runtime.windows_foreground import GameMouse, foreground_lock, restore_game  # noqa: E402
from runtime.windows_steam import SteamSession  # noqa: E402
from runtime import windows_hdr, windows_launcher, windows_login, windows_ready  # noqa: E402
from runtime.windows_hd import (  # noqa: E402
    GameWindow, Input, check_window, choose_window, connect_windows, game_windows, input_allowed, input_restriction,
    login_window, valid_frame,
)


REFERENCE_RESOLUTION = (1280, 720)
STOP_WAIT_TIMEOUT_SECONDS = 5


def configure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")


def parse_args() -> argparse.Namespace:
    def file_path(value: str) -> Path:
        if not value.strip() or Path(value).is_dir():
            raise argparse.ArgumentTypeError("请指定文件路径，不能使用空值或目录")
        return Path(value)

    parser = argparse.ArgumentParser(description="连接国服安卓、国服高清客户端或国际服 Steam（简中）",
                                     allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--self-check", action="store_true", help="检查运行依赖和资源，不发现或连接设备")
    parser.add_argument("--platform", choices=("android", "windows", "steam"))
    mode.add_argument("--list-windows", action="store_true", help="只列出所选客户端的游戏窗口")
    mode.add_argument("--probe-launcher", action="store_true", help="只读检查已经打开的官方启动器")
    parser.add_argument("--hwnd", type=lambda value: int(value, 0), help="游戏窗口句柄，支持十进制或 0x 前缀")
    parser.add_argument("--window-pid", type=int, help="核对所选游戏窗口的进程")
    parser.add_argument("--windows-start", choices=("running", "launcher", "steam"),
                        help="指定 Windows 启动方式，Steam 国际服仅可使用 steam")
    parser.add_argument("--launcher-foreground", action="store_true", help="允许官方启动器短暂使用前台鼠标")
    parser.add_argument("--windows-restart", action="store_true", help="允许确认游戏更新并重新连接一次")
    parser.add_argument("--windows-login-platform", choices=("current", "android", "ios"),
                        help="高清版自动日常遇到平台选择时使用的区服，默认沿用本次登录平台")
    parser.add_argument("--windows-close", action="store_true", help="日常全部成功后正常关闭本次启动的游戏")
    parser.add_argument("--adb", type=file_path, help="模拟器 adb.exe 的完整路径")
    parser.add_argument("--serial", help="设备地址/序列号；仅发现一台设备时可以省略")
    parser.add_argument(
        "--task",
        choices=("tutorial", "puzzle", "dungeon", "tracker", "daily", "launch"),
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
    parser.add_argument("--recovery-attempts", type=int, choices=range(6), help="日常单轮重连或读图恢复次数")
    parser.add_argument("--finish", choices=("home", "stay"), help="日常结束后返回主页或停留当前页面")
    parser.add_argument("--auto-start", action="store_true", help="在已连接的安卓设备上启动影之诗并沿用当前登录")
    emulator = parser.add_mutually_exclusive_group()
    emulator.add_argument("--detect-mumu", action="store_true", help="按所选 ADB 地址匹配 MuMu，连接失败且实例未运行时启动")
    emulator.add_argument("--android-mumu-cli", help="安卓日常启动模拟器使用的本机 mumu-cli.exe")
    parser.add_argument("--android-mumu-index", type=int, help="安卓日常专用 MuMu 实例编号")
    parser.add_argument("--emulator-timeout", type=int, help="等待 MuMu 和 ADB 就绪的秒数（默认 120）")
    parser.add_argument("--close-emulator", action="store_true", help="成功关闭游戏后仅关闭本轮启动的 MuMu")
    parser.add_argument("--resolution", choices=sorted(set(RESOLUTIONS) | set(WINDOWS_RESOLUTIONS)),
                        help="自动启动时仅在尺寸不受支持时调整，1600x900 限安卓，2560x1440 限 Windows 客户端")
    parser.add_argument("--close-game", action="store_true", help="日常全部成功后关闭所选游戏")
    parser.add_argument("--restore-resolution", action="store_true", help="日常结束时恢复本轮调整前的游戏尺寸")
    mode.add_argument("--plan-only", type=Path, help="使用现有 OCR 回放文件推演日常，不连接设备")
    parser.add_argument("--solution", help="解法 ID；盘面解密默认使用 puzzle_001")
    parser.add_argument("--profile", help="地城对战策略 ID")
    parser.add_argument("--battle-count", type=int, help="地城目标胜利场数")
    parser.add_argument("--deck-code", help="独立记牌必填，地城可选，需完整的 40 张牌组长码")
    mode.add_argument(
        "--execute",
        action="store_true",
        help="启动任务（tracker 仅截图识别）；不加此参数时只连接并截图",
    )
    parser.add_argument(
        "--skip-completed",
        action="store_true",
        help="从列表启动时跳过已完成的解谜，常规盘面还需显示已领取",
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
    parser.add_argument("--stop-file", type=file_path, help="前端用于请求优雅停止的控制文件")
    parser.add_argument(
        "--save-draw",
        action="store_true",
        help="保存 Maa 识别绘制图到 debug/vision",
    )
    args = parser.parse_args()
    # No option is repeatable. Never let the last target or queue silently win.
    flags = [arg.partition("=")[0] for arg in sys.argv[1:] if arg.startswith("--")]
    if len(flags) != len(set(flags)):
        parser.error("同一选项不能重复指定")
    # Check explicit choices before filling in defaults. Zero and empty strings
    # are supplied values, even when they are invalid for the requested task.
    supplied = {key for key, value in vars(args).items() if value is not None and value is not False}
    args.platform = args.platform or "android"
    args.task = args.task or "puzzle"
    windows = args.platform in ("windows", "steam")
    steam = args.platform == "steam"
    if steam:
        if args.probe_launcher or args.windows_start not in (None, "steam"):
            parser.error("国际服只能通过 Steam 启动，不支持国服启动器")
        if args.task == "launch":
            args.windows_start = "steam"
    elif args.windows_start == "steam":
        parser.error("通过 Steam 启动需指定 --platform steam")
    if windows and args.resolution is not None and args.resolution not in WINDOWS_RESOLUTIONS:
        parser.error("1600x900 仅用于安卓模拟器")
    if not windows and args.resolution is not None and args.resolution not in RESOLUTIONS:
        parser.error("2560x1440 仅用于 Windows 客户端")
    allowed = {"platform", "task"}
    if args.self_check:
        allowed = {"self_check"}
    elif args.list_windows or args.probe_launcher:
        if not windows or args.task != "puzzle":
            parser.error("窗口列表和启动器检查仅用于 Windows 只读查询")
        allowed.update(("list_windows", "probe_launcher"))
    elif args.plan_only:
        if args.task != "daily":
            parser.error("--plan-only 仅用于离线日常回放")
        allowed.add("plan_only")
    else:
        if args.execute:
            allowed.update(("execute", "stop_file"))
        if args.task == "launch":
            if not windows or not args.execute:
                parser.error("只启动游戏需要 --platform windows 或 steam，并指定 --task launch --execute")
        elif args.schedule is None:
            allowed.update(("hwnd", "window_pid") if windows else ("adb", "serial"))
            allowed.add("save_draw")
        if not args.execute and not windows and args.task == "daily":
            allowed.add("preset")  # Legacy Android screenshot-only invocation.

    if args.execute and args.task in ("puzzle", "tutorial"):
        if args.batch is not None:
            allowed.add("batch")
        else:
            allowed.update(("solution", "start_step", "skip_completed", "reset_before_execute"))
    if args.execute and args.task in ("tracker", "dungeon"):
        allowed.add("deck_code")
        if args.task == "dungeon":
            allowed.update(("profile", "battle_count"))
    if args.task == "daily" and (args.execute or args.plan_only):
        allowed.add("daily_tasks")
        if not steam:
            allowed.add("preset")
        if args.execute and not windows:
            allowed.add("schedule")
        if args.schedule is None and args.preset is None:
            allowed.update(("refresh_strategy", "max_matches", "run_minutes", "recovery_attempts", "finish"))
            if args.execute:
                allowed.add("close_game")
                if (windows and args.windows_start) or (not windows and args.auto_start):
                    allowed.add("resolution")
                    if args.resolution:
                        allowed.add("restore_resolution")
            if not windows:
                allowed.add("auto_start")
                if args.execute and args.auto_start and (args.detect_mumu or args.android_mumu_cli is not None):
                    allowed.update(("detect_mumu", "emulator_timeout", "close_emulator"))
                    if not args.detect_mumu:
                        allowed.update(("android_mumu_cli", "android_mumu_index"))
    if windows and args.execute and args.task in ("launch", "daily"):
        allowed.add("windows_start")
        if not steam and (args.windows_start or args.task == "launch"):
            allowed.add("launcher_foreground")
        if args.windows_start:
            if not steam and args.task == "daily":
                allowed.add("windows_login_platform")
            if args.task == "daily" and args.windows_start != "running":
                allowed.update(("windows_restart", "windows_close"))

    if args.close_game and args.windows_close:
        parser.error("请选择一种关闭游戏的方式")
    if invalid := supplied - allowed:
        parser.error("当前模式不接受 " + " ".join("--" + key.replace("_", "-") for key in sorted(invalid)))
    args.emulator = None
    if args.detect_mumu or args.android_mumu_cli is not None:
        try:
            args.emulator = AndroidEmulator.parse(
                dict(cli="" if args.detect_mumu else args.android_mumu_cli,
                     index=-1 if args.detect_mumu else args.android_mumu_index,
                     auto_detect=args.detect_mumu, close=args.close_emulator,
                     timeout_seconds=120 if args.emulator_timeout is None else args.emulator_timeout),
                args.serial, auto_start=args.auto_start, close_game=args.close_game)
        except ValueError as error:
            parser.error(str(error))
    if args.windows_start:
        if args.task == "launch" and args.windows_start not in windows_launcher.TITLE_ROUTES:
            parser.error("所选方式不支持只启动到标题页")
        try:
            windows_launcher.Startup(args.windows_start,
                                     foreground=args.launcher_foreground).validate()
        except ValueError as error:
            parser.error(str(error))
    if args.serial is not None and not args.serial.strip():
        parser.error("--serial 不能为空")
    if args.hwnd is not None and args.hwnd <= 0:
        parser.error("--hwnd 必须是正整数")
    if args.window_pid is not None and (args.hwnd is None or args.window_pid <= 0):
        parser.error("--window-pid 需要正整数和对应的 --hwnd")
    if args.start_step is None:
        args.start_step = 1
    if args.profile is None:
        args.profile = "aggro_nightmare"
    if args.battle_count is None:
        args.battle_count = 1
    return args


def save_screenshot(controller, *, save: bool = True, windows: bool = False, steam: bool = False,
                    for_input: bool = False) -> tuple[int, int]:
    if windows:
        # Reuse the same nonblank probe frame selected by connect_windows.
        image = controller.cached_image
        if not valid_frame(image):
            raise RuntimeError("游戏窗口截图无效")
    else:
        screenshot = controller.post_screencap().wait()
        if not screenshot.succeeded:
            raise RuntimeError("模拟器截图失败")
        image = screenshot.get()
    height, width = image.shape[:2]
    if for_input and not matches_input_area(image, controller.resolution):
        raise Blocked("无法确认安卓输入区域，请检查显示比例和黑边。")
    print(f"截图成功: {width} x {height}；设备原始分辨率: {controller.resolution}")
    if not save:
        return width, height
    output_path = PROJECT_ROOT / "debug" / ("steam" if steam else "windows" if windows else "") / "smoke.png"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if image.ndim == 3 and image.shape[2] >= 3:
        Image.fromarray(image[:, :, :3][:, :, ::-1]).save(output_path)
    else:
        Image.fromarray(image).save(output_path)
    print(f"截图已保存: {output_path}")
    if height > width:
        print("警告：当前是竖屏，请先把游戏切换为横屏。")
    return width, height


def probe_windows_ocr(controller, window: GameWindow) -> tuple[int, str]:
    if login_window(window):
        return 0, windows_ready.NETEASE_LOGIN
    tasker = create_tasker(PROJECT_ROOT, controller, extra_actions={})
    image = controller.cached_image
    words = windows_ready.words_on_screen(tasker, image)
    if login_window(window):
        return 0, windows_ready.NETEASE_LOGIN
    reader = Reader(find_resource_root(PROJECT_ROOT) / "layouts" / "daily.json", windows_hd=True, steam=window.steam)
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
                requested = stop_requested(stop_file)
                if requested:
                    if lease and not lease.revoke():
                        return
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
        # A disconnected controller can receive the stop but reject its completion job.
        # Even reading .done on ID 0 triggers a native "runner id not found" error.
        if stop_job.job_id == MaaInvalidId.value:
            emit_event("control", "Maa 未返回有效的停止任务编号，未确认停止，等待回调退出", state="failed")
            return False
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
                            window: GameWindow | None = None, lease: DeviceLease | None = None,
                            input_size: tuple[int, int] | None = None) -> bool:
    """等待 Maa 任务，同时让 Windows 主线程能够及时处理 Ctrl+C。"""
    next_hdr_check = time.monotonic() + 3
    try:
        while not task.done:
            if stop_event and stop_event.is_set():
                return False
            if window is not None:
                # The input guard can restore the game before the read-only
                # checks below reject a minimized client. Keep focus failures
                # distinct from user cancellation when run_device stops Maa.
                try:
                    if input_size is not None:
                        windows_ready.check_no_login(window)
                        if lease and lease.pointer_guard:
                            lease.pointer_guard()
                    check_window(window)
                    if time.monotonic() >= next_hdr_check:
                        windows_hdr.require_sdr(window)
                        next_hdr_check = time.monotonic() + 3
                    if input_size is not None:
                        check_client_size(window, input_size)
                except (RuntimeError, Blocked) as error:
                    if lease and not lease.revoke():
                        return False  # The user's stop monitor won the race.
                    confirmed = request_task_stop(tasker, str(error), STOP_WAIT_TIMEOUT_SECONDS)
                    if isinstance(error, Blocked) and confirmed:
                        raise
                    reason = str(error) if confirmed else f"{error}，未确认 Maa 停止"
                    raise Blocked(reason) from error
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


def replay_daily(plan: Plan, path: Path, platform: Platform = Platform.ANDROID) -> int:
    from daily.tasks import execute_daily

    platform = Platform(platform)
    reader = Reader(find_resource_root(PROJECT_ROOT) / "layouts" / "daily.json", windows_hd=platform.pc, steam=platform == Platform.STEAM)
    io = Replay.load(reader, path, steam_account=digest("replay/steam") if reader.steam else "")
    with tempfile.TemporaryDirectory() as directory, closing(
            Journal(platform.folder(Path(directory)), plan, "replay", platform=platform)) as journal:
        run = RoutineRunner(plan, journal, lambda: False, replay=True)
        nav = Navigator(io, reader, journal, plan, run.stopped)
        ok = execute_daily(run, nav)
        if run.state == "succeeded" and (len(io.steps) != 1 or io.steps[0].get("expect")):
            run.state, run.reason = "failed", "离线回放未消费全部预期输入"
        return run.finish(ok)


def launch_windows_game(config: windows_launcher.Startup, stop_file: Path | None = None) -> int:
    """Stop at the title screen without sending any input to the game."""
    if config.route not in ("launcher", "steam"):
        raise ValueError("只启动到标题页仅支持国服官方启动器或 Steam。")

    def stopped() -> bool:
        return stop_requested(stop_file)

    windows_launcher.prepare_dpi()
    platform = "steam" if config.route == "steam" else "windows"
    Toolkit.init_option(str(PROJECT_ROOT / "debug" / platform))
    folder = data_directory() / platform
    try:
        with foreground_lock(), device_lock(folder, "win32:startup"):
            window, started = windows_launcher.acquire(PROJECT_ROOT, config, None, None, stopped)
            if config.invoke_only and not started:
                raise Blocked("游戏已运行，未调用 Invoke，无法验证本次启动。")
            print(f"{'新启动' if started else '已复用'} · {window.name}", flush=True)
            with device_lock(folder, window.address):
                windows_hdr.require_sdr(window, report=True)
                controller = windows_ready.connect_for_start(window, stopped)
                observe = windows_ready.scene_reader(PROJECT_ROOT, window, controller)
                scene = windows_ready.wait_for_title(observe, stopped)
                check_window(window)
                emit_event("window_probe", f"{window.name} · {scene.name} · 未向游戏发送输入", scene=scene.name)
                return 0 if scene.name == windows_ready.TITLE else 3
    except Cancelled:
        return 130
    except (Blocked, RuntimeError) as error:
        emit_event("window_probe", str(error))
        return 3


def main() -> int:
    configure_utf8_stdio()
    args = parse_args()
    code = _run(args)
    if args.execute and args.stop_file is not None:
        emit_event("control", "运行清理已结束", state="cleaned")
    return code


def _run(args: argparse.Namespace) -> int:
    if stop_requested(args.stop_file):
        emit_event("run", "启动前已收到停止请求", state="stopped")
        return 130
    if args.task == "launch":
        config = windows_launcher.Startup(args.windows_start or "launcher",
                                          foreground=args.launcher_foreground)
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
    if args.execute and args.task in ("dungeon", "tracker"):
        cards = (load_tracker_catalog(PROJECT_ROOT) if args.task == "tracker"
                 else CardCatalogRepository.for_project(PROJECT_ROOT).load())
        if args.task == "dungeon":
            BattleProfileRepository.for_project(PROJECT_ROOT, cards).load(args.profile)
        if args.task == "tracker" or args.deck_code is not None:
            DeckTracker.from_validated_code(args.deck_code, cards)

    plan = batch_plan(PROJECT_ROOT, args.task, args.batch) if args.batch is not None else None
    if args.task == "daily" and (args.platform == "android" or args.execute or args.plan_only):
        from daily.tasks import HANDLERS

        catalog = Catalog(PROJECT_ROOT, set(HANDLERS))
        if args.schedule is not None:
            schedule = Schedule.load(data_directory(), args.schedule)
            # A local executable belongs only to the host, never to a generic
            # Maa callback, the run journal, or an emitted plan event.
            if isinstance(schedule.queue, dict) and "emulator" in schedule.queue:
                queue = dict(schedule.queue)
                emulator = queue.pop("emulator")
                plan = catalog.queue(queue)
                args.emulator = AndroidEmulator.parse(emulator, schedule.serial, auto_start=plan.auto_start,
                                                      close_game=plan.close_game)
            else:
                plan = catalog.queue(schedule.queue) if schedule.queue is not None else catalog.resolve(schedule.preset)
            if plan.resolution and not plan.auto_start:
                raise ValueError("安卓计划自动调整分辨率需要启用自动启动")
            return run_scheduled(args, schedule, plan)
        if args.preset is not None:
            plan = catalog.resolve(args.preset)
        else:
            tasks = args.daily_tasks.split(",") if args.daily_tasks is not None else catalog.manual_defaults(args.platform)
            options = {k: v for k, v in vars(args).items() if v is not None and k in {
                "refresh_strategy", "max_matches", "run_minutes", "auto_start", "resolution", "restore_resolution",
                "recovery_attempts", "finish"}}
            options["close_game"] = args.close_game or args.windows_close
            plan = catalog.queue({"tasks": tasks, **options}, platform=args.platform)
        if args.plan_only:
            return replay_daily(plan, args.plan_only, args.platform)

    windows = args.platform in ("windows", "steam")
    if windows and args.execute and args.task != "tracker":
        windows_launcher.prepare_dpi()
    Toolkit.init_option(str(PROJECT_ROOT / "debug" / args.platform if windows else PROJECT_ROOT))
    if args.probe_launcher:
        target = windows_launcher.find_launcher()
        if target is None:
            raise RuntimeError("未找到官方启动器。若已打开游戏，请刷新窗口。")
        windows_launcher.start_once(PROJECT_ROOT, target, click=False, foreground=False, stopped=lambda: False)
        hint = input_restriction(target)
        emit_event("window_probe", f"启动器 · 已识别开始游戏按钮{hint}", scene="启动器")
        return 0
    if args.list_windows:
        matches = game_windows(steam=args.platform == "steam")
        if not matches:
            print("未发现国际服-Steam 游戏窗口。" if args.platform == "steam" else "未发现影之诗高清版游戏窗口。")
        for window in matches:
            emit_event("game_window", window.name, hwnd=window.hwnd, pid=window.pid)
        return 0
    if args.save_draw:
        Tasker.set_save_draw(True)
        Tasker.set_debug_mode(True)
    stop_event = threading.Event()
    def stopped() -> bool:
        return stop_event.is_set() or stop_requested(args.stop_file)

    folder = data_directory() / args.platform if windows else data_directory()
    if args.windows_start and plan:
        return run_windows_daily(args, plan, folder, stop_event, stopped)
    try:
        if args.emulator is not None:
            # A cold VM has no live ADB device yet. Lock its explicitly selected address first.
            device, address = None, args.serial
        else:
            if args.platform == "steam":
                device = choose_window(args.hwnd, args.window_pid, steam=True)
            else:
                device = choose_window(args.hwnd, args.window_pid) if windows else choose_device(args.adb, args.serial, print)
            address = str(device.address)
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
        mouse = foreground_lock() if windows and args.task != "tracker" else nullcontext()
        with mouse, device_lock(folder, address) as lease:
            if plan is None:
                try:
                    return run_device(args, device, solution_id, stop_event, None, lease=lease)
                except Cancelled:
                    # Restoring the window can be cancelled before the monitor starts.
                    emit_event("run", "任务已由用户停止", state="stopped")
                    return 130
            with closing(Journal(folder, plan, address)) as journal:
                journal.recover_interrupted()
                run = RoutineRunner(plan, journal, stopped)
                try:
                    if args.emulator is not None:
                        code = run_mumu_daily(args, args.emulator, args.adb, address, stop_event, run, lease)
                    else:
                        code = run_daily_device(args, device, solution_id, stop_event, run, lease)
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
        with closing(Journal(folder, plan, address)) as journal:
            run = RoutineRunner(plan, journal, stopped)
            run.state, run.reason = "blocked", str(error)
            return run.finish(False)


def run_windows_daily(args: argparse.Namespace, plan: Plan, folder: Path, stop_event: threading.Event,
                      stopped) -> int:
    """Hold the startup lock through launch, any one restart, and task handoff."""
    config = windows_launcher.Startup(args.windows_start,
                                      foreground=args.launcher_foreground)
    with closing(Journal(folder, plan, "win32:startup")) as journal:
        run = RoutineRunner(plan, journal, stopped)

        def status(message: str) -> None:
            run.event("window_state", message)

        try:
            with foreground_lock(), device_lock(folder, "win32:startup"):
                journal.recover_interrupted()
                status("正在查找国际服-Steam 游戏窗口" if config.route == "steam" else "正在查找高清版游戏窗口")
                window, started = windows_launcher.acquire(PROJECT_ROOT, config, args.hwnd, args.window_pid, stopped)
                login = None if window.steam else windows_login.SavedLogin(PROJECT_ROOT, stopped, status)
                steam_session = SteamSession() if window.steam else None
                for attempt in range(2):
                    with device_lock(folder, window.address) as lease:
                        windows_launcher.check_stop(stopped)
                        windows_hdr.require_sdr(window, report=True)
                        if steam_session:
                            steam_session.check()
                            lease.steam_account = steam_session.check
                        if not input_allowed(window):
                            if window.steam:
                                raise Blocked("无法确认 Steam 游戏的输入权限，请检查助手与游戏进程的权限级别。")
                            raise Blocked("高清版输入权限不足或未知，未操作游戏。请在设置中以管理员身份打开高清版助手。")
                        restore_game(window, stopped)
                        # The owned dialog can disable Unity and prevent a resize.
                        if login:
                            login.enter(window)
                        with DailyGameSession(run, window, windows=True) as session:
                            controller = windows_ready.connect_for_start(window, stopped, for_input=True)
                            if session.effective_size and controller.resolution != session.effective_size:
                                raise Blocked("游戏截图与已确认的窗口尺寸不一致，未操作游戏。")
                            run.event("window_state", f"已连接 {window.name}", state="connected",
                                      hwnd=window.hwnd, pid=window.pid)
                            mouse = GameMouse(window, controller, lambda owner=lease: owner.revoked or stopped())
                            mouse.steam_account = lease.steam_account
                            lease.pointer_guard = mouse.check
                            restarting = windows_ready.prepare_game(
                                PROJECT_ROOT, window, controller, stopped, status, args.windows_restart and attempt == 0,
                                on_login=(lambda: login.enter(window)) if login else None, mouse=mouse,
                                login_platform=args.windows_login_platform or "current")
                            if not restarting:
                                windows_launcher.check_stop(stopped)
                                code = run_device(args, window, None, stop_event, run, lease=lease, prepared=controller,
                                                  expected_size=session.effective_size)
                                session.complete(code, close=started if args.windows_close else plan.close_game)
                                return run.finish(code == 0, cancelled=code == 130)
                            if attempt or not windows_ready.wait_closed(window, stopped):
                                raise Blocked("无法确认已退出旧窗口，未再次启动。")
                            session.restarting = True
                    run.event("window_state", "更新后重新查找游戏窗口", state="restarting")
                    window = windows_launcher.after_update(PROJECT_ROOT, config, stopped)
                raise Blocked("游戏更新后仍未就绪。")
        except (Cancelled, KeyboardInterrupt):
            return run.finish(False, cancelled=True)
        except (Blocked, RuntimeError) as error:
            run.state, run.reason = "blocked", str(error)
            return run.finish(False)
        except Exception:
            return run.finish(False, error="Windows 游戏启动或执行异常，请检查本地日志")


def run_scheduled(args: argparse.Namespace, schedule: Schedule, plan: Plan) -> int:
    folder = data_directory()
    stop_event = threading.Event()

    def stopped() -> bool:
        return stop_event.is_set() or stop_requested(args.stop_file)

    with closing(Journal(folder, plan, schedule.serial, schedule.trigger())) as journal:
        run = RoutineRunner(plan, journal, stopped)

        def attempt(lease: DeviceLease) -> int:
            Toolkit.init_option(str(PROJECT_ROOT))
            if isinstance(args.emulator, AndroidEmulator):
                return run_mumu_daily(args, args.emulator, Path(schedule.adb) if schedule.adb else None,
                                      schedule.serial, stop_event, run, lease, schedule)
            try:
                device = choose_device(Path(schedule.adb) if schedule.adb else None, schedule.serial)
            except RuntimeError as error:
                raise Transient("找不到定时计划指定的设备") from error
            return run_daily_device(args, device, None, stop_event, run, lease)

        return execute_slot(schedule, run, attempt)


def run_mumu_daily(args: argparse.Namespace, config: AndroidEmulator, adb: Path | None, serial: str,
                   stop_event: threading.Event, run: RoutineRunner, lease: DeviceLease,
                   schedule: Schedule | None = None) -> int:
    if not lease.matches(serial):
        raise Blocked("未持有 MuMu 所选设备锁")

    def stopped() -> bool:
        if run.stopped():
            return True
        if schedule is not None:
            try:
                if Schedule.load(run.journal.folder, schedule.id) != schedule:
                    raise Blocked("定时计划已停用或修改，未继续操作模拟器")
            except (OSError, ValueError) as error:
                raise Blocked("无法核对定时计划，未继续操作模拟器") from error
        return False

    detected = config.auto_detect
    if detected:
        if stopped():
            raise Cancelled()
        match = detect_mumu(adb, serial)
        if match is None:
            # The selected ADB may belong to a phone or a different emulator.
            # Preserve its normal online path, but never guess which VM to launch.
            run.event("window_state", "未唯一匹配 MuMu 实例，仅连接已选 ADB 设备")
            try:
                device = choose_device(adb, serial)
            except RuntimeError as error:
                raise Transient("设备离线，无法匹配 MuMu。请确认使用自带的 ADB，或填写程序路径和实例编号。") from error
            return run_daily_device(args, device, None, stop_event, run, lease)
        cli, index = match
        config = AndroidEmulator(str(cli), index, config.timeout_seconds, config.close)

    # Two lists can point to the same instance but different (stale) serials.
    with device_lock(run.journal.folder, f"mumu:android:{config.index}"):
        emulator = MuMuSession(config, serial, adb, stopped, lambda message: run.event("window_state", message))
        emulator.acquire(detected=detected)
        try:
            device = choose_device(emulator.adb, serial)
        except RuntimeError as error:
            raise Transient("MuMu 已启动，仍未发现指定 ADB 设备") from error
        emulator.verify()
        return run_daily_device(args, device, None, stop_event, run, lease, emulator)


def run_daily_device(args: argparse.Namespace, device, solution_id: str | None, stop_event: threading.Event,
                     run: RoutineRunner, lease: DeviceLease, emulator: MuMuSession | None = None) -> int:
    # A batch of puzzles or tutorials can also have a RoutineRunner.
    if args.task != "daily" or not (run.plan.auto_start or run.plan.resolution or run.plan.close_game
                                    or run.journal.pending_display(lease.device)):
        return run_device(args, device, solution_id, stop_event, run, lease=lease)
    if not lease.matches(str(device.address)):
        raise Blocked("当前任务未持有目标设备锁")
    windows = args.platform in ("windows", "steam")
    if not windows and run.plan.auto_start:
        run.event("window_state", "正在确认安卓游戏前台和登录状态")
        try:
            if ensure_game(device, run.stopped):
                run.event("window_state", "已请求启动影之诗，等待游戏就绪")
        except (RuntimeError, OSError, subprocess.SubprocessError) as error:
            raise Transient("模拟器连接或启动失败") from error
    with DailyGameSession(run, device, windows=windows) as session:
        code = run_device(args, device, solution_id, stop_event, run, lease=lease, expected_size=session.effective_size)
        if emulator is not None and code == 0 and run.state == "succeeded" and run.plan.close_game:
            emulator.verify()
        session.complete(code, close=run.plan.close_game)
        if emulator is not None and session.game_closed:
            emulator.close_after_game()
        return code


def run_device(args: argparse.Namespace, device, solution_id: str | None, stop_event: threading.Event,
               run: RoutineRunner | None, *, lease: DeviceLease | None = None, prepared=None,
               expected_size: tuple[int, int] | None = None) -> int:
    if args.execute and (lease is None or not lease.matches(str(device.address))):
        raise Blocked("当前任务未持有目标设备锁")
    print(f"连接设备: {device.name} ({device.address})")
    windows = args.platform in ("windows", "steam")
    window = device if windows else None
    if windows and (not isinstance(window, GameWindow) or window.steam != (args.platform == "steam")):
        raise RuntimeError("游戏窗口与所选客户端不符，请重新连接。")
    if window is not None:
        for_input = args.execute and args.task != "tracker"
        windows_hdr.require_sdr(window, report=prepared is None)
        if args.execute and window.steam and args.task == "daily" and lease is not None:
            if lease.steam_account is None:
                lease.steam_account = SteamSession().check
            lease.steam_account()

        def stopped() -> bool:
            return ((lease is not None and lease.revoked) or stop_event.is_set()
                    or stop_requested(args.stop_file))

        if args.execute and args.task == "daily":
            windows_ready.check_no_login(window)
        if for_input and prepared is not None:
            if lease is None or lease.pointer_guard is None:
                raise Blocked("未绑定前台鼠标检查，已停止操作。")
            lease.pointer_guard()
        if for_input and prepared is None and input_allowed(window):
            restore_game(window, stopped)
        controller = prepared if prepared is not None else connect_windows(
            window, mouse=Input.Seize if for_input else Input.PostMessage)
        check_window(window)
        screenshot_size = save_screenshot(controller, save=run is None, windows=True, steam=window.steam)
    elif run and args.task == "daily":
        try:
            controller = connect_daily_controller(device, run.stopped)
            screenshot_size = save_screenshot(controller, save=False, for_input=True)
        except (RuntimeError, OSError, subprocess.SubprocessError) as error:
            raise Transient("模拟器连接或截图失败") from error
    else:
        controller = connect_daily_controller(device) if args.task == "daily" else connect_controller(device)
        screenshot_size = save_screenshot(controller, save=run is None, for_input=args.execute and args.task != "tracker")

    if not args.execute:
        if window is not None:
            count, scene = probe_windows_ocr(controller, window)
            check_window(window)
            width, height = screenshot_size
            hint = "，请调整为 16:9" if screenshot_size != REFERENCE_RESOLUTION else ""
            hint += input_restriction(window)
            detail = "" if scene == windows_ready.NETEASE_LOGIN else f" · OCR {count} 处文字"
            emit_event("window_probe", f"{scene} · {width}×{height}{detail}{hint}",
                       text_count=count, scene=scene)
        print("只读连接测试完成。")
        return 0

    if run and run.plan.resolution and (expected_size is None or controller.resolution != expected_size):
        raise Blocked("游戏实际截图与已确认的显示尺寸不一致，请核对设备或窗口设置。")
    if screenshot_size != REFERENCE_RESOLUTION:
        if window is not None:
            raise RuntimeError(f"游戏窗口截图缩放后为 {screenshot_size}，应为 1280×720。请将游戏客户区调整为 16:9。")
        if run:
            raise Blocked("日常截图缩放后应为 1280×720，请检查游戏画面是否为 16:9 横屏。")
        raise RuntimeError(
            "当前 Maa 截图为 "
            f"{screenshot_size[0]}x{screenshot_size[1]}，必须将模拟器设为 1280x720 后再执行"
        )

    if window is not None and args.task != "tracker" and not input_allowed(window):
        raise RuntimeError("无法确认游戏窗口输入权限，请检查 Runner 和游戏进程的权限级别。")
    if window is not None and args.task != "tracker" and prepared is None:
        assert lease is not None
        mouse = GameMouse(window, controller, stopped)
        mouse.steam_account = lease.steam_account
        mouse.focus()
        lease.pointer_guard = mouse.check
    if window is not None and run and args.task == "daily" and prepared is None:
        run.event("window_state", f"已连接 {window.name}", state="connected", hwnd=window.hwnd, pid=window.pid)
    if window is None and run and args.task == "daily":
        run.event("window_state", "已连接所选安卓设备并确认游戏画面", state="android_connected")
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
    task = None
    monitor = start_stop_monitor(tasker, args.stop_file, done_event, stop_event, submission_lock, lease)
    try:
        input_size = None
        if window is not None and args.task != "tracker":
            if lease.pointer_guard:
                lease.pointer_guard()
            input_size = verify_input_area(window, controller, stop_event.is_set)
            print("PC 鼠标模式 · 悬停显示卡牌信息，拖动选择。请保持游戏内对应设置。", flush=True)
        elif args.task != "tracker":
            print("安卓触屏模式 · 点按显示卡牌信息，滑动出牌。", flush=True)
        print(f"即将执行: {args.task} / {display_target}")
        emit_event("run", f"即将执行：{args.task} / {display_target}", state="starting")
        # Do not let a stop be consumed before submission and then start a new
        # task behind it. Requests arriving during post_task are handled next.
        with submission_lock:
            if stop_event.is_set() or stop_requested(args.stop_file):
                stop_event.set()
                emit_event("run", "任务已由用户停止", state="stopped")
                return 130
            if window is not None:
                if args.task == "daily":
                    windows_ready.check_no_login(window)
                if lease.pointer_guard:
                    lease.pointer_guard()
                check_window(window)
                windows_hdr.require_sdr(window)
                if stop_event.is_set() or stop_requested(args.stop_file):
                    raise Cancelled()
            task = tasker.post_task(entry, override)
            if task.job_id == MaaInvalidId.value:
                # Submission was rejected. There is no task to poll or stop.
                lease.revoke()
                raise RuntimeError("Maa 任务提交失败，未返回有效任务编号，请检查设备连接和日志。")
        completed = wait_task_interruptibly(tasker, task, 0.1, stop_event, window, lease, input_size)
    except Cancelled:
        # The foreground guard can observe the same stop file as the monitor.
        with submission_lock:
            done_event.set()
            stop_needed = task is not None and not lease.revoked
            lease.revoke()
            stop_event.set()
        if stop_needed:
            request_task_stop(tasker, "收到停止请求，正在停止 Maa 任务", STOP_WAIT_TIMEOUT_SECONDS)
        completed = False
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
        if lease.revoked or stop_event.is_set():
            emit_event("control", "正在等待已进入的任务回调退出", state="cleaning")
        lease.close()
        if monitor is not None:
            monitor.join(timeout=STOP_WAIT_TIMEOUT_SECONDS + 1)
        if stop_requested(args.stop_file):
            stop_event.set()
        if args.stop_file is not None and args.stop_file.is_file():
            try:
                args.stop_file.unlink(missing_ok=True)
            except OSError:
                # The GUI also removes its unique marker. Preserve the task outcome.
                emit_event("control", "未能移除停止标记，请检查文件权限", state="failed")
    if not completed or stop_event.is_set():
        emit_event("run", "任务已取消", state="stopped")
        return 130
    assert task is not None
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
