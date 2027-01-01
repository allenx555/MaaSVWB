from __future__ import annotations

import argparse
from _thread import LockType
from collections.abc import Callable
from contextlib import closing, nullcontext
from functools import partial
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
from actions.device_action import DeviceAction  # noqa: E402

from daily.observation import Reader  # noqa: E402
from daily.visual import page_ocr_image  # noqa: E402
from routine import Platform  # noqa: E402
from routine.batch import batch_plan  # noqa: E402
from routine.schedule import Schedule  # noqa: E402
from routine.scheduled import execute_slot  # noqa: E402
from routine.config import Catalog, Plan, data_directory  # noqa: E402
from runtime.i18n import tr  # noqa: E402
from runtime.runner_cli import parse_args, requests_input, task_entry, windows_startup  # noqa: E402
from routine.device import Blocked, Cancelled, DeviceLease, Transient, device_lock  # noqa: E402
from routine.journal import Journal  # noqa: E402
from routine.runner import RoutineRunner, failure_reason  # noqa: E402
from runtime.game_display import connect_daily_controller, ensure_game  # noqa: E402
from runtime.daily_session import DailyGameSession  # noqa: E402
from runtime.mumu import AndroidEmulator, MuMuSession, instance_lock  # noqa: E402
from runtime.mumu_discovery import detect_mumu  # noqa: E402
from runtime.navigation import Navigator, Replay  # noqa: E402
from runtime.paths import find_resource_root  # noqa: E402
from runtime.stop import stop_requested  # noqa: E402
from battle_engine.deck_tracker import DeckTracker  # noqa: E402
from card_data import load_tracker_catalog  # noqa: E402
from battle_engine.models import DEFAULT_DUNGEON_PROFILE, NIGHTMARE_PROFILE  # noqa: E402
from battle_engine.repository import BattleProfileRepository, CardCatalogRepository  # noqa: E402
from runtime.events import JsonContextEventSink, JsonTaskEventSink, emit_event  # noqa: E402
from runtime.session import (  # noqa: E402
    TaskSession, bind_tasker, choose_device, create_tasker, matches_input_area, prepare_platform,
)
from runtime.windows_resolution import check_client_size, verify_input_area  # noqa: E402
from runtime.windows_foreground import foreground_lock, restore_game  # noqa: E402
from runtime.windows_epic import require_epic_game  # noqa: E402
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


def save_screenshot(controller, *, save: bool = True, platform: Platform = Platform.ANDROID,
                    for_input: bool = False) -> tuple[int, int]:
    if platform.pc:
        # Reuse the same nonblank probe frame selected by connect_windows.
        image = controller.cached_image
        if not valid_frame(image):
            raise RuntimeError(tr("runner.invalidGameWindowCapture"))
    else:
        screenshot = controller.post_screencap().wait()
        if not screenshot.succeeded:
            raise RuntimeError(tr("runner.emulatorCaptureFailed"))
        image = screenshot.get()
    height, width = image.shape[:2]
    if for_input and not matches_input_area(image, controller.resolution):
        raise Blocked(tr("runner.cannotConfirmAndroidInputArea"))
    print(tr("capture.success", width, height, controller.resolution))
    if not save:
        return width, height
    output_path = platform.folder(PROJECT_ROOT / "debug") / "smoke.png"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if image.ndim == 3 and image.shape[2] >= 3:
        Image.fromarray(image[:, :, :3][:, :, ::-1]).save(output_path)
    else:
        Image.fromarray(image).save(output_path)
    print(tr("capture.saved", output_path))
    if height > width:
        print(tr("runner.warningSwitchGameLandscapeFirst"))
    return width, height


def probe_input_allowed(window: GameWindow) -> bool:
    """Check the same integrity levels as execution without attempting any input."""
    if restriction := input_restriction(window):
        emit_event("window_probe", tr("runner.adminRestart", restriction), state="blocked")
        return False
    return True


