from __future__ import annotations

import argparse
from _thread import LockType
from contextlib import closing
import os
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

from actions.registry import instances  # noqa: E402
from daily.observation import Reader  # noqa: E402
from daily.tasks import HANDLERS, execute_daily  # noqa: E402
from routine.batch import batch_plan  # noqa: E402
from routine.schedule import Schedule  # noqa: E402
from routine.config import REFRESH_STRATEGIES, Catalog, Plan, data_directory  # noqa: E402
from routine.journal import Blocked, Journal, device_lock  # noqa: E402
from routine.runner import RoutineRunner  # noqa: E402
from runtime.game_display import connect_daily_controller  # noqa: E402
from runtime.navigation import Navigator, Replay  # noqa: E402
from runtime.runner import find_resource_root  # noqa: E402
from battle_engine.deck_tracker import DeckTracker  # noqa: E402
from battle_engine.repository import CardCatalogRepository  # noqa: E402
from runtime.events import JsonContextEventSink, JsonTaskEventSink, emit_event  # noqa: E402
from runtime.session import choose_device, connect_controller, create_tasker  # noqa: E402


REFERENCE_RESOLUTION = (1280, 720)
STOP_WAIT_TIMEOUT_SECONDS = 5


def configure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="运行 MaaSVWB 安卓模拟器任务")
    parser.add_argument("--self-check", action="store_true", help="检查运行依赖和资源，不发现或连接设备")
    parser.add_argument("--adb", type=Path, help="模拟器 adb.exe 的完整路径")
    parser.add_argument("--serial", help="设备地址/序列号；不填时使用发现到的第一台设备")
    parser.add_argument(
        "--task",
        choices=("tutorial", "puzzle", "dungeon", "tracker", "daily"),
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
    parser.add_argument("--plan-only", type=Path, help="使用现有 OCR 回放文件推演日常，不连接设备")
    parser.add_argument("--solution", help="解法 ID；盘面解密默认使用 puzzle_001")
    parser.add_argument("--profile", default="aggro_nightmare", help="地城对战策略 ID")
    parser.add_argument("--battle-count", type=int, default=1, help="地城目标胜利场数")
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
        default=1,
        help="调试用：从解法的指定步骤开始执行（从 1 开始）",
    )
    parser.add_argument("--stop-file", type=Path, help="前端用于请求优雅停止的控制文件")
    parser.add_argument(
        "--save-draw",
        action="store_true",
        help="保存 Maa 识别绘制图到 debug/vision",
    )
    args = parser.parse_args()
    if args.batch is not None and (args.task not in {"puzzle", "tutorial"} or not args.execute
                                   or args.solution or args.start_step != 1 or args.reset_before_execute):
        parser.error("--batch 仅用于从列表执行同类解法，不能与单关参数混用")
    if args.schedule is not None and (not args.execute or args.adb is not None
                                      or args.serial is not None or args.self_check):
        parser.error("定时运行需 --execute，设备由计划指定")
    if args.task != "daily" and any(v is not None for v in (args.plan_only, args.preset, args.daily_tasks, args.schedule)):
        parser.error("日常参数只能用于 --task daily")
    if any(v is not None for v in (args.refresh_strategy, args.max_matches, args.run_minutes)) and (
            args.task != "daily" or args.schedule is not None or args.preset is not None):
        parser.error("高级选项仅可用于手动日常队列")
    if args.plan_only and args.execute:
        parser.error("--plan-only 不允许同时传入 --execute")
    return args


def save_screenshot(controller, *, save: bool = True) -> tuple[int, int]:
    screenshot = controller.post_screencap().wait()
    if not screenshot.succeeded:
        raise RuntimeError("模拟器截图失败")
    image = screenshot.get()
    height, width = image.shape[:2]
    print(f"截图成功: {width} x {height}；设备原始分辨率: {controller.resolution}")
    if not save:
        return width, height
    output_path = PROJECT_ROOT / "debug" / "smoke.png"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if image.ndim == 3 and image.shape[2] >= 3:
        Image.fromarray(image[:, :, :3][:, :, ::-1]).save(output_path)
    else:
        Image.fromarray(image).save(output_path)
    print(f"截图已保存: {output_path}")
    if height > width:
        print("警告：当前是竖屏，请先把游戏切换为横屏。")
    return width, height


