"""Offline MCP tests. Only the optional stdio smoke test needs the MCP SDK."""
from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from tools.maasvwb_mcp import desktop, runs
from tools.maasvwb_mcp.configure import configure
from tools.maasvwb_mcp.content import catalog, get_solution, validate_manual, validated
from tools.maasvwb_mcp.runs import Access, Manager
from pipeline_nodes import CURRENT_ENERGY
from routine.device import device_lock


class OfflineTests(unittest.IsolatedAsyncioTestCase):
    def test_content(self):
        self.assertTrue(catalog("puzzle")["puzzle_001"]["has_solution"])
        self.assertEqual(len(validated("puzzle_001").steps), 4)
        with self.assertRaises(ValueError):
            get_solution("../puzzle_001")
        with self.assertRaises(ValueError):
            validated("puzzle_001", 5)
        for step in (dict(action="tap", point="x"), dict(action="play_card", hand_index=3, hand_count=2),
                     dict(action="attack", attacker_index=1, target={"type": "ally_leader"}),
                     dict(action="evolve", target={"type": "ally_follower", "index": 0})):
            with self.assertRaises(ValueError):
                validate_manual(step, "puzzle")
        for step in (dict(action="play_card", hand_index=1, hand_count=2),
                     dict(action="attack", attacker_index=1, target={"type": "enemy_leader"}),
                     dict(action="select_target", target={"type": "enemy_follower", "index": 1}),
                     dict(action="evolve", target={"type": "ally_follower", "index": 1})):
            validate_manual(step, "puzzle")

    async def test_explicit_targets_and_readonly(self):
        with patch("asyncio.create_subprocess_exec") as create:
            for access in (Access(), Access(serial="offline"), Access(allow_input=True),
                           Access(allow_input=True, platform="steam", hwnd=5),
                           Access(allow_input=True, platform="epic", hwnd=5)):
                with self.assertRaises(ValueError):
                    await Manager(access).start("puzzle_001")
            with self.assertRaises(ValueError):
                await Manager(Access()).start(None)
            for access in (Access(serial="offline", allow_input=True), Access(serial="offline", allow_battle=True),
                           Access(allow_input=True, allow_battle=True)):
                with self.assertRaises(ValueError):
                    await Manager(access).start(None, battle=True)
            with self.assertRaises(ValueError):
                await Manager(Access(serial="offline", allow_battle=True, allow_input=True)).start(
                    "puzzle_001", battle=True)
            create.assert_not_called()
        self.assertIn("--window-pid", Access(platform="windows", hwnd=5, window_pid=6).target())
        self.assertIn("epic", Access(platform="epic", hwnd=5, window_pid=6).target())

    def test_setup_preserves_existing_config(self):
        with tempfile.TemporaryDirectory() as directory, patch("builtins.print"):
            root = Path(directory)
            for name in ("maasvwb-mcp", "maa-mcp"):
                python = root / ".ai-tools" / name / "Scripts/python.exe"
                python.parent.mkdir(parents=True)
                python.touch()
            configure(root)
            configure(root)
            path = root / ".codex/config.toml"
            config = tomllib.loads(path.read_text(encoding="utf-8"))["mcp_servers"]
            self.assertNotIn("--allow-input", config["MaaSVWB"]["args"])
            self.assertNotIn("--allow-battle", config["MaaSVWB"]["args"])
            self.assertNotIn("--allow-control", config["MaaSVWB"]["args"])
            self.assertNotIn("run_pipeline", config["MaaMCP"]["enabled_tools"])
            self.assertEqual(config["MaaMCP"]["env"]["WIN_PD_OVERRIDE_LOCAL_APPDATA"],
                             str(root / ".ai-tools/maa-mcp-data"))
            path.write_text("# personal", encoding="utf-8")
            with self.assertRaises(SystemExit):
                configure(root)
            self.assertEqual(path.read_text(encoding="utf-8"), "# personal")

    async def test_liquefy_only_runs_in_desktop_preview_mode(self):
        self.assertIn("liquefy", desktop.TASKS)
        for available in (False, True):
            current = {"busy": False, "selection": {"liquefy": {"previewAvailable": available}}}
            current["snapshot"] = desktop.snapshot(current)
            with patch.object(desktop, "request", new=AsyncMock(return_value=current)) as call:
                if available:
                    await desktop.control(12, "start", current["snapshot"], "liquefy")
                    call.assert_awaited_with("start", 12, task="liquefy")
                else:
                    with self.assertRaises(ValueError):
                        await desktop.control(12, "start", current["snapshot"], "liquefy")
                    call.assert_awaited_once_with("status", 12)

    async def test_gui_snapshot(self):
        current = {"busy": False, "selection": {"puzzle": "puzzle_001"}}
        current["snapshot"] = desktop.snapshot(current)
        other = desktop.snapshot(dict(current, selection={"puzzle": "all_incomplete"}))
        with patch.object(desktop, "request", new=AsyncMock(return_value=current)) as call:
            with self.assertRaises(ValueError):
                await desktop.control(12, "start", other, "puzzle")
            call.assert_awaited_once_with("status", 12)
            await desktop.control(12, "start", current["snapshot"], "puzzle")
            call.assert_awaited_with("start", 12, task="puzzle")
        with self.assertRaises(ValueError):
            await desktop.request("start", 12, task="not-an-option")


