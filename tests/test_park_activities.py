"""Sanitised plaza layouts and deterministic end-to-end daily queue replays."""
from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import sys
from unittest.mock import Mock, patch

import numpy as np
from maa.define import OCRResult

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_daily as daily
from test_daily import lobby, plaza, step, word
from daily.screen import Word
from daily.visual import visual_cues
from routine import Platform
from runtime import windows_ready
from runtime.navigation import Replay


def board(expect="leave_park_tasks", *, inside=True, done=(), missing=(), bingo=False, extra=()) -> dict:
    words = [word(114, 31, "任务"), word(101, 135, "乐园任务"), word(118, 201, "每周任务"),
             word(1000, 201, "每日任务"), word(151, 613, "本周获得点数"), word(178, 651, "100/100"),
             word(1048, 660, "持有"), word(1147, 660, "8"),
             word(809, 567, "剩余时间 3小时39分钟"), word(1123, 568, "剩余时间♀39分钟"),
             word(316, 640, "×3"), word(316, 671, "↓20"), word(454, 671, "40")]
    if bingo:
        words.append(word(432, 140, "宾果任务"))
    cards = [
        (201, 242, "visits", "进入乐园3天", "1/3", "20点", ""),
        (484, 242, "matches", "在乐园的随机对战或对战台进行5\n次对战(不可初期弃权)", "0/5", "40点", "对战入口 >"),
        (767, 242, "friends", "与好友或公会成员在对战台对战\n(不可初期弃权)", "0/1", "30点", "点数已到达上限"),
        (201, 411, "guild", "向好友或公会成员发送消息", "0/1", "10点", "消息"),
        (484, 411, "watch", "在乐园中观看对战", "0/1", "10点", "对战入口"),
        (767, 411, "oz", "在广场中与欧丝对战（不可弃\n权)", "0/1", "20点", "传送至欧丝"),
        (1081, 242, "entry", "进入乐园", "1/1", "宝箱钥匙1把", "完成"),
        (1081, 411, "table", "通过对战台进行对战（不可初期\n弃权)", "0/1", "宝箱钥匙1把", "对战入口"),
    ]
    for x, y, key, label, progress, reward, action in cards:
        if key in missing:
            continue
        if key in done:
            progress, action = "1/1", "√完成"
        words.append(word(x-80, y, "进度" + progress))
        words.extend(word(x, y+25+i*21, line) for i, line in enumerate(label.splitlines()))
        words.append(word(x+94, y+90, reward, 0.86 if key in done else 1))
        if action and (inside or key in done or key == "entry"):
            words.append(word(x+72, y+124, action, 0.79 if key in done else 1))
    return step("home", expect, words + list(extra), lit=False)


def finish():
    return [lobby("home"), step("home")]


def page(expect, *rows, cues=(), lit=False):
    return dict(step("home", expect, [word(*row) for row in rows], lit=lit), cues=cues)


def chat(expect, state="select", *, name="测试公会", extra=()) -> dict:
    rows = [(115, 32, "消息"), (335, 666, "管理好友")]
    cues = []
    if state != "none":
        rows += [(151, 94, "公会"), (256, 93, "测试公会(30)")]
    if state == "select":
        rows += [(867, 408, "未选择消息")]
    else:
        rows += [(535, 102, name), (682, 651, "请输入文字"), (1120, 650, "发送")]
        cues = ["guild_selected", "picker_closed"] if state == "guild" else ["guild_selected", "picker_open"]
        if state == "picker":
            cues += ["greeting"]
    return page(expect, *rows, *extra, cues=cues)


def channel():
    return [dict(board("open_park_messages"), point=[273, 535]), chat("guild_channel"),
            chat("guild_picker", "guild"), dict(chat("guild_greeting", "picker"), point=[558, 409])]