def start_stop_monitor(
    tasker: Tasker,
    stop_file: Path | None,
    done_event: threading.Event,
    stop_event: threading.Event,
    submission_lock: LockType | None = None,
) -> threading.Thread | None:
    if stop_file is None:
        return None
    stop_file = stop_file.resolve()
    stop_file.parent.mkdir(parents=True, exist_ok=True)
    gate = submission_lock if submission_lock is not None else threading.Lock()

    def monitor() -> None:
        while not done_event.is_set():
            with gate:
                if stop_file.is_file():
                    stop_event.set()
                    request_task_stop(tasker, "收到停止请求，正在停止 Maa 任务")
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
            return True
        deadline = time.monotonic() + timeout_seconds
        while not stop_job.done and time.monotonic() < deadline:
            time.sleep(0.05)
        return bool(stop_job.done)
    except Exception as error:
        emit_event("control", f"Maa 停止请求失败：{error}", state="failed")
        return False


def wait_task_interruptibly(tasker: Tasker, task, poll_interval: float = 0.1,
                            stop_event: threading.Event | None = None) -> bool:
    """等待 Maa 任务，同时让 Windows 主线程能够及时处理 Ctrl+C。"""
    try:
        while not task.done:
            time.sleep(poll_interval)
        return True
    except KeyboardInterrupt:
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
    reader = Reader(find_resource_root(PROJECT_ROOT) / "layouts" / "daily.json")
    io = Replay.load(reader, path)
    with tempfile.TemporaryDirectory() as directory, closing(Journal(Path(directory), plan, "replay")) as journal:
        run = RoutineRunner(plan, journal, lambda: False, replay=True)
        nav = Navigator(io, reader, journal, plan, run.stopped)
        ok = execute_daily(run, nav)
        if len(io.steps) != 1 or io.steps[0].get("expect"):
            run.state, run.reason = "failed", "离线回放未消费全部预期输入"
        return run.finish(ok)


def main() -> int:
    configure_utf8_stdio()
    args = parse_args()
    if args.self_check:
        from runtime.self_check import check_runtime
        check_runtime(PROJECT_ROOT, "runner")
        return 0
    solution_id = args.solution or ("puzzle_001" if args.task == "puzzle" else None)
    if args.battle_count < 1 or args.battle_count > 99:
        raise RuntimeError("战斗次数必须在 1 到 99 之间。")
    if args.execute and args.task not in {"dungeon", "tracker", "daily"} and not solution_id and args.batch is None:
        raise RuntimeError("执行教程时必须通过 --solution 指定已录入的教程脚本。")
    if args.execute and args.task == "tracker":
        catalog = CardCatalogRepository.for_project(PROJECT_ROOT).load()
        tracker = DeckTracker.from_deck_code(args.deck_code or "", catalog)
        if tracker.total_remaining != 40 or set(tracker.initial_counts) - set(catalog.cards):
            raise RuntimeError("独立记牌需要完整的 40 张牌组码，且所有卡牌须在目录中。")

    plan = batch_plan(PROJECT_ROOT, args.task, args.batch) if args.batch is not None else None
    if args.task == "daily":
        catalog = Catalog(PROJECT_ROOT, set(HANDLERS))
        if args.schedule is not None:
            schedule = Schedule.load(data_directory(), args.schedule)
            plan = catalog.queue(schedule.queue) if schedule.queue is not None else catalog.resolve(schedule.preset)
            return run_scheduled(args, schedule, plan)
        if args.preset is not None:
            plan = catalog.resolve(args.preset)
        else:
            tasks = args.daily_tasks.split(",") if args.daily_tasks is not None else (
                list(catalog.defaults) if args.execute else ["scan_missions"])
            options = {k: v for k, v in vars(args).items()
                       if k in {"refresh_strategy", "max_matches", "run_minutes"} and v is not None}
            plan = catalog.queue({"tasks": tasks, **options})
        if args.plan_only:
            return replay_daily(plan, args.plan_only)

    Toolkit.init_option(str(PROJECT_ROOT))
    if args.save_draw:
        Tasker.set_save_draw(True)
        Tasker.set_debug_mode(True)
    stop_event = threading.Event()
    def stopped() -> bool:
        return stop_event.is_set() or (args.stop_file is not None and args.stop_file.is_file())

    try:
        device = choose_device(args.adb, args.serial, print)
    except RuntimeError as error:
        if not plan or not args.execute:
            raise
        with closing(Journal(data_directory(), plan, args.serial or "unavailable")) as journal:
            run = RoutineRunner(plan, journal, stopped)
            run.state, run.reason = "blocked", str(error)
            return run.finish(False)
    folder = data_directory()
    if not args.execute:
        return run_device(args, device, solution_id, stop_event, None)
    try:
        with device_lock(folder, str(device.address)):
            if plan is None:
                return run_device(args, device, solution_id, stop_event, None)
            with closing(Journal(folder, plan, str(device.address))) as journal:
                journal.recover_interrupted()
                run = RoutineRunner(plan, journal, stopped)
                try:
                    code = run_device(args, device, solution_id, stop_event, run)
                    return run.finish(code == 0, cancelled=code == 130)
                except Blocked as error:
                    run.state, run.reason = "blocked", str(error)
                    return run.finish(False)
                except KeyboardInterrupt:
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


