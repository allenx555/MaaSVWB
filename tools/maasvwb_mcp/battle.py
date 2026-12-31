"""One already-open match. The MCP client chooses every action on a fresh view."""
from __future__ import annotations

import time
from dataclasses import asdict, dataclass

import numpy as np

from battle_engine.observer import ObservedHandCard, normalize_card_name, recognition_results_to_hand_texts
from battle_engine.repository import CardCatalogRepository
from pipeline_nodes import (
    BATTLE_DEFEAT, BATTLE_END_CONFIRM, BATTLE_EXTRA_ENERGY, BATTLE_MULLIGAN, BATTLE_MULLIGAN_NAMES,
    BATTLE_OPPONENT_TURN, BATTLE_PLAYER_TURN, BATTLE_TURN_ORDER, BATTLE_VICTORY, DUNGEON_REPLAY,
    DUNGEON_RETURN, EVOLVE_BUTTON, PUZZLE_OPERABLE, SUPER_EVOLVE_BUTTON, TUTORIAL_EVOLVE,
    TUTORIAL_MULLIGAN_READY, TUTORIAL_SUPER_EVOLVE,
)
from routine.device import Cancelled, uses_pc_mouse
from runtime import tutorial
from runtime.backend import MaaBackend, ObservedBoardState
from runtime.battle_runner import BattleOutcome, Settlement, recognize_outcome
from runtime.hand_observer import CostHandObserver

from . import ROOT
from .observation import check_regions, frame_from

SETTLEMENT = Settlement("battle", BATTLE_VICTORY, BATTLE_DEFEAT)


@dataclass
class View:
    frame: np.ndarray
    phase: str
    outcome: str | None = None
    energy: tuple[int, int] | None = None
    hand_count: int | None = None
    board: ObservedBoardState | None = None
    extra: bool | None = None
    expanded: bool | None = None
    cards: tuple[ObservedHandCard, ...] = ()


