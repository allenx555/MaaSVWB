"""Prepare and validate a deck catalog from the current SV AiRENA Top 20."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import subprocess
import sys
import tempfile
import unicodedata
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]
BUNDLED = ROOT / "assets/decks/library.json"
POOL_PATH = ROOT / "tools/arena_card_pool.json"
OUTPUT = ROOT / "artifacts/arena-decks"
BEIJING = timezone(timedelta(hours=8))
LEADERBOARD = "https://api.sv-ai-arena.dev/api/leaderboard?scope=agents&page=1&pageSize=20"
PUBLISHED = "https://raw.githubusercontent.com/allenx555/MaaSVWB/refs/heads/deck-resources/library.json"
LIMIT = 20
# Recheck the Rotation pool against the new snapshot before enabling a new season.
SEASON = 11
ROTATION = {10000, 10006, 10007, 10008, 10009, 10010, 10011}
JOBS = ("", "エルフ", "ロイヤル", "ウィッチ", "ドラゴン", "ナイトメア", "ビショップ", "ネメシス")
LEADERS = ("", "精灵", "皇家护卫", "巫师", "龙族", "梦魇", "主教", "超越者")
TAG = "AI 竞技场"
Fingerprint = tuple[int, int, tuple[int, ...]]


@dataclass(frozen=True)
class Card:
    code: str
    job: int
    name: str


@dataclass(frozen=True)
class CardPool:
    by_code: dict[str, int]
    rotation: dict[int, Card]

    def fingerprint(self, code: str) -> Fingerprint:
        fmt, job, *hashes = code.split(".")
        return int(fmt), int(job), tuple(sorted(self.by_code[h] for h in hashes))


def pool_metadata(index: dict) -> dict:
    return {"season": SEASON, "sets": sorted(ROTATION), "snapshot": index["snapshot"],
            "variants_sha256": index["variants_sha256"]}


def rotation_codes(index: dict, variants: Path, by_code: dict[str, int]) -> dict[str, int]:
    """Keep just the normal print's code and class for each legal base card."""
    raw = variants.read_bytes()
    if hashlib.sha256(raw).hexdigest() != index["variants_sha256"]:
        raise ValueError("card_variants.csv 与当前卡牌索引的快照不一致，请核对 --variants")

    normal: dict[int, tuple[str, int]] = {}
    legal: set[int] = set()
    for row in csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline="")):
        if row["FoilType"] != "0":
            continue
        base = int(row["BaseCardId"])
        if by_code.get(row["HashId"]) != base:
            raise ValueError(f"短码和基础卡 ID 不一致，需更新索引 {base}")
        # A reprint can make an older base card legal. Keep its original hash.
        if int(row["CardSetId"]) in ROTATION:
            legal.add(base)
        if row["CardId"] == row["BaseCardId"]:
            normal[base] = row["HashId"], int(row["BaseClass"])
    return dict(normal[cid] for cid in sorted(legal))


def load_pool(variants: Path | None, *, write_pool: bool = False) -> CardPool:
    index = json.loads((ROOT / "assets/cards/index.json").read_bytes())
    by_code = {c["deck_code_id"]: int(c["id"]) for c in index["cards"]}
    names = {int(c["id"]): c["name"] for c in index["cards"]}
    if variants is not None:
        codes = rotation_codes(index, variants, by_code)
    else:
        if write_pool:
            raise ValueError("生成指定卡池需要 --variants")
        saved = json.loads(POOL_PATH.read_bytes())
        codes = saved.pop("cards")
        if saved != pool_metadata(index):
            raise ValueError("指定卡池与赛季或卡牌索引不一致，请核对后用 --write-pool 重新生成")

    if not isinstance(codes, dict) or not codes:
        raise ValueError("指定卡池为空或格式错误")
    rotation: dict[int, Card] = {}
    for code, job in codes.items():
        cid = by_code[code]
        if cid in rotation or type(job) is not int or job not in range(len(JOBS)):
            raise ValueError(f"指定卡池有重复卡牌或未知职业 {code}")
        rotation[cid] = Card(code, job, names[cid])
    if write_pool:
        data = pool_metadata(index) | {"cards": codes}
        POOL_PATH.write_text(json.dumps(data, indent=4) + "\n", encoding="utf-8", newline="\n")
    return CardPool(by_code, rotation)