def probe_windows_ocr(controller, window: GameWindow) -> tuple[int, str]:
    if login_window(window):
        return 0, windows_ready.NETEASE_LOGIN
    tasker = create_tasker(PROJECT_ROOT, controller, extra_actions={})
    image = controller.cached_image
    reader = Reader(find_resource_root(PROJECT_ROOT) / "layouts" / "daily.json", platform=window.platform)
    words = windows_ready.words_on_screen(tasker, page_ocr_image(image, reader))
    if login_window(window):
        return 0, windows_ready.NETEASE_LOGIN
    scene = windows_ready.classify(words, image, reader,
                                   read_line=lambda roi: windows_ready.words_on_screen(tasker, image, roi))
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
                request_task_stop(tasker, tr("runner.stopRequestedStoppingMaaTask"), STOP_WAIT_TIMEOUT_SECONDS)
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
            emit_event("control", tr("runner.invalidStopJobIdWaiting"), state="failed")
            return False
        if timeout_seconds is None:
            stop_job.wait()
        else:
            deadline = time.monotonic() + timeout_seconds
            while not stop_job.done and time.monotonic() < deadline:
                time.sleep(0.05)
            if not stop_job.done:
                emit_event("control", tr("runner.stopTimedOutWaitingCallback"), state="failed")
                return False
        if not stop_job.succeeded:
            emit_event("control", tr("runner.stopJobFailedWaitingCallback"), state="failed")
            return False
        return True
    except Exception as error:
        emit_event("control", tr("runner.maaStopRequestFailedStop", error), state="failed")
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
                    reason = str(error) if confirmed else tr("runner.maaStopUnconfirmed", error)
                    raise Blocked(reason) from error
            time.sleep(poll_interval)
        return True
    except KeyboardInterrupt:
        if lease:
            lease.revoke()
        if stop_event:
            stop_event.set()
        print(tr("runner.stopCtrlCReceivedStopping"), flush=True)
        request_task_stop(
            tasker,
            tr("runner.ctrlCReceivedStoppingMaa"),
            STOP_WAIT_TIMEOUT_SECONDS,
        )
        return False


def replay_daily(plan: Plan, path: Path, platform: Platform = Platform.ANDROID) -> int:
    from daily.tasks import execute_daily

    platform = Platform(platform)
    reader = Reader(find_resource_root(PROJECT_ROOT) / "layouts" / "daily.json", platform=platform)
    io = Replay.load(reader, path)
    with tempfile.TemporaryDirectory() as directory, closing(
            Journal(platform.folder(Path(directory)), plan, "replay", platform=platform)) as journal:
        run = RoutineRunner(plan, journal, lambda: False, replay=True)
        nav = Navigator(io, reader, journal, plan, run.stopped)
        ok = execute_daily(run, nav)
        if run.state == "succeeded" and (len(io.steps) != 1 or io.steps[0].get("expect")):
            run.state, run.reason = "failed", tr("runner.incompleteReplay")
        return run.finish(ok)


def launch_windows_game(config: windows_launcher.Startup, stop_file: Path | None = None) -> int:
    """Stop at the title screen without sending any input to the game."""
    if config.route not in windows_launcher.TITLE_ROUTES:
        raise ValueError(tr("runner.launchTitleRequiresCnLauncher"))

    def stopped() -> bool:
        return stop_requested(stop_file)

    platform = config.platform
    prepare_platform(PROJECT_ROOT, platform, for_input=True)
    folder = platform.folder(data_directory())
    try:
        with foreground_lock(), device_lock(folder, "win32:startup"):
            window, started = windows_launcher.acquire(PROJECT_ROOT, config, None, None, stopped)
            if config.invoke_only and not started:
                raise Blocked(tr("runner.gameAlreadyOpenNoInvoke"))
            print(tr("runner.windowStarted" if started else "runner.windowReused", window.name), flush=True)
            with device_lock(folder, window.address):
                windows_hdr.require_sdr(window, report=True)
                controller = windows_ready.connect_for_start(window, stopped)
                observe = windows_ready.scene_reader(PROJECT_ROOT, window, controller)
                scene = windows_ready.wait_for_title(observe, stopped)
                check_window(window)
                emit_event("window_probe", tr("runner.noInputSentGame", window.name, windows_ready.scene_label(scene.name)), scene=scene.name)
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
        emit_event("control", tr("runner.cleanupComplete"), state="cleaned")
    return code