class Battle:
    def __init__(self, backend: MaaBackend):
        self.backend = backend
        self.layout = backend.layout
        self.hand = CostHandObserver(backend, CardCatalogRepository.for_project(ROOT).load())
        self.exchanged: set[int] = set()
        self.confirmed = False
        self.started = False

    def _frame(self) -> np.ndarray:
        if self.backend.is_stopping():
            raise Cancelled()
        return frame_from(self.backend)

    def _snapshot(self) -> View:
        frame = self._frame()
        backend = self.backend
        outcome = recognize_outcome(backend, SETTLEMENT, frame)
        if outcome == BattleOutcome.UNKNOWN:
            return View(frame, "blocked")
        if outcome is not None:
            return View(frame, "ended", outcome.value)
        if backend.verify("识别_记牌器通用结算", frame) or (
                backend.verify(DUNGEON_RETURN, frame) and backend.verify(DUNGEON_REPLAY, frame)):
            return View(frame, "ended", BattleOutcome.SETTLED.value)
        if tutorial.panel(frame) or backend.probe(PUZZLE_OPERABLE, frame) is not False:
            return View(frame, "blocked")
        turn = backend.read_turn(frame)
        confirm = backend.probe(BATTLE_END_CONFIRM, frame)
        # read_turn prioritizes the player button if both labels are visible.
        if (turn == BATTLE_PLAYER_TURN or confirm) and backend.probe(BATTLE_OPPONENT_TURN, frame) is not False:
            return View(frame, "blocked")
        if confirm is not False:
            return View(frame, "end_confirm" if confirm and turn != BATTLE_OPPONENT_TURN else "blocked")
        mulligan = backend.probe(BATTLE_MULLIGAN, frame)
        if mulligan is None:
            return View(frame, "unknown")
        if mulligan:
            if self.confirmed and not self.started:
                return View(frame, "waiting")
            # A playable opening is enough to identify a new match even if the
            # turn-order label is unreadable. A stray “交换” alone stays blocked.
            ready = not turn and backend.verify(TUTORIAL_MULLIGAN_READY, frame)
            if self.started and (ready or backend.verify(BATTLE_TURN_ORDER, frame)):
                raise RuntimeError("已进入另一局换牌，原对战会话结束")
            return View(frame, "mulligan" if ready else "blocked")
        if turn == BATTLE_OPPONENT_TURN:
            return View(frame, "opponent")
        if turn != BATTLE_PLAYER_TURN:
            return View(frame, "unknown")
        energy = backend.read_energy_points(frame=frame)
        return View(frame, "player" if energy else "unknown", energy=energy)

    def _scene(self) -> View:
        view = self._snapshot()
        if view.phase != "ended":
            return view
        # Use the first two result frames even during a turn transition.
        time.sleep(.2)
        again = self._snapshot()
        if again.phase != "ended":
            return View(again.frame, "unknown")
        if again.outcome != view.outcome:
            again.outcome = BattleOutcome.SETTLED.value
        return again

    def read(self, wait_seconds: int = 0) -> View:
        if type(wait_seconds) is not int or not 0 <= wait_seconds <= 15:
            raise ValueError("等待时间须为 0～15 秒")
        deadline = time.monotonic() + wait_seconds
        while True:
            view = self._scene()
            if view.phase in ("player", "opponent"):
                self.started = True
            if view.phase in ("player", "mulligan", "blocked", "ended") or time.monotonic() >= deadline:
                break
            time.sleep(.4)
        if view.phase in ("player", "opponent"):
            self._read_board(view)
        return view

    def _read_board(self, view: View) -> None:
        frame = view.frame
        if view.phase == "opponent":
            view.energy = self.backend.read_energy_points(frame=frame)
        view.board = self.backend.observe_board_state(include_attacks=True, frame=frame)
        view.hand_count = self.backend.read_hand_count(frame=frame)
        view.extra = self.backend.probe(BATTLE_EXTRA_ENERGY, frame)
        if view.hand_count:
            hand = self.hand.read_battle_hand(frame, view.energy[0] if view.energy else 0,
                                              hand_count=view.hand_count)
            if hand:
                view.expanded, view.cards = hand.expanded, hand.cards

    def _rules(self, card_id: str | None) -> dict | None:
        # Most catalog entries provide a name only. Their placeholder cost,
        # targeting and effects must not become advice to the decision maker.
        card = self.hand.catalog.cards.get(card_id) if card_id else None
        if card is None or card.name_only:
            return None
        return dict(base_cost=card.base_cost, traits=sorted(card.traits), targets=sorted(card.allowed_targets),
                    effects={k: v for k, v in asdict(card.effects).items() if v})

    def describe(self, view: View) -> dict:
        data = {"phase": view.phase, "outcome": view.outcome}
        if view.phase == "mulligan":
            detail = self.backend.recognize(BATTLE_MULLIGAN_NAMES, frame=view.frame)
            titles = recognition_results_to_hand_texts(detail.filtered_results if detail and detail.hit else ())
            opening = []
            for i in range(1, 5):
                x, _ = self.layout.indexed_point("starting_hand", 4, i)
                matches = [t.text for t in titles if t.confidence >= .8 and not t.text.isdecimal()
                           and abs(t.center_x - x) < 90]
                title = matches[0] if len(matches) == 1 else None
                hit = self.hand.names.match(normalize_card_name(title), 1.0, .01) if title else None
                opening.append(dict(index=i, title=title, exchanged=i in self.exchanged,
                                    known_rules=self._rules(hit[0]) if hit else None))
            order = self.backend.recognize(BATTLE_TURN_ORDER, frame=view.frame)
            labels = {getattr(item, "text", "").strip() for item in order.filtered_results} if order and order.hit else set()
            return dict(data, opening=opening, turn_order=next(iter(labels)) if len(labels) == 1 else None)
        if view.phase not in ("player", "opponent"):
            return data
        health = self.backend.read_leader_health(hand_expanded=bool(view.expanded))
        return dict(data, energy=view.energy, extra_energy_available=view.extra, hand_count=view.hand_count,
                    expanded=view.expanded, board=asdict(view.board) if view.board else None,
                    health_two_samples=asdict(health) if health else None,
                    hand=[dict(index=c.card.hand_index, name=c.name, card_id=c.card.card_id, score=c.score,
                               cost=c.card.observed_cost, type=c.card.observed_type,
                               known_rules=self._rules(c.card.card_id)) for c in view.cards])

    def prepare(self, view: View, step: dict) -> View:
        """Check the command without input. A settled view ends the session before dispatch."""
        validate_action(step)
        action = step["action"]
        opening = action in ("mulligan", "confirm_mulligan")
        if view.phase != ("mulligan" if opening else "player"):
            raise ValueError("当前阶段不允许此动作，请刷新对战盘面")
        now = self._scene()
        if now.phase == "ended":
            return now
        if now.phase != view.phase or now.energy != view.energy:
            raise ValueError("回合、能量或场景已变化，请刷新对战盘面")
        if opening:
            check_regions(self.backend, view.frame, now.frame, ("mulligan_selection",))
            if step.get("index") in self.exchanged:
                raise ValueError("已选择交换该位置")
            return now
        self._read_board(now)
        regions = ("battle_board", "hand_and_board", "enemy_leader_health")
        check_regions(self.backend, view.frame, now.frame, regions)
        if (now.hand_count, now.expanded, now.extra) != (view.hand_count, view.expanded, view.extra):
            raise ValueError("手牌或额外能量已变化，请刷新对战盘面")
        if not now.board or not view.board or (
            now.board.ally_count, now.board.enemy_count, now.board.enemy_ward_indexes, now.board.ally_attacks
        ) != (
            view.board.ally_count, view.board.enemy_count, view.board.enemy_ward_indexes, view.board.ally_attacks
        ):
            raise ValueError("随从或守护变化或未识别，请刷新对战盘面")
        if action == "play_card":
            index = step["index"]
            if index > len(now.cards) or index > len(view.cards):
                raise ValueError("未确认展开的手牌位置")
            old, card = view.cards[index - 1], now.cards[index - 1]
            if not card.card.playable or old.card != card.card or abs(old.source[0] - card.source[0]) > 12:
                raise ValueError("手牌或费用变化、费用未知或能量不足")
        if action == "expand_hand" and (not now.hand_count or now.expanded is not False):
            raise ValueError("未确认有待展开的手牌")
        if action == "use_extra_energy" and (not now.extra or not now.energy or now.energy[0] > now.energy[1]):
            raise ValueError("未确认可用的额外能量")
        if action in ("attack", "evolve"):
            self._point(now, "ally_follower", step["index"])
        if action in ("attack", "select_target"):
            self._point(now, step["target"], step.get("target_index"))
        wards = now.board.enemy_ward_indexes
        if action == "attack" and wards and step.get("target_index") not in wards:
            raise ValueError("请先攻击敌方守护随从")
        # Hand OCR may take a substantial part of the last second of a turn.
        latest = self._scene()
        if latest.phase == "ended":
            return latest
        if latest.phase != "player":
            raise ValueError("输入前未确认可操作的己方回合")
        check_regions(self.backend, now.frame, latest.frame, regions)
        if latest.energy != now.energy:
            raise ValueError("输入前能量变化或未识别")
        if self.backend.read_hand_count(frame=latest.frame) != now.hand_count:
            raise ValueError("输入前手牌数量变化")
        if action == "use_extra_energy" and self.backend.probe(BATTLE_EXTRA_ENERGY, latest.frame) is not True:
            raise ValueError("输入前未确认额外能量按钮")
        return now

    def _point(self, view: View, target: str, index: int | None) -> tuple[int, int]:
        if target.endswith("_leader"):
            return self.layout.fixed_point(target)
        assert view.board and index is not None
        if target == "enemy_follower":
            centers = view.board.enemy_centers
            count = view.board.enemy_count
        else:
            peaks = self.backend._follower_stat_peaks("ally", frame=view.frame)
            centers = tuple(x + 46 for x in peaks or ())
            count = view.board.ally_count
        if len(centers) != count or index > count:
            raise ValueError("未确认目标随从位置")
        # Count followers, not amulets. Use observed badge centers for mixed boards.
        _, y = self.layout.indexed_point(target + "s", count, index)
        return centers[index - 1], y

    def dispatch(self, before: View, step: dict) -> tuple[View, str]:
        """All errors from here are terminal. Do not repeat an uncertain gesture."""
        backend = self.backend
        action = step["action"]
        if backend.is_stopping():
            raise Cancelled()
        if before.phase not in ("mulligan", "player"):
            raise ValueError("当前阶段不允许输入")
        if action == "mulligan":
            index = step["index"]
            x, y = self.layout.indexed_point("starting_hand", 4, index)
            _, dest = self.layout.fixed_point("mulligan_replace_anchor")
            require(backend.swipe(x, y, x, dest, 450), "换牌拖动失败")
            time.sleep(.45)
            require(backend.wait_changed(before.frame, (x - 60, y - 55, 120, 110), 1800, 36, 200),
                    "未确认起手卡牌移走")
            self.exchanged.add(index)
            return self.read(), "slot_changed"
        if action == "confirm_mulligan":
            require(backend.tap(*self.layout.fixed_point("mulligan_confirm")), "换牌决定失败")
            # The other player can still be choosing. Never enable a second
            # confirmation, even if the same selection remains on screen.
            self.confirmed = True
            after = self.read(wait_seconds=3)
            return after, "mulligan_finished" if self.started else "dispatched"
        if action == "end_turn":
            require(backend.tap(*self.layout.fixed_point("end_turn")), "结束回合失败")
            return self._transition(before, action)
        if action == "use_extra_energy":
            require(backend.tap(*self.layout.fixed_point("extra_energy")), "额外能量操作失败")
            return self._transition(before, action)
        if action == "expand_hand":
            require(backend.tap(*self.layout.fixed_point("hand_expand")), "展开手牌失败")
        elif action == "play_card":
            x, y = before.cards[step["index"] - 1].source
            require(backend.swipe(x, y, *self.layout.fixed_point("play_area"), 350), "出牌拖动失败")
            require(backend.clear_card_hover(), "移开悬停指针失败")
        elif action == "attack":
            source = self._point(before, "ally_follower", step["index"])
            target = self._point(before, step["target"], step.get("target_index"))
            require(backend.swipe(*source, *target, 350), "攻击拖动失败")
        elif action == "select_target":
            point = self._point(before, step["target"], step.get("target_index"))
            if step["target"] == "ally_follower" and uses_pc_mouse():
                point = point[0], self.layout.fixed_point("puzzle_attack_row")[1]
            require(backend.tap(*point), "选择目标失败")
        elif action == "evolve":
            point = self._point(before, "ally_follower", step["index"])
            require(backend.open_card_details(*point), "打开进化详情失败")
            time.sleep(.4)
            normal = step.get("evolution_type", "normal") == "normal"
            node = (TUTORIAL_EVOLVE if normal else TUTORIAL_SUPER_EVOLVE) if uses_pc_mouse() else (
                EVOLVE_BUTTON if normal else SUPER_EVOLVE_BUTTON)
            # The turn may expire while the card details are opening.
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline:
                panel = self._scene()
                if panel.phase == "ended":
                    return panel, "ended"
                if panel.phase != "player" or panel.energy != before.energy:
                    raise RuntimeError("进化前未确认原己方回合")
                detail = backend.recognize(node, frame=panel.frame)
                if detail and detail.hit and detail.box is not None:
                    box = detail.box
                    require(backend.tap(box.x + box.w // 2, box.y + box.h // 2), "点击进化按钮失败")
                    break
                time.sleep(.25)
            else:
                raise RuntimeError("未确认进化按钮")
        else:
            raise ValueError("不支持的对战动作")
        time.sleep(.8)
        after = self.read()
        if after.phase == "ended":
            return after, "ended"
        if action == "expand_hand" and after.expanded:
            return after, "hand_expanded"
        if action == "play_card" and before.hand_count and after.hand_count == before.hand_count - 1:
            return after, "hand_count_decreased"
        return after, "dispatched"

    def _transition(self, before: View, action: str) -> tuple[View, str]:
        # Only the confirmation belonging to our own end-turn press is actionable.
        deadline = time.monotonic() + 12
        confirmed = False
        while time.monotonic() < deadline:
            time.sleep(.4)
            now = self._scene()
            if action == "end_turn" and now.phase == "end_confirm" and not confirmed:
                now = self._scene()
                if now.phase == "end_confirm":
                    self._confirm_end_turn(now.frame)
                    confirmed = True
                    continue
            if now.phase == "ended":
                return now, "ended"
            if now.phase == "blocked":
                raise RuntimeError("操作后出现异常提示或场景不明确，停止会话")
            if now.phase not in ("opponent", "player"):
                continue
            if action == "use_extra_energy":
                assert before.energy
                if now.phase == "opponent":
                    raise RuntimeError("使用额外能量后已进入对方回合，无法确认结果")
                if now.energy != (before.energy[0] + 1, before.energy[1]):
                    continue
                evidence = "energy_increased"
            else:
                assert before.energy
                if now.phase != "opponent" and not (
                    now.energy and now.energy[1] > before.energy[1] and now.energy[0] == now.energy[1]
                ):
                    continue
                evidence = "turn_changed"
            self._read_board(now)
            return now, evidence
        raise RuntimeError(f"{action} 已派发，未确认状态转换，停止会话以避免重复输入")

    def _confirm_end_turn(self, frame: np.ndarray) -> None:
        # The shared detector accepts substrings, including unrelated dialog labels.
        detail = self.backend.recognize(BATTLE_END_CONFIRM, frame=frame)
        hits = detail.filtered_results if detail and detail.hit else ()
        if not detail or detail.box is None or len(hits) != 1:
            raise RuntimeError("结束回合确认按钮不明确")
        label = "".join(getattr(hits[0], "text", "").split())
        if label not in ("结束", "結束", "结束回合", "結束回合") or getattr(hits[0], "score", 0) < .8:
            raise RuntimeError("结束回合确认按钮不明确")
        box = detail.box
        require(self.backend.tap(box.x + box.w // 2, box.y + box.h // 2), "确认结束失败")


def require(ok: bool, message: str) -> None:
    if not ok:
        raise RuntimeError(message)


def validate_action(step: dict) -> None:
    """Enforce the semantic allowlist inside the worker as well as at the MCP boundary."""
    limits = {"mulligan": 4, "attack": 5, "evolve": 5, "play_card": 9}
    action = step.get("action")
    fields = {"action"}
    if action in limits:
        index = step.get("index")
        if type(index) is not int or not 1 <= index <= limits[action]:
            raise ValueError(f"{action} 需要有效的 index")
        fields.add("index")
    elif action not in ("confirm_mulligan", "use_extra_energy", "expand_hand", "end_turn", "select_target"):
        raise ValueError("不支持的对战动作")
    if action in ("attack", "select_target"):
        target = step.get("target")
        if target not in ("enemy_follower", "enemy_leader", "ally_follower", "ally_leader"):
            raise ValueError("需要有效的 target")
        if action == "attack" and not target.startswith("enemy_"):
            raise ValueError("攻击目标必须为敌方")
        fields.add("target")
        if target.endswith("_follower"):
            index = step.get("target_index")
            if type(index) is not int or not 1 <= index <= 5:
                raise ValueError("需要有效的 target_index")
            fields.add("target_index")
    if action == "evolve":
        if step.get("evolution_type", "normal") not in ("normal", "super"):
            raise ValueError("未知的进化类型")
        fields.add("evolution_type")
    if step.keys() - fields:
        raise ValueError("对战动作包含无关参数")
