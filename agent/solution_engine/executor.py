from __future__ import annotations

import logging
import time
from typing import Any, Callable, Protocol

from battle_controls import SelectionBackend, select_battle
from pipeline_nodes import (
    ACTIVATE_BUTTON,
    BATTLE_END_CONFIRM,
    BATTLE_MULLIGAN,
    DISCARD_PROMPT,
    END_TURN_CARD_INFO,
    FUSE_BUTTON,
    FUSION_CARD_NAME,
    HAND_MULTI_PROMPT,
    HAND_SELECTION_CONFIRM,
    HAND_SELECTION_ENABLED,
    NAMED_FUSE_BUTTON,
    TUTORIAL_ACTIVATE,
    TUTORIAL_BATTLE_INFO,
    TUTORIAL_FUSE,
    TUTORIAL_FUSION,
    TUTORIAL_INVOCATION,
    TUTORIAL_LEADER_OPERABLE,
    TUTORIAL_MULLIGAN_READY,
    TUTORIAL_SPELLBOOST,
    evolution_buttons,
)

from .actions import SUPPORTED_ACTIONS
from .attack import AttackCheck, AttackState
from .layout import BoardLayout
from .models import Solution, SolutionError


_CARD_INFO_HINT = "请核对日志中的「显示卡牌信息窗口」与游戏设置是否一致。也可尝试「鼠标悬停」后重新启动任务。"


class ActionBackend(SelectionBackend, Protocol):
    def is_stopping(self) -> bool: ...

    def tap(self, x: int, y: int) -> bool: ...

    def open_card_details(self, x: int, y: int) -> bool: ...

    def inspect_card(self, x: int, y: int) -> bool: ...

    def confirm_activation_if_shown(self) -> bool: ...

    def clear_card_hover(self) -> bool: ...

    def tutorial_card_pending(self, prompt: str, source_x: int) -> bool: ...

    def wait_tutorial_prompt(self, prompt: str, *, free_play: bool = False,
                             advance_prompt: bool = False, play_card: bool = False) -> bool: ...

    def key(self, keycode: int) -> bool: ...

    def verify(self, pipeline_node: str) -> bool: ...

    def wait_recognition(
        self, pipeline_node: str, timeout_ms: int, interval_ms: int = 500
    ) -> bool: ...

    def wait_recognition_gone(
        self, pipeline_node: str, timeout_ms: int, interval_ms: int = 500
    ) -> bool: ...

    def wait_recognition_frame(
        self, pipeline_node: str, timeout_ms: int, interval_ms: int = 500
    ) -> Any | None: ...

    def capture_frame(self) -> Any | None: ...

    def read_hand_count(self, *, frame: Any = ...) -> int | None: ...

    def wait_hand_card_cost(self, count: int, index: int, cost: int) -> bool: ...

    def puzzle_play_unchanged(self, before: Any, hand_count: int) -> bool: ...

    def wait_attack_ready(self, check: AttackCheck, retry_of: AttackState | None = None) -> AttackState: ...

    def wait_attack_result(self, check: AttackCheck, before: AttackState, timeout_ms: int) -> bool: ...

    def read_energy_points(self) -> tuple[int, int] | None: ...

    def read_follower_count(self, side: str) -> int | None: ...

    def hand_is_expanded(
        self, point: tuple[int, int]
    ) -> bool | None: ...

    def tap_recognition(
        self, pipeline_node: str, timeout_ms: int, interval_ms: int = 250,
        *, expected_text: str | None = None, text_node: str | None = None,
        on_timeout: Callable[[], None] | None = None,
    ) -> bool: ...

    def wait_changed(
        self,
        reference: Any,
        roi: tuple[int, int, int, int],
        timeout_ms: int,
        threshold: float,
        settle_ms: int,
    ) -> bool: ...

    def skip_dialogue(
        self,
        pipeline_node: str,
        click_x: int,
        click_y: int,
        max_clicks: int,
        interval_ms: int,
        stable_hits: int,
        ready_grace_ms: int = 0,
    ) -> bool: ...

    def replay_mumu_script(self, script_name: str) -> bool: ...


