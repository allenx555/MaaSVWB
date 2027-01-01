"""Real Maa scaling, simulated Android display and Windows client. No system input."""
from __future__ import annotations

import ctypes
from argparse import Namespace
from contextlib import closing
import json
import os
from io import BytesIO
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, PropertyMock, patch

from maa.toolkit import Toolkit
import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "agent"), str(ROOT / "tools")]

from pipeline_nodes import BATTLE_PLAYER_TURN
from routine.device import Blocked, DeviceLease
from runtime import game_display, windows_hd as hd, windows_launcher, windows_ready, windows_resolution as sizing
from runtime.session import create_tasker
import inspect_puzzle_catalog
import run_android


class DisplayMappingTests(unittest.TestCase):
    def setUp(self):
        self.size = (1280, 720)
        self.logical = 1
        self.inputs = []
        self.png = b""
        self.enterContext(patch.object(game_display, "_adb", side_effect=self.adb))
        self.assertTrue(Toolkit.init_option(self.enterContext(tempfile.TemporaryDirectory()), {"logging": False}))

    def adb(self, device, *args):
        if args == ("shell", "dumpsys", "activity", "activities"):
            return b"Display #0 (activities\nDisplay #1 (activities\ntopResumedActivity=ActivityRecord{u0 com.netease.yzs/Main}"
        if args == ("shell", "dumpsys", "display"):
            return (f'mOverrideDisplayInfo=DisplayInfo{{displayId {self.logical}, uniqueId "local:88", '
                    f'real {self.size[0]} x {self.size[1]}}}').encode()
        if args == ("exec-out", "screencap", "-d", "88", "-p"):
            return self.png
        self.inputs.append(args)
        return b""

    def set_frame(self, image):
        data = BytesIO()
        image.save(data, format="PNG")
        self.png = data.getvalue()

    def test_maa_scales_ocr_tap_and_swipe_once(self):
        controller = game_display.connect_daily_controller(Mock(address="offline"))
        has_ocr = (ROOT / "assets/resource/model/ocr/det.onnx").is_file()
        tasker = create_tasker(ROOT, controller, extra_actions={}) if has_ocr else None
        with Image.open(ROOT / "tests/fixtures/screens/fight3.png") as original:
            # Retain only the real turn ROI on a synthetic, unpadded display.
            scene = Image.new("RGB", original.size, "gray")
            scene.paste(original.crop((1080, 210, 1270, 420)), (1080, 210))
            for w, h in sizing.SUPPORTED:
                with self.subTest(size=(w, h)):
                    self.size = w, h
                    self.set_frame(scene.resize(self.size))
                    self.inputs.clear()
                    capture = controller.post_screencap().wait()
                    self.assertEqual(capture.get().shape[:2], (720, 1280))
                    self.assertEqual(controller.resolution, self.size)
                    if tasker:
                        job = tasker.post_task(BATTLE_PLAYER_TURN, {BATTLE_PLAYER_TURN: {"timeout": 500}})
                        self.assertTrue(job.wait().succeeded)
                    left, right = str(w // 4), str(3 * w // 4)
                    self.assertTrue(controller.post_click(960, 360).wait().succeeded)
                    self.assertTrue(controller.post_swipe(320, 540, 960, 180, 120).wait().succeeded)
                    self.assertEqual(self.inputs, [
                        ("shell", "input", "-d", "1", "tap", right, str(h // 2)),
                        ("shell", "input", "-d", "1", "swipe", left, str(3 * h // 4), right, str(h // 4), "120"),
                    ])

    def test_capture_timings_are_opt_in_and_exclude_device_and_pixels(self):
        self.set_frame(Image.new("RGB", self.size, "gray"))
        for enabled in ("0", "1"):
            with patch.dict(os.environ, MAASVWB_CAPTURE_TIMING=enabled), patch.object(game_display, "emit_event") as emit:
                controller = game_display.DisplayController(Mock(address="offline"))
                controller.screencap()
                if enabled == "1":
                    self.assertEqual(emit.call_args.args[0], "capture_timing")
                    self.assertEqual(set(emit.call_args.kwargs), {"locate_ms", "capture_ms", "decode_ms"})
                    self.assertTrue(all(ms >= 0 for ms in emit.call_args.kwargs.values()))
                else:
                    emit.assert_not_called()
        self.assertEqual(self.inputs, [])

    def test_display_changed_after_capture_rejects_input(self):
        self.set_frame(Image.new("RGB", self.size, "gray"))
        controller = game_display.connect_daily_controller(Mock(address="offline"))
        self.assertTrue(controller.post_screencap().wait().succeeded)
        for self.logical, self.size in ((18, (1280, 720)), (1, (1600, 900))):
            with self.subTest(logical=self.logical, size=self.size):
                self.assertFalse(controller.post_click(640, 360).wait().succeeded)
        self.assertFalse(self.inputs)

    def test_standalone_probes_use_the_game_display(self):
        self.set_frame(Image.new("RGB", self.size, "gray"))
        for task in ("dungeon", "tracker", "tutorial", "puzzle"):
            args = Namespace(task=task, platform="android", execute=False)
            stop = threading.Event()
            device = Mock(address="offline")
            with (self.subTest(task=task), patch.object(game_display, "connect_controller") as default,
                  patch("run_android.save_screenshot", return_value=self.size) as save):
                self.assertEqual(run_android.run_device(args, device, None, stop, None), 0)
                default.assert_not_called()
                controller = save.call_args.args[0]
                self.assertEqual(controller.display, (1, "88"))
                self.assertTrue(controller.post_screencap().wait().succeeded)
                stop.set()
                self.assertFalse(controller.post_click(640, 360).wait().succeeded)
        self.assertFalse(self.inputs)

    def test_catalog_inspection_checks_the_game_display_before_initial_click(self):
        self.set_frame(Image.new("RGB", self.size, "gray"))
        args = Namespace(click=["320,240"], reset_to_top=False, scroll_pages=0, scroll_distance=240,
                         find_click=[], tutorial_titles=False, screenshot=None)
        with (patch.object(game_display, "connect_controller") as default,
              patch.object(inspect_puzzle_catalog, "create_tasker") as tasker,
              patch.object(inspect_puzzle_catalog.DumpPuzzleText, "_recognize", return_value={}),
              patch("inspect_puzzle_catalog.time.sleep"), patch("builtins.print")):
            self.assertEqual(inspect_puzzle_catalog.inspect_catalog(args, Mock(address="offline")), 0)
            default.assert_not_called()
            _, controller, action = tasker.call_args.args
            context = Mock()
            context.tasker.controller = controller
            self.assertTrue(action.run(context, Mock()))
        self.assertEqual(self.inputs, [("shell", "input", "-d", "1", "tap", "320", "240")])

    def test_android_rejects_padded_and_non_widescreen_input_but_keeps_probe(self):
        controller = game_display.connect_daily_controller(Mock(address="offline"))
        for self.size in ((1600, 1000), (1280, 720)):
            image = Image.new("RGB", self.size, "gray")
            if self.size == (1280, 720):
                image.paste("black", (0, 0, 1280, 48))
                image.paste("black", (0, 672, 1280, 720))
            self.set_frame(image)
            with self.subTest(size=self.size):
                self.assertEqual(run_android.save_screenshot(controller, save=False)[1], 720)
                with self.assertRaises(Blocked):
                    run_android.save_screenshot(controller, save=False, for_input=True)
                self.assertFalse(controller.post_swipe(320, 540, 960, 180, 120).wait().succeeded)
        self.assertFalse(self.inputs)


class WindowGeometryTests(unittest.TestCase):
    def setUp(self):
        self.window = hd.GameWindow(123, 456)
        self.user = Mock()
        self.client = (2560, 1440)
        self.origin = (-1920, -100)
        self.border = (16, 40)
        self.user.GetDpiForWindow.return_value = 96
        self.user.GetWindowLongW.return_value = 0x00C40000
        self.user.IsZoomed.return_value = False
        self.user.FindWindowExW.return_value = None
        self.user.GetClientRect.side_effect = lambda hwnd, out: self.rect(out, (0, 0), self.client)
        self.user.GetWindowRect.side_effect = lambda hwnd, out: self.rect(out, self.origin,
            (self.client[0] + self.border[0], self.client[1] + self.border[1]))
        self.user.ClientToScreen.side_effect = self.to_screen
        self.user.SetWindowPos.side_effect = self.resize
        self.enterContext(patch.object(sys, "platform", "win32"))
        self.enterContext(patch.object(ctypes, "WinDLL", return_value=self.user, create=True))
        self.enterContext(patch.object(ctypes, "windll", Mock(user32=self.user), create=True))
        self.enterContext(patch.object(hd, "choose_window", return_value=self.window))
        self.enterContext(patch.object(hd, "input_allowed", return_value=True))
        self.enterContext(patch.object(hd, "_owner", return_value=self.window.pid))
        self.user.IsIconic.return_value = False
        self.enterContext(patch.object(sizing.time, "sleep"))
        self.stopped = Mock(return_value=False)

    @staticmethod
    def rect(out, origin, size):
        rect = out._obj
        rect.left, rect.top = origin
        rect.right, rect.bottom = rect.left + size[0], rect.top + size[1]
        return True

    def to_screen(self, hwnd, out):
        out._obj.x += self.origin[0]
        out._obj.y += self.origin[1]
        return True

    def resize(self, hwnd, after, x, y, w, h, flags):
        self.assertEqual(hwnd.value, self.window.hwnd)
        self.assertTrue(flags & 0x0002)  # SWP_NOMOVE
        self.client = (w - self.border[0], h - self.border[1])
        return True

    def test_client_size_and_restore_after_moving_between_monitors(self):
        image = np.full((720, 1280, 3), 120, dtype=np.uint8)
        for dpi in (96, 120, 144, 192):
            for size in sizing.SUPPORTED:
                with self.subTest(dpi=dpi, size=size):
                    self.client = (1600, 900)
                    self.user.GetDpiForWindow.return_value = dpi
                    self.border = dpi // 6, dpi * 5 // 12
                    actual, original = sizing.apply_resolution(self.window, size, self.stopped)
                    self.assertEqual((actual, original), (size, (1600, 900)))
                    self.assertEqual(self.client, size)
                    controller = Mock(resolution=size, cached_image=image)
                    self.assertEqual(sizing.verify_input_area(self.window, controller, self.stopped), size)
                    self.assertEqual(windows_launcher.screen_point(self.window, image, (960, 360)),
                                     (self.origin[0] + 3 * size[0] // 4, self.origin[1] + size[1] // 2))
                    self.origin = (200, 300)
                    self.user.GetDpiForWindow.return_value = 144
                    self.border = (24, 60)
                    sizing.restore_resolution(self.window, original, size, self.stopped)
                    self.assertEqual(self.client, (1600, 900))
                    controller.resolution = self.client
                    self.assertEqual(sizing.verify_input_area(self.window, controller, self.stopped), self.client)
                    self.origin = (-1920, -100)
        with self.assertRaises(Blocked):
            sizing.apply_resolution(self.window, (3840, 2160), self.stopped)

    def test_interrupted_restore_rejects_a_reused_window_and_is_idempotent(self):
        record = dict(window=self.window.address, started=42, client=[1600, 900])
        with patch.object(sizing, "_process_start", side_effect=[43, 42, 42]):
            with self.assertRaisesRegex(Blocked, "窗口实例"):
                sizing.recover_resolution(self.window, record, (2560, 1440))
            self.user.SetWindowPos.assert_not_called()
            sizing.recover_resolution(self.window, record, (2560, 1440))
            sizing.recover_resolution(self.window, record, (2560, 1440))
            self.user.SetWindowPos.assert_called_once()

    def test_supported_hd_client_is_never_resized_even_with_a_different_fallback(self):
        self.user.GetDpiForWindow.return_value = 144
        self.border = (22, 56)
        self.assertEqual(sizing.SUPPORTED, ((1280, 720), (1920, 1080), (2560, 1440)))
        for current in sizing.SUPPORTED:
            for fallback in sizing.SUPPORTED:
                with self.subTest(current=current, fallback=fallback):
                    self.client = current
                    self.assertEqual(sizing.apply_resolution(self.window, fallback, self.stopped), (current, None))
                    self.assertEqual(self.client, current)
        self.user.SetWindowPos.assert_not_called()

    def test_minimized_or_changing_window_never_resized(self):
        self.client = (1600, 900)
        self.user.IsIconic.return_value = True
        with self.assertRaises(Blocked):
            sizing.apply_resolution(self.window, (1920, 1080), self.stopped)
        self.user.IsIconic.return_value = False
        self.user.GetDpiForWindow.side_effect = [96, 120]
        with self.assertRaises(Blocked):
            sizing.apply_resolution(self.window, (1920, 1080), self.stopped)
        self.user.SetWindowPos.assert_not_called()

    def test_resize_during_task_revokes_input_and_preserves_new_size(self):
        self.client = (1920, 1080)
        lease = DeviceLease(self.window.address)
        stopped = threading.Event()
        task = Mock()
        type(task).done = PropertyMock(side_effect=[False, True])
        plan = run_android.Plan("queue", ("scan_missions",))
        with (tempfile.TemporaryDirectory() as root,
              closing(run_android.Journal(Path(root), plan, self.window.address)) as journal,
              patch.object(run_android, "request_task_stop", return_value=True) as stop,
              patch("routine.runner.emit_event") as emit):
            run = run_android.RoutineRunner(plan, journal, stopped.is_set)
            with self.assertRaisesRegex(Blocked, "尺寸已变化") as blocked:
                run_android.wait_task_interruptibly(Mock(), task, 0, stopped, self.window, lease, (1600, 900))
            stop.assert_called_once()
            self.assertTrue(lease.revoked)
            self.assertFalse(stopped.is_set())
            run.state, run.reason = "blocked", str(blocked.exception)
            stopped.set()  # A late user stop cannot reclassify the protection.
            self.assertEqual(run.finish(False), 3)
            self.assertEqual(run.finish(False, cancelled=True), 3)
            final, = [call.kwargs for call in emit.call_args_list if call.args[0] == "run_finished"]
            saved = json.loads((Path(root) / "results" / f"{journal.run_id}.json").read_text(encoding="utf-8"))
            for record in (final, saved):
                self.assertEqual((record["state"], record["reason"]), ("blocked", str(blocked.exception)))
        with self.assertRaises(Blocked):
            sizing.restore_resolution(self.window, (1600, 900), (2560, 1440), self.stopped)
        self.user.SetWindowPos.assert_not_called()

    def test_changed_client_is_not_owned_even_if_outer_size_matches(self):
        before = sizing._Geometry((1280, 720), (1296, 760), 96)
        self.client, self.border = (1592, 880), (24, 60)
        self.user.GetDpiForWindow.return_value = 144
        with self.assertRaises(Blocked):
            sizing._rollback(self.user, self.window, before, (1600, 900))
        self.user.SetWindowPos.assert_not_called()

    def test_stale_or_padded_game_frame_cannot_drive_startup(self):
        controller = Mock(resolution=(1600, 900))
        image = np.full((720, 1280, 3), 120, dtype=np.uint8)
        image[:360] = 200
        # Exercise the actual final check after the OCR result, without a real window.
        with (patch.object(windows_ready, "scene_reader"),
              patch.object(windows_ready, "wait_for_daily", side_effect=lambda read, click, *args: click((640, 640)))):
            for padding in (False, True):
                self.client = (1600, 900) if padding else (1280, 720)
                if padding:
                    image[:, :80] = image[:, -80:] = 0
                controller.cached_image = image
                with self.subTest(padding=padding), self.assertRaises(Blocked):
                        windows_ready.prepare_game(ROOT, self.window, controller, self.stopped, Mock(), False, mouse=Mock())
        controller.post_click.assert_not_called()

    def test_empty_launcher_client_has_no_screen_point(self):
        self.client = (0, 0)
        with self.assertRaises(Blocked):
            windows_launcher.screen_point(self.window, np.empty((720, 1280, 3)), (960, 360))
        self.user.ClientToScreen.assert_not_called()
