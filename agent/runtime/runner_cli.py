"""Runner CLI validation and translation of a validated request to a Maa task."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

from battle_engine.models import DEFAULT_DUNGEON_PROFILE
from routine import Platform
from routine.config import DECK_FORMATS, REFRESH_STRATEGIES, RESOLUTIONS, WINDOWS_RESOLUTIONS, DungeonDeck, Plan
from runtime import windows_launcher
from runtime.mumu import AndroidEmulator


def windows_startup(args: argparse.Namespace) -> windows_launcher.Startup:
    return windows_launcher.Startup(args.windows_start or "launcher", foreground=args.launcher_foreground,
                                    mumu_cli=vars(args).get("windows_entry"), mumu_index=vars(args).get("mumu_index"))


def parse_args() -> argparse.Namespace:
    def file_path(value: str) -> Path:
        if not value.strip() or Path(value).is_dir():
            raise argparse.ArgumentTypeError("请指定文件路径，不能使用空值或目录")
        return Path(value)

    parser = argparse.ArgumentParser(description="连接国服安卓、国服高清客户端或国际服 Steam / Epic（简中）",
                                     allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--self-check", action="store_true", help="检查运行依赖和资源，不发现或连接设备")
    parser.add_argument("--platform", choices=tuple(p.value for p in Platform))
    mode.add_argument("--list-windows", action="store_true", help="只列出所选客户端的游戏窗口")
    mode.add_argument("--probe-launcher", action="store_true", help="只读检查已经打开的官方启动器")
    parser.add_argument("--hwnd", type=lambda value: int(value, 0), help="游戏窗口句柄，支持十进制或 0x 前缀")
    parser.add_argument("--window-pid", type=int, help="核对所选游戏窗口的进程")
    parser.add_argument("--windows-start", choices=windows_launcher.ROUTES,
                        help="指定 Windows 启动方式，国际服启动方式须与所选商店一致")
    parser.add_argument("--windows-entry", type=Path, default=argparse.SUPPRESS,
                        help="仅供高清版指定本机 mumu-cli.exe 完整路径")
    parser.add_argument("--mumu-index", type=int, default=argparse.SUPPRESS,
                        help="高清版使用的 MuMu 实例编号，和 --windows-entry 同时指定")
    parser.add_argument("--launcher-foreground", action="store_true", help="允许官方启动器短暂使用前台鼠标")
    parser.add_argument("--windows-restart", action="store_true", help="允许确认游戏更新并重新连接一次")
    parser.add_argument("--windows-login-platform", choices=("current", "android", "ios"),
                        help="高清版自动日常遇到平台选择时使用的区服，默认沿用本次登录平台")
    parser.add_argument("--windows-close", action="store_true", help="日常全部成功后正常关闭本次启动的游戏")
    parser.add_argument("--adb", type=file_path, help="模拟器 adb.exe 的完整路径")
    parser.add_argument("--serial", help="设备地址/序列号；仅发现一台设备时可以省略")
    parser.add_argument(
        "--task",
        choices=("tutorial", "puzzle", "dungeon", "tracker", "daily", "launch", "liquefy"),
        help="执行的任务类型",
    )
    liquefy = parser.add_mutually_exclusive_group()
    liquefy.add_argument("--select-for-preview", action="store_true", help="选一批多余普卡后停在确认框，默认只扫描")
    liquefy.add_argument("--auto-liquefy", action="store_true", help="确认并分解多余普卡，无法撤销，需明确保留策略")
    parser.add_argument("--max-kinds", type=int, metavar="1-40", help="每批种类上限，默认 40")
    parser.add_argument("--max-copies", type=int, metavar="1-999", help="每批张数上限")
    parser.add_argument("--max-batches", type=int, metavar="1-99", help="自动分解批次上限，默认 1")
    retention = parser.add_mutually_exclusive_group()
    retention.add_argument("--keep-three-normal", action="store_true", help="每种至少保留 3 张普卡，闪卡不计入")
    retention.add_argument("--keep-three-total", action="store_true", help="按游戏上限选普卡，普卡和闪卡合计保留 3 张")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--preset", help=argparse.SUPPRESS)
    selection.add_argument("--schedule", help="按已保存的定时计划触发一次日常")
    parser.add_argument("--batch", help="同类解法 ID 列表，逗号分隔，共用一个连接")
    parser.add_argument("--puzzle-list-order", action="store_true", help="批量盘面解密按游戏列表从上到下选关")
    selection.add_argument("--daily-tasks", help="按顺序选择日常任务 ID，逗号分隔")
    parser.add_argument("--refresh-strategy", choices=REFRESH_STRATEGIES, help="每日任务的变更策略")
    parser.add_argument("--max-matches", type=int, choices=range(1, 11), help="本轮地城对局上限")
    parser.add_argument("--deck-format", choices=DECK_FORMATS, help="日常和地城的优先赛制，默认无限制，ranked 对应指定系列")
    parser.add_argument("--deck-name", help="地城优先使用的完整牌组名，留空自动选牌并匹配策略")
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
    parser.add_argument("--profile", help=f"地城对战策略 ID，默认 {DEFAULT_DUNGEON_PROFILE}（通用中速）")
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
    args.platform = Platform(args.platform or Platform.ANDROID)
    args.task = args.task or "puzzle"
    windows = args.platform.pc
    international = args.platform.international
    if international:
        if args.probe_launcher or args.windows_start not in (None, args.platform.value):
            parser.error(f"{args.platform.label} 只能通过对应商店启动")
        if args.task == "launch":
            args.windows_start = args.platform.value
    elif args.windows_start in windows_launcher.STORE_URIS:
        parser.error("需要指定与启动方式匹配的国际服客户端")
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
                parser.error("只启动游戏需要 --platform windows、steam 或 epic，并指定 --task launch --execute")
        elif args.schedule is None:
            allowed.update(("hwnd", "window_pid") if windows else ("adb", "serial"))
            allowed.add("save_draw")
        if not args.execute and not windows and args.task == "daily":
            allowed.add("preset")  # Legacy Android screenshot-only invocation.

    if args.execute and args.task in ("puzzle", "tutorial"):
        if args.batch is not None:
            allowed.add("batch")
            if args.task == "puzzle":
                allowed.add("puzzle_list_order")
        else:
            allowed.update(("solution", "start_step", "skip_completed", "reset_before_execute"))
    if args.task == "liquefy":
        if international:
            parser.error("普卡分解暂限国服")
        if args.execute:
            if windows and (args.hwnd is None or args.window_pid is None):
                parser.error("普卡分解需要指定 --hwnd 和 --window-pid")
            if not windows and not args.serial:
                parser.error("普卡分解需要指定 --serial")
            allowed.update(("select_for_preview", "auto_liquefy", "keep_three_normal", "keep_three_total"))
            if args.auto_liquefy:
                if not (args.keep_three_normal or args.keep_three_total):
                    parser.error("自动分解必须指定 --keep-three-normal 或 --keep-three-total")
                allowed.add("max_batches")
                if args.max_batches is not None and not 1 <= args.max_batches <= 99:
                    parser.error("--max-batches 需要 1 到 99 之间的整数")
            if args.select_for_preview or args.auto_liquefy:
                allowed.update(("max_kinds", "max_copies"))
                if args.max_kinds is not None and not 1 <= args.max_kinds <= 40:
                    parser.error("--max-kinds 需要 1 到 40 之间的整数")
                if args.max_copies is not None and not 1 <= args.max_copies <= 999:
                    parser.error("--max-copies 需要 1 到 999 之间的整数")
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
            windows_startup(args).validate()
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
    elif args.task == "liquefy":
        entry = "分解多余普卡"
        display_target = "选卡到确认框" if args.select_for_preview else "仅扫描多余普卡"
        params = {"select_for_preview": args.select_for_preview, "keep_three_normal": args.keep_three_normal}
        if args.auto_liquefy:
            display_target = f"自动分解最多 {args.max_batches or 1} 批"
            params.update(automatic=True, max_batches=args.max_batches or 1)
        display_target += "（保留 3 张普卡）" if args.keep_three_normal else "（合计保留 3 张）"
        if args.max_kinds is not None:
            params["max_kinds"] = args.max_kinds
        if args.max_copies is not None:
            params["max_copies"] = args.max_copies
    elif args.task == "tracker":
        entry = "运行记牌器"
        display_target = "独立只读记牌"
        params = {"deck_code": args.deck_code}
    elif args.task == "dungeon":
        entry = "执行地城试炼"
        display_target = f"{args.profile or '自动选牌'} / {args.battle_count} 场胜利"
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
    return entry, display_target, {entry: {"custom_action_param": params}}