def _run(args: argparse.Namespace) -> int:
    if stop_requested(args.stop_file):
        emit_event("run", tr("runner.stopRequestedBeforeStartup"), state="stopped")
        return 130
    if args.task == "launch":
        return launch_windows_game(windows_startup(args), args.stop_file)
    if args.self_check:
        from runtime.self_check import check_runtime
        check_runtime(PROJECT_ROOT, "runner")
        return 0
    solution_id = "puzzle_001" if args.solution is None and args.task == "puzzle" else args.solution
    if args.battle_count < 1 or args.battle_count > 99:
        raise RuntimeError(tr("runner.battleCountMustBeBetween"))
    if args.execute and args.task in ("puzzle", "tutorial") and args.batch is None:
        from solution_engine.repository import validate_solution

        if not solution_id:
            raise RuntimeError(tr("runner.singleStageRequiresValidSolution"))
        validate_solution(PROJECT_ROOT, solution_id, category=args.task, start_step=args.start_step,
                          skip_completed=args.skip_completed, reset_before_execute=args.reset_before_execute)
    if args.execute and args.task in ("dungeon", "tracker"):
        cards = (load_tracker_catalog(PROJECT_ROOT) if args.task == "tracker"
                 else CardCatalogRepository.for_project(PROJECT_ROOT).load())
        if args.task == "dungeon":
            profiles = BattleProfileRepository.for_project(PROJECT_ROOT, cards)
            if args.deck_format is not None:
                profiles.load(DEFAULT_DUNGEON_PROFILE)
                profiles.load(NIGHTMARE_PROFILE)
            else:
                profiles.load(args.profile)
        if args.task == "tracker" or args.deck_code is not None:
            DeckTracker.from_validated_code(args.deck_code, cards)

    plan = (batch_plan(PROJECT_ROOT, args.task, args.batch, scan_puzzle_list=args.puzzle_list_order,
                       puzzle_retries=args.puzzle_retries, skip_failed_puzzles=args.skip_failed_puzzles)
            if args.batch is not None else None)
    if args.task == "daily" and (args.platform == Platform.ANDROID or args.execute or args.plan_only):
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
                raise ValueError(tr("runner.androidSchedulesRequireAutoStart"))
            return run_scheduled(args, schedule, plan)
        if args.preset is not None:
            plan = catalog.resolve(args.preset)
        else:
            tasks = args.daily_tasks.split(",") if args.daily_tasks is not None else catalog.manual_defaults(args.platform)
            options = {k: v for k, v in vars(args).items() if v is not None and k in {
                "refresh_strategy", "max_matches", "run_minutes", "auto_start", "resolution", "restore_resolution",
                "recovery_attempts", "finish", "deck_format", "deck_name"}}
            options["close_game"] = args.close_game or args.windows_close
            plan = catalog.queue({"tasks": tasks, **options}, platform=args.platform)
        if args.plan_only:
            return replay_daily(plan, args.plan_only, args.platform)

    platform: Platform = args.platform
    for_input = requests_input(args)
    prepare_platform(PROJECT_ROOT, platform, for_input=for_input)
    if args.probe_launcher:
        target = windows_launcher.find_launcher()
        if target is None:
            raise RuntimeError(tr("runner.officialLauncherMissingRefreshWindows"))
        if not probe_input_allowed(target):
            return 3
        windows_launcher.start_once(PROJECT_ROOT, target, click=False, foreground=False, stopped=lambda: False)
        emit_event("window_probe", tr("runner.launcherReady"), scene="启动器")
        return 0
    if args.list_windows:
        matches = game_windows(platform=platform)
        if not matches:
            print(tr("runner.windowMissing", platform.label))
        for window in matches:
            emit_event("game_window", window.name, hwnd=window.hwnd, pid=window.pid)
        return 0
    if args.save_draw:
        Tasker.set_save_draw(True)
        Tasker.set_debug_mode(True)
    stop_event = threading.Event()
    def stopped() -> bool:
        return stop_event.is_set() or stop_requested(args.stop_file)

    folder = platform.folder(data_directory())
    if args.windows_start and plan:
        return run_windows_daily(args, plan, folder, stop_event, stopped)
    try:
        if args.emulator is not None:
            # A cold VM has no live ADB device yet. Lock its explicitly selected address first.
            device, address = None, args.serial
        else:
            device = (choose_window(args.hwnd, args.window_pid, platform=platform) if platform.pc
                      else choose_device(args.adb, args.serial, print))
            address = str(device.address)
    except RuntimeError as error:
        if not plan or not args.execute:
            raise
        unavailable = "win32:unavailable" if platform.pc else args.serial or "unavailable"
        with closing(Journal(folder, plan, unavailable, platform=platform)) as journal:
            run = RoutineRunner(plan, journal, stopped)
            run.state, run.reason = "blocked", str(error)
            return run.finish(False)
    if not args.execute:
        return run_device(args, device, solution_id, stop_event, None)
    try:
        mouse = foreground_lock() if platform.pc and for_input else nullcontext()
        with mouse, device_lock(folder, address) as lease:
            if plan is None:
                try:
                    return run_device(args, device, solution_id, stop_event, None, lease=lease)
                except Cancelled:
                    # Restoring the window can be cancelled before the monitor starts.
                    emit_event("run", tr("runner.taskStoppedUser"), state="stopped")
                    return 130
            with closing(Journal(folder, plan, address, platform=platform)) as journal:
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
                except Exception as error:
                    return run.finish(False, error=failure_reason(error))
    except Blocked as error:
        if plan is None:
            raise
        with closing(Journal(folder, plan, address, platform=platform)) as journal:
            run = RoutineRunner(plan, journal, stopped)
            run.state, run.reason = "blocked", str(error)
            return run.finish(False)


