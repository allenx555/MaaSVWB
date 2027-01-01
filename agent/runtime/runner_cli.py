"""Runner CLI validation and translation of a validated request to a Maa task."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys

from battle_engine.models import DEFAULT_DUNGEON_PROFILE
from routine import Platform
from routine.config import (
    DECK_FORMATS, PUZZLE_RETRY_COUNTS, REFRESH_STRATEGIES, RESOLUTIONS, WINDOWS_RESOLUTIONS, DungeonDeck, Plan, data_directory,
)
from runtime import windows_launcher
from runtime.i18n import DEFAULT, GAME_LOCALES, UI_LOCALES, configure, scheduled_languages, select_game, tr
from runtime.mumu import AndroidEmulator


def windows_startup(args: argparse.Namespace) -> windows_launcher.Startup:
    return windows_launcher.Startup(args.windows_start or "launcher", foreground=args.launcher_foreground,
                                    mumu_cli=vars(args).get("windows_entry"), mumu_index=vars(args).get("mumu_index"))


def parse_args() -> argparse.Namespace:
    # The help text must use the selected language even when --help comes first.
    options = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    options.add_argument("--ui-locale", choices=UI_LOCALES)
    requested, _ = options.parse_known_args()
    scheduled = any(arg.partition("=")[0] == "--schedule" for arg in sys.argv[1:])
    ui, game = scheduled_languages(data_directory()) if scheduled else (DEFAULT, DEFAULT)
    configure(requested.ui_locale or os.environ.get("MAASVWB_UI_LOCALE", ui))

    def file_path(value: str) -> Path:
        if not value.strip() or Path(value).is_dir():
            raise argparse.ArgumentTypeError(tr("cli.filePath"))
        return Path(value)

    parser = argparse.ArgumentParser(description=tr("cli.description"),
                                     allow_abbrev=False)
    parser.add_argument("--ui-locale", choices=UI_LOCALES, help=tr("cli.help.ui_locale"))
    parser.add_argument("--game-locale", choices=GAME_LOCALES, help=tr("cli.help.game_locale"))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--self-check", action="store_true", help=tr("cli.help.self_check"))
    parser.add_argument("--platform", choices=tuple(p.value for p in Platform))
    mode.add_argument("--list-windows", action="store_true", help=tr("cli.help.list_windows"))
    mode.add_argument("--probe-launcher", action="store_true", help=tr("cli.help.probe_launcher"))
    parser.add_argument("--hwnd", type=lambda value: int(value, 0), help=tr("cli.help.hwnd"))
    parser.add_argument("--window-pid", type=int, help=tr("cli.help.window_pid"))
    parser.add_argument("--windows-start", choices=windows_launcher.ROUTES,
                        help=tr("cli.help.windows_start"))
    parser.add_argument("--windows-entry", type=Path, default=argparse.SUPPRESS,
                        help=tr("cli.help.windows_entry"))
    parser.add_argument("--mumu-index", type=int, default=argparse.SUPPRESS,
                        help=tr("cli.help.mumu_index"))
    parser.add_argument("--launcher-foreground", action="store_true", help=tr("cli.help.launcher_foreground"))
    parser.add_argument("--windows-restart", action="store_true", help=tr("cli.help.windows_restart"))
    parser.add_argument("--windows-login-platform", choices=("current", "android", "ios"),
                        help=tr("cli.help.windows_login_platform"))
    parser.add_argument("--windows-close", action="store_true", help=tr("cli.help.windows_close"))
    parser.add_argument("--adb", type=file_path, help=tr("cli.help.adb"))
    parser.add_argument("--serial", help=tr("cli.help.serial"))
    parser.add_argument(
        "--task",
        choices=("tutorial", "puzzle", "dungeon", "tracker", "daily", "launch"),
        help=tr("cli.help.task"),
    )
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--preset", help=argparse.SUPPRESS)
    selection.add_argument("--schedule", help=tr("cli.help.schedule"))
    parser.add_argument("--batch", help=tr("cli.help.batch"))
    parser.add_argument("--puzzle-list-order", action="store_true", help=tr("cli.help.puzzle_list_order"))
    parser.add_argument("--puzzle-retries", type=int, choices=PUZZLE_RETRY_COUNTS, help=tr("cli.help.puzzle_retries"))
    parser.add_argument("--skip-failed-puzzles", action="store_true", help=tr("cli.help.skip_failed_puzzles"))
    selection.add_argument("--daily-tasks", help=tr("cli.help.daily_tasks"))
    parser.add_argument("--refresh-strategy", choices=REFRESH_STRATEGIES, help=tr("cli.help.refresh_strategy"))
    parser.add_argument("--max-matches", type=int, choices=range(1, 11), help=tr("cli.help.max_matches"))
    parser.add_argument("--deck-format", choices=DECK_FORMATS, help=tr("cli.help.deck_format"))
    parser.add_argument("--deck-name", help=tr("cli.help.deck_name"))
    parser.add_argument("--run-minutes", type=int, choices=range(1, 31), help=tr("cli.help.run_minutes"))
    parser.add_argument("--recovery-attempts", type=int, choices=range(6), help=tr("cli.help.recovery_attempts"))
    parser.add_argument("--finish", choices=("home", "stay"), help=tr("cli.help.finish"))
    parser.add_argument("--auto-start", action="store_true", help=tr("cli.help.auto_start"))
    emulator = parser.add_mutually_exclusive_group()
    emulator.add_argument("--detect-mumu", action="store_true", help=tr("cli.help.detect_mumu"))
    emulator.add_argument("--android-mumu-cli", help=tr("cli.help.android_mumu_cli"))
    parser.add_argument("--android-mumu-index", type=int, help=tr("cli.help.android_mumu_index"))
    parser.add_argument("--emulator-timeout", type=int, help=tr("cli.help.emulator_timeout"))
    parser.add_argument("--close-emulator", action="store_true", help=tr("cli.help.close_emulator"))
    parser.add_argument("--resolution", choices=sorted(set(RESOLUTIONS) | set(WINDOWS_RESOLUTIONS)),
                        help=tr("cli.help.resolution"))
    parser.add_argument("--close-game", action="store_true", help=tr("cli.help.close_game"))
    parser.add_argument("--restore-resolution", action="store_true", help=tr("cli.help.restore_resolution"))
    mode.add_argument("--plan-only", type=Path, help=tr("cli.help.plan_only"))
    parser.add_argument("--solution", help=tr("cli.help.solution"))
    parser.add_argument("--profile", help=tr("cli.help.profile", DEFAULT_DUNGEON_PROFILE))
    parser.add_argument("--battle-count", type=int, help=tr("cli.help.battle_count"))
    parser.add_argument("--deck-code", help=tr("cli.help.deck_code"))
    mode.add_argument(
        "--execute",
        action="store_true",
        help=tr("cli.help.execute"),
    )
    parser.add_argument(
        "--skip-completed",
        action="store_true",
        help=tr("cli.help.skip_completed"),
    )
    parser.add_argument(
        "--reset-before-execute",
        action="store_true",
        help=tr("cli.help.reset_before_execute"),
    )
    parser.add_argument(
        "--start-step",
        type=int,
        help=tr("cli.help.start_step"),
    )
    parser.add_argument("--stop-file", type=file_path, help=tr("cli.help.stop_file"))
    parser.add_argument(
        "--save-draw",
        action="store_true",
        help=tr("cli.help.save_draw"),
    )
    args = parser.parse_args()
    # No option is repeatable. Never let the last target or queue silently win.
    flags = [arg.partition("=")[0] for arg in sys.argv[1:] if arg.startswith("--")]
    if len(flags) != len(set(flags)):
        parser.error(tr("cli.duplicateOptionsNotAllowed"))
    # Check explicit choices before filling in defaults. Zero and empty strings
    # are supplied values, even when they are invalid for the requested task.
    supplied = {key for key, value in vars(args).items() if value is not None and value is not False}
    supplied.difference_update(("ui_locale", "game_locale"))
    args.game_locale = args.game_locale or os.environ.get("MAASVWB_GAME_LOCALE", game)
    if args.game_locale not in GAME_LOCALES or (scheduled and game not in GAME_LOCALES):
        parser.error(tr("settings.unsupportedLanguage"))
    select_game(args.game_locale)
    args.platform = Platform(args.platform or Platform.ANDROID)
    args.task = args.task or "puzzle"
    windows = args.platform.pc
    international = args.platform.international
    if international:
        if args.probe_launcher or args.windows_start not in (None, args.platform.value):
            parser.error(tr("cli.storeMismatch", args.platform.label))
        if args.task == "launch":
            args.windows_start = args.platform.value
    elif args.windows_start in windows_launcher.STORE_URIS:
        parser.error(tr("cli.selectStore"))
    if windows and args.resolution is not None and args.resolution not in WINDOWS_RESOLUTIONS:
        parser.error(tr("cli.xOnlyAvailableAndroidEmulators"))
    if not windows and args.resolution is not None and args.resolution not in RESOLUTIONS:
        parser.error(tr("cli.xOnlyAvailableWindowsClients"))
    allowed = {"platform", "task"}
    if args.self_check:
        allowed = {"self_check"}
    elif args.list_windows or args.probe_launcher:
        if not windows or args.task != "puzzle":
            parser.error(tr("cli.listingWindowsProbingLauncherRead"))
        allowed.update(("list_windows", "probe_launcher"))
    elif args.plan_only:
        if args.task != "daily":
            parser.error(tr("cli.planOnlyRequiresOfflineDaily"))
        allowed.add("plan_only")
    else:
        if args.execute:
            allowed.update(("execute", "stop_file"))
        if args.task == "launch":
            if not windows or not args.execute:
                parser.error(tr("cli.launchingOnlyRequiresPlatformWindows"))
        elif args.schedule is None:
            allowed.update(("hwnd", "window_pid") if windows else ("adb", "serial"))
            allowed.add("save_draw")
        if not args.execute and not windows and args.task == "daily":
            allowed.add("preset")  # Legacy Android screenshot-only invocation.

    if args.execute and args.task in ("puzzle", "tutorial"):
        if args.task == "puzzle" and not args.reset_before_execute and args.start_step in (None, 1):
            allowed.add("puzzle_retries")
        if args.batch is not None:
            allowed.add("batch")
            if args.task == "puzzle":
                allowed.update(("puzzle_list_order", "skip_failed_puzzles"))
        else:
            allowed.update(("solution", "start_step", "skip_completed", "reset_before_execute"))
    if args.execute and args.task == "tracker":
        allowed.add("deck_code")
    if args.execute and args.task == "dungeon":
        allowed.add("battle_count")
        if args.deck_format is not None or args.deck_name is not None:
            allowed.update(("deck_format", "deck_name"))
            try:
                deck = DungeonDeck(args.deck_format or "unlimited", args.deck_name or "")
            except ValueError as error:
                parser.error(str(error))
            args.deck_format, args.deck_name = deck.format, deck.name.strip()
        else:
            allowed.update(("profile", "deck_code"))
    if args.task == "daily" and (args.execute or args.plan_only):
        allowed.add("daily_tasks")
        if not international:
            allowed.add("preset")
        if args.execute and not windows:
            allowed.add("schedule")
        if args.schedule is None and args.preset is None:
            allowed.update(("refresh_strategy", "max_matches", "run_minutes", "recovery_attempts", "finish",
                            "deck_format", "deck_name"))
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
        if not international and (args.windows_start or args.task == "launch"):
            allowed.add("launcher_foreground")
        if args.windows_start:
            if args.windows_start == "mumu":
                allowed.update(("windows_entry", "mumu_index"))
            if not international and args.task == "daily":
                allowed.add("windows_login_platform")
            if args.task == "daily" and args.windows_start != "running":
                allowed.update(("windows_restart", "windows_close"))

    if args.close_game and args.windows_close:
        parser.error(tr("cli.chooseOnlyOneWayClose"))
    if invalid := supplied - allowed:
        parser.error(tr("cli.unsupportedOptions") + " ".join("--" + key.replace("_", "-") for key in sorted(invalid)))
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
            parser.error(tr("cli.launchMethodCannotStopTitle"))
        try:
            windows_startup(args).validate()
        except ValueError as error:
            parser.error(str(error))
    if args.serial is not None and not args.serial.strip():
        parser.error(tr("cli.serialCannotBeBlank"))
    if args.hwnd is not None and args.hwnd <= 0:
        parser.error(tr("cli.hwndMustBePositiveInteger"))
    if args.window_pid is not None and (args.hwnd is None or args.window_pid <= 0):
        parser.error(tr("cli.windowPidRequiresPositiveInteger"))
    if args.start_step is None:
        args.start_step = 1
    if args.puzzle_retries is None:
        args.puzzle_retries = 0
    if args.profile is None and not (args.task == "dungeon" and args.deck_format is not None):
        args.profile = DEFAULT_DUNGEON_PROFILE
    if args.battle_count is None:
        args.battle_count = 1
    return args


def requests_input(args: argparse.Namespace) -> bool:
    return args.execute and args.task != "tracker"


def task_entry(args: argparse.Namespace, solution_id: str | None, plan: Plan | None) -> tuple[str, str, dict]:
    if plan:
        entry = "执行计划"
        display_target = plan.id
        params = {"tasks": list(plan.tasks)}
    elif args.task == "tracker":
        entry = "运行记牌器"
        display_target = tr("runner.readOnlyDeckTracking")
        params = {"deck_code": args.deck_code}
    elif args.task == "dungeon":
        entry = "执行地城试炼"
        display_target = tr("runner.wins", args.profile or tr("dungeon.autoSelect"), args.battle_count)
        if args.deck_format is not None:
            params = {"deck_format": args.deck_format, "deck_name": args.deck_name, "battle_count": args.battle_count}
        else:
            params = {"profile": args.profile, "battle_count": args.battle_count, "deck_code": args.deck_code}
    else:
        entry = "执行解法"
        display_target = str(solution_id)
        params = {
            "solution": solution_id,
            "category": args.task,
            "skip_completed": args.skip_completed,
            "reset_before_execute": args.reset_before_execute,
            "start_step": args.start_step,
        }
        if args.puzzle_retries:
            params["puzzle_retries"] = args.puzzle_retries
    return entry, display_target, {entry: {"custom_action_param": params}}