def run_scheduled(args: argparse.Namespace, schedule: Schedule, plan: Plan) -> int:
    folder = data_directory()
    stop_event = threading.Event()

    def stopped() -> bool:
        return stop_event.is_set() or (args.stop_file is not None and args.stop_file.is_file())

    with closing(Journal(folder, plan, schedule.serial, schedule.trigger())) as journal:
        run = RoutineRunner(plan, journal, stopped)
        try:
            journal.reserve_trigger()
            with device_lock(folder, schedule.serial):
                journal.recover_interrupted()
                if stopped():
                    return run.finish(False, cancelled=True)
                Toolkit.init_option(str(PROJECT_ROOT))
                try:
                    device = choose_device(Path(schedule.adb) if schedule.adb else None, schedule.serial)
                except RuntimeError as error:
                    raise Blocked("找不到定时计划指定的设备") from error
                code = run_device(args, device, None, stop_event, run)
                return run.finish(code == 0, cancelled=code == 130)
        except Blocked as error:
            run.state, run.reason = "blocked", str(error)
            return run.finish(False)
        except KeyboardInterrupt:
            return run.finish(False, cancelled=True)
        except Exception:
            return run.finish(False, error="定时运行异常，请检查本地日志")


def run_device(args: argparse.Namespace, device, solution_id: str | None, stop_event: threading.Event,
               run: RoutineRunner | None) -> int:
    print(f"连接设备: {device.name} ({device.address})")
    controller = (connect_daily_controller(device, run.stopped if run else None)
                  if args.task == "daily" else connect_controller(device))
    screenshot_size = save_screenshot(controller, save=run is None)

    if not args.execute:
        print("只读连接测试完成。")
        return 0

    if screenshot_size != REFERENCE_RESOLUTION:
        if run:
            raise Blocked("日常仅支持 1280×720 横屏")
        raise RuntimeError(
            "当前 Maa 截图为 "
            f"{screenshot_size[0]}x{screenshot_size[1]}，必须将模拟器设为 1280x720 后再执行"
        )

    tasker = create_tasker(PROJECT_ROOT, controller, extra_actions=instances(run))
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
                    "skip_completed": args.skip_completed,
                    "reset_before_execute": args.reset_before_execute,
                    "start_step": args.start_step,
                }
            }
        }
    done_event = threading.Event()
    submission_lock = threading.Lock()
    monitor = start_stop_monitor(tasker, args.stop_file, done_event, stop_event, submission_lock)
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
            task = tasker.post_task(entry, override)
        if not wait_task_interruptibly(tasker, task, 0.1, stop_event):
            emit_event("run", "任务已由用户停止", state="stopped")
            return 130
        if stop_event.is_set() or (args.stop_file is not None and args.stop_file.is_file()):
            stop_event.set()
            emit_event("run", "任务已由用户停止", state="stopped")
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
    finally:
        done_event.set()
        if monitor is not None:
            monitor.join(timeout=1)
        if args.stop_file is not None:
            args.stop_file.resolve().unlink(missing_ok=True)


if __name__ == "__main__":
    raise SystemExit(main())