def store_guard(platform: Platform) -> Callable[[int], None]:
    """Validate the selected game even if an update replaces its window."""
    if platform == Platform.EPIC:
        return require_epic_game
    if platform == Platform.STEAM:
        session = SteamSession()
        return lambda _pid: session.check()
    raise ValueError(tr("runner.storeOnly"))


def run_windows_daily(args: argparse.Namespace, plan: Plan, folder: Path, stop_event: threading.Event,
                      stopped) -> int:
    """Hold the startup lock through launch, any one restart, and task handoff."""
    config = windows_startup(args)
    with closing(Journal(folder, plan, "win32:startup", platform=Platform(args.platform))) as journal:
        run = RoutineRunner(plan, journal, stopped)

        def status(message: str) -> None:
            run.event("window_state", message)

        try:
            with foreground_lock(), device_lock(folder, "win32:startup"):
                journal.recover_interrupted()
                status(tr("runner.findWindow", config.platform.label))
                window, started = windows_launcher.acquire(PROJECT_ROOT, config, args.hwnd, args.window_pid, stopped)
                login = None if config.platform.international else windows_login.SavedLogin(PROJECT_ROOT, stopped, status)
                guard = store_guard(config.platform) if config.platform.international else None
                for attempt in range(2):
                    with device_lock(folder, window.address) as lease:
                        windows_launcher.check_stop(stopped)
                        windows_hdr.require_sdr(window, report=True)
                        if window.platform != config.platform:
                            raise Blocked(tr("runner.windowMismatch"))
                        if guard:
                            lease.check_store = partial(guard, window.pid)
                            lease.check_store()
                        if not input_allowed(window):
                            if window.platform.international:
                                raise Blocked(tr("runner.storeAccess", window.platform.label))
                            raise Blocked(tr("runner.hdInputAccessMissingUnknown"))
                        restore_game(window, stopped)
                        # The owned dialog can disable Unity and prevent a resize.
                        if login:
                            login.enter(window)
                        with DailyGameSession(run, window, windows=True) as session:
                            controller = windows_ready.connect_for_start(window, stopped, for_input=True)
                            if session.effective_size and controller.resolution != session.effective_size:
                                raise Blocked(tr("runner.screenshotWindowSizesDifferNo"))
                            run.event("window_state", tr("runner.connected", window.name), state="connected",
                                      hwnd=window.hwnd, pid=window.pid)
                            mouse = windows_ready.bind_mouse(window, controller, lease, stopped)
                            # One binding per locked window attempt. No business actions during startup.
                            prepared = bind_tasker(PROJECT_ROOT, controller)
                            restarting = windows_ready.prepare_game(
                                PROJECT_ROOT, window, controller, stopped, status, args.windows_restart and attempt == 0,
                                on_login=(lambda: login.enter(window)) if login else None, mouse=mouse,
                                login_platform=args.windows_login_platform or "current", tasker=prepared.tasker)
                            if not restarting:
                                windows_launcher.check_stop(stopped)
                                code = run_device(args, window, None, stop_event, run, lease=lease, prepared=prepared,
                                                  expected_size=session.effective_size)
                                session.complete(code, close=started if args.windows_close else plan.close_game)
                                return run.finish(code == 0, cancelled=code == 130)
                            del prepared
                            if attempt or not windows_ready.wait_closed(window, stopped):
                                raise Blocked(tr("runner.previousWindowExitUnconfirmedNo"))
                            session.restarting = True
                    run.event("window_state", tr("runner.lookingUpdatedGameWindow"), state="restarting")
                    window = windows_launcher.after_update(PROJECT_ROOT, config, stopped)
                raise Blocked(tr("runner.gameStillUnavailableAfterUpdate"))
        except (Cancelled, KeyboardInterrupt):
            return run.finish(False, cancelled=True)
        except (Blocked, RuntimeError) as error:
            run.state, run.reason = "blocked", str(error)
            return run.finish(False)
        except Exception as error:
            return run.finish(False, error=failure_reason(error))