class SolutionExecutor:
    SUPPORTED_ACTIONS = SUPPORTED_ACTIONS
    _HANDLERS = {action: f"_handle_{action}" for action in SUPPORTED_ACTIONS}

    def __init__(
        self,
        backend: ActionBackend,
        logger: logging.Logger | None = None,
        layout: BoardLayout | None = None,
        *,
        pc_mouse: bool = False,
    ) -> None:
        self.backend = backend
        self.logger = logger or logging.getLogger(__name__)
        self.layout = layout
        self._pc_mouse = pc_mouse
        self._hand_expanded = False
        # Optional developer instrumentation. The same executor remains alive across pauses.
        self.step_boundary: Callable[[int, bool], None] | None = None

    def execute(self, solution: Solution, start_step: int = 1) -> None:
        if not 1 <= start_step <= len(solution.steps):
            raise SolutionError(
                f"调试起始步骤必须在 1 到 {len(solution.steps)} 之间"
            )
        self._hand_expanded = False
        for index, step in enumerate(
            solution.steps[start_step - 1 :], start=start_step
        ):
            action = step.get("action")
            if action not in self.SUPPORTED_ACTIONS:
                raise SolutionError(f"第 {index} 步包含未知动作: {action!r}")

            label = step.get("label", action)
            if self.step_boundary:
                self.step_boundary(index, False)
            self.logger.info("执行第 %d/%d 步: %s", index, len(solution.steps), label)
            self.execute_checked_step(solution, step, index)
            if self.step_boundary:
                self.step_boundary(index, True)

    def execute_checked_step(self, solution: Solution, step: dict, index: int) -> None:
        """Apply one step with the current hand state and the usual pre/postconditions."""
        if "tutorial_prompt" in step:
            self._require_success(
                self.backend.wait_tutorial_prompt(
                    step["tutorial_prompt"], advance_prompt=step.get("advance_prompt", False),
                    play_card=step.get("action") == "play_card",
                ), index, "等待教学指引"
            )
        attack = AttackCheck.for_step(solution, step, index)
        if attack:
            self._execute_checked_attack(solution, step, attack)
            return
        change_check = self._prepare_change_check(step, index)
        self._execute_step(solution, step, index)
        self._verify_postconditions(step, index, change_check)

        after_ms = self._milliseconds(step.get("after_ms", 0), "after_ms", index)
        if after_ms:
            time.sleep(after_ms / 1000)

        # A previous animation can satisfy change_roi. A final play has no next
        # step to catch an unspent card. Manual debug actions can reuse the index.
        if (solution.category == "puzzle" and solution.navigation is not None
                and index == len(solution.steps) and step is solution.steps[-1]
                and step["action"] == "play_card"
                and change_check is not None
                and self.backend.puzzle_play_unchanged(change_check[0], step["hand_count"])):
            raise SolutionError(f"第 {index} 步出牌未生效，手牌数和能量点均未变化。请检查出牌和目标选择。")

    def _execute_checked_attack(self, solution: Solution, step: dict, check: AttackCheck) -> None:
        index = check.index
        after_ms = self._milliseconds(step.get("after_ms", 0), "after_ms", index)
        timeout_ms = self._milliseconds(step.get("post_timeout_ms", 5_000), "post_timeout_ms", index)
        before = None
        for attempt in range(2):
            before = self.backend.wait_attack_ready(check, before)
            change_check = self._prepare_change_check(step, index, before)
            # Both dynamic coordinates must come from the same confirmed frame.
            action: dict = dict(step, ally_count=check.allies or len(before.allies))
            if check.target is not None and check.enemies is None:
                action["target"] = dict(step["target"], count=len(before.enemies))
            self._handle_attack(solution, action, index)
            if self._pc_mouse:
                self._require_success(self.backend.clear_card_hover(), index, "移开攻击后的悬停指针")
            self._verify_postconditions(step, index, change_check, checking_attack=True)
            if after_ms:
                time.sleep(after_ms / 1000)
            if self.backend.wait_attack_result(check, before, timeout_ms):
                return
            if attempt or not check.retry_if_ready or self.step_boundary:
                raise SolutionError(f"第 {index} 步攻击未生效，停止后续操作")
            self.logger.warning("第 %d 步盘面未变且原随从仍可攻击，重新确认后补攻一次", index)

    def _prepare_change_check(
        self, step: dict, index: int, before: AttackState | None = None
    ) -> tuple[Any, tuple[int, int, int, int]] | None:
        region_name = step.get("change_roi")
        if region_name is None:
            return None
        if not isinstance(region_name, str) or not region_name:
            raise SolutionError(f"第 {index} 步 change_roi 必须是非空字符串")
        layout = self._require_layout(index)
        reference = before.frame if before else self.backend.capture_frame()
        if reference is None:
            raise SolutionError(f"第 {index} 步无法取得动作前截图")
        return reference, layout.region(region_name)

    def _verify_postconditions(
        self,
        step: dict,
        index: int,
        change_check: tuple[Any, tuple[int, int, int, int]] | None,
        *,
        checking_attack: bool = False,
    ) -> None:
        timeout_ms = self._milliseconds(
            step.get("post_timeout_ms", 5_000), "post_timeout_ms", index
        )
        interval_ms = self._milliseconds(
            step.get("post_interval_ms", 250), "post_interval_ms", index
        )

        if change_check is not None:
            reference, roi = change_check
            threshold = step.get("change_threshold", 2.5)
            if not isinstance(threshold, (int, float)) or not 0 < threshold <= 255:
                raise SolutionError(f"第 {index} 步 change_threshold 必须在 0 到 255 之间")
            settle_ms = self._milliseconds(
                step.get("change_settle_ms", 350), "change_settle_ms", index
            )
            if not self.backend.wait_changed(reference, roi, timeout_ms, float(threshold), settle_ms):
                if not checking_attack:
                    raise SolutionError(f"第 {index} 步执行后盘面没有发生预期变化")
                self.logger.info("第 %d 步画面变化不足，继续核对本次攻击的结算结果", index)

        wait_for = step.get("wait_for")
        if wait_for is not None:
            if not isinstance(wait_for, str) or not wait_for:
                raise SolutionError(f"第 {index} 步 wait_for 必须是非空 Pipeline 节点名")
            if not self.backend.wait_recognition(wait_for, timeout_ms, interval_ms):
                raise SolutionError(f"第 {index} 步未等到状态: {wait_for}")

        wait_until_gone = step.get("wait_until_gone")
        if wait_until_gone is not None:
            if not isinstance(wait_until_gone, str) or not wait_until_gone:
                raise SolutionError(
                    f"第 {index} 步 wait_until_gone 必须是非空 Pipeline 节点名"
                )
            if not self.backend.wait_recognition_gone(
                wait_until_gone, timeout_ms, interval_ms
            ):
                raise SolutionError(f"第 {index} 步未能确认状态消失: {wait_until_gone}")

    def _execute_step(self, solution: Solution, step: dict, index: int) -> None:
        action = step["action"]
        handler_name = self._HANDLERS.get(action)
        if handler_name is None:
            raise SolutionError(f"第 {index} 步包含未知动作: {action!r}")
        handler = getattr(self, handler_name)
        handler(solution, step, index)

    def _handle_tap(self, solution: Solution, step: dict, index: int) -> None:
        x, y = self._point(solution, step, "point", index)
        self._require_success(self.backend.tap(x, y), index, "tap")

    def _handle_swipe(self, solution: Solution, step: dict, index: int) -> None:
        x1, y1 = self._point(solution, step, "from", index)
        x2, y2 = self._point(solution, step, "to", index)
        duration = self._milliseconds(step.get("duration_ms", 300), "duration_ms", index)
        self._require_success(
            self.backend.swipe(x1, y1, x2, y2, duration), index, "swipe"
        )

    def _handle_wait(self, _solution: Solution, step: dict, index: int) -> None:
        duration = self._milliseconds(
            step.get("duration_ms"), "duration_ms", index, required=True
        )
        time.sleep(duration / 1000)

    def _handle_key(self, _solution: Solution, step: dict, index: int) -> None:
        keycode = step.get("keycode")
        if not isinstance(keycode, int) or keycode < 0:
            raise SolutionError(f"第 {index} 步 keycode 必须是非负整数")
        self._require_success(self.backend.key(keycode), index, "key")

    def _handle_verify(self, _solution: Solution, step: dict, index: int) -> None:
        node = step.get("pipeline_node")
        if not isinstance(node, str) or not node:
            raise SolutionError(f"第 {index} 步缺少 pipeline_node")
        retries = step.get("retries", 1)
        if not isinstance(retries, int) or not 1 <= retries <= 20:
            raise SolutionError(f"第 {index} 步 retries 必须在 1 到 20 之间")
        interval = self._milliseconds(step.get("interval_ms", 500), "interval_ms", index)
        for attempt in range(retries):
            if self.backend.verify(node):
                return
            if attempt + 1 < retries:
                time.sleep(interval / 1000)
        raise SolutionError(f"第 {index} 步识别校验失败: {node}")

    def _handle_mulligan(self, _solution: Solution, step: dict, index: int) -> None:
        layout = self._require_layout(index)
        self._require_success(self.backend.wait_recognition(BATTLE_MULLIGAN, 4000), index, "换牌界面")
        target_y = layout.fixed_point("mulligan_replace_anchor")[1]
        for choice in step["choice_indices"]:
            x, y = layout.indexed_point("starting_hand", 4, choice)
            # The first arrow can appear before dragging is enabled. Check just
            # this card's art, excluding the arrow tips and adjacent slots.
            before = self.backend.capture_frame()
            self._require_success(before is not None, index, "确认换牌前画面")
            for attempt in range(2):
                if attempt:
                    self._require_success(self.backend.verify(BATTLE_MULLIGAN), index, "重新确认换牌界面")
                self._require_success(self.backend.swipe(x, y, x, target_y, 450), index, "重新抽取")
                time.sleep(.45)
                if self.backend.wait_changed(before, (x - 60, y - 55, 120, 110), 1800, 36.0, 200):
                    break
            else:
                raise SolutionError(f"第 {index} 步换牌失败：第 {choice} 张牌未移走")
        self._require_success(self.backend.wait_recognition(TUTORIAL_MULLIGAN_READY, 3000), index, "换牌确认")

    def _handle_confirm_mulligan(
        self, _solution: Solution, _step: dict, index: int
    ) -> None:
        # 支持从确认步骤单独执行，不能沿用拖动结束时的换牌画面。
        if not self.backend.tap_recognition(TUTORIAL_MULLIGAN_READY, 3_000, 200):
            raise SolutionError(f"第 {index} 步换牌确认失败，未能点击亮起的「决定」按钮。")

    def _handle_read_energy(
        self, _solution: Solution, step: dict, index: int
    ) -> None:
        observed = self.backend.read_energy_points()
        if observed is None:
            raise SolutionError(f"第 {index} 步未能识别当前能量点")
        current, maximum = observed
        expected_current = step.get("current_energy")
        expected_maximum = step.get("max_energy")
        if expected_current is not None:
            expected_current = self._non_negative_int(
                expected_current, "current_energy", index
            )
            if current != expected_current:
                raise SolutionError(
                    f"第 {index} 步当前能量点为 {current}，"
                    f"与预期 {expected_current} 不一致"
                )
        if expected_maximum is not None:
            expected_maximum = self._non_negative_int(
                expected_maximum, "max_energy", index
            )
            if maximum != expected_maximum:
                raise SolutionError(
                    f"第 {index} 步能量点上限为 {maximum}，"
                    f"与预期 {expected_maximum} 不一致"
                )
        self.logger.info("当前能量点: %d/%d", current, maximum)

    def _handle_use_extra_energy(
        self, _solution: Solution, _step: dict, index: int
    ) -> None:
        layout = self._require_layout(index)
        self._require_success(
            self.backend.tap(*layout.fixed_point("extra_energy")),
            index,
            "use_extra_energy",
        )

    def _hand_card_point(self, solution: Solution, step: dict, index: int) -> tuple[int, int]:
        layout = self._require_layout(index)
        hand_index = self._positive_int(step.get("hand_index"), "hand_index", index)
        authored_hand_count = self._positive_int(
            step.get("hand_count"), "hand_count", index
        )
        hand_count = self._validate_hand_count(
            authored_hand_count, hand_index, index
        )
        expand_hand = step.get("expand_hand")
        if expand_hand is not None and not isinstance(expand_hand, bool):
            raise SolutionError(f"第 {index} 步 expand_hand 必须是布尔值")
        observed_expanded = self._observe_hand_expanded(layout, hand_count)
        if expand_hand is None:
            should_expand = (
                not observed_expanded
                if observed_expanded is not None
                else not self._hand_expanded
            )
        else:
            should_expand = expand_hand
        if should_expand:
            self._require_success(
                self.backend.tap(*layout.fixed_point("hand_expand")),
                index,
                step["action"],
            )
            expand_delay = self._milliseconds(
                step.get("expand_delay_ms", 350), "expand_delay_ms", index
            )
            if expand_delay:
                time.sleep(expand_delay / 1000)
        # 普通出牌后手牌保持展开；显式 false 也表示调用方确认它已经展开。
        self._hand_expanded = True
        if solution.category == "tutorial" and hand_count in layout.indexed.get("tutorial_hand", {}):
            return layout.indexed_point("tutorial_hand", hand_count, hand_index)
        return layout.indexed_point("hand", hand_count, hand_index)

    def _handle_open_battle_record(self, _solution: Solution, _step: dict, index: int) -> None:
        point = self._require_layout(index).fixed_point("battle_record")
        self._require_success(self.backend.tap(*point), index, "打开对战记录")

    def _handle_show_battle_info(self, _solution: Solution, _step: dict, index: int) -> None:
        self._require_success(
            self.backend.tap_recognition(TUTORIAL_BATTLE_INFO, 5_000), index, "查看详细信息"
        )

    def _handle_inspect_invocation(self, _solution: Solution, step: dict, index: int) -> None:
        self._require_success(
            self.backend.tap_recognition(TUTORIAL_INVOCATION, 5_000, expected_text=step["card_name"]),
            index, "查看瞬念召唤卡牌",
        )

    def _handle_show_spellboost(self, _solution: Solution, _step: dict, index: int) -> None:
        self._require_success(
            self.backend.tap_recognition(TUTORIAL_SPELLBOOST, 5_000), index, "显示增幅数"
        )

    def _handle_wait_free_play(self, _solution: Solution, _step: dict, index: int) -> None:
        self._require_success(
            self.backend.wait_tutorial_prompt("自由操作", free_play=True), index, "等待自由操作"
        )
        self._hand_expanded = False

    def _handle_inspect_crest(self, _solution: Solution, step: dict, index: int) -> None:
        # The spellboost toggle moves both rows up without changing slot order.
        slots = "ally_crests_spellboost" if self.backend.verify(TUTORIAL_SPELLBOOST) else "ally_crests"
        point = self._require_layout(index).indexed_point(slots, 5, step["crest_index"])
        self._require_success(self.backend.inspect_card(*point), index, "查看纹章")

    def _handle_inspect_card(self, solution: Solution, step: dict, index: int) -> None:
        layout = self._require_layout(index)
        if "target" in step:
            point = self._target_point(layout, step["target"], index)
        else:
            point = self._hand_card_point(solution, step, index)
        self._require_success(self.backend.inspect_card(*point), index, "查看卡牌")

    def _handle_play_card(self, solution: Solution, step: dict, index: int) -> None:
        layout = self._require_layout(index)
        source = self._hand_card_point(solution, step, index)
        if "hand_cost" in step and not self.backend.wait_hand_card_cost(
            step["hand_count"], step["hand_index"], step["hand_cost"]
        ):
            raise SolutionError(
                f"第 {index} 步未确认第 {step['hand_index']} 张手牌已就位且费用为 {step['hand_cost']}，停止出牌"
            )
        destination = layout.fixed_point("play_area")
        duration = self._milliseconds(step.get("duration_ms", 350), "duration_ms", index)
        for attempt in range(2):
            self._require_success(
                select_battle(self.backend, source, destination, duration), index, "play_card"
            )
            # 鼠标留在出牌落点会弹出新随从详情，遮住下一个要悬停的场位。
            if self._pc_mouse or solution.category == "tutorial":
                self._require_success(self.backend.clear_card_hover(), index, "移开出牌后的悬停指针")
            if solution.category != "tutorial":
                break
            prompt = step.get("tutorial_prompt")
            if not prompt or step.get("advance_prompt") or not self.backend.tutorial_card_pending(prompt, source[0]):
                break
            if attempt:
                raise SolutionError(f"第 {index} 步出牌后仍在指示原卡牌")
            self.logger.info("[教程] 原指引与手牌高亮仍在，重试出牌一次")
        target = step.get("target")
        if target is not None:
            delay = self._milliseconds(
                step.get("target_delay_ms", 600), "target_delay_ms", index
            )
            if delay:
                time.sleep(delay / 1000)
            self._tap_target(layout, target, index)
            # 指定目标完成后游戏会把手牌收回右下角；下一次出牌需重新展开。
            self._hand_expanded = False

    def _handle_attack(self, solution: Solution, step: dict, index: int) -> None:
        layout = self._require_layout(index)
        attacker_index = self._positive_int(
            step.get("attacker_index"), "attacker_index", index
        )
        ally_count = self._field_count(
            step.get("ally_count"), "ally", "ally_count", index
        )
        source = layout.indexed_point("ally_followers", ally_count, attacker_index)
        # 盘面解谜中的进化框底边可能无法拖动。沿用场位横坐标，从卡面中部起拖。
        if "puzzle_attack_row" in layout.fixed:
            source = (source[0], layout.fixed_point("puzzle_attack_row")[1])
        target = self._target_point(layout, step.get("target"), index)
        duration = self._milliseconds(step.get("duration_ms", 300), "duration_ms", index)
        self.logger.info(
            "攻击：当前己方随从 %d/%d，%s -> %s，目标=%s",
            attacker_index,
            ally_count,
            source,
            target,
            step.get("target", {}).get("type"),
        )
        self._require_success(
            select_battle(self.backend, source, target, duration, attack=True), index, "attack"
        )

    def _handle_select_target(
        self, solution: Solution, step: dict, index: int
    ) -> None:
        self._tap_target(self._require_layout(index), step.get("target"), index,
                         guided=solution.category == "tutorial")

    def _handle_select_hand_card(
        self, _solution: Solution, step: dict, index: int
    ) -> None:
        """Choose a card in the central hand-selection dialog of a pending effect."""
        layout = self._require_layout(index)
        hand_index = self._positive_int(step.get("hand_index"), "hand_index", index)
        count = self._positive_int(step.get("hand_count"), "hand_count", index)
        source_count = self._positive_int(
            step.get("source_hand_count", count), "source_hand_count", index
        )
        # 手牌数可能在护符详情切换到弃牌窗口期间变化。
        frame = None
        if step.get("discard"):
            frame = self.backend.wait_recognition_frame(DISCARD_PROMPT, 5_000, 200)
            if frame is None:
                raise SolutionError(f"第 {index} 步未识别到弃牌提示，停止选择手牌。")
        self._validate_hand_count(source_count, hand_index, index, frame=frame)
        self._require_success(
            self.backend.tap(*layout.indexed_point("hand_choices", count, hand_index)),
            index,
            "select_hand_card",
        )
        self._hand_expanded = False

    def _handle_fuse_card(self, solution: Solution, step: dict, index: int) -> None:
        """查看融合主体，只在识别到融合按钮后选择素材。"""
        source = self._hand_card_point(solution, step, index)
        guided = solution.category == "tutorial"
        button = TUTORIAL_FUSE if guided or self._pc_mouse else FUSE_BUTTON
        if not guided or not self.backend.wait_recognition(button, 900):
            if self._pc_mouse and not guided:
                # 展开时右侧卡也可能有“融合”。等旧按钮消失，避免点击上一张牌的详情。
                self._require_success(self.backend.clear_card_hover(), index, "移开融合前的悬停指针")
                if not self.backend.wait_recognition_gone(button, 1_500, 200):
                    raise SolutionError(f"第 {index} 步未能确认上一张牌的「融合」按钮已消失。")
            inspect = self.backend.inspect_card if guided or self._pc_mouse else self.backend.tap
            self._require_success(inspect(*source), index, "fuse_card")
        if "card_name" in step:
            name = step["card_name"]
            if not self.backend.tap_recognition(
                NAMED_FUSE_BUTTON, 5_000, expected_text=name, text_node=FUSION_CARD_NAME
            ):
                raise SolutionError(f"第 {index} 步未能点击「{name}」的融合按钮，已停止选择素材。")
        else:
            self._require_success(self.backend.tap_recognition(button, 5_000), index, "融合按钮")
        self._select_materials(step, index, guided=guided)

    def _handle_select_hand_cards(self, _solution: Solution, step: dict, index: int) -> None:
        """在多选弹窗中选择多张手牌，与单选后自动结算的 select_hand_card 分开。"""
        self._validate_hand_count(step["hand_count"], 1, index)
        self._select_materials(step, index)

    def _select_materials(self, step: dict, index: int, *, guided: bool = False) -> None:
        layout = self._require_layout(index)
        auto_confirm = step.get("auto_confirm", False)
        prompt = HAND_MULTI_PROMPT if auto_confirm else HAND_SELECTION_CONFIRM
        if guided:
            # 教学遮罩在选中指定素材后才会露出“决定”按钮。
            prompt = TUTORIAL_FUSION
        points = [
            layout.indexed_point("hand_choices", step["choice_count"], choice)
            for choice in step["choice_indices"]
        ]
        self._require_success(
            self.backend.wait_recognition(prompt, 5_000), index, "选牌窗口"
        )
        if guided and "material_prompt" in step:
            self._require_success(
                self.backend.wait_tutorial_prompt(step["material_prompt"]), index, "等待融合素材指引"
            )
        # 按钮早于候选牌出现，尤其是仅剩一张可选素材时。
        time.sleep(0.7)
        for point in points:
            self._require_success(self.backend.tap(*point), index, "选择卡牌")
            time.sleep(1.0 if guided else 0.4)
        # 弹窗关闭后，主战者立绘也可能满足颜色条件。只点击同一帧里亮起的“决定”。
        if not auto_confirm and not self.backend.tap_recognition(HAND_SELECTION_ENABLED, 3_000, 200):
            raise SolutionError(f"第 {index} 步确认选牌失败，未能点击亮起的「决定」按钮。")
        self._require_success(
            self.backend.wait_recognition_gone(prompt, 5_000), index, "等待选牌结算"
        )
        self._hand_expanded = False

    def _handle_select_choice(
        self, _solution: Solution, step: dict, index: int
    ) -> None:
        layout = self._require_layout(index)
        choice_index = self._positive_int(
            step.get("choice_index"), "choice_index", index
        )
        choice_count = self._positive_int(
            step.get("choice_count"), "choice_count", index
        )
        point = layout.indexed_point("choices", choice_count, choice_index)
        self._require_success(
            self.backend.tap(*point), index, "select_choice"
        )
        # 模式选择完成后回到盘面，手牌会收回右下角。
        self._hand_expanded = False

    def _handle_evolve(self, solution: Solution, step: dict, index: int) -> None:
        layout = self._require_layout(index)
        evolution_type = step.get("evolution_type", "normal")
        evolution_nodes = evolution_buttons(both_sides=self._pc_mouse or solution.category == "tutorial")
        if evolution_type not in evolution_nodes:
            raise SolutionError(
                f"第 {index} 步 evolution_type 必须是 normal 或 super"
            )
        point = self._target_point(layout, step.get("target"), index)
        self._require_success(self.backend.open_card_details(*point), index, "evolve")

        def missing_button() -> None:
            button = "超进化" if evolution_type == "super" else "进化"
            raise SolutionError(
                f"第 {index} 步 evolve 执行失败，未识别到「{button}」按钮。{_CARD_INFO_HINT}"
            )

        detail_delay = self._milliseconds(
            step.get("detail_delay_ms", 500), "detail_delay_ms", index
        )
        if detail_delay:
            time.sleep(detail_delay / 1000)
        self._require_success(
            self.backend.tap_recognition(
                evolution_nodes[evolution_type],
                self._milliseconds(
                    step.get("evolution_timeout_ms", 5_000),
                    "evolution_timeout_ms",
                    index,
                ),
                on_timeout=missing_button if self._pc_mouse else None,
            ),
            index,
            "evolve",
        )
        self._hand_expanded = False

    def _handle_activate_amulet(
        self, _solution: Solution, step: dict, index: int
    ) -> None:
        layout = self._require_layout(index)
        amulet_index = self._positive_int(
            step.get("amulet_index"), "amulet_index", index
        )
        ally_count = self._positive_int(
            step.get("ally_count"), "ally_count", index
        )
        self._require_success(
            self.backend.open_card_details(
                *layout.indexed_point(
                    "ally_followers", ally_count, amulet_index
                )
            ),
            index,
            "activate_amulet",
        )
        detail_delay = self._milliseconds(
            step.get("detail_delay_ms", 500), "detail_delay_ms", index
        )
        if detail_delay:
            time.sleep(detail_delay / 1000)
        self._handle_confirm_activation(_solution, step, index)
        target = step.get("target")
        if target is not None:
            target_delay = self._milliseconds(
                step.get("target_delay_ms", 600), "target_delay_ms", index
            )
            if target_delay:
                time.sleep(target_delay / 1000)
            self._tap_target(layout, target, index)

    def _handle_confirm_activation(self, solution: Solution, step: dict, index: int) -> None:
        # Guided tutorials already opened the details. A second tap would close them.
        self._require_success(
            self.backend.tap_recognition(
                TUTORIAL_ACTIVATE if self._pc_mouse or solution.category == "tutorial" else ACTIVATE_BUTTON,
                self._milliseconds(
                    step.get("activation_timeout_ms", 5_000),
                    "activation_timeout_ms",
                    index,
                ),
            ),
            index,
            step["action"],
        )
        self._hand_expanded = False
        # 详情栏和确认框都有「启动」按钮。只检查弹窗，避免把后续选目标的点击发给它。
        if not self.backend.confirm_activation_if_shown():
            raise SolutionError(
                f"第 {index} 步未能确认「是否启动？」弹窗状态，已停止操作。"
                "可在游戏的「设置 → 对战」中取消勾选「启动前确认」，然后重新进入关卡。"
            )

    def _handle_end_turn(
        self, _solution: Solution, _step: dict, index: int
    ) -> None:
        layout = self._require_layout(index)
        # 等短暂的卡牌说明自行收起。仅在超时后仍能确认遮挡时提示检查设置。
        if self._pc_mouse and not self.backend.wait_recognition_gone(END_TURN_CARD_INFO, 1_500, 200):
            if not self.backend.is_stopping() and self.backend.verify(END_TURN_CARD_INFO):
                raise SolutionError(
                    f"第 {index} 步卡牌信息窗口挡住了「结束回合」按钮，已停止执行。{_CARD_INFO_HINT}"
                    "请将鼠标移到战场空白处，确认窗口收起后重新进入关卡。"
                )
            raise SolutionError(f"第 {index} 步未能确认「结束回合」按钮是否可见。")
        self._require_success(
            self.backend.tap(*layout.fixed_point("end_turn")), index, "end_turn"
        )
        # Both puzzles and tutorial free play can end with unused cards or attacks.
        if self.backend.wait_recognition(BATTLE_END_CONFIRM, 1800, 200):
            self._require_success(
                self.backend.tap_recognition(BATTLE_END_CONFIRM, 1500), index, "确认结束回合"
            )
            self._require_success(
                self.backend.wait_recognition_gone(BATTLE_END_CONFIRM, 3000), index, "等待结束回合确认消失"
            )

    def _handle_skip_dialogue(
        self, _solution: Solution, step: dict, index: int
    ) -> None:
        layout = self._require_layout(index)
        node = step.get("pipeline_node", TUTORIAL_LEADER_OPERABLE)
        if not isinstance(node, str) or not node:
            raise SolutionError(f"第 {index} 步 pipeline_node 必须是非空字符串")
        max_clicks = self._positive_int(step.get("max_clicks", 30), "max_clicks", index)
        stable_hits = self._positive_int(
            step.get("stable_hits", 2), "stable_hits", index
        )
        if max_clicks > 100:
            raise SolutionError(f"第 {index} 步 max_clicks 不能超过 100")
        if stable_hits > 5:
            raise SolutionError(f"第 {index} 步 stable_hits 不能超过 5")
        interval = self._milliseconds(
            step.get("interval_ms", 500), "interval_ms", index
        )
        ready_grace_ms = self._milliseconds(
            step.get("ready_grace_ms", 0), "ready_grace_ms", index
        )
        click_x, click_y = layout.fixed_point("dialog_advance")
        self._require_success(
            self.backend.skip_dialogue(
                node,
                click_x,
                click_y,
                max_clicks,
                interval,
                stable_hits,
                ready_grace_ms,
            ),
            index,
            "skip_dialogue",
        )

    def _handle_replay_mumu_script(
        self, _solution: Solution, step: dict, index: int
    ) -> None:
        script_name = step.get("script_name")
        if not isinstance(script_name, str) or not script_name:
            raise SolutionError(f"第 {index} 步 script_name 必须是非空字符串")
        self._require_success(
            self.backend.replay_mumu_script(script_name),
            index,
            "replay_mumu_script",
        )

    @staticmethod
    def _milliseconds(
        value: object, field: str, index: int, *, required: bool = False
    ) -> int:
        if value is None and required:
            raise SolutionError(f"第 {index} 步缺少必填字段 {field}")
        if not isinstance(value, int) or not 0 <= value <= 30_000:
            raise SolutionError(f"第 {index} 步 {field} 必须在 0 到 30000 毫秒之间")
        return value

    @staticmethod
    def _positive_int(value: object, field: str, index: int) -> int:
        if not isinstance(value, int) or value < 1:
            raise SolutionError(f"第 {index} 步 {field} 必须是正整数")
        return value

    @staticmethod
    def _non_negative_int(value: object, field: str, index: int) -> int:
        if not isinstance(value, int) or value < 0:
            raise SolutionError(f"第 {index} 步 {field} 必须是非负整数")
        return value

    def _require_layout(self, index: int) -> BoardLayout:
        if self.layout is None:
            raise SolutionError(f"第 {index} 步需要加载棋盘布局")
        return self.layout

    def _validate_hand_count(
        self, authored_count: int, hand_index: int, index: int, *, frame: Any | None = None
    ) -> int:
        observed = self.backend.read_hand_count() if frame is None else self.backend.read_hand_count(frame=frame)
        if observed is None:
            return authored_count
        if observed < hand_index:
            raise SolutionError(
                f"第 {index} 步实时手牌只有 {observed} 张，无法选择第 {hand_index} 张"
            )
        if observed != authored_count:
            raise SolutionError(
                f"第 {index} 步实时手牌为 {observed} 张，与脚本预期的 "
                f"{authored_count} 张不一致；上一动作可能未成功结算"
            )
        return observed

    def _field_count(
        self, value: object, side: str, field: str, index: int
    ) -> int:
        if value is not None:
            return self._positive_int(value, field, index)
        observed = self.backend.read_follower_count(side)
        if observed is None:
            raise SolutionError(f"第 {index} 步未能识别实时场上随从数量: {side}")
        return observed

    def _observe_hand_expanded(
        self, layout: BoardLayout, hand_count: int
    ) -> bool | None:
        # 始终探测最左侧展开卡位，避免右侧收拢牌扇与目标牌位重叠而误判。
        return self.backend.hand_is_expanded(
            layout.indexed_point("hand", hand_count, 1)
        )

    def _tap_target(self, layout: BoardLayout, target: object, index: int, *, guided: bool = False) -> None:
        point = self._target_point(layout, target, index)
        # PC 鼠标和教学高亮框可能不接受卡面底端的点击。保留场位横坐标，点随从图像中部。
        if (guided or self._pc_mouse) and isinstance(target, dict) and target.get("type") == "ally_follower":
            point = (point[0], layout.fixed_point("puzzle_attack_row")[1])
        self._require_success(self.backend.tap(*point), index, "select_target")

    def _target_point(self, layout: BoardLayout, target: object, index: int) -> tuple[int, int]:
        if not isinstance(target, dict):
            raise SolutionError(f"第 {index} 步 target 必须是对象")
        target_type = target.get("type")
        fixed_targets = {
            "enemy_leader": "enemy_leader",
            "ally_leader": "ally_leader",
        }
        if target_type in fixed_targets:
            return layout.fixed_point(fixed_targets[target_type])

        indexed_targets = {
            "enemy_follower": "enemy_followers",
            "ally_follower": "ally_followers",
        }
        if target_type in indexed_targets:
            target_index = self._positive_int(target.get("index"), "target.index", index)
            side = "enemy" if target_type == "enemy_follower" else "ally"
            target_count = self._field_count(
                target.get("count"), side, "target.count", index
            )
            return layout.indexed_point(
                indexed_targets[target_type], target_count, target_index
            )
        raise SolutionError(f"第 {index} 步包含未知目标类型: {target_type!r}")

    @staticmethod
    def _require_success(success: bool, index: int, action: str) -> None:
        if not success:
            raise SolutionError(f"第 {index} 步 {action} 执行失败")

    @staticmethod
    def _point(solution: Solution, step: dict, field: str, index: int) -> tuple[int, int]:
        value = step.get(field)
        if isinstance(value, str):
            try:
                return solution.points[value]
            except KeyError as exc:
                raise SolutionError(f"第 {index} 步引用了未知坐标点: {value}") from exc
        if (
            isinstance(value, list)
            and len(value) == 2
            and all(isinstance(coordinate, int) for coordinate in value)
        ):
            return value[0], value[1]
        raise SolutionError(f"第 {index} 步 {field} 必须是坐标点名称或 [x, y]")