def number(value: object) -> int:
    # Public API integer fields may also be serialized as decimal strings.
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        return int(value)
    if type(value) is int and value >= 0:
        return value
    raise ValueError("需要非负整数")


def display(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("参赛 AI 或作者名称无效")
    cleaned = "".join(" " if unicodedata.category(c) in {"Cc", "Cf", "Cs"} else c for c in value)
    return " ".join(cleaned.split()) or "匿名"


def clip(value: str, limit: int) -> str:
    # DeckCatalog counts UTF-16 code units.
    raw = value.encode("utf-16-le")
    if len(raw) <= limit * 2:
        return value
    return raw[: (limit - 1) * 2].decode("utf-16-le", errors="ignore") + "…"


@dataclass(frozen=True)
class Entry:
    rank: int
    agent: UUID
    name: str
    owner: str
    key: Fingerprint

    @property
    def url(self) -> str:
        return f"https://sv-ai-arena.dev/agents/{self.agent}"

    @property
    def label(self) -> str:
        return f"#{self.rank} {self.name}（{self.owner}）"


def check_deck(item: dict, pool: CardPool) -> Fingerprint:
    if item["deckClass"] not in JOBS[1:]:
        raise ValueError("未知职业")
    job = JOBS.index(item["deckClass"])
    cards, detail = item["deckCardIds"], item["deckCards"]
    if not isinstance(cards, list) or len(cards) != 40 or not isinstance(detail, list):
        raise ValueError("需要 40 张卡及数量明细")
    ids = tuple(sorted(number(cid) for cid in cards))
    counts = Counter(ids)
    listed = {number(row["cardId"]): number(row["count"]) for row in detail}
    if len(listed) != len(detail) or listed != dict(counts) or max(counts.values()) > 3:
        raise ValueError("两份牌表数量不符、明细重复或同卡超过三张")
    for cid in counts:
        if cid not in pool.rotation:
            raise ValueError(f"卡牌 {cid} 未收录或不在 S{SEASON} 指定卡池")
        if pool.rotation[cid].job not in (0, job):
            raise ValueError(f"卡牌 {cid} 不属于该职业或中立")
    return 1, job, ids


def standings(data: dict, pool: CardPool) -> list[Entry]:
    if not isinstance(data, dict) or data.get("restricted", False) is not False or number(data["page"]) != 1:
        raise ValueError("榜单受限或非第一页，停止生成")
    if not (number(data["currentSeason"]) == number(data["season"]) == SEASON):
        raise ValueError(f"当前只支持 S{SEASON}，请先核对新赛季指定卡池和卡牌索引")
    items = data["items"]
    if (not isinstance(items, list) or len(items) < LIMIT
            or len(items) != min(number(data["pageSize"]), number(data["totalCount"]))):
        raise ValueError("榜单不完整，未取得前 20 名")
    entries: list[Entry] = []
    seen: set[UUID] = set()
    for rank, item in enumerate(items[:LIMIT], 1):
        try:
            agent = UUID(str(item["agentId"]))
            if number(item["rank"]) != rank or agent in seen:
                raise ValueError("名次不连续或参赛 AI 重复")
            seen.add(agent)
            entries.append(Entry(rank, agent, display(item["name"]), display(item["ownerName"]),
                                 check_deck(item, pool)))
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"第 {rank} 名数据异常，{exc}") from exc
    return entries


