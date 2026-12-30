"""Named regions, game observations and evidence from the active Maa callback."""
from __future__ import annotations

from dataclasses import asdict
from pathlib import Path

import numpy as np
from PIL import Image

from battle_engine.repository import CardCatalogRepository
from pipeline_nodes import (
    BATTLE_MULLIGAN, BATTLE_OPPONENT_TURN, BATTLE_PLAYER_TURN, DUNGEON_LIST,
    PUZZLE_GOAL, PUZZLE_LIST, PUZZLE_OPERABLE, PUZZLE_REWARD,
    TUTORIAL_LEADER_OPERABLE, TUTORIAL_LIST, TUTORIAL_REWARD,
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


def require_current(backend: MaaBackend, solution: Solution, paused: np.ndarray, current: np.ndarray,
                    *, finishing: bool = False) -> None:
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
    elif not (tutorial.panel(current) or backend.verify(TUTORIAL_LEADER_OPERABLE, current)
              or backend.verify(BATTLE_MULLIGAN, current)):
        raise ValueError("未确认教程面板或可操作状态")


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
