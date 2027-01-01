"""Exercise both PC clients and their nested input guard without touching the desktop."""
from __future__ import annotations

import ctypes
import multiprocessing
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, PropertyMock, patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import run_android as runner  # noqa: E402
from routine import Platform  # noqa: E402
from routine.device import Blocked, DeviceLease, InputBlocked, NotSubmitted, current_platform, uses_pc_mouse  # noqa: E402
from runtime import windows_foreground as fg, windows_hd as hd, windows_ready as ready  # noqa: E402
from runtime.backend import MaaBackend  # noqa: E402
from runtime.paths import load_layout  # noqa: E402


def _mock_pc_run(platform, root, execute, *, probe=False):
    window = hd.GameWindow(21, 22) if platform == "windows" else hd.GameWindow(11, 12, Platform(platform))
    argv = ["runner", "--platform", platform] + ([] if probe else ["--execute"])
    with (patch.object(sys, "argv", argv), patch.object(runner, "configure_utf8_stdio"),
          patch.object(runner.Toolkit, "init_option"), patch.object(runner.windows_launcher, "prepare_dpi"),
          patch.object(runner, "data_directory", return_value=root),
          patch.object(runner, "choose_window", return_value=window),
          patch.object(runner, "run_device", side_effect=execute)):
        return runner.main()


def _hold_callback(platform, root, entered, release):
    def admit(*args, lease):
        def callback():
            with lease.borrow():
                entered.set()
                release.wait(20)
        threading.Thread(target=callback).start()
        assert entered.wait(5)
        return 0  # device_lock must drain the callback before releasing the mouse.
    _mock_pc_run(platform, root, admit)


@unittest.skipUnless(sys.platform == "win32", "Windows session mutex")
class ForegroundProcessTests(unittest.TestCase):
    def test_other_client_is_blocked_until_callback_exit_or_process_death(self):
        for owner, other in (("windows", "steam"), ("steam", "windows"), ("epic", "steam")):
            with self.subTest(owner=owner), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                entered, release = multiprocessing.Event(), multiprocessing.Event()
                child = multiprocessing.Process(target=_hold_callback, args=(owner, root / "a", entered, release))
                child.start()
                execute = Mock(return_value=0)
                try:
                    self.assertTrue(entered.wait(10))
                    with self.assertRaisesRegex(Blocked, "前台鼠标"):
                        _mock_pc_run(other, root / "b", execute)
                    execute.assert_not_called()
                    self.assertEqual(_mock_pc_run(other, root / "b", execute, probe=True), 0)
                    if owner == "steam":
                        child.terminate()
                    else:
                        release.set()
                    child.join(5)
                    self.assertFalse(child.is_alive())
                    self.assertEqual(child.exitcode == 0, owner != "steam")
                    self.assertEqual(_mock_pc_run(other, root / "b", execute), 0)
                finally:
                    if child.is_alive():
                        child.terminate()
                        child.join(5)