def area(expect, *, empty=False, menu=False):
    rows = [(135, 32, "对战入口"), (98, 109, "快速游戏"), (83, 175, "对战区域"), (83, 240, "回放")]
    if menu:
        rows += [(889, 48, "乐园任务"), (270, 105, "阶位对战"), (830, 105, "连胜对战"),
                 (646, 296, "对战"), (1000, 255, "招募对战")]
    else:
        rows += [(275, 94, "对战区域"), (311, 148, "当前所选类别"), (1123, 149, "筛选类别")]
        rows += [(623, 394, "暂无可观战场次")] if empty else [(1100, 365, "观战"), (1100, 247, "观战")]
    return page(expect, *rows)


def room(expect, *, leave=False, ready=True) -> dict:
    rows = [(147, 50, "私人对战", 0.94), (727, 52, "公开观战"), (1062, 54, "观战人数"),
            (445, 115, "正在对战"), (835, 115, "正在对战"), (640, 513, "准备观战" if ready else "开始对战")]
    if leave:
        rows += [(638, 171, "退出房间"), (633, 346, "确定要退出房间吗？"), (510, 533, "取消"), (766, 533, "退出")]
    return page(expect, *rows)


def watch():
    return [dict(board("open_spectators"), point=[556, 535]), area("spectate_list", menu=True),
            dict(area("watch_public"), point=[1100, 247]), room("prepare_spectator"),
            page("spectator_menu", (1163, 300, "访客"), (1163, 335, "回合"), (1160, 204, "能量点1/3"),
                 (1160, 433, "能量点1/3")),
            page("exit_spectator", (638, 83, "对战菜单"), (639, 146, "结束观战"), (638, 274, "返回对战")),
            page("confirm_spectator_end", (637, 171, "结束观战"), (634, 346, "确定结束观战吗？"),
                 (510, 533, "取消"), (765, 533, "结束")),
            room("spectator_leave"), room("close_spectator_room", leave=True), plaza("park_tasks")]