def draft(group: list[Entry], pool: CardPool, serial: int, when: datetime) -> dict:
    first = group[0]
    fmt, job, ids = first.key
    counts = Counter(ids)
    cards = pool.rotation
    highlights = sorted(counts, key=lambda c: (cards[c].job == job, counts[c], c), reverse=True)[:3]
    summary = "、".join(f"{cards[c].name} ×{counts[c]}" for c in highlights)
    owners = list(dict.fromkeys(e.owner for e in group))
    author = "、".join(owners)
    if len(owners) > 1 and clip(author, 40) != author:
        author = f"{clip(owners[0], 32)}等 {len(owners)} 人"
    header = f"SV AiRENA S{SEASON} · {when:%Y-%m-%d %H:%M}（北京时间）"
    labels = "\n".join(e.label for e in group)
    credit = f"{header}\n{labels}\n{first.url}"
    if clip(credit, 500) != credit:
        suffix = f" 等 {len(group)} 个参赛 AI" if len(group) > 1 else ""
        credit = f"{header}\n{clip(first.label, 300)}{suffix}\n{first.url}"
    return {
        "id": f"SV-{serial:04d}", "revision": 1, "updated": when.date().isoformat(),
        "name": clip(f"{LEADERS[job]} · {cards[highlights[0]].name}", 48),
        "code": f"{fmt}.{job}." + ".".join(cards[c].code for c in ids),
        "author": clip(author, 40), "region": "未核实", "source_tag": TAG,
        "summary": f"牌表包含{summary}。", "credit": credit,
    }


def highest_id(decks: list[dict]) -> int:
    return max(int(d["id"][3:]) for d in decks)


def prepare(baseline: bytes, entries: list[Entry], pool: CardPool, when: datetime, *,
            highest_used: int = 0) -> tuple[bytes, str]:
    catalog = json.loads(baseline)
    decks = catalog["decks"]
    before = catalog["version"]
    known: dict[Fingerprint, dict] = {}
    for deck in sorted(decks, key=lambda d: d["revision"]):
        known[pool.fingerprint(deck["code"])] = deck
    highest = max(highest_used, highest_id(decks))
    groups: dict[Fingerprint, list[Entry]] = {}
    for entry in entries:
        groups.setdefault(entry.key, []).append(entry)

    added: dict[Fingerprint, dict] = {}
    for key, group in groups.items():
        if key not in known:
            added[key] = draft(group, pool, highest + len(added) + 1, when)
    result = baseline
    if added:
        decks.extend(added.values())
        catalog["version"] = max(before + 1, int(when.strftime("%Y%m%d01")))
        result = (json.dumps(catalog, ensure_ascii=False, indent=4) + "\n").encode("utf-8")

    lines = [
        f"前 {len(entries)} 名 · {len(groups)} 套不同牌表 · 榜内重复 {len(entries) - len(groups)} 名"
        f" · 已有 {len(groups) - len(added)} 套 · 新增 {len(added)} 套",
        f"基线版本 {before} → 候选版本 {catalog['version']}",
        "请核对出处、署名、命名、编号、赛制及区服。未核实的牌组不代表已在游戏中验证。",
        "",
    ]
    for entry in entries:
        deck = added.get(entry.key) or known[entry.key]
        first = groups[entry.key][0]
        state = "新增" if entry.key in added else "已收录"
        tag = deck.get("source_tag") or "无来源标签"
        if tag != TAG:
            state += f"，保留原来源「{tag}」"
        if first.rank != entry.rank:
            state += f"，同第 {first.rank} 名"
        lines += [f"{entry.label}　{state}　{deck['id']}@{deck['revision']} {display(deck['name'])}",
                  f"  {entry.url}"]
    return result, "\n".join(lines) + "\n"


def download(url: str) -> bytes:
    limit = 2 * 1024 * 1024
    request = Request(url, headers={"User-Agent": "MaaSVWB/DeckReview", "Accept": "application/json"})
    with urlopen(request, timeout=20) as response:
        if response.status != 200 or response.url != url:
            raise ValueError(f"下载地址或状态异常，{url}")
        data = response.read(limit + 1)
    if not data or len(data) > limit:
        raise ValueError(f"响应为空或超过 2 MiB，{url}")
    return data


def read_baseline(catalog: Path | None, offline: bool) -> tuple[bytes, str]:
    if catalog:
        return catalog.read_bytes(), catalog.name
    if not offline:
        try:
            return download(PUBLISHED), "deck-resources"
        except HTTPError as exc:
            if exc.code != 404:
                raise
    return BUNDLED.read_bytes(), "内置库"


