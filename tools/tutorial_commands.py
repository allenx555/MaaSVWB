"""Convert a decoded BattleTutorial snapshot to reviewable, non-executable outlines."""
from __future__ import annotations

import argparse
from collections import defaultdict
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
KEY = re.compile(r"BTT_\d+(?:_\d+)*")
PLATFORM = re.compile(r"<platform def=(\S+) pc=([^>]+)>")
ACTIONS = {
    1: "play_card", 5: "end_turn", 6: "attack", 7: "confirm_activation", 8: "evolve", 16: "mulligan",
    20: "use_extra_energy", 28: "select_target", 31: "inspect_card", 32: "fuse_card",
    35: "select_choice", 36: "open_battle_record", 38: "show_spellboost",
    43: "show_battle_info", 45: "inspect_invocation",
}


def outline(rows: list[list], labels: dict[str, str]) -> dict:
    # The engine also uses the play/attack opcodes to construct the initial board.
    # Only the section starting at the title (71) belongs to the visible lesson.
    rows = sorted(rows, key=lambda r: r[0])
    starts = [i for i, row in enumerate(rows) if row[2] == 71]
    if len(starts) != 1:
        raise ValueError("教程必须有唯一的开场标题指令")
    start = starts[0]
    steps = []
    prompts = []
    review = []
    free = False
    fusion = None
    focus = None
    for command, _, kind, *args in rows[start:]:
        # Only a dialogue (54) can separate the selection from its highlight.
        # Never carry a hint across a move, including a fusion material pick.
        hint = focus
        if kind != 54:
            focus = (kind, args) if kind in (10, 21) and args[:1] == ["ON"] else None
        if kind in (71, 54, 4):
            for key in KEY.findall(" ".join(args)):
                text = labels[key].replace("\r", "").replace("\n", "")
                if "自由操作" in text:
                    free = True
                prompts.append({"command": command, "key": key, "touch": PLATFORM.sub(r"\1", text),
                                "mouse": PLATFORM.sub(r"\2", text)})
            continue
        if fusion is not None and not free and kind in (28, 34):
            # A single fuse_card includes all material selections and the final
            # confirmation. Preserve command IDs, never treat object IDs as slots.
            fusion["materials" if kind == 28 else "confirm"].append(
                {"command": command, "op": kind, "args": [a for a in args if a], "prompts": prompts})
            prompts = []
            if kind == 34:
                fusion = None
            continue
        if (kind not in ACTIONS or free
                or (kind == 31 and args[0] not in ("AllyHand", "AllyField", "AllyCrest"))
                or (kind == 36 and args[:1] != ["ON"])
                or (kind == 43 and args[:1] != ["Information"])
                or (kind == 45 and args[1:2] != ["Ally"])):
            # Includes highlights, effects, delays and as-yet unmapped instructions.
            review.append({"command": command, "op": kind, "args": [a for a in args if a]})
            continue
        action = {"command": command, "op": kind, "candidate": ACTIONS[kind],
                  "args": [a for a in args if a], "prompts": prompts}
        if kind == 31 and args[0] == "AllyCrest":
            action["candidate"] = "inspect_crest"
        elif kind == 8:
            action["evolution_type"] = "super" if "Super" in args else "normal"
        elif kind == 28 and args:
            if args[0] == "2:0":
                action["target"] = {"type": "enemy_leader"}
            elif hint:
                # Commands address an instance (instance:card), whereas a
                # highlight names the card and its occurrence (card:ordinal).
                zone, marked = hint
                card = args[0].partition(":")[2]
                if card and len(marked) >= 2 and marked[1].startswith(card + ":"):
                    if zone == 10:
                        action["candidate"] = "select_hand_card"
                    elif len(marked) >= 3 and marked[2] in ("Ally", "Oppo"):
                        side = "ally" if marked[2] == "Ally" else "enemy"
                        action["target"] = {"type": side + "_follower"}
        elif kind == 32:
            action.update(materials=[], confirm=[])
            fusion = action
        elif kind == 35:
            action["choice_index"] = int(args[0]) + 1
        elif kind == 6 and args[1] == "2:0":
            action["target"] = {"type": "enemy_leader"}
        steps.append(action)
        if kind == 16:
            steps.append({"command": command, "op": kind, "candidate": "confirm_mulligan",
                          "args": [], "prompts": []})
        prompts = []
    if fusion is not None:
        raise ValueError("融合缺少确认指令")
    if free:
        steps.append({"candidate": "wait_free_play", "prompts": prompts})
        prompts = []
    return {"visible_from": rows[start][0], "steps": steps, "ending": prompts,
            "free_play": free, "review": review}


def load_outlines(tables: Path, items: list[dict]) -> dict[str, dict]:
    def read(name: str) -> list:
        return json.loads((tables / f"{name}.json").read_text(encoding="utf-8-sig"))

    menu = {row[0]: row for row in read("BattleTutorialMenuList")}
    leaves = menu.keys() - {row[2] for row in menu.values()}
    ids = {item["tutorial_id"] for item in items}
    if ids != leaves or len(ids) != len(items):
        raise ValueError(f"教程目录有重复或与菜单不一致：差异 {sorted(ids ^ leaves)}")
    scripts = {r[0]: r[1] for r in read("BattleTutorial")}
    commands = defaultdict(list)
    for r in read("BattleTutorialCommand"):
        commands[r[1]].append(r)
    labels = {r["Id"]: r["Text"] for r in read("MasterTextLabel")
              if r["Id"].startswith(("BTT_", "Tutorial_BattleList_Title_"))}
    results = {}
    for item in items:
        key = item["tutorial_id"]
        name = labels[f"Tutorial_BattleList_Title_{key}"]
        if item["name"].split(" · ")[0] != name:
            raise ValueError(f"{key}: 目录名称应为 {name}")
        parent = menu[key][2]
        group = labels[f"Tutorial_BattleList_Title_{parent}"] if parent else None
        if item.get("group") != group:
            raise ValueError(f"{key}: 目录分组应为 {group}")
        results[item["id"]] = {"tutorial_id": key, "script_id": scripts[key], "name": item["name"],
                               **outline(commands[scripts[key]], labels)}
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tables", type=Path, help="已解码的 decoded/tables 目录")
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts" / "tutorial-drafts")
    parser.add_argument("--id", action="append", type=int, help="只导出指定教程编号，可以重复")
    args = parser.parse_args()
    catalog = json.loads((ROOT / "assets/catalog/tutorial_catalog.json").read_text(encoding="utf-8"))
    results = load_outlines(args.tables, catalog["items"])
    if args.id and set(args.id) - {v["tutorial_id"] for v in results.values()}:
        parser.error("指定编号不在对战教程目录中")
    if args.output.resolve().is_relative_to((ROOT / "assets").resolve()):
        parser.error("候选稿不可直接写入正式资源")
    args.output.mkdir(parents=True, exist_ok=True)
    for name, data in results.items():
        if not args.id or data["tutorial_id"] in args.id:
            (args.output / f"{name}.draft.json").write_text(
                json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"已核对 {len(results)} 关，导出 {len(set(args.id or results))} 份候选稿：{args.output}")


if __name__ == "__main__":
    main()