class WindowsForegroundTests(unittest.TestCase):
    def setUp(self):
        self.game = hd.GameWindow(123, 456)
        self.lease = DeviceLease(self.game.address)
        self.user = self.enterContext(patch.object(ctypes, "windll", create=True)).user32
        self.user.GetForegroundWindow.return_value = 789
        self.user.IsIconic.return_value = False
        self.user.GetWindowLongW.return_value = 0
        self.user.SetForegroundWindow.side_effect = self.activate
        self.enterContext(patch.object(hd, "_owner", return_value=self.game.pid))
        self.choose = self.enterContext(patch.object(hd, "choose_window", return_value=self.game))
        self.allowed = self.enterContext(patch.object(hd, "input_allowed", return_value=True))
        self.login = self.enterContext(patch.object(hd, "login_window", return_value=None))
        self.enterContext(patch.object(fg, "focus_window"))
        self.enterContext(patch.object(fg, "pause", side_effect=lambda _, stopped: fg.check_stop(stopped)))
        self.enterContext(patch.object(fg.windows_hdr, "require_sdr"))
        self.enterContext(patch.object(fg, "check_client_size"))
        self.visible = self.enterContext(patch.object(fg, "unobstructed", return_value=True))
        frame = np.full((720, 1280, 3), 60, dtype=np.uint8)
        frame[360:] = 180
        self.controller = Mock(cached_image=frame, resolution=(1920, 1080))
        self.capture = self.controller.post_screencap.return_value.wait.return_value
        self.capture.get.return_value = frame.copy()
        self.mouse = fg.GameMouse(self.game, self.controller, lambda: self.lease.revoked)
        self.lease.pointer_guard = self.mouse.check
        context = Mock()
        context.tasker.controller = self.controller
        context.tasker.stopping = False
        self.backend = MaaBackend(context, load_layout(Path(__file__).resolve().parents[1]))

    def activate(self, hwnd):
        self.assertEqual(hwnd.value, self.game.hwnd)
        self.user.GetForegroundWindow.return_value = hwnd.value

    def bind_steam(self, store_check):
        self.game = hd.GameWindow(self.game.hwnd, self.game.pid, platform=Platform.STEAM)
        self.choose.return_value = self.game
        self.lease.check_store = store_check
        return ready.bind_mouse(self.game, self.controller, self.lease, lambda: False)

    def test_tutorial_checks_store_before_restore_but_read_only_tasks_do_not(self):
        for platform in (Platform.STEAM, Platform.EPIC):
            guard = "run_android.require_epic_game" if platform == Platform.EPIC else "run_android.SteamSession.check"
            game = hd.GameWindow(self.game.hwnd, self.game.pid, platform=platform)
            with (self.subTest(platform=platform), patch.object(runner, "restore_game") as restore,
                  patch.object(hd, "integrity_level", return_value=8192),
                  patch.object(runner, "connect_windows", side_effect=Blocked("capture")) as connect,
                  patch(guard, side_effect=Blocked("store")) as check):
                for task, execute in (("tracker", True), ("tutorial", False), ("tutorial", True)):
                    args = Mock(task=task, execute=execute, platform=platform)
                    expected = "store" if execute and task == "tutorial" else "capture"
                    with self.subTest(task=task, execute=execute), self.assertRaisesRegex(Blocked, expected):
                        runner.run_device(args, game, None, threading.Event(), None, lease=DeviceLease(game.address))
                if platform == Platform.EPIC:
                    check.assert_called_once_with(game.pid)
                else:
                    check.assert_called_once_with()
                restore.assert_not_called()
                self.assertEqual(connect.call_count, 2)

    def test_runner_lends_exact_client_to_worker_callbacks_and_restores_nested_lease(self):
        self.user.GetForegroundWindow.return_value = self.game.hwnd

        def inspect(action):
            with action.device(Mock()):
                client = self.backend.menu_reader.platform
                with DeviceLease("android-test").borrow():
                    self.assertIs(self.backend.menu_reader.platform, Platform.ANDROID)
                    self.assertFalse(uses_pc_mouse())
                self.assertIs(current_platform(), client)
                return client, uses_pc_mouse()

        with (ThreadPoolExecutor(max_workers=1) as worker, patch.object(runner, "restore_game"),
              patch.object(runner, "connect_windows", return_value=self.controller),
              patch.object(runner, "input_allowed", return_value=True),
              patch.object(runner, "save_screenshot", return_value=(1280, 720)),
              patch.object(runner.SteamSession, "check"),
              patch.object(runner, "require_epic_game"),
              patch.object(runner, "create_tasker", side_effect=Blocked("offline")) as register):
            for platform in (Platform.WINDOWS, Platform.STEAM, Platform.EPIC):
                game = hd.GameWindow(self.game.hwnd, self.game.pid, platform)
                self.choose.return_value = game
                for task in ("puzzle", "tracker"):
                    args = Mock(task=task, execute=True, platform=game.platform, stop_file=None)
                    with self.subTest(client=game.platform, task=task), self.assertRaisesRegex(Blocked, "offline"):
                        runner.run_device(args, game, None, threading.Event(), None, lease=DeviceLease(game.address))
                    actions = register.call_args.kwargs["extra_actions"]
                    names = ("ExecuteDeckTracker",) if task == "tracker" else (
                        "ExecuteSolution", "ExecuteRoutine", "ExecuteDungeon")
                    for name in names:
                        self.assertEqual(worker.submit(inspect, actions[name]).result(), (game.platform, task != "tracker"))
                    self.assertIs(worker.submit(current_platform).result(), Platform.ANDROID)

    def test_steam_rechecks_session_and_drag_target_after_poll_restores_game(self):
        store_check = Mock()
        mouse = self.bind_steam(store_check)
        self.user.IsIconic.return_value = True
        self.user.ShowWindowAsync.side_effect = lambda *_: setattr(self.user.IsIconic, "return_value", False)
        mouse.check()
        self.choose.assert_called_with(self.game.hwnd, self.game.pid, platform=Platform.STEAM)
        self.user.ShowWindowAsync.assert_called_once()
        self.user.SetForegroundWindow.assert_called_once()
        store_check.assert_called()
        store_check.reset_mock()
        self.capture.get.return_value[80:120, 380:420] = 255
        with self.lease.borrow(), self.assertRaisesRegex(InputBlocked, "目标已变化"):
            self.backend.swipe(100, 100, 400, 100, 200)
        store_check.assert_called()
        self.controller.post_swipe.assert_not_called()

    def test_steam_focus_loss_recovers_once_but_never_reactivates_a_changed_session(self):
        store_check = Mock()
        self.bind_steam(store_check)
        with self.lease.borrow():
            self.assertTrue(self.backend.tap(100, 200))
            self.user.GetForegroundWindow.return_value = 789
            store_check.side_effect = Blocked("Steam 进程已变化")
            with self.assertRaisesRegex(InputBlocked, "进程"):
                self.backend.tap(300, 200)
        self.user.SetForegroundWindow.assert_called_once()
        self.controller.post_screencap.assert_called_once()
        self.controller.post_click.assert_called_once_with(100, 200)

    def test_hd_hovers_but_nested_android_lease_taps_and_restores_mouse_on_exit(self):
        self.user.GetForegroundWindow.return_value = self.game.hwnd
        layout = self.backend.layout
        point = layout.indexed_point("ally_followers", 2, 2)
        android = DeviceLease("127.0.0.1:16384")
        with self.lease.borrow():
            self.assertTrue(self.backend.open_card_details(*point))
            self.controller.post_touch_move.assert_called_once_with(730, 405)
            self.controller.post_click.assert_not_called()
            with self.assertRaises(InterruptedError), android.borrow():
                self.assertTrue(self.backend.open_card_details(*point))
                self.controller.post_click.assert_called_once_with(*point)
                self.assertTrue(self.backend.dismiss_card_details())
                self.controller.post_click.assert_called_with(*layout.fixed_point("play_area"))
                raise InterruptedError
            self.assertTrue(self.backend.dismiss_card_details())
            self.controller.post_touch_move.assert_called_with(*layout.fixed_point("puzzle_prompt_blank"))
        self.assertEqual(self.controller.post_touch_move.call_count, 2)
        self.assertEqual(self.controller.post_click.call_count, 2)

    def test_blocked_hd_hover_never_falls_back_to_click(self):
        self.user.GetForegroundWindow.return_value = self.game.hwnd
        self.visible.return_value = False
        with self.lease.borrow(), self.assertRaises(InputBlocked):
            self.backend.open_card_details(730, 465)
        self.controller.post_click.assert_not_called()
        self.controller.post_touch_move.assert_not_called()

    def test_occlusion_diagnosis_keeps_unknown_process_names_private(self):
        self.user.GetForegroundWindow.return_value = self.game.hwnd
        self.visible.return_value = False
        for name, expected in (("GameOverlayUI.exe", "Steam 叠加层"), ("private-user.exe", "悬浮窗")):
            with (patch.object(fg, "window_at", return_value=12345),
                  patch.object(hd, "process_path", return_value=f"C:/private/{name}"),
                  self.assertRaisesRegex(Blocked, expected) as error):
                self.mouse.check((700, 450))
            self.assertNotIn("private", str(error.exception))
        self.controller.post_click.assert_not_called()

    def test_prepared_pc_input_cannot_run_as_touch_without_mouse_guard(self):
        args = Mock(execute=True, platform="windows", task="daily", stop_file=None)
        self.lease.pointer_guard = None
        with patch.object(ready, "check_no_login"), self.assertRaisesRegex(Blocked, "前台鼠标"):
            runner.run_device(args, self.game, None, threading.Event(), None,
                              lease=self.lease, prepared=Mock(controller=self.controller))
        self.controller.post_click.assert_not_called()

    def test_poll_restores_before_minimized_check_and_action_revalidates_once(self):
        def restore(hwnd, command):
            self.assertEqual((hwnd.value, command), (self.game.hwnd, 9))
            self.user.IsIconic.return_value = False

        self.user.IsIconic.return_value = True
        self.user.ShowWindowAsync.side_effect = restore
        task = Mock()
        type(task).done = PropertyMock(side_effect=[False, True])
        with patch.object(runner, "check_client_size"):
            self.assertTrue(runner.wait_task_interruptibly(Mock(), task, 0, window=self.game,
                                                          lease=self.lease, input_size=self.controller.resolution))
        self.controller.post_screencap.assert_not_called()
        self.user.ShowWindowAsync.assert_called_once()
        with self.lease.borrow():
            self.assertTrue(self.backend.tap(100, 200))
            self.assertTrue(self.backend.swipe(40, 40, 120, 40, 100))
        self.controller.post_screencap.assert_called_once()
        self.controller.post_click.assert_called_once_with(100, 200)
        self.controller.post_swipe.assert_called_once_with(40, 40, 120, 40, 100)
        self.user.SetForegroundWindow.assert_called_once()

    def test_rejected_activation_temporarily_raises_the_game_and_retries(self):
        def retry(hwnd):
            if self.user.SetForegroundWindow.call_count == 2:
                self.activate(hwnd)

        self.user.SetForegroundWindow.side_effect = retry
        with self.lease.borrow():
            self.assertTrue(self.backend.tap(100, 200))
        changes = self.user.SetWindowPos.call_args_list
        self.assertEqual([c.args[1].value for c in changes if c.args[1]],
                         [ctypes.c_void_p(-1).value, ctypes.c_void_p(-2).value])
        self.assertTrue(all(c.args[0].value == self.game.hwnd for c in changes))
        self.controller.post_click.assert_called_once()

    def test_poll_and_nested_input_share_one_recovery(self):
        activating, tapping = threading.Event(), threading.Event()

        def activate(hwnd):
            activating.set()
            self.assertTrue(tapping.wait(2))
            self.activate(hwnd)

        def tap():
            with self.lease.borrow():
                tapping.set()
                return self.backend.tap(100, 200)

        self.user.SetForegroundWindow.side_effect = activate
        with ThreadPoolExecutor(max_workers=2) as pool:
            poll = pool.submit(self.mouse.check)
            self.assertTrue(activating.wait(2))
            action = pool.submit(tap)
            poll.result(timeout=3)
            self.assertTrue(action.result(timeout=3))
        self.user.SetForegroundWindow.assert_called_once()
        self.controller.post_screencap.assert_called_once()
        self.controller.post_click.assert_called_once_with(100, 200)

    def test_obstruction_requires_new_frame_and_final_hit_test(self):
        self.user.GetForegroundWindow.return_value = self.game.hwnd
        self.visible.side_effect = [False, True, False]
        with self.lease.borrow(), self.assertRaisesRegex(InputBlocked, "遮挡"):
            self.backend.tap(640, 360)
        self.controller.post_screencap.assert_called_once()
        self.controller.post_click.assert_not_called()

    def test_interrupted_raise_is_undone_and_existing_pin_is_preserved(self):
        hwnd = ctypes.c_void_p(self.game.hwnd)
        self.user.SetWindowPos.side_effect = [KeyboardInterrupt, True]
        with self.assertRaises(KeyboardInterrupt):
            fg._raise_window(hwnd)
        self.assertEqual(self.user.SetWindowPos.call_args.args[1].value, ctypes.c_void_p(-2).value)
        self.user.SetWindowPos.reset_mock(side_effect=True)
        self.user.GetWindowLongW.return_value = 0x0008
        fg._raise_window(hwnd)
        self.user.SetWindowPos.assert_called_once()
        self.assertIsNone(self.user.SetWindowPos.call_args.args[1])

    def test_changed_drag_endpoint_is_blocked_even_when_page_is_unchanged(self):
        self.capture.get.return_value[80:120, 380:420] = 255
        with self.lease.borrow(), self.assertRaisesRegex(InputBlocked, "画面"):
            self.backend.swipe(100, 100, 400, 100, 200)
        self.controller.post_swipe.assert_not_called()

    def test_failed_capture_or_changed_page_never_reuses_an_old_click(self):
        for issue in ("capture", "page", "size"):
            with self.subTest(issue=issue), self.lease.borrow(), self.assertRaises(InputBlocked):
                self.capture.succeeded = issue != "capture"
                self.capture.get.return_value = (255 - self.controller.cached_image if issue == "page"
                                                 else self.controller.cached_image)
                if issue == "size":
                    self.controller.resolution = (1280, 720)
                self.backend.tap(640, 350)
        self.controller.post_click.assert_not_called()

    def test_no_activation_for_replaced_window_revoked_permission_or_login(self):
        for issue in ("window", "permission", "login"):
            with self.subTest(issue=issue), self.lease.borrow(), self.assertRaises(InputBlocked):
                self.choose.return_value = hd.GameWindow(123, 999) if issue == "window" else self.game
                self.allowed.return_value = issue != "permission"
                self.login.return_value = hd.GameWindow(222, 456) if issue == "login" else None
                self.backend.tap(640, 360)
        self.user.SetForegroundWindow.assert_not_called()
        self.user.SetWindowPos.assert_not_called()
        self.controller.post_click.assert_not_called()

    def test_stop_during_restore_prevents_new_input(self):
        self.user.IsIconic.return_value = True
        self.user.ShowWindowAsync.side_effect = lambda *_: self.lease.revoke()
        with self.lease.borrow(), self.assertRaises(NotSubmitted):
            self.backend.tap(640, 360)
        self.user.SetForegroundWindow.assert_not_called()
        self.controller.post_click.assert_not_called()

    def test_stop_during_recovery_at_submission_or_poll_stops_only_a_live_task(self):
        for phase in ("startup", "submission", "poll"):
            with self.subTest(phase=phase), tempfile.TemporaryDirectory() as folder:
                marker = Path(folder) / "stop"
                tasker = Mock()
                task = tasker.post_task.return_value
                type(task).done = PropertyMock(side_effect=[False, True])
                self.user.GetForegroundWindow.return_value = 789 if phase == "startup" else self.game.hwnd
                self.user.SetForegroundWindow.side_effect = lambda *_: marker.touch()

                def switch(*_args, **fields):
                    if (phase == "submission" and fields.get("state") == "starting") or phase == "poll":
                        self.user.GetForegroundWindow.return_value = 789
                    return task

                if phase == "poll":
                    tasker.post_task.side_effect = switch
                with (patch.object(sys, "argv", ["run", "--platform", "windows", "--execute", "--stop-file", str(marker)]),
                      patch.object(runner, "configure_utf8_stdio"), patch.object(runner.Toolkit, "init_option"),
                      patch.object(runner.windows_launcher, "prepare_dpi"),
                      patch.object(runner, "data_directory", return_value=Path(folder)),
                      patch.object(runner, "choose_window", return_value=self.game),
                      patch.object(runner, "connect_windows", return_value=self.controller),
                      patch.object(runner, "input_allowed", return_value=True),
                      patch.object(runner, "save_screenshot", return_value=(1280, 720)),
                      patch.object(runner, "verify_input_area", return_value=self.controller.resolution),
                      patch.object(runner, "create_tasker", return_value=tasker),
                      patch.object(runner, "emit_event", side_effect=switch if phase == "submission" else None),
                      patch.object(runner, "request_task_stop", return_value=True) as stop):
                    self.assertEqual(runner.main(), 130)
                self.assertEqual(tasker.post_task.call_count, int(phase == "poll"))
                self.assertEqual(stop.call_count, int(phase == "poll"))
        self.controller.post_click.assert_not_called()

    def test_read_only_capture_does_not_activate_but_nested_capture_does(self):
        self.backend.capture_frame()
        self.user.SetForegroundWindow.assert_not_called()
        with self.lease.borrow():
            self.backend.capture_frame()
        self.user.SetForegroundWindow.assert_called_once()

    def test_switch_after_second_title_frame_discards_stale_button(self):
        self.user.GetForegroundWindow.return_value = self.game.hwnd
        title = ready.Scene(ready.TITLE, (640, 640))
        home = ready.Scene(ready.READY, page="home")
        frames = iter([title, title, home, home])

        def read():
            frame = next(frames)
            if read_scene.call_count == 2:
                self.user.GetForegroundWindow.return_value = 789
            return frame

        read_scene = Mock(side_effect=read)
        with (patch.object(ready, "scene_reader", return_value=read_scene),
              patch.object(ready, "pause"), patch.object(ready, "verify_input_area")):
            self.assertFalse(ready.prepare_game(Path(), self.game, self.controller, lambda: False,
                                                Mock(), False, mouse=self.mouse))
        self.user.SetForegroundWindow.assert_called_once()
        self.controller.post_click.assert_not_called()