def run_scheduled(args: argparse.Namespace, schedule: Schedule, plan: Plan) -> int:
    folder = data_directory()
    stop_event = threading.Event()

    def stopped() -> bool:
        return stop_event.is_set() or stop_requested(args.stop_file)

    with closing(Journal(folder, plan, schedule.serial, schedule.trigger(), platform=Platform.ANDROID)) as journal:
        run = RoutineRunner(plan, journal, stopped)

        def attempt(lease: DeviceLease) -> int:
            prepare_platform(PROJECT_ROOT, Platform.ANDROID, for_input=True)
            if isinstance(args.emulator, AndroidEmulator):
                return run_mumu_daily(args, args.emulator, Path(schedule.adb) if schedule.adb else None,
                                      schedule.serial, stop_event, run, lease, schedule)
            try:
                device = choose_device(Path(schedule.adb) if schedule.adb else None, schedule.serial)
            except RuntimeError as error:
                raise Transient(tr("runner.scheduledDeviceNotFound")) from error
            return run_daily_device(args, device, None, stop_event, run, lease)

        return execute_slot(schedule, run, attempt)


def run_mumu_daily(args: argparse.Namespace, config: AndroidEmulator, adb: Path | None, serial: str,
                   stop_event: threading.Event, run: RoutineRunner, lease: DeviceLease,
                   schedule: Schedule | None = None) -> int:
    if not lease.matches(serial):
        raise Blocked(tr("runner.noLockOnSelectedMumu"))

    def stopped() -> bool:
        if run.stopped():
            return True
        if schedule is not None:
            try:
                if Schedule.load(run.journal.folder, schedule.id) != schedule:
                    raise Blocked(tr("runner.scheduleDisabledChangedEmulatorLeft"))
            except (OSError, ValueError) as error:
                raise Blocked(tr("runner.cannotVerifyScheduleEmulatorLeft")) from error
        return False

    detected = config.auto_detect
    if detected:
        if stopped():
            raise Cancelled()
        match = detect_mumu(adb, serial)
        if match is None:
            # The selected ADB may belong to a phone or a different emulator.
            # Preserve its normal online path, but never guess which VM to launch.
            run.event("window_state", tr("runner.noUniqueMumuInstanceConnecting"))
            try:
                device = choose_device(adb, serial)
            except RuntimeError as error:
                raise Transient(tr("runner.deviceOfflineCannotMatchMumu")) from error
            return run_daily_device(args, device, None, stop_event, run, lease)
        cli, index = match
        config = AndroidEmulator(str(cli), index, config.timeout_seconds, config.close)

    # Two lists can point to the same instance but different (stale) serials.
    with instance_lock(run.journal.folder, config.index):
        emulator = MuMuSession(config, serial, adb, stopped, lambda message: run.event("window_state", message))
        emulator.acquire(detected=detected)
        try:
            device = choose_device(emulator.adb, serial)
        except RuntimeError as error:
            raise Transient(tr("runner.mumuStartedButSelectedAdb")) from error
        emulator.verify()
        return run_daily_device(args, device, None, stop_event, run, lease, emulator)


