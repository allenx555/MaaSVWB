"""Inspect an HD window. Only --start-game may request a launch."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
if __name__ == "__main__":
    os.environ["MAASVWB_ROOT"] = str(ROOT)

import run_android as runner  # noqa: E402
from routine.device import Blocked  # noqa: E402
from runtime import windows_hd as hd, windows_launcher as launcher, windows_ready  # noqa: E402


def main() -> int:
    runner.configure_utf8_stdio()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start-game", action="store_true", help="只启动到标题页，不在游戏中点击")
    methods = parser.add_mutually_exclusive_group()
    methods.add_argument("--sevo", type=Path, metavar="PATH", help="用指定的 sevo.exe 独立启动")
    methods.add_argument("--launcher-foreground", action="store_true", help="改用核对前台遮挡后的鼠标点击")
    methods.add_argument("--invoke-only", action="store_true", help="只调用 UI Automation Invoke，禁用鼠标和消息回退")
    args = parser.parse_args()
    if (args.launcher_foreground or args.invoke_only or args.sevo) and not args.start_game:
        parser.error("指定启动方式需要 --start-game")
    if args.start_game:
        config = launcher.Startup("sevo" if args.sevo else "launcher", args.sevo,
                                  foreground=args.launcher_foreground, invoke_only=args.invoke_only)
        try:
            config.validate()
        except ValueError as error:
            parser.error(str(error))
        return runner.launch_windows_game(config)
    launcher.prepare_dpi()
    hd.Toolkit.init_option(str(ROOT / "debug" / "windows"))

    def stopped() -> bool:
        return False

    if hd.game_windows():
        window = hd.choose_window()
    else:
        target = launcher.find_launcher()
        if target is None:
            raise Blocked("未发现高清版游戏或官方启动器。")
        launcher.start_once(ROOT, target, click=False, foreground=False, stopped=stopped)
        print(f"官方启动器{hd.input_restriction(target)}")
        return 0
    print(f"已找到 {window.name}{hd.input_restriction(window)}")
    controller = windows_ready.connect_for_start(window, stopped)
    runner.save_screenshot(controller, save=False, windows=True)
    count, scene = runner.probe_windows_ocr(controller, window)
    detail = "" if scene == windows_ready.NETEASE_LOGIN else f" · OCR 识别到 {count} 处文字"
    print(f"{scene}{detail}，未向游戏发送输入。")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (RuntimeError, Blocked) as error:
        print(f"启动检查失败：{error}", file=sys.stderr)
        raise SystemExit(1) from None
