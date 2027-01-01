from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, call, patch

import numpy as np
from maa.define import OCRResult


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "agent"))

from actions.execute_dungeon import ExecuteDungeon
from daily.observation import Reader
from pipeline_nodes import (  # noqa: E402
    BATTLE_INTERRUPTION, BATTLE_MULLIGAN, BATTLE_PLAYER_TURN,
    DUNGEON_BLOCKED, DUNGEON_CHALLENGE, DUNGEON_DECK_CONFIRM, DUNGEON_FIRST,
    DUNGEON_LIST, DUNGEON_REPLAY, DUNGEON_RETURN, DUNGEON_SHIFTED,
)
from routine import Platform
from routine.device import DeviceLease
from runtime.battle_runner import BattleOutcome  # noqa: E402
from runtime.dungeon_runner import DungeonRunner  # noqa: E402
from runtime.dungeon_session import DungeonSession  # noqa: E402
from runtime.runner_cli import parse_args, task_entry
from solution_engine.layout import BoardLayout  # noqa: E402
from solution_engine.models import SolutionError  # noqa: E402
from test_daily import deck_dialog, deck_grid, word


def _dialog_without_decide():
    rows = deck_dialog("快梦")["ocr"]
    assert isinstance(rows, list)
    return [row for row in rows if row[2] != "决定"]


class DungeonRunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.backend = MagicMock()
        self.backend.is_stopping.return_value = False
        signals = {
            "home": {DUNGEON_BLOCKED},  # The ranked tile is visible on the home screen.
            "list": {DUNGEON_LIST, DUNGEON_FIRST},
            "shifted": {DUNGEON_LIST, DUNGEON_SHIFTED},
            "other": {DUNGEON_SHIFTED},
            "incomplete": {DUNGEON_LIST},
            "selected": {DUNGEON_LIST, DUNGEON_CHALLENGE},
            "paid": {DUNGEON_LIST, DUNGEON_CHALLENGE, DUNGEON_BLOCKED},
            "pvp": {DUNGEON_DECK_CONFIRM, DUNGEON_BLOCKED},
            "challenge": {DUNGEON_CHALLENGE},
            "deck": {DUNGEON_DECK_CONFIRM},
            "deck_over_list": {DUNGEON_LIST, DUNGEON_CHALLENGE, DUNGEON_DECK_CONFIRM},
            "settlement": {DUNGEON_REPLAY, DUNGEON_RETURN},
            "replay": {DUNGEON_REPLAY},
            "mulligan": {BATTLE_MULLIGAN},
            "battle": {BATTLE_PLAYER_TURN},
        }
        self.backend.verify.side_effect = lambda node, frame: node in signals.get(frame, set())
        self.backend.probe.side_effect = self.backend.verify.side_effect
        positions = {DUNGEON_CHALLENGE: (920, 520), DUNGEON_SHIFTED: (143, 424)}

        def recognize(node, *, frame):
            x, y = positions.get(node, (756, 619))
            return SimpleNamespace(hit=node in signals.get(frame, set()), box=SimpleNamespace(x=x, y=y, w=20, h=20))

        self.backend.recognize.side_effect = recognize
        self.backend.tap.return_value = True
        self.battle = MagicMock()
        self.layout = BoardLayout.load(PROJECT_ROOT / "assets/resource/layouts/default.json")
        self.runner = DungeonRunner(self.backend, self.layout, self.battle, DungeonSession(2))
        sleep_patch = patch("runtime.dungeon_runner.time.sleep")
        sleep_patch.start()
        self.addCleanup(sleep_patch.stop)

    def test_generic_screens_never_authorize_a_new_or_interrupted_session(self) -> None:
        for frame in ("battle", "mulligan", "replay", "settlement", "challenge", "deck", "deck_over_list"):
            with self.subTest(frame=frame):
                self.backend.capture_frame.side_effect = [frame, "battle"]
                with self.assertRaises(SolutionError):
                    self.runner.play_one()
                self.backend.tap.assert_not_called()
                self.backend.tap_recognition.assert_not_called()
                self.battle.run.assert_not_called()

    def test_list_alone_does_not_authorize_battle_or_unrelated_challenge(self) -> None:
        self.backend.capture_frame.side_effect = ["list", "challenge", "mulligan"]
        with self.assertRaises(SolutionError):
            self.runner.play_one()
        self.backend.tap.assert_called_once_with(640, 400)
        self.backend.tap_recognition.assert_not_called()
        self.battle.run.assert_not_called()

    def test_incomplete_selection_and_conflicting_prompt_never_authorize_click(self) -> None:
        self.backend.capture_frame.side_effect = ["incomplete", "paid", "battle"]
        with self.assertRaises(SolutionError):
            self.runner.play_one()
        self.backend.tap.assert_not_called()
        self.battle.run.assert_not_called()

    def test_interrupted_challenge_does_not_authorize_resume_or_switch_to_pvp(self) -> None:
        self.backend.capture_frame.side_effect = ["selected", "pvp", "deck", "battle"]
        with self.assertRaises(SolutionError):
            self.runner.play_one()
        with self.assertRaises(SolutionError):
            self.runner.play_one()
        self.backend.tap.assert_called_once_with(930, 530)
        self.battle.run.assert_not_called()

    def test_shifted_list_uses_verified_first_label_once_and_cold_restart_rejects_deck(self):
        self.backend.capture_frame.side_effect = ["other", "shifted", "shifted", "selected", "pvp", "deck"]
        with self.assertRaises(SolutionError):
            self.runner.play_one()
        with self.assertRaisesRegex(SolutionError, "未确认地城模式"):
            self.runner.play_one()
        self.assertEqual(self.backend.tap.call_args_list, [call(153, 434), call(930, 530)])
        self.battle.run.assert_not_called()

    def test_list_proof_requires_dungeon_title_and_solo_evidence_in_same_frame(self) -> None:
        pipeline = json.loads((PROJECT_ROOT / "assets/i18n/game/zh-Hans/pipeline/dungeon.json").read_text(encoding="utf-8"))
        self.assertEqual(pipeline[DUNGEON_LIST]["recognition"], "And")
        parts = pipeline[DUNGEON_LIST]["all_of"]
        self.assertIn("识别_地城标题", parts)
        self.assertIn("识别_地城单人模式", parts)

    def test_dungeon_period_label_is_not_a_maintenance_warning(self) -> None:
        pipeline = json.loads((PROJECT_ROOT / "assets/i18n/game/zh-Hans/pipeline/battle.json").read_text(encoding="utf-8"))
        patterns = pipeline[BATTLE_INTERRUPTION]["expected"]
        for text, blocked in (
            ("开放期间 第12弹维护前", False),
            ("开放期间第12弹维护前", False),
            ("開放期間 第13彈維護前", False),
            ("维护", True),
            ("系統維護中", True),
            ("维护前请退出游戏", True),
            ("开放期间第12弹维护前 系统维护中", True),
            ("开放期间第12弹维护前\n网络连接失败", True),
        ):
            with self.subTest(text=text):
                self.assertEqual(any(re.search(pattern, text) for pattern in patterns), blocked)

    def test_failed_conflict_recognition_cannot_authorize_challenge(self):
        self.backend.capture_frame.side_effect = ["selected", "deck", "battle"]
        self.backend.probe.side_effect = lambda *_: None
        with self.assertRaisesRegex(SolutionError, "未能排除"):
            self.runner.play_one()
        self.backend.tap.assert_not_called()
        self.battle.run.assert_not_called()

    def test_first_entry_confirms_dungeon_stage_and_uses_observed_deck_button(self) -> None:
        self.backend.capture_frame.side_effect = ["list", "selected", "deck", "mulligan"]
        self.runner.play_one()
        self.assertEqual(self.backend.tap.call_args_list, [call(640, 400), call(930, 530), call(766, 629)])
        self.battle.run.assert_called_once()

    def _auto(self, pages, *, series="unlimited", name="快梦", wins=1, error="", fallback="", platform=Platform.STEAM):
        # Feed each selector frame twice through the real OCR reader, CLI and Maa callback.
        with patch.object(sys, "argv", ["runner", "--platform", platform.value, "--task", "dungeon", "--execute",
                                      "--deck-format", series, f"--deck-name={name}", "--battle-count", str(wins)]):
            entry, _, overrides = task_entry(parse_args(), None, None)
        request = overrides[entry]["custom_action_param"]
        self.assertEqual(request, {"deck_format": series, "deck_name": name, "battle_count": wins})
        action = ExecuteDungeon()
        action.lease = DeviceLease("offline")
        action.lease.platform = platform
        argv = MagicMock(node_name=entry, custom_action_param=json.dumps(request))
        backend = self.backend
        backend.reset_mock()
        backend.menu_reader = Reader(PROJECT_ROOT / "assets/resource/layouts/daily.json", platform=platform)
        frames = [np.zeros((720, 1280, 3), dtype=np.uint8) for _ in pages]
        samples = {id(frame): page for frame, page in zip(frames, pages)}
        backend.capture_frame.side_effect = ["selected", *(f for frame in frames for f in (frame, frame)),
                                             "battle", *(["settlement", "battle"] * (wins - 1))]

        def verify(node, frame):
            if isinstance(frame, np.ndarray):
                return node == DUNGEON_DECK_CONFIRM and any(r[2] == "确认牌组" for r in samples[id(frame)]["ocr"])
            return node in {"selected": {DUNGEON_LIST, DUNGEON_CHALLENGE}, "battle": {BATTLE_PLAYER_TURN},
                            "settlement": {DUNGEON_RETURN, DUNGEON_REPLAY}}[frame]

        def recognize(node, override=None, *, frame):
            if node == DUNGEON_CHALLENGE:
                return SimpleNamespace(hit=True, box=SimpleNamespace(x=920, y=520, w=20, h=20))
            self.assertEqual(node, "识别_日常页面")
            sample = samples[id(frame)]
            results = sample["ocr"]
            if override:
                self.assertTrue(override[node]["only_rec"])
                results = sample.get("lines", {}).get(tuple(override[node]["roi"]), [])
            hits = [OCRResult(*row) for row in results]
            return SimpleNamespace(hit=bool(hits), all_results=hits)

        backend.probe.side_effect = backend.verify.side_effect = verify
        backend.recognize.side_effect = recognize
        with (patch("runtime.dungeon_runner.MaaBackend", return_value=backend),
              patch("runtime.dungeon_runner.emit_event") as events, patch("runtime.dungeon_selection.emit_event") as selection,
              patch("runtime.battle_runner.DeckTrackingSession.publish"), patch("builtins.print"),
              patch("runtime.battle_runner.BattleRunner.run", autospec=True, return_value=BattleOutcome.VICTORY) as play):
            if error:
                with self.assertLogs("maasvwb.dungeon", level="ERROR"):
                    self.assertFalse(action.run(MagicMock(), argv))
                self.assertIn(error, events.call_args.args[1])
                self.assertNotIn((766, 629), [c.args for c in backend.tap.call_args_list])
                play.assert_not_called()
                return
            self.assertTrue(action.run(MagicMock(), argv))
            self.assertEqual(play.call_count, wins)
            backend.tap_recognition.assert_called_once_with(DUNGEON_RETURN, 15_000)
            battle = play.call_args.args[0]
            self.assertTrue(all(c.args[0] is battle for c in play.call_args_list))
            self.assertFalse(battle.policy.options.trust_profile_deck)
            self.assertIn(battle.policy.profile.name, selection.call_args.args[1])
            if fallback:
                self.assertIn(f"没有可用的无限制「快梦」，已自动改选{fallback}", selection.call_args_list[0].args[1])
            return battle.policy.profile.id

    def test_cn_can_select_deck_without_id_but_rejects_purchase_prompts(self):
        for platform in (Platform.ANDROID, Platform.WINDOWS):
            with self.subTest(platform=platform):
                grid = deck_grid("无限制1", word(640, 358, "快梦"))
                self.assertEqual(self._auto([grid, deck_dialog("快梦")], platform=platform), "aggro_nightmare")
                unsafe = deck_grid("无限制1", word(640, 358, "所需水晶：100"))
                self._auto([unsafe], name="", platform=platform, error="选牌时检测到异常提示")
                self.backend.tap.assert_called_once_with(930, 530)

    def test_shared_deck_falls_back_from_missing_or_incomplete_default_and_reuses_real_policy(self):
        wizard = word(274, 358, "巫师(2)")
        fast = word(640, 358, "快梦")
        empty = word(274, 319, "新牌组")
        ranked = deck_grid("指定系列1", wizard)
        for grids, chosen, points in (
            ([deck_grid("无限制1", wizard)], "巫师(2)", [(274, 358)]),
            ([deck_grid("无限制1", wizard, fast, word(640, 338, "包含未持有的卡牌"))], "巫师(2)", [(274, 358)]),
            ([deck_grid("无限制1", wizard, fast, word(640, 338, "缺卡"))], "巫师(2)", [(274, 358)]),
            ([ranked, deck_grid("无限制1", empty), ranked], "巫师(2)", [(657, 185), (294, 184), (274, 358)]),
            ([deck_grid("无限制1", empty), deck_grid("指定系列1", fast)], "快梦", [(294, 184), (640, 358)]),
        ):
            with self.subTest(chosen=chosen, points=points):
                destination = "无限制" if len(grids) == 1 else "阶位"
                profile = self._auto([deck_dialog("上次牌组"), *grids, deck_dialog(chosen)], wins=2,
                                     fallback=f"{destination}「{chosen}」")
                self.assertEqual(profile, "default_midrange")
                self.assertEqual([c.args for c in self.backend.tap.call_args_list],
                                 [(930, 530), (502, 288), *points, (766, 629), (1110, 465)])

    def test_shared_deck_prefers_custom_then_exact_unlimited_nightmare(self):
        fast = word(640, 358, "快梦")
        other = word(274, 358, "快梦(2)")
        grid = deck_grid("无限制1", other, fast)
        for name in ("快梦", "", "没有这个牌组"):
            with self.subTest(name=name):
                self.assertEqual(self._auto([grid, deck_dialog("快梦")], name=name), "aggro_nightmare")
        self.assertEqual(self._auto([grid, deck_dialog("快梦(2)")], name="快梦(2)"), "default_midrange")
        self.assertEqual(self._auto([grid, deck_grid("指定系列1", fast), deck_dialog("快梦")],
                                    series="ranked"), "default_midrange")

    def test_shared_deck_rereads_clipped_name_and_uncertain_decide_on_the_same_frame(self):
        grid = deck_grid("无限制1", word(640, 358, "快梦"))
        # HD full-frame OCR missed 梦 and scored the illuminated button below .95.
        dialog = {"ocr": [word(638, 65, "确认牌组"), word(633, 163, "使用以下牌组进行对战。"),
                          word(827, 294, "确认牌组"), word(523, 338, "快", .9997),
                          word(511, 629, "取消"), word(767, 629, "决定", .9351)]}
        name, decide = (486, 327, 92, 22), (722, 612, 92, 36)
        lines = {name: [word(532, 338, "快梦", .9982)], decide: [word(768, 630, "决定", .9999)]}
        confirmed = dict(dialog, lines=lines)
        self.assertEqual(self._auto([confirmed, grid, confirmed]), "aggro_nightmare")
        self.assertEqual([c.args for c in self.backend.tap.call_args_list],
                         [(930, 530), (502, 288), (640, 358), (767, 629)])

        for roi, result, error in (
            (name, [], "无法核对"), (name, [word(532, 338, "龙族")], "无法核对"),
            (name, [word(532, 338, "快梦", .94)], "无法核对"),
            (name, [word(532, 338, "快 梦")], "不一致"),
            (decide, [], "开局按钮"), (decide, [word(768, 630, "决定", .94)], "开局按钮"),
            (decide, [word(768, 630, "取消")], "开局按钮"), (decide, lines[decide] * 2, "开局按钮"),
        ):
            with self.subTest(roi=roi, result=result):
                self._auto([grid, dict(dialog, lines={**lines, roi: result})], error=error)
                self.assertEqual([c.args for c in self.backend.tap.call_args_list], [(930, 530), (640, 358)])

    def test_shared_deck_distinguishes_a_single_character_from_a_clipped_grid_label(self):
        grid = dict(deck_grid("无限制1", word(274, 358, "梦"), word(649, 358, "梦")),
                    lines={(594, 347, 92, 22): [word(640, 358, "快梦")]})
        self.assertEqual(self._auto([grid, deck_dialog("快梦")]), "aggro_nightmare")
        self.assertEqual(self.backend.tap.call_args_list[1].args, (640, 358))
        self.assertEqual(self._auto([grid, deck_dialog("梦")], name="梦"), "default_midrange")
        self.assertEqual(self.backend.tap.call_args_list[1].args, (274, 358))

    def test_split_class_name_still_requires_an_agreeing_confirmation(self):
        left, right = word(265, 356, "梦", .9999), word(279, 357, "魔", .9608)
        roi = (228, 347, 92, 22)
        grid = dict(deck_grid("无限制1", right, left, word(639, 319, "新牌组")),
                    lines={roi: [word(274, 358, "梦魔", .7566)]})
        for name in ("梦魔", "梦魇"):
            self.assertEqual(self._auto([grid, deck_dialog(name)], name=""), "default_midrange")
            self.assertEqual([c.args for c in self.backend.tap.call_args_list],
                             [(930, 530), (274, 358), (766, 629)])
        self._auto([grid, deck_dialog("精灵")], name="", error="不一致")
        empty = deck_grid("指定系列1", word(274, 319, "新牌组"))
        for bad in (
            dict(grid, lines={roi: [word(274, 358, "梦 魔")]}),
            deck_grid("无限制1", left, word(279, 366, "魔")),
            deck_grid("无限制1", left, word(279, 357, "魔", .93)),
            deck_grid("无限制1", left, word(269, 357, "魔")),
            deck_grid("无限制1", left, word(289, 357, "魔")),
            deck_grid("无限制1", left, right, word(308, 357, "(2)")),
            deck_grid("无限制1", left, right, word(272, 320, "缺卡")),
            deck_grid("无限制1", word(265, 356, "快"), word(279, 357, "梦")),
        ):
            with self.subTest(grid=bad):
                self._auto([bad, empty], name="", error="均未识别到可用牌组")
                self.assertEqual([c.args for c in self.backend.tap.call_args_list], [(930, 530), (294, 184)])

    def test_shared_deck_requires_a_clean_reread_for_a_leading_dot_on_decide(self):
        grid = deck_grid("无限制1", word(640, 358, "快梦"))
        # One Android frame read the button glow as punctuation at high confidence.
        dialog = {"ocr": _dialog_without_decide() + [word(764, 629, ".决定", .9751)]}
        roi = (722, 612, 92, 36)
        confirmed = dict(dialog, lines={roi: [word(768, 630, "决定", .9995)]})
        self.assertEqual(self._auto([grid, confirmed]), "aggro_nightmare")
        self.assertEqual(self.backend.tap.call_args_list[-1].args, (764, 629))
        for reread in ([], [word(768, 630, ".决定")], [word(768, 630, "决定", .94)]):
            with self.subTest(reread=reread):
                self._auto([grid, dict(dialog, lines={roi: reread})], error="开局按钮")
                self.assertEqual([c.args for c in self.backend.tap.call_args_list], [(930, 530), (640, 358)])

    def test_shared_deck_cannot_create_a_decide_button_from_a_crop_alone(self):
        grid = deck_grid("无限制1", word(640, 358, "快梦"))
        labels = _dialog_without_decide()
        lines = {(722, 612, 92, 36): [word(768, 630, "决定")]}
        for buttons in ([], [word(767, 629, "决定", .83)], [word(630, 629, "决定", .92)],
                        [word(630, 629, ".决定")], [word(767, 629, "决定?")],
                        [word(630, 629, "决定")], [word(768, 658, "决定")],
                        [word(764, 629, ".决定"), word(769, 629, "决定")],
                        [word(767, 629, "决定", .92), word(769, 629, "决定")]):
            with self.subTest(buttons=buttons):
                self._auto([grid, dict(ocr=labels + buttons, lines=lines)], error="开局按钮")
                self.assertEqual([c.args for c in self.backend.tap.call_args_list], [(930, 530), (640, 358)])

    def test_shared_deck_preserves_distinct_names_and_selects_the_exact_policy(self):
        for other, name, profile in (
            ("快 梦", "快梦", "aggro_nightmare"), ("快梦", "快 梦", "default_midrange"),
            ("梦魔", "梦魇", "default_midrange"), ("梦魇", "梦魔", "default_midrange"),
            ("阶位法", "水晶教", "default_midrange"),
        ):
            with self.subTest(name=name):
                grid = deck_grid("无限制1", word(274, 358, other), word(640, 358, name))
                self.assertEqual(self._auto([grid, deck_dialog(name)], name=name), profile)
                self.assertEqual(self.backend.tap.call_args_list[1].args, (640, 358))
                self._auto([grid, deck_dialog(other)], name=name, error="不一致")

        spaced = deck_grid("无限制1", word(274, 358, "快 梦"))
        self.assertEqual(self._auto([spaced, deck_dialog("快 梦")], name=""), "default_midrange")
        self._auto([spaced, deck_dialog("快梦")], error="不一致")

    def test_shared_deck_rejects_cost_and_ranked_prompts_even_if_both_names_match(self):
        for warning in ("水晶：100", "所需水晶：100", "将扣减水晶", "阶位赛"):
            with self.subTest(warning=warning):
                grid = deck_grid("无限制1", word(640, 358, warning))
                self._auto([grid, deck_dialog(warning)], name="", error="选牌时检测到异常提示")
                self.backend.tap.assert_called_once_with(930, 530)

    def test_shared_deck_stops_before_selecting_an_ambiguous_name(self):
        for series, title, name in (("unlimited", "无限制1", "快梦"), ("unlimited", "无限制1", ""),
                                    ("ranked", "指定系列1", "快梦")):
            with self.subTest(series=series, name=name):
                grid = deck_grid(title, word(274, 358, "快梦"), word(640, 358, "快梦"))
                self._auto([grid, deck_dialog("快梦")], series=series, name=name, error="同名")
                self.backend.tap.assert_called_once_with(930, 530)

    def test_shared_deck_stops_before_decide_if_no_usable_deck_or_wrong_confirmation(self):
        empty = word(274, 319, "新牌组")
        self._auto([deck_grid("无限制1", empty), deck_grid("指定系列1", empty)], error="均未识别到可用牌组")
        self.assertEqual([c.args for c in self.backend.tap.call_args_list], [(930, 530), (294, 184)])
        self._auto([deck_grid("无限制1", word(274, 358, "巫师(2)")), deck_dialog("快梦")], error="不一致")

    def test_home_navigation_is_only_for_cold_start_and_does_not_authorize_a_challenge(self):
        with patch("runtime.dungeon_runner.open_solo_list", return_value=True) as navigate:
            self.backend.capture_frame.side_effect = ["home", "paid"]
            with self.assertRaisesRegex(SolutionError, "消费"):
                self.runner.play_one()
            self.backend.capture_frame.side_effect = ["home"]
            with self.assertRaises(SolutionError):
                self.runner._enter_or_resume_battle(replay=True)
            navigate.assert_called_once_with(self.backend, "home", DUNGEON_LIST)
        self.backend.tap.assert_not_called()
        self.battle.run.assert_not_called()

    def test_home_navigation_hands_off_to_regular_stage_and_deck_checks(self):
        self.backend.capture_frame.side_effect = ["home", "list", "selected", "deck", "mulligan"]
        with patch("runtime.dungeon_runner.open_solo_list", return_value=True) as navigate:
            self.runner.play_one()
            navigate.assert_called_once_with(self.backend, "home", DUNGEON_LIST)
        self.assertEqual(self.backend.tap.call_args_list, [call(640, 400), call(930, 530), call(766, 629)])
        self.battle.run.assert_called_once()

    def test_replay_without_return_button_stops_even_after_a_win(self) -> None:
        self.backend.capture_frame.side_effect = ["list", "selected", "deck", "battle", "replay", "battle"]
        self.battle.run.return_value = BattleOutcome.VICTORY
        with patch("runtime.dungeon_runner.emit_event"), self.assertRaises(SolutionError):
            self.runner.run()
        self.assertNotIn(call(1110, 465), self.backend.tap.call_args_list)
        self.battle.run.assert_called_once()

    def test_retries_replay_until_battle_really_starts(self) -> None:
        self.backend.capture_frame.side_effect = ["settlement", "settlement", "battle"]

        self.runner._enter_or_resume_battle(replay=True)

        self.assertEqual(self.backend.tap.call_count, 2)
        self.backend.tap.assert_called_with(1110, 465)
        self.backend.tap_recognition.assert_not_called()

    def test_replay_is_bounded_when_settlement_never_leaves(self) -> None:
        self.backend.capture_frame.return_value = "settlement"

        with self.assertRaisesRegex(SolutionError, "点击再战 3 次后仍停留"):
            self.runner._enter_or_resume_battle(replay=True)

        self.assertEqual(self.backend.tap.call_count, 3)

    def test_failed_replay_click_stops(self) -> None:
        self.backend.capture_frame.return_value = "settlement"
        self.backend.tap.return_value = False

        with self.assertRaisesRegex(SolutionError, "点击再战失败"):
            self.runner._enter_or_resume_battle(replay=True)

        self.backend.tap.assert_called_once()

    def test_loading_frame_does_not_trigger_blind_replay_click(self) -> None:
        self.backend.capture_frame.side_effect = [None, "loading", "battle"]

        with self.assertRaises(SolutionError):
            self.runner._enter_or_resume_battle(replay=True)

        self.backend.tap.assert_not_called()

    def test_two_victories_count_once_each_despite_replay_retry(self) -> None:
        self.backend.capture_frame.side_effect = ["list", "selected", "deck", "battle",
                                                  "settlement", "settlement", "battle"]
        self.battle.run.return_value = BattleOutcome.VICTORY

        with patch("runtime.dungeon_runner.emit_event"):
            self.runner.run()

        self.assertEqual(self.runner.session.victories, 2)
        self.assertEqual(self.battle.run.call_count, 2)
        self.assertEqual(self.battle.reset_tracker.call_count, 2)
        self.assertEqual(self.backend.tap.call_args_list.count(call(1110, 465)), 2)
        self.backend.tap_recognition.assert_called_once_with(DUNGEON_RETURN, 15_000)


if __name__ == "__main__":
    unittest.main()