def run_daily_device(args: argparse.Namespace, device, solution_id: str | None, stop_event: threading.Event,
                     run: RoutineRunner, lease: DeviceLease, emulator: MuMuSession | None = None) -> int:
    # A batch of puzzles or tutorials can also have a RoutineRunner.
    if args.task != "daily" or not (run.plan.auto_start or run.plan.resolution or run.plan.close_game
                                    or run.journal.pending_display(lease.device)):
        return run_device(args, device, solution_id, stop_event, run, lease=lease)
    if not lease.matches(str(device.address)):
        raise Blocked(tr("runner.taskDoesNotHoldTarget"))
    windows = run.journal.platform.pc
    if not windows and run.plan.auto_start:
        run.event("window_state", tr("runner.checkingAndroidGameLogin"))
        try:
            if ensure_game(device, run.stopped):
                run.event("window_state", tr("runner.gameLaunchRequestedWaitingGame"))
        except (RuntimeError, OSError, subprocess.SubprocessError) as error:
            raise Transient(tr("runner.emulatorStartError", failure_reason(error))) from error
    with DailyGameSession(run, device, windows=windows) as session:
        code = run_device(args, device, solution_id, stop_event, run, lease=lease, expected_size=session.effective_size)
        if emulator is not None and code == 0 and run.state == "succeeded" and run.plan.close_game:
            emulator.verify()
        session.complete(code, close=run.plan.close_game)
        if emulator is not None and session.game_closed:
            emulator.close_after_game()
        return code