class PcParkTests(daily.DailyReplayCase):
    def readers(self):
        for platform in (Platform.WINDOWS, Platform.STEAM):
            yield daily.Reader(daily.ROOT / "assets/resource/layouts/daily.json", platform=platform)

    @staticmethod
    def words(source: dict) -> list[Word]:
        return [Word.from_ocr(*w) for w in source["ocr"]]

    def run_park(self, reader: daily.Reader, frames: list[dict], *, code=0):
        tasks = ["park_key", "park_guild_emote", "park_spectate"]
        plan = self.catalog.queue({"tasks": tasks}, platform=reader.platform)
        # Replay with the actual HD badge position or a Steam session and no badge.
        badge = [] if reader.international else [word(1236, 5, "ID 000000000001")]
        steps = [dict(f, ocr=badge + [w for w in f["ocr"] if not w[2].startswith("ID ")]) for f in frames]
        io = Replay(reader, steps, client_account=daily.digest("test/steam") if reader.international else "")
        with closing(daily.Journal(reader.platform.folder(self.folder), plan, "test", platform=reader.platform)) as journal:
            run = daily.RoutineRunner(plan, journal, lambda: False, replay=True)
            nav = daily.Navigator(io, reader, journal, plan, run.stopped)
            self.assertEqual(run.finish(daily.execute_daily(run, nav)), code, self.events[-1])
            self.assertEqual(io.actions, [f["expect"] for f in frames if f.get("expect")])
            return run.results

    def test_dim_lobby_and_partial_plaza_guide_skip_park_without_input(self):
        # The active bottom tab or highlighted battle tile stays white during onboarding.
        for reader in self.readers():
            for source, cx, cy in ((lobby(None), 968, 92), (plaza(None), 1129, 91)):
                with self.subTest(client=reader.platform, x=cx):
                    image = np.zeros((720, 1280, 3), dtype=np.uint8)
                    image[490:517, 585:696] = 226
                    image[660:697, 976:1041] = 255
                    image[135:151, 1170:1231] = 245
                    image[cy-10:cy+10, cx-32:cx+32] = 118
                    image[cy, cx] = 255
                    words = self.words(source)
                    scene = windows_ready.classify(words, image, reader)
                    self.assertEqual((scene.name, scene.page, scene.button), (windows_ready.READY, "park_setup", None))
                    frame = dict(source, cues=visual_cues(image, reader, words))
                    results = self.run_park(reader, [frame], code=2)
                    self.assertEqual({result.reason for result in results.values()}, {"park_setup_required"})
                    image[cy-8:cy+8, cx-30:cx+30:4] = 230
                    bright = reader.read(words, 1, 0, bool(source["nav_lit"]), cues=visual_cues(image, reader, words))
                    self.assertEqual(bright.button, (cx, cy))
            # The first line appears before the full instruction, even without pixel evidence.
            words = self.words(plaza(None)) + [Word("首先是“对战入口”。从这里", 1, (613, 623))]
            partial = reader.read(words, 1, 0, False)
            self.assertEqual((partial.page, partial.button), ("park_setup", None))

    def test_dim_claim_and_weekly_shortcuts_cannot_authorize_input(self):
        for reader in self.readers():
            image = np.full((720, 1280, 3), 244, dtype=np.uint8)
            for region in ("park_daily_entry", "park_weekly_4"):
                x, y, w, h = reader.regions[region]
                image[y:y+h, x:x+w] = 161
            for label in ("领取", "完成"):
                with self.subTest(client=reader.platform, label=label):
                    data = board()
                    data["ocr"] = [word(1060, 365, label) if w[2] == "完成" else w for w in data["ocr"]]
                    words = self.words(data)
                    page = reader.read(words, 1, 0, False, cues=visual_cues(image, reader, words))
                    self.assertEqual(page.status, "done" if label == "完成" else "unknown")
                    self.assertIsNone(page.button)
                    self.assertEqual(dict(page.options), {"park_spectate": (556, 535)})
            image.fill(244)
            words = self.words(daily.park_card(state="领取"))
            page = reader.read(words, 2, 1, False, cues=visual_cues(image, reader, words))
            self.assertEqual((page.status, page.button), ("claimable", (1060, 362)))

    def test_key_receipt_hint_overlaps_home_without_lighting_the_navigation_bar(self):
        rows = [word(123, 32, "任务"), word(102, 135, "乐园任务"),
                word(639, 80, "领取结果"), word(632, 142, "已领取以下奖励。"),
                word(638, 466, "宝箱钥匙"), word(639, 653, "点击")]
        words = [Word.from_ocr(*row) for row in rows]
        image = np.zeros((720, 1280, 3), dtype=np.uint8)
        image[651:656, 624:654] = 246  # White strokes of 点击 overlap the top of nav_home.
        for reader in self.readers():
            with self.subTest(client=reader.platform):
                scene = windows_ready.classify(words, image, reader)
                self.assertEqual((scene.name, scene.page, scene.button), (windows_ready.READY, "park_receipt", None))
                backend = Mock()
                backend.recognize.side_effect = [
                    Mock(all_results=[OCRResult(*row) for row in rows]),
                    Mock(hit=True, all_results=[OCRResult(*word(1236, 5, "ID 000000000001"))]),
                ]
                live = daily.LiveScreen(backend, reader, client_account=lambda: "test")
                receipt = live.read_frame(image, 0)
                self.assertTrue(receipt.account)
                self.assertEqual((receipt.page, receipt.button), ("park_receipt", (639, 653)))
                for key in ("nav_home", "nav_shop", "nav_solo", "nav_park"):
                    lit = image.copy()
                    x, y, w, h = reader.regions[key]
                    lit[y+h-5:y+h, x:x+w] = 255
                    self.assertEqual(windows_ready.classify(words, lit, reader).name, windows_ready.BLOCKED, key)
                for extra in ("消耗", "开启宝箱", "确认购买"):
                    unsafe = [*words, Word(extra, 1, (640, 510))]
                    self.assertEqual(windows_ready.classify(unsafe, image, reader).name, windows_ready.BLOCKED)
                clipped = [words[0], Word("园任务", .93, (112, 135)), *words[2:]]
                self.assertEqual(windows_ready.classify(clipped, image, reader).name, windows_ready.UNKNOWN)
                for partial in (words[2:], words[:4] + words[5:], [*words, words[-1]]):
                    self.assertEqual(windows_ready.classify(partial, image, reader).name, windows_ready.BLOCKED)

    def test_dim_plaza_and_board_transitions_cannot_supply_actions(self):
        for reader in self.readers():
            for source, key in ((lobby(None), "park_plaza_label"), (board(), "park_tasks_tab")):
                with self.subTest(client=reader.platform, region=key):
                    words = self.words(source)
                    image = np.full((720, 1280, 3), 244, dtype=np.uint8)
                    x, y, w, h = reader.regions[key]
                    image[y:y+h, x:x+w] = 110
                    screen = reader.read(words, 1, 0, True, cues=visual_cues(image, reader, words))
                    self.assertEqual((screen.status, screen.button, screen.options), ("loading", None, ()))

    def test_conflicting_key_and_spectator_labels_cannot_advance_the_queue(self):
        empty: dict = area(None, empty=True)
        empty["ocr"].append(word(1100, 247, "观战"))
        mixed = room(None)
        mixed["ocr"].append(word(640, 546, "开始对战"))
        for reader in self.readers():
            for sample in (empty, mixed):
                screen = reader.read(self.words(sample), 1, 0, False)
                self.assertIsNone(screen.button)
                self.assertNotIn(screen.status, ("available", "ready"))
            for data in (daily.park_card(state="完成", extra=[word(1060, 355, "领取")]),
                         daily.park_card(state="完成", progress="0/1")):
                screen = reader.read(self.words(data), 1, 0, False)
                self.assertEqual((screen.status, screen.button), ("unknown", None))

    def test_pc_start_on_task_board_or_bingo_does_not_require_another_plaza_visit(self):
        bingo = page("return_park_tasks", (116, 35, "任务"), (101, 135, "乐园任务"),
                     (433, 136, "宾果任务"), (565, 195, "连线奖励"), (700, 441, "领取"))
        tasks = board(done=["guild", "watch"], bingo=True)
        for reader in self.readers():
            for source, expected in ((bingo, "park_bingo"), (tasks, "park_tasks")):
                with self.subTest(client=reader.platform, page=expected):
                    image = np.full((720, 1280, 3), 244, dtype=np.uint8)
                    words = self.words(source)
                    scene = windows_ready.classify(words, image, reader)
                    self.assertEqual((scene.name, scene.page, scene.button), (windows_ready.READY, expected, None))
            self.run_park(reader, [bingo, tasks, *finish()])

    def test_pc_key_greeting_and_spectating_finish_together_and_do_not_repeat(self):
        frames = [
            step("home", "park_lobby"), lobby("park_tasks"), daily.park_card("leave_park_tasks", "前往", "0/1"),
            lobby("enter_plaza"), plaza("park_tasks"), daily.park_card("park_key", "领取"),
            page("close_key_receipt", (640, 120, "获得奖励"), (640, 307, "宝箱钥匙1把"), (640, 556, "好的")),
            *channel(), chat("return_plaza", "guild"), plaza("park_tasks"),
            board("open_spectators", done=["guild"]), *watch()[1:], board(done=["guild", "watch"]),
            plaza("park_menu"), page("exit_park", (908, 663, "主界面菜单"), (1050, 672, "其他菜单"),
                                    (1207, 672, "返回主界面")),
            page("confirm_home", (640, 140, "返回主界面"), (640, 281, "要退出影之诗乐园并返回主界面吗？"),
                 (530, 595, "取消"), (762, 595, "返回主界面")), step("home"),
        ]
        for reader in self.readers():
            with self.subTest(client=reader.platform):
                results = self.run_park(reader, frames)
                self.assertEqual(results["park_key"].reason, "park_claimed")
                for key in ("park_guild_emote", "park_spectate"):
                    self.assertEqual(results[key].reason, "park_verified")
                again = self.run_park(reader, [board(done=["guild", "watch"]), *finish()])
                self.assertEqual(again["park_key"].reason, "park_recorded")
                self.assertEqual(again["park_guild_emote"].reason, "park_already_done")
                self.assertEqual(again["park_spectate"].reason, "park_already_done")


