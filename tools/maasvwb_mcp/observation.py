"""Named regions, game observations and evidence from the active Maa callback."""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
from PIL import Image

from battle_engine.repository import CardCatalogRepository
from pipeline_nodes import (
    BATTLE_MULLIGAN, BATTLE_OPPONENT_TURN, BATTLE_PLAYER_TURN, DUNGEON_LIST,
    PUZZLE_GOAL, PUZZLE_LIST, PUZZLE_OPERABLE, PUZZLE_REWARD,
    TUTORIAL_LEADER_OPERABLE, TUTORIAL_LIST, TUTORIAL_MULLIGAN_READY, TUTORIAL_REWARD,
)
from runtime import tutorial
from runtime.backend import MaaBackend
from runtime.hand_observer import HandObserver
from runtime.puzzle_identity import PuzzleIdentity
from solution_engine.models import Solution

from . import ROOT

SCENES = {
    "puzzle_list": PUZZLE_LIST, "tutorial_list": TUTORIAL_LIST, "puzzle_goal": PUZZLE_GOAL,
    "puzzle_reward": PUZZLE_REWARD, "tutorial_reward": TUTORIAL_REWARD, "puzzle_battle": PUZZLE_OPERABLE,
    "tutorial_battle": TUTORIAL_LEADER_OPERABLE, "dungeon_list": DUNGEON_LIST, "mulligan": BATTLE_MULLIGAN,
}


def frame_from(backend: MaaBackend) -> np.ndarray:
    frame = backend.capture_frame()
    if frame is None or frame.shape != (720, 1280, 3):
        raise RuntimeError("没有取得有效的 1280×720 游戏截图")
    return frame


def png(frame: np.ndarray, path: Path) -> str:
    # MaaFramework supplies BGR pixels. Replace the last frame only after encoding.
    temp = path.with_suffix(".tmp")
    Image.fromarray(frame[:, :, ::-1]).save(temp, format="PNG", compress_level=2)
    temp.replace(path)
    return path.name


def difference(before: np.ndarray, after: np.ndarray) -> float:
    return round(float(np.abs(before[::4, ::4].astype(np.int16) - after[::4, ::4]).mean()), 3)


@dataclass(frozen=True)
class PauseBoard:
    hand: int | None
    energy: tuple[int, int] | None
    turn: str | None
    ally: int | None
    enemy: int | None

    @classmethod
    def read(cls, backend: MaaBackend, frame: np.ndarray) -> PauseBoard:
        return cls(backend.read_hand_count(frame=frame), backend.read_energy_points(frame=frame),
                   backend.read_turn(frame), backend.read_follower_count("ally", frame=frame),
                   backend.read_follower_count("enemy", frame=frame))