def run_device(args: argparse.Namespace, device, solution_id: str | None, stop_event: threading.Event,
               run: RoutineRunner | None, *, lease: DeviceLease | None = None, prepared: TaskSession | None = None,
               expected_size: tuple[int, int] | None = None,
               debug_action: DeviceAction | None = None, observe_only: bool = False) -> int:
    if (observe_only or debug_action is not None) and (
        debug_action is None or not args.execute or args.task not in ("puzzle", "tutorial", "dungeon")
        or (args.task == "dungeon" and (observe_only or solution_id is not None))
        or run is not None or prepared is not None or args.batch is not None
    ):
        raise ValueError(tr("runner.debugCallbackRequired"))
    if args.execute and (lease is None or not lease.matches(str(device.address))):
        raise Blocked(tr("runner.taskDoesNotHoldTarget"))
    print(tr("runner.connecting", device.name, device.address))
    platform = Platform(args.platform)
    window = device if platform.pc else None
    if platform.pc and (not isinstance(window, GameWindow) or window.platform != platform):
        raise RuntimeError(tr("runner.gameWindowClientDifferReconnect"))
    for_input = requests_input(args) and not observe_only
    if window is not None:
        if not args.execute and not probe_input_allowed(window):
            return 3
        windows_hdr.require_sdr(window, report=prepared is None)
        if for_input and platform.international and lease is not None:
            if lease.check_store is None:
                lease.check_store = partial(store_guard(platform), window.pid)
            lease.check_store()

        def stopped() -> bool:
            return ((lease is not None and lease.revoked) or stop_event.is_set()
                    or stop_requested(args.stop_file))

        if args.execute and args.task == "daily":
            windows_ready.check_no_login(window)
        if for_input and prepared is not None:
            if lease is None or lease.pointer_guard is None:
                raise Blocked(tr("runner.foregroundMouseGuardMissingStopped"))
            lease.pointer_guard()
        if for_input and prepared is None and input_allowed(window):
            restore_game(window, stopped)
        controller = prepared.controller if prepared is not None else connect_windows(
            window, mouse=Input.Seize if for_input else Input.PostMessage)
        check_window(window)
        screenshot_size = save_screenshot(controller, save=run is None and debug_action is None, platform=platform)
    elif run and args.task == "daily":
        try:
            controller = connect_daily_controller(device, run.stopped)
            screenshot_size = save_screenshot(controller, save=False, for_input=True)
        except (RuntimeError, OSError, subprocess.SubprocessError) as error:
            raise Transient(tr("runner.emulatorCaptureError", failure_reason(error))) from error
    else:
        # MuMu may run another app on the default display. Keep recognition
        # and input on the game's display for every standalone task.
        controller = connect_daily_controller(device, stop_event.is_set)
        screenshot_size = save_screenshot(controller, save=run is None and debug_action is None, for_input=for_input)

    if not args.execute:
        if window is not None:
            count, scene = probe_windows_ocr(controller, window)
            check_window(window)
            width, height = screenshot_size
            hint = tr("runner.switch") if screenshot_size != REFERENCE_RESOLUTION else ""
            detail = "" if scene == windows_ready.NETEASE_LOGIN else tr("runner.ocrRegions", count)
            emit_event("window_probe", f"{windows_ready.scene_label(scene)} · {width}×{height}{detail}{hint}",
                       text_count=count, scene=scene)
        print(tr("runner.readOnlyConnectionTestComplete"))
        return 0

    if run and run.plan.resolution and (expected_size is None or controller.resolution != expected_size):
        raise Blocked(tr("runner.captureSizeDiffersFromVerified"))
    if screenshot_size != REFERENCE_RESOLUTION:
        if window is not None:
            raise RuntimeError(tr("runner.scaledGameCaptureExpectedSet", screenshot_size))
        message = tr("runner.scaledAndroidCaptureExpectedUse", screenshot_size[0], screenshot_size[1])
        if run:
            raise Blocked(message)
        raise RuntimeError(message)

    if window is not None and for_input and not input_allowed(window):
        raise RuntimeError(tr("runner.cannotVerifyInputPermissionsCheck"))
    if window is not None and for_input and prepared is None:
        assert lease is not None
        windows_ready.bind_mouse(window, controller, lease, stopped).focus()
    if window is not None and run and args.task == "daily" and prepared is None:
        run.event("window_state", tr("runner.connected", window.name), state="connected", hwnd=window.hwnd, pid=window.pid)
    if window is None and run and args.task == "daily":
        run.event("window_state", tr("runner.androidDeviceConnectedGameScreen"), state="android_connected")
    from actions.registry import instances

    assert lease is not None
    lease.platform = platform
    actions = instances(run, lease=lease)
    if debug_action is not None:
        debug_action.lease = lease
        # Reuse the battle display and input guards, replacing the entire dungeon
        # callback before registration. No navigation, policy or replay runs here.
        actions["ExecuteDungeon" if args.task == "dungeon" else "ExecuteSolution"] = debug_action
    tasker = (prepared.register(actions) if prepared is not None
              else create_tasker(PROJECT_ROOT, controller, extra_actions=actions))
    tasker.add_sink(JsonTaskEventSink())
    tasker.add_context_sink(JsonContextEventSink())
    entry, display_target, override = task_entry(args, solution_id, run.plan if run else None)
    if debug_action is not None and args.task == "dungeon":
        display_target = tr("runner.mcpBattle")
    done_event = threading.Event()
    submission_lock = threading.Lock()
    task = None
    monitor = start_stop_monitor(tasker, args.stop_file, done_event, stop_event, submission_lock, lease)
    try:
        input_size = None
        if window is not None and for_input:
            if lease.pointer_guard:
                lease.pointer_guard()
            input_size = verify_input_area(window, controller, stop_event.is_set)
        print(tr("run.startingLine", args.task, display_target))
        emit_event("run", tr("run.starting", args.task, display_target), state="starting")
        # Do not let a stop be consumed before submission and then start a new
        # task behind it. Requests arriving during post_task are handled next.
        with submission_lock:
            if stop_event.is_set() or stop_requested(args.stop_file):
                stop_event.set()
                emit_event("run", tr("runner.taskStoppedUser"), state="stopped")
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
                raise RuntimeError(tr("runner.maaReturnedInvalidTaskId"))
        completed = wait_task_interruptibly(tasker, task, 0.1, stop_event, window, lease, input_size)
    except Cancelled:
        # The foreground guard can observe the same stop file as the monitor.
        with submission_lock:
            done_event.set()
            stop_needed = task is not None and not lease.revoked
            lease.revoke()
            stop_event.set()
        if stop_needed:
            request_task_stop(tasker, tr("runner.stopRequestedStoppingMaaTask"), STOP_WAIT_TIMEOUT_SECONDS)
        completed = False
    except KeyboardInterrupt:
        # Ctrl+C can also arrive in post_task, before the polling loop starts.
        lease.revoke()
        stop_event.set()
        request_task_stop(tasker, tr("runner.ctrlCDuringSubmissionStopping"), STOP_WAIT_TIMEOUT_SECONDS)
        completed = False
    except Exception:
        # A broken submission or status poll can leave Maa executing. Abort the
        # loan without classifying a host failure as a user cancellation.
        if not lease.revoked:
            lease.revoke()
            request_task_stop(tasker, tr("runner.submissionPollingFailedStopping"), STOP_WAIT_TIMEOUT_SECONDS)
        raise
    finally:
        done_event.set()
        # Even when the native stop timed out, no host may finish or close
        # its journal until the last admitted action has returned.
        if lease.revoked or stop_event.is_set():
            emit_event("control", tr("runner.waitingActiveCallbackExit"), state="cleaning")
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
                emit_event("control", tr("runner.couldNotRemoveStopMarker"), state="failed")
    if not completed or stop_event.is_set():
        emit_event("run", tr("runner.taskCancelled"), state="stopped")
        return 130
    assert task is not None
    if not task.succeeded:
        if run:
            return 1
        raise RuntimeError(tr("runner.taskFailedCheckDebugMaafw"))
    detail = task.get()
    if detail is None:
        raise RuntimeError(tr("runner.taskSucceededButDetailsUnavailable"))
    print(tr("runner.taskCompleteTaskIdEntry", detail.task_id, detail.entry))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (RuntimeError, Blocked, ValueError) as error:
        print(error, file=sys.stderr)
        raise SystemExit(1) from None