@unittest.skipUnless(sys.platform == "win32", "Windows Runner integration")
class RunnerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        model = ROOT / "assets/resource/model/ocr/rec.onnx"
        if not model.exists():
            self.skipTest("需要已安装的 Maa OCR 模型")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        self.enterContext(patch.object(runs, "RUNS", folder))
        create = asyncio.create_subprocess_exec
        self.mode = "normal"

        async def launch(*args, **kwargs):
            self.assertEqual(args[5], "tools.maasvwb_mcp.worker")
            kwargs["env"].update(APPDATA=str(folder), MCP_TEST_MODE=self.mode)
            return await create(*args[:4], str(ROOT / "tests/mcp_offline_worker.py"), *args[6:], **kwargs)

        self.enterContext(patch("asyncio.create_subprocess_exec", launch))
        self.manager = Manager(Access(allow_input=True, serial="offline", idle=30))
        self.addAsyncCleanup(self.manager.close)

    async def wait_for(self, run, state):
        async with asyncio.timeout(45):
            while run.state["state"] != state and not run.finished.done():
                await asyncio.sleep(.05)
        self.assertEqual(run.state["state"], state, run.summary(12))
        return run.state.get("pause_id")

    async def test_pause_resume_and_finish(self):
        run = self.manager.get((await self.manager.start("puzzle_001", until=0))["run_id"])
        token = await self.wait_for(run, "paused")
        with self.assertRaisesRegex(ValueError, "独立对战"):
            await run.command("battle_action", token, step={"action": "end_turn"})
        with self.assertRaises(ValueError):
            await self.manager.start("puzzle_001")
        with self.assertRaises(ValueError):
            await run.command("resume", "expired")
        await run.command("resume", token, until=2)
        second = await self.wait_for(run, "paused")
        self.assertNotEqual(token, second)
        self.assertEqual(run.state["completed_step"], 2)
        self.assertTrue(run.verify("step", "battle_board", 0.5)["changed"])
        with self.assertRaises(ValueError):
            await run.command("resume", second, until=2)
        await run.command("resume", second, until=4)
        last = await self.wait_for(run, "paused")
        self.assertIsNone(run.state["returned_to_list"])
        await run.command("resume", last)
        await self.wait_for(run, "succeeded")
        self.assertTrue(run.state["returned_to_list"])
        self.assertEqual(run.state["completed_step"], 4)

    async def test_failure_on_third_step_with_images(self):
        self.mode = "failure"
        run = self.manager.get((await self.manager.start("puzzle_001"))["run_id"])
        await self.wait_for(run, "failed")
        assert run.failure
        self.assertEqual(run.failure["failed_step"], 3)
        self.assertEqual(run.failure["action"]["action"], "attack")
        self.assertEqual(run.failure["completed_step"], 2)
        self.assertEqual(run.failure["action"]["change_roi"], "battle_board")
        self.assertIsInstance(run.failure["observed"], dict)
        self.assertFalse(run.verify("failure", "battle_board", 2.5)["changed"])
        record = json.loads((run.folder / "result.json").read_text(encoding="utf-8"))
        self.assertEqual(record["failure"]["failed_step"], 3)
        self.assertNotEqual(run.image("failure_before"), run.image("failure_after"))
        with self.assertRaises(ValueError):
            run.image("../other")

    async def test_manual_input_and_stop(self):
        run = self.manager.get((await self.manager.start("puzzle_001", until=0))["run_id"])
        token = await self.wait_for(run, "paused")
        result = await run.command("manual", token, step={"action": "play_card", "hand_index": 1, "hand_count": 2})
        self.assertTrue(result["image_delta"] > 0)
        async with asyncio.timeout(5):
            while run.state.get("pause_id") == token:
                await asyncio.sleep(.02)
        self.assertFalse(run.state["can_resume"])
        self.assertTrue(run.verify("manual", "battle_board", 0.5)["changed"])
        with self.assertRaises(ValueError):
            await run.command("manual", token, step={"action": "play_card", "hand_index": 1, "hand_count": 1})
        with self.assertRaises(ValueError):
            await run.command("resume", run.state["pause_id"])
        self.assertEqual(run.stop()["state"], "stopping")
        await self.wait_for(run, "stopped")

    async def test_device_lock_conflict(self):
        with device_lock(runs.RUNS / "MaaSVWB", "offline"):
            run = self.manager.get((await self.manager.start("puzzle_001"))["run_id"])
            await self.wait_for(run, "failed")
            self.assertIn("其他任务", run.state["error"])
            self.assertEqual(run.state["completed_step"], 0)
            self.assertFalse(list(run.folder.glob("*.png")))

    async def test_midstart_navigation_failure_does_not_count_skipped_steps(self):
        self.mode = "list"
        run = self.manager.get((await self.manager.start("puzzle_001", start=3))["run_id"])
        await self.wait_for(run, "failed")
        self.assertEqual(run.state["start_step"], 3)
        self.assertEqual(run.state["completed_step"], 0)
        assert run.failure
        self.assertEqual(run.failure["phase"], "navigation")
        self.assertEqual(run.failure["completed_step"], 0)
        record = json.loads((run.folder / "result.json").read_text(encoding="utf-8"))
        self.assertEqual(record["failure"]["completed_step"], record["summary"]["completed_step"])

    async def test_midstart_breakpoint_uses_absolute_indexes(self):
        run = self.manager.get((await self.manager.start("puzzle_001", start=3, until=2))["run_id"])
        token = await self.wait_for(run, "paused")
        self.assertEqual(run.state["completed_step"], 0)
        with self.assertRaisesRegex(ValueError, "后续步骤"):
            await run.command("resume", token, until=2)
        await run.command("resume", token, until=3)
        await self.wait_for(run, "paused")
        self.assertEqual(run.state["completed_step"], 3)
        run.stop()
        await self.wait_for(run, "stopped")

    async def test_reset_rejects_list(self):
        self.mode = "list"
        run = self.manager.get((await self.manager.start("puzzle_001", until=0, reset=True))["run_id"])
        await self.wait_for(run, "failed")
        self.assertIn("必须从目标关卡内开始", run.state["error"])
        self.assertEqual(run.state["completed_step"], 0)

    async def test_changed_screen_rejects_resume_and_manual(self):
        self.mode = "changed"
        run = self.manager.get((await self.manager.start("puzzle_001", until=0))["run_id"])
        token = await self.wait_for(run, "paused")
        with self.assertRaisesRegex(ValueError, "画面明显变化"):
            await run.command("resume", token)
        with self.assertRaisesRegex(ValueError, "画面明显变化"):
            await run.command("manual", token, step={"action": "play_card", "hand_index": 1, "hand_count": 2})
        run.stop()
        await self.wait_for(run, "stopped")

    async def test_local_attacker_change_blocks_the_third_swipe(self):
        self.mode = "local_change"
        run = self.manager.get((await self.manager.start("puzzle_001", until=2))["run_id"])
        token = await self.wait_for(run, "paused")
        with self.assertRaisesRegex(ValueError, "局部画面变化"):
            await run.command("resume", token, until=3)
        with self.assertRaisesRegex(ValueError, "局部画面变化"):
            await run.command("manual", token, step=get_solution("puzzle_001")["steps"][2])
        self.assertEqual(run.state["completed_step"], 2)
        self.assertEqual(run.state["pause_id"], token)
        run.stop()
        await self.wait_for(run, "stopped")

    async def test_generic_mulligan_cannot_authorize_tutorial_input(self):
        self.mode = "mulligan"
        launch = await self.manager.start("tutorial_basic_battle_basics_play_card", until=0)
        run = self.manager.get(launch["run_id"])
        token = await self.wait_for(run, "paused")
        with self.assertRaisesRegex(ValueError, "操作指引"):
            await run.command("manual", token, step=dict(action="select_target", target={"type": "enemy_leader"}))
        with self.assertRaisesRegex(ValueError, "未确认教程"):
            await run.command("resume", token)
        self.assertEqual(run.state["pause_id"], token)
        self.assertEqual(run.state["completed_step"], 0)
        run.stop()
        await self.wait_for(run, "stopped")

    async def test_tutorial_first_step(self):
        self.mode = "tutorial"
        solution = "tutorial_basic_battle_basics_play_card"
        run = self.manager.get((await self.manager.start(solution, until=0))["run_id"])
        token = await self.wait_for(run, "paused")
        await run.command("resume", token, until=1)
        await self.wait_for(run, "paused")
        self.assertEqual(run.state["completed_step"], 1)
        run.stop()
        await self.wait_for(run, "stopped")

    async def test_observation_timeout_without_screenshot(self):
        self.mode = "observe"
        self.manager.access = Access(serial="offline", idle=1)
        run = self.manager.get((await self.manager.start(None))["run_id"])
        await self.wait_for(run, "failed")
        self.assertEqual(run.state["phase"], "observe")
        self.assertIn("超时", run.state["error"])
        self.assertFalse(list(run.folder.glob("*.png")))

    async def test_observe_ocr_and_disconnect(self):
        self.mode = "observe"
        run = self.manager.get((await self.manager.start(None))["run_id"])
        token = await self.wait_for(run, "paused")
        with self.assertRaises(ValueError):
            await run.command("manual", token, step={})
        with self.assertRaisesRegex(ValueError, "独立对战"):
            await run.command("battle_action", token, step={"action": "end_turn"})
        self.assertEqual((await run.command("scene"))["turn"], "player")
        self.assertIn("visible", await run.command("prompt"))
        board = await run.command("board")
        self.assertEqual(board["energy"], [1, 1])
        self.assertEqual(board["turn"], "player")
        self.assertEqual((await run.command("hand"))["hand_count"], 5)
        self.assertTrue((await run.command("recognition", name=CURRENT_ENERGY))["hit"])
        await run.command("region", name="battle_board")
        self.assertTrue(run.image("region").startswith(b"\x89PNG"))
        assert run.proc.stdin
        run.proc.stdin.close()
        await self.wait_for(run, "stopped")

    async def test_battle_actions_wait_and_settle_without_replay(self):
        self.mode = "battle"
        self.manager.access = Access(serial="offline", allow_battle=True, allow_input=True)
        run = self.manager.get((await self.manager.start(None, battle=True))["run_id"])
        token = await self.wait_for(run, "paused")
        self.assertEqual(run.state["battle"]["phase"], "player")
        with self.assertRaises(ValueError):
            await run.command("resume", token)
        with self.assertRaises(ValueError):
            await run.command("manual", token, step={"action": "attack"})
        with self.assertRaises(ValueError):
            await self.manager.start(None)
        passed = await run.command("battle_action", token, step={"action": "end_turn"})
        self.assertEqual(passed["battle"]["phase"], "opponent")
        self.assertEqual(passed["last_action"]["evidence"], "turn_changed")
        with self.assertRaisesRegex(ValueError, "pause_id"):
            await run.command("battle_action", token, step={"action": "end_turn"})
        with self.assertRaisesRegex(ValueError, "当前阶段"):
            await run.command("battle_action", passed["pause_id"], step={"action": "end_turn"})
        ready = await run.command("battle_state", wait_seconds=5)
        self.assertEqual(ready["battle"]["phase"], "player")
        self.assertNotEqual(passed["pause_id"], ready["pause_id"])
        with self.assertRaisesRegex(ValueError, "pause_id"):
            await run.command("battle_action", passed["pause_id"], step={"action": "end_turn"})
        result = await run.command("battle_action", ready["pause_id"],
                                   step={"action": "attack", "index": 1, "target": "enemy_leader"})
        self.assertEqual(result["battle"], {"phase": "ended", "outcome": "victory"})
        await self.wait_for(run, "succeeded")
        self.assertEqual(run.state["completed_step"], 2)
        self.assertNotIn("pause_id", run.state)
        self.assertTrue(run.verify("manual", "battle_board", .5)["changed"])

    async def test_battle_dispatch_failure_is_terminal(self):
        self.mode = "battle_failure"
        self.manager.access = Access(serial="offline", allow_battle=True, allow_input=True)
        run = self.manager.get((await self.manager.start(None, battle=True))["run_id"])
        token = await self.wait_for(run, "paused")
        with self.assertRaisesRegex(RuntimeError, "结束回合失败"):
            await run.command("battle_action", token, step={"action": "end_turn"})
        await self.wait_for(run, "failed")
        assert run.failure
        self.assertEqual(run.failure["action"], {"action": "end_turn"})
        self.assertEqual(run.failure["phase"], "battle_action")
        self.assertEqual(run.state["completed_step"], 0)
        self.assertIn("before", run.failure["images"])