def check_regions(backend: MaaBackend, paused: np.ndarray, current: np.ndarray,
                  regions: tuple[str, ...] = ("battle_board", "hand_and_board")) -> None:
    # A single replaced card can have little effect on the average of the whole screen.
    # Compare roughly 80 px tiles inside the configured play areas, ignoring the rest of the UI.
    for name in regions:
        x, y, w, h = backend.layout.region(name)
        if x < 0 or y < 0 or x + w > current.shape[1] or y + h > current.shape[0]:
            raise ValueError(f"局部检查区域越界，请核对 {name}")
        before = paused[y:y+h:4, x:x+w:4].astype(np.int16)
        after = current[y:y+h:4, x:x+w:4]
        delta = np.abs(before - after)
        for row in np.array_split(delta, max(1, h // 80)):
            if any(tile.mean() > 24 for tile in np.array_split(row, max(1, w // 80), axis=1)):
                raise ValueError(f"暂停后局部画面变化，拒绝继续，请核对 {name}")


def _check_follower(backend: MaaBackend, frame: np.ndarray, side: str, visible: int | None,
                    index: int, slots: int | None) -> None:
    if not visible or (slots is None and index > visible):
        raise ValueError("无法确认动作所需的随从")
    if slots is None or slots == visible:
        return
    # Authored slots include amulets. When the counts differ, require a stat badge at
    # the actual addressed position, using the same centre offset as observe_board_state.
    if visible < slots:
        x, _ = backend.layout.indexed_point(f"{side}_followers", slots, index)
        peaks = backend._follower_stat_peaks(side, frame=frame)
        if peaks and any(abs(peak + 46 - x) <= 40 for peak in peaks):
            return
    raise ValueError("随从位置与动作预期不符")


def _check_action(backend: MaaBackend, frame: np.ndarray, board: PauseBoard, step: dict) -> None:
    action = step["action"]
    if board.turn == BATTLE_OPPONENT_TURN and action not in ("wait", "verify", "read_energy", "wait_free_play"):
        raise ValueError("当前为对方回合，拒绝输入")
    if "hand_count" in step and board.hand != step.get("source_hand_count", step["hand_count"]):
        raise ValueError("无法确认动作所需的手牌数")
    if action == "attack":
        _check_follower(backend, frame, "ally", board.ally, step["attacker_index"], step.get("ally_count"))
    # A play or an amulet can change the field before the target prompt opens.
    target = step.get("target")
    if action in ("attack", "evolve", "select_target", "inspect_card") and target:
        if target["type"].endswith("_follower"):
            side = target["type"].split("_")[0]
            visible = board.ally if side == "ally" else board.enemy
            _check_follower(backend, frame, side, visible, target["index"], target.get("count"))


def _require_instruction(backend: MaaBackend, solution: Solution, index: int,
                         paused: np.ndarray, current: np.ndarray) -> None:
    # wait_tutorial_prompt may advance dialogue. A manual preflight must be read-only.
    step = solution.steps[index - 1] if 1 <= index <= len(solution.steps) else None
    prompt = step.get("tutorial_prompt") if step else None
    if not prompt or backend.probe(BATTLE_MULLIGAN, current) is not False:
        raise ValueError("未确认目标教程的操作指引，拒绝手动输入")
    previous = None
    for frame in (paused, current):
        panel = tutorial.panel(frame)
        if not panel or panel[2]:
            raise ValueError("请在目标教程的操作指引出现后再试做")
        text = tutorial._text(backend, frame, panel[0], panel[1])
        if not text or not re.search(prompt, text) or (previous is not None and text != previous):
            raise ValueError(f"教学指引与目标教程第 {index} 步不符或已变化")
        previous = text


def require_current(backend: MaaBackend, solution: Solution, paused: np.ndarray, current: np.ndarray,
                    *, baseline: PauseBoard, next_step: int, manual: dict | None = None) -> None:
    finishing = manual is None and next_step > len(solution.steps)
    if finishing:
        # The last step may have transitioned to the reward or list while paused.
        terminal = ((PUZZLE_LIST, PUZZLE_REWARD) if solution.category == "puzzle"
                    else (TUTORIAL_LIST, TUTORIAL_REWARD))
        if any(backend.verify(node, current) for node in terminal):
            return
    if difference(paused, current) > 12:
        raise ValueError("暂停后画面明显变化，拒绝继续，请重新确认关卡")
    if solution.category == "puzzle":
        if not backend.verify(PUZZLE_OPERABLE, current):
            raise ValueError("无法确认可操作盘面")
        PuzzleIdentity.for_solution(solution).require_title(backend, current)
    elif manual is not None:
        _require_instruction(backend, solution, next_step, paused, current)
    elif 1 < next_step <= len(solution.steps) and solution.steps[next_step - 1]["action"] == "confirm_mulligan":
        if not (solution.steps[next_step - 2]["action"] == "mulligan"
                and backend.verify(BATTLE_MULLIGAN, current)
                and backend.verify(TUTORIAL_MULLIGAN_READY, current)):
            raise ValueError("未确认教程换牌决定按钮")
    elif not (tutorial.panel(current) or backend.verify(TUTORIAL_LEADER_OPERABLE, current)):
        raise ValueError("未确认教程面板或可操作状态")
    if finishing:
        return
    check_regions(backend, paused, current)
    board = PauseBoard.read(backend, current)
    if board != baseline:
        raise ValueError("暂停后手牌、能量、回合或随从数量变化，拒绝继续")
    step = manual if manual is not None else solution.steps[next_step - 1]
    # Guided playback first synchronizes dialogue. Its hand is often still obscured here.
    if manual is not None or not step.get("tutorial_prompt"):
        _check_action(backend, current, board, step)


def board_state(backend: MaaBackend, frame: np.ndarray) -> dict:
    turn = {BATTLE_PLAYER_TURN: "player", BATTLE_OPPONENT_TURN: "opponent"}.get(backend.read_turn(frame) or "")
    board = backend.observe_board_state(include_attacks=True, frame=frame)
    return {"turn": turn, "energy": backend.read_energy_points(frame=frame),
            "hand_count": backend.read_hand_count(frame=frame), "board": asdict(board) if board else None}


def observe(backend: MaaBackend, folder: Path, op: str, name: str = "") -> dict:
    frame = frame_from(backend)
    if op == "region":
        if name != "full":
            x, y, w, h = backend.layout.region(name)
            frame = frame[y:y + h, x:x + w]
        return {"image": png(frame, folder / "region.png"), "region": name}
    if op == "recognition":
        if not name.startswith("识别_") or not backend.context.get_node_data(name):
            raise ValueError("只能测试已加载的识别节点")
        result = backend.recognize(name, frame=frame)
        findings = []
        for item in (getattr(result, "all_results", None) or ())[:30]:
            box = getattr(item, "box", None)
            if box is not None and hasattr(box, "x"):
                box = [box.x, box.y, box.w, box.h]
            findings.append({"text": getattr(item, "text", None), "score": getattr(item, "score", None),
                             "box": list(box) if box is not None else None})
        return {"node": name, "hit": result.hit if result is not None else None, "results": findings}
    if op == "prompt":
        panel = tutorial.panel(frame)
        if not panel:
            return {"visible": False, "text": None}
        x, y, advance = panel
        return {"visible": True, "advance": advance, "text": tutorial._text(backend, frame, x, y) or None}
    if op == "hand":
        reader = HandObserver(backend, CardCatalogRepository.for_project(ROOT).load())
        seen = reader.observe(frame)
        return {"hand_count": backend.read_hand_count(frame=frame), "complete": seen.complete,
                "reason": seen.reason, "cards": [
                    {"name": card.name, "source": card.source, "score": card.score,
                     "index": i if seen.complete else None, "cost": reader.card_cost(frame, card)}
                    for i, card in enumerate(seen.cards, 1)]}
    if op not in ("scene", "board"):
        raise ValueError("无效的观测请求")
    if op == "scene":
        turn = {BATTLE_PLAYER_TURN: "player", BATTLE_OPPONENT_TURN: "opponent"}.get(backend.read_turn(frame) or "")
        scene = next((key for key, node in SCENES.items() if backend.probe(node, frame) is True), None)
        return {"scene": scene or ("battle" if turn else None), "turn": turn}
    result = board_state(backend, frame)
    health = backend.read_leader_health()  # The existing reader needs two agreeing samples.
    return dict(result, health_two_samples=asdict(health) if health else None)
