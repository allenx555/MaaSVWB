"""Controlled child process for the C# AutomationService integration tests."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import time


def run_tracker(source: Path, deck_code: str, stop_file: Path) -> int:
    """Real tracker and private stdin pipe, with a fixed hand and no device access."""
    from unittest.mock import Mock, patch

    from battle_engine.models import ObservedCard
    from battle_engine.observer import ObservedHandCard
    from card_data import load_tracker_catalog
    from pipeline_nodes import BATTLE_PLAYER_TURN
    from runtime.backend import MaaBackend
    from runtime.hand_observer import HandObservation, HandObserver
    from runtime.tracker_runner import TrackerRunner

    catalog = load_tracker_catalog(source)
    ids = catalog.by_deck_code
    hand = tuple(
        ObservedHandCard(ObservedCard(ids[code], i, False), catalog.cards[ids[code]].name, (0, 0), 1.0)
        for i, code in enumerate(("cH06", "cH06", "cH1g", "cH3E"), 1)
    )
    # Four visible draws and one unresolved loss. All later frames stay the
    # same so a stale screen must not undo a manual correction.
    observed = HandObservation(hand, complete=True, deck_count=35)
    backend = Mock(spec_set=MaaBackend)
    deadline = time.monotonic() + 25
    backend.is_stopping.side_effect = lambda: stop_file.is_file() or time.monotonic() >= deadline
    backend.capture_frame.return_value = object()
    backend.verify.return_value = False
    backend.probe.return_value = False
    backend.read_turn.return_value = BATTLE_PLAYER_TURN
    with patch.object(HandObserver, "observe", return_value=observed):
        TrackerRunner(backend, catalog, deck_code).run()
    return 130 if stop_file.is_file() else 99


def main() -> int:
    root = Path.cwd()
    source = Path((root / "source-root.txt").read_text(encoding="utf-8"))
    sys.path[:0] = [str(source / "tools"), str(source / "agent")]
    # Exercise the real CLI parser and Python event producer consumed by C#.
    from run_android import configure_utf8_stdio, parse_args
    from runtime.events import emit_deck_update, emit_event

    # Match the runner even with isolated Python, which ignores PYTHONIOENCODING.
    configure_utf8_stdio()
    args = parse_args()
    mode = (root / "mode.txt").read_text(encoding="utf-8")
    data = vars(args).copy()
    project_root = os.environ.get("MAASVWB_ROOT")
    data.update(
        pid=os.getpid(),
        cwd=str(root),
        project_root=project_root,
        cwd_matches_project_root=project_root is not None and root.samefile(project_root),
    )
    (root / "arguments.json").write_text(json.dumps(data, default=str), encoding="utf-8")
    if mode == "windows-input-denied":
        from unittest.mock import patch
        import run_android
        from runtime import windows_hd as hd

        window = hd.GameWindow(0x12345, 234)
        with (patch("run_android.prepare_platform"), patch("run_android.choose_window", return_value=window),
              patch("run_android.windows_launcher.find_launcher", return_value=window),
              patch("run_android.windows_launcher.start_once"), patch("run_android.connect_windows"),
              patch.object(hd, "integrity_level", side_effect=[8192, 12288])):
            return run_android._run(args)
    if mode in ("batch-failure", "batch-mismatch"):
        from types import SimpleNamespace
        from unittest.mock import patch
        import run_android

        run_android.PROJECT_ROOT = source
        device = SimpleNamespace(name="fixture", address="offline")
        with (patch("run_android.data_directory", return_value=root), patch("run_android.prepare_platform"),
              patch("run_android.choose_device", return_value=device),
              patch("run_android.connect_daily_controller", side_effect=RuntimeError("ADB 连接中断"))):
            code = run_android._run(args)
        return code if mode == "batch-failure" else 3
    if mode == "puzzle-partial":
        stream = dict(protocol=1, run_id="puzzle-run", timestamp="2026-01-01T01:02:03+00:00")
        emit_event("run_started", "开始执行计划", seq=1, **stream)
        items = {name: dict(state="succeeded", message="已执行") for name in args.batch.split(",")}
        items[next(iter(items))] = dict(state="partial", message="失败，已跳过本关")
        emit_event("run_finished", "部分项目未确认", seq=2, state="partial", items=items, **stream)
        return 2
    if mode == "platform":
        import run_android
        from daily.tasks import HANDLERS
        from routine.config import Catalog
        run_android.PROJECT_ROOT = source
        plan = Catalog(source, set(HANDLERS)).queue({"tasks": args.daily_tasks.split(",")}, platform=args.platform)
        return run_android.replay_daily(plan, source / "tests/fixtures/daily_scan.json", args.platform)
    if mode == "history":
        from contextlib import closing
        from routine.batch import batch_plan
        from routine.config import Plan
        from routine.journal import Journal
        from routine.runner import Outcome, RoutineRunner
        from routine.schedule import Trigger

        daily = Plan("queue", ("scan_missions",))
        puzzle = batch_plan(source, args.task, args.batch, scan_puzzle_list=args.puzzle_list_order,
                            puzzle_retries=args.puzzle_retries, skip_failed_puzzles=args.skip_failed_puzzles)
        tutorial = batch_plan(source, "tutorial", "tutorial_basic_battle_basics_play_card")
        for index, plan in enumerate((daily, daily, daily, tutorial, puzzle)):
            trigger = Trigger("schedule_test", "2026-01-01T00:00:00Z") if index == 1 else None
            with closing(Journal(root, plan, "offline", trigger)) as journal:
                run = RoutineRunner(plan, journal, lambda: False)
                handlers = {name: lambda: Outcome("succeeded", "已完成", "fixture") for name in plan.tasks}
                if run.finish(run.execute(handlers, lambda: None, lambda: None)) != 0:
                    return 1
                if index == 0:
                    path = root / "results" / f"{journal.run_id}.json"
                    old = json.loads(path.read_text(encoding="utf-8"))
                    del old["plan"]["category"]
                    path.write_text(json.dumps(old), encoding="utf-8")
        return 0
    if mode == "android-cold" and args.task == "daily" and args.execute and args.detect_mumu:
        stream = dict(protocol=1, run_id="android-run", timestamp="2026-01-01T01:02:03+00:00")
        emit_event("run_started", "开始日常", seq=1, **stream)
        emit_event("window_state", "测试设备已连接", seq=2, state="android_connected", **stream)
        items = {task: dict(state="succeeded", message="已完成") for task in args.daily_tasks.split(",")}
        emit_event("run_finished", "所选项目已完成", seq=3, state="succeeded", items=items, **stream)
        return 0
    if mode.startswith("windows-"):
        # The final discovery overwrites arguments.json. Keep the full call order too.
        calls = root / "windows-calls.jsonl"
        first = not calls.exists()
        with calls.open("a", encoding="utf-8") as output:
            print(json.dumps(data, default=str), file=output)
        if args.list_windows:
            if mode == "windows-stop" or (mode == "windows-stop-after" and not first):
                emit_event("fixture", "等待停止窗口查找")
                time.sleep(30)
                return 99
            if (mode == "windows-cold" and first) or (mode == "windows-manual" and not first):
                return 0
            if mode == "windows-many" and first:
                emit_event("game_window", "另一个窗口", hwnd=0x12346, pid=235)
            # Fall through to the standard single-window response below.
        elif args.task == "daily" and args.execute:
            stream = dict(protocol=1, run_id="windows-run", timestamp="2026-01-01T01:02:03+00:00")
            emit_event("run_started", "开始日常", seq=1, **stream)
            if mode != "windows-unverified":
                emit_event("window_state", "测试窗口已连接", seq=2, state="connected", hwnd=0x12345, pid=234, **stream)
            items = {task: dict(state="succeeded", message="已完成") for task in args.daily_tasks.split(",")}
            emit_event("run_finished", "所选项目已完成", seq=3, state="succeeded", items=items, **stream)
            return 0
    if mode in {"ignore-stop", "cancel", "dispose"}:
        # The parent must also clean up descendants when forcing termination.
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
        (root / "descendant.pid").write_text(str(child.pid), encoding="utf-8")
    if mode == "slow-cleanup":
        from runtime.stop import stop_requested
        # A directory at the unique marker path forces the GUI's fallback signal.
        args.stop_file.mkdir()
        try:
            emit_event("fixture", "子进程就绪", state="ready")
            while not stop_requested(args.stop_file):
                time.sleep(0.02)
            emit_event("control", "收到停止请求", state="stopping")
            emit_event("control", "等待回调退出", state="cleaning")
            time.sleep(8.3)
            emit_event("control", "清理已结束", state="cleaned")
            return 130
        finally:
            args.stop_file.rmdir()
    emit_event("fixture", "子进程就绪", state="ready")
    if mode == "tracker":
        if args.task != "tracker" or not args.execute or not args.stop_file:
            return 98
        return run_tracker(source, args.deck_code, args.stop_file)
    if args.list_windows:
        emit_event("game_window", "测试窗口", hwnd=0x12345, pid=234)
        return 0
    if args.probe_launcher:
        emit_event("window_probe", "仅检查启动器", scene="启动器")
        return 0
    if mode == f"windows-{args.platform}-hdr" and args.platform.international:
        emit_event("windows_hdr", "[HDR] 游戏自动 HDR 已开启", state="enabled")
        print("[警告] 检测到自动 HDR 已开启，请重启游戏。已停止任务。", flush=True)
        return 1
    if args.platform in ("steam", "epic"):
        emit_event("windows_hdr", "[HDR] 游戏自动 HDR 已关闭", state="auto_off")
    if args.platform in ("windows", "steam", "epic") and not args.execute:
        emit_event("window_probe", "1280×720 · OCR 2 处文字", text_count=2)
        return 0
    if mode == "daily":
        stream = dict(protocol=1, run_id="test-run", timestamp="2026-01-01T01:02:03+00:00")
        emit_event("run_started", "开始日常", seq=1, **stream)
        emit_event("item_started", "正在扫描", seq=2, item_id="advance_solo_missions", state="running", **stream)
        emit_event("item_started", "重复消息", seq=2, item_id="advance_solo_missions", state="running", **stream)
        emit_event("run_finished", "其他进程", protocol=1, run_id="old", seq=99, state="succeeded")
        summary = dict(total=3, complete=1, manual=1, unknown=1,
                       goals=[dict(label="阶位对战", mode="pvp", state="manual", current=1, total=2),
                              dict(label="完成", state="complete"), dict(label="待核实", state="unknown")])
        emit_event("missions_observed", "读取任务", seq=3, mission_summary=summary, **stream)
        emit_event("run_finished", "部分项目未确认", seq=4, state="partial", mission_summary=summary,
                   matches=[dict(number=1, outcome="defeat", duration_seconds=89.9,
                                 progress=[dict(label="使用10次法术", before=2, after=4, total=10),
                                           dict(label="使用20次随从", before=7, after=None, total=20)])],
                   items={"advance_solo_missions": dict(state="partial", message="一个任务未知")}, **stream)
        return 2
    if mode in {"graceful", "ignore-stop", "cancel", "dispose"}:
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            if mode == "graceful" and args.stop_file and args.stop_file.is_file():
                emit_event("run", "任务已由用户停止", state="stopped")
                return 130
            time.sleep(0.02)
        return 99
    if mode == "crash":
        print("预期的测试错误", file=sys.stderr, flush=True)
        return 7
    if mode == "malformed":
        print('@maasvwb-event {broken', flush=True)
        print('@maasvwb-event {"event":"deck_update","total":"bad","entries":[]}', flush=True)
    emit_deck_update({"test": 3}, {"test": "测试卡牌"},
                     session_id="integration-session", sequence=1,
                     state="tracking", reason="已更新")
    print("最后一行输出", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