def validate(candidate: Path, previous: Path | None) -> None:
    dotnet = ROOT / ".dotnet/dotnet.exe"
    command = [str(dotnet) if dotnet.is_file() else "dotnet", "run", "--no-restore",
               "--project", "gui/MaaSVWB.Desktop.IntegrationTests", "--",
               "--validate-decks", str(ROOT), str(candidate)]
    if previous:
        command.append(str(previous))
    subprocess.run(command, cwd=ROOT, check=True, timeout=180)


def run(snapshot: Path | None, catalog: Path | None, variants: Path | None, output: Path | None, *,
        highest_used: int = 0) -> None:
    when = datetime.now(BEIJING)
    if snapshot:
        if not output:
            raise ValueError("离线回放请用 --output 指定独立的新目录")
        when = datetime.fromtimestamp(snapshot.stat().st_mtime, BEIJING)
    target = (output or OUTPUT / when.date().isoformat()).resolve()
    if target.exists():
        if not output and all((target / f).is_file() for f in ("library.json", "review.txt")):
            print(f"今日已有审核结果，跳过联网。{target}")
            return
        raise FileExistsError(f"输出目录已存在，保留原文件。{target}")

    pool = load_pool(variants)
    baseline, source = read_baseline(catalog, offline=snapshot is not None)
    data = snapshot.read_bytes() if snapshot else download(LEADERBOARD)
    entries = standings(json.loads(data), pool)
    result, report = prepare(baseline, entries, pool, when, highest_used=highest_used)
    mode = "离线回放，时间取文件修改时间" if snapshot else "实时采集"
    heading = f"SV AiRENA S{SEASON} · {when:%Y-%m-%d %H:%M:%S} 北京时间 · {mode} · 基线 {source}\n"

    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as work:
        staging = Path(work) / "review"
        staging.mkdir()
        candidate = staging / "library.json"
        candidate.write_bytes(result)
        previous = None
        if result != baseline:
            previous = Path(work) / "baseline.json"
            previous.write_bytes(baseline)
        validate(candidate, previous)
        (staging / "review.txt").write_text(heading + report, encoding="utf-8")
        staging.rename(target)
    print(heading + report.splitlines()[0])
    print(target)


def main() -> int:
    parser = argparse.ArgumentParser(description="生成 SV AiRENA 前 20 名的本地候选库和审核清单")
    parser.add_argument("--snapshot", type=Path, help="离线回放榜单 JSON，不联网抓取数据")
    parser.add_argument("--catalog", type=Path, help="指定完整基线，默认读取已发布库，未发布时用内置库")
    parser.add_argument("--highest-used", type=int, default=0, help="历史已分配的最大编号（数字部分），包括已下架牌组")
    parser.add_argument("--variants", type=Path, help="用匹配卡牌索引的 decoded/card_variants.csv 代替内置指定卡池")
    parser.add_argument("--write-pool", action="store_true", help="从 --variants 更新指定卡池，不联网采集")
    parser.add_argument("--output", type=Path, help="新目录，默认 artifacts/arena-decks/北京时间日期")
    args = parser.parse_args()
    try:
        if args.write_pool:
            if args.snapshot or args.catalog or args.output or args.highest_used:
                parser.error("--write-pool 只能和 --variants 一起使用")
            pool = load_pool(args.variants, write_pool=True)
            print(f"S{SEASON} 指定卡池共 {len(pool.rotation)} 张，已写入 {POOL_PATH}")
            return 0
        if not 0 <= args.highest_used <= 99999999:
            parser.error("--highest-used 应为 0 到 99999999 之间的整数")
        run(args.snapshot, args.catalog, args.variants, args.output, highest_used=args.highest_used)
    except (OSError, HTTPException, KeyError, TypeError, ValueError, csv.Error, subprocess.SubprocessError) as exc:
        print(f"候选库生成失败，未写入正式库。{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
