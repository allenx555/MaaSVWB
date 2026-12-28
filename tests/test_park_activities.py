"""Sanitised plaza layouts and deterministic end-to-end daily queue replays."""
from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import sys
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_daily as daily
from test_daily import lobby, plaza, step, word
from daily.screen import Word
from daily.visual import visual_cues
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