class ParkActivities(daily.DailyReplayCase):
    def test_eight_cards_with_and_without_plaza_links(self):
        for inside in (True, False):
            screen = Replay(self.reader, [board(inside=inside)]).read()
            assert screen.park is not None
            self.assertTrue(all(screen.park.find(card.key) for card in screen.park.cards))
            self.assertEqual([c.period for c in screen.park.cards], ["weekly"]*6 + ["daily"]*2)
            self.assertEqual(screen.park.points, (100, 100))
            self.assertEqual([(m.threshold, m.amount, m.checked) for m in screen.park.milestones],
                             [(20, 3, False), (40, None, False)])
            self.assertEqual(screen.park.weekly_remaining, "3小时39分钟")
            self.assertEqual(screen.park.daily_remaining, "39分钟")
            self.assertEqual(screen.park.keys, 8)
            friends, table, oz = (screen.park.find(k) for k in ("friends", "table", "park_oz"))
            assert friends and table and oz
            self.assertEqual(friends.state, "incomplete")
            self.assertEqual(table.reward, "宝箱钥匙1把")
            self.assertEqual(oz.current, 0)
            self.assertEqual(set(dict(screen.options)), {"park_spectate", "park_guild_emote"} if inside else set())
            self.assertIsNone(oz.point)

    def test_scan_and_oz_unavailable_as_standalone_tasks(self):
        pi = json.loads((daily.ROOT / "assets/interface.json").read_text(encoding="utf8"))
        for key in ("park_scan", "park_oz"):
            self.assertNotIn(key, self.catalog.tasks)
            self.assertNotIn(f"daily_{key}", {task["name"] for task in pi["task"]})
            with self.assertRaises(ValueError):
                self.catalog.queue({"tasks": [key]})
        self.assertFalse(set(self.catalog.defaults) & {"park_guild_emote", "park_spectate"})

    def test_milestone_requires_check_shape_at_the_correct_position(self):
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        x, y, w, h = self.reader.regions["park_tick_2"]
        icon = frame[y:y+h, x:x+w]
        labels = [Word.from_ocr(*w) for w in board()["ocr"]]
        icon[:] = (30, 204, 255)
        self.assertNotIn("park_tick_2", visual_cues(frame, self.reader, labels))
        icon[:] = 0
        for left, top in ((5, 15), (15, 24), (33, 8)):
            icon[top:top+10, left:left+10] = (30, 204, 255)
        read = self.reader.read(labels, 1, 1, False, cues=visual_cues(frame, self.reader, labels))
        assert read.park
        self.assertEqual([m.threshold for m in read.park.milestones if m.checked], [40])

    def test_false_emote_colour_without_matching_greeting_cannot_send(self):
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        for name, color in (("guild_selection", (93, 230, 255)), ("guild_picker_icon", (93, 230, 255)),
                            ("guild_picker_tabs", (119, 80, 51))):
            x, y, w, h = self.reader.regions[name]
            frame[y:y+h, x:x+w] = color
        x, y, w, h = self.reader.regions["guild_greeting_text"]
        frame[y:y+h, x:x+14] = (20, 212, 32)
        labels = [Word.from_ocr(*w) for w in chat(None, "picker")["ocr"]]
        read = self.reader.read(labels, 1, 1, False, cues=visual_cues(frame, self.reader, labels))
        self.assertEqual(read.status, "picker")
        self.assertIsNone(read.button)

    def test_completed_weeklies_read_the_board_without_an_extra_visit(self):
        run, io = self.play("park_key,park_guild_emote,park_spectate", [
            step("home", "park_lobby"), lobby("park_tasks"),
            board(inside=False, done=["guild", "watch"]), *finish()])
        self.assertEqual(io.actions, ["park_lobby", "park_tasks", "leave_park_tasks", "home"])
        for key in ("park_guild_emote", "park_spectate"):
            self.assertEqual(run.results[key].reason, "park_already_done")
        self.assertNotIn("100/100", json.dumps(self.events))
        self.assertEqual(run.missions, {})
        self.assertEqual(run.matches, [])

    def test_low_confidence_duplicates_and_progress_conflicts_are_local(self):
        for extra in [[word(106, 413, "进度1/1")], [word(251, 534, "消息")], [word(207, 448, "其他文字")]]:
            run, io = self.play("park_guild_emote,park_spectate", [
                board(done=["watch"], extra=extra), *finish()], code=2)
            self.assertEqual(io.actions, ["leave_park_tasks", "home"])
            self.assertEqual(run.results["park_guild_emote"].reason, "park_card_unknown")
            self.assertEqual(run.results["park_spectate"].state, "succeeded")

    def test_missing_unselected_cards_do_not_block_spectating(self):
        run, io = self.play("park_spectate", [
            board("open_spectators", missing=["guild", "oz", "table"], bingo=True),
            *watch()[1:], board(done=["watch"]), *finish()])
        self.assertEqual(run.results["park_spectate"].reason, "park_verified")
        self.assertNotIn("open_park_messages", io.actions)

    def test_visit_then_recheck_before_opening_any_link(self):
        _, io = self.play("park_guild_emote", [
            board(inside=False), lobby("enter_plaza"), plaza("park_tasks"), board(done=["guild"]), *finish()])
        self.assertNotIn("open_park_messages", io.actions)

    def test_single_emote_only_in_verified_channel(self):
        run, io = self.play("park_guild_emote", [
            *channel(), chat("return_plaza", "guild"), plaza("park_tasks"), board(done=["guild"]), *finish()])
        self.assertEqual(io.actions.count("guild_greeting"), 1)
        self.assertEqual(run.results["park_guild_emote"].reason, "park_verified")
        self.assertNotIn("测试公会", json.dumps(self.events, ensure_ascii=False))

    def test_skip_missing_guild_other_channel_and_unrecognised_picker(self):
        for bad in (chat("return_plaza", "none"), chat("return_plaza", "picker", name="其他频道"),
                    chat("return_plaza", "unknown"), dict(chat("return_plaza", "picker"), cues=["greeting"])):
            _, io = self.play("park_guild_emote", [board("open_park_messages"), bad, board(), *finish()], code=2)
            self.assertNotIn("guild_greeting", io.actions)

    def test_disconnect_no_repeat_then_reconcile(self):
        self.play("park_guild_emote", [*channel(), step("home", lit=False)], code=3)
        _, again = self.play("park_guild_emote", [board()], code=3)
        self.assertEqual(again.actions, [])
        self.play("park_guild_emote", [board(done=["guild"]), *finish()])

    def test_unchanged_card_no_repeat(self):
        self.play("park_guild_emote", [*channel(), board(), *finish()], code=2)
        _, again = self.play("park_guild_emote", [board(), *finish()], code=2)
        self.assertEqual(again.actions, ["leave_park_tasks", "home"])

    def test_guild_disconnect_and_unchanged_card_are_not_retried_next_day(self):
        for disconnected in (True, False):
            with self.subTest(disconnected=disconnected):
                day = 7 if disconnected else 17
                with patch("routine.journal.game_day", return_value=f"2026-12-{day:02}"):
                    ending = [step("home", lit=False)] if disconnected else [board(), *finish()]
                    self.play("park_guild_emote", [*channel(), *ending], code=3 if disconnected else 2)
                with patch("routine.journal.game_day", return_value=f"2026-12-{day + 1:02}"):
                    again = [board()] if disconnected else [board(), *finish()]
                    _, io = self.play("park_guild_emote", again, code=3 if disconnected else 2)
                    self.assertNotIn("open_park_messages", io.actions)
                    self.assertNotIn("guild_greeting", io.actions)
                    self.play("park_guild_emote", [board(done=["guild"]), *finish()])

    def test_guild_reservation_is_atomic_across_devices_and_scoped_to_account_and_week(self):
        plan = self.catalog.queue({"tasks": ["park_guild_emote"]})
        with patch("routine.journal.game_day", return_value="2026-12-19"):
            with closing(daily.Journal(self.folder, plan, "device-a")) as journal:
                journal.bind("account-a")
                journal.reserve("park_guild_emote", 1, evidence={"weekly_days_left": 1})
        with patch("routine.journal.game_day", return_value="2026-12-20"):
            with closing(daily.Journal(self.folder, plan, "device-b")) as journal:
                journal.bind("account-a")
                with self.assertRaisesRegex(daily.Blocked, "本周"):
                    journal.reserve("park_guild_emote", 1, evidence={"weekly_days_left": 0})
                journal.reserve("park_key", 2)
            with closing(daily.Journal(self.folder, plan, "device-b")) as journal:
                journal.bind("account-b")
                journal.reserve("park_guild_emote", 1)
        with patch("routine.journal.game_day", return_value="2026-12-21"):
            with closing(daily.Journal(self.folder, plan, "device-c")) as journal:
                journal.bind("account-a")
                self.assertEqual(journal.guild_emote_state(None), "pending")
                journal.reserve("park_guild_emote", 1, evidence={"weekly_days_left": 6})
        with patch("routine.journal.game_day", return_value="2026-12-27"):
            with closing(daily.Journal(self.folder, plan, "device-b")) as journal:
                journal.bind("account-b")
                journal.reserve("park_guild_emote", 1)

    def test_guild_confirmation_blocks_replay_until_weekly_counter_resets(self):
        with patch("routine.journal.game_day", return_value="2026-12-19"):
            self.play("park_guild_emote", [*channel(), board(done=["guild"]), *finish()])
        with patch("routine.journal.game_day", return_value="2026-12-20"):
            _, io = self.play("park_guild_emote", [board(), *finish()], code=2)
            self.assertNotIn("open_park_messages", io.actions)
            steps = channel()
            for row in steps[0]["ocr"]:
                if row[2] == "剩余时间 3小时39分钟":
                    row[2] = "剩余时间 6天3小时39分钟"
            _, io = self.play("park_guild_emote", [*steps, board(done=["guild"]), *finish()])
            self.assertEqual(io.actions.count("guild_greeting"), 1)

    def test_public_watch_full_exit_only_credits_card(self):
        run, io = self.play("park_spectate", [*watch(), board(done=["watch"]), *finish()])
        self.assertEqual(run.results["park_spectate"].reason, "park_verified")
        self.assertEqual(io.actions.count("prepare_spectator"), 1)
        self.assertFalse(run.matches)

    def test_watch_must_not_join_room_or_infer_success(self):
        for steps in ([area("return_plaza", empty=True)],
                      [area("watch_public"), room("spectator_leave", ready=False), room("close_spectator_room", leave=True)]):
            _, io = self.play("park_spectate", [board("open_spectators"), *steps, board(), *finish()], code=2)
            self.assertNotIn("prepare_spectator", io.actions)
        run, _ = self.play("park_spectate", [*watch(), board(), *finish()], code=2)
        self.assertEqual(run.results["park_spectate"].reason, "park_unchanged")

    def test_account_change_and_ambiguous_watch_exit_stop(self):
        changed = room(None)
        changed["ocr"][0] = word(80, 708, "ID000000000002")
        _, io = self.play("park_spectate", [*watch()[:3], changed], code=3)
        self.assertNotIn("prepare_spectator", io.actions)
        wrong = page(None, (638, 83, "对战菜单"), (639, 146, "弃权"), (638, 274, "返回对战"))
        _, io = self.play("park_spectate", [*watch()[:5], wrong], code=3)
        self.assertNotIn("exit_spectator", io.actions)
