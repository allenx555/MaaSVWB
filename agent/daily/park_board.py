"""Read the two daily and six weekly plaza cards from a single frame."""
from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Callable

from daily.screen import Point, Word


# The position identifies the period and the card boundary, never the objective.
_TITLES = {
    "daily": (
        ("entry", r"进入乐园"),
        ("table", r"通过对战台进行对战\(不可初期弃权\)"),
    ),
    "weekly": (
        ("visits", r"进入乐园\d+天"),
        ("matches", r"在乐园的随机对战或对战台进行\d+次对战\(不可初期弃权\)"),
        ("friends", r"与好友或公会成员在对战台对战\(不可初期弃权\)"),
        ("park_guild_emote", r"向好友或公会成员发送消息"),
        ("park_spectate", r"在乐园中观看对战"),
        ("park_oz", r"在广场中与欧丝对战\(不可弃权\)"),
    ),
}
_SHORTCUTS = {"park_guild_emote": "消息", "park_spectate": "对战入口"}
_LINKS = {"前往", "管理好友", "传送至欧丝", "点数已到达上限", "点数已达到上限", *_SHORTCUTS.values()}
_CONTROLS = {"完成", "已完成", "领取", "领取奖励", "可领取", "已领取", *_LINKS}


@dataclass(frozen=True)
class ParkCard:
    period: str
    key: str = ""
    title: str = ""
    state: str = "unknown"
    current: int | None = None
    total: int | None = None
    reward: str = ""
    shortcut: str = ""
    # Screen.options compares actionable coordinates with a small jitter tolerance.
    point: Point | None = field(default=None, compare=False)

    @property
    def done(self) -> bool:
        return self.state in {"complete", "claimable", "claimed"}


@dataclass(frozen=True)
class Milestone:
    threshold: int
    amount: int | None
    checked: bool


@dataclass(frozen=True)
class ParkBoard:
    cards: tuple[ParkCard, ...]
    points: tuple[int, int] | None
    milestones: tuple[Milestone, ...]
    keys: int | None
    weekly_remaining: str = field(compare=False)
    daily_remaining: str = field(compare=False)

    @property
    def weekly_days_left(self) -> int | None:
        # Keep the day component stable across both observations. Do not
        # assume a fixed weekday for a server-side weekly reset.
        match = re.fullmatch(r"(?:([0-6])天)?(?:(\d{1,3})小时)?(?:\d{1,2}分(?:钟)?)?(?:\d{1,2}秒)?",
                             self.weekly_remaining)
        if not match or not self.weekly_remaining:
            return None
        hours = int(match[2] or 0)
        if (match[1] and hours >= 24) or hours >= 168:
            return None
        return int(match[1] or 0) + hours // 24

    def find(self, key: str) -> ParkCard | None:
        hits = [card for card in self.cards if card.key == key]
        return hits[0] if len(hits) == 1 and hits[0].state != "unknown" else None

    @property
    def complete_read(self) -> bool:
        return len(self.cards) == 8 and all(self.find(card.key) for card in self.cards)


def _progress(words: list[Word]) -> tuple[int, int] | None:
    reads = [m for word in words if word.score >= 0.94
             and (m := re.fullmatch(r"(?:进度[:：]?)?(\d{1,3})/(\d{1,3})", word.text))]
    if len(reads) == 1:
        now, total = map(int, reads[0].groups())
        if 0 <= now <= total and total > 0:
            return now, total
    return None


def _card(period: str, words: list[Word], top: int) -> ParkCard:
    # Each card has four bands. A neighbouring reward or a link on another row
    # cannot supply missing evidence, even if its OCR text is identical.
    def band(start: int, end: int) -> list[Word]:
        return sorted((w for w in words if start <= w.center[1] - top < end),
                      key=lambda w: (w.center[1], w.center[0]))

    counter, title, reward, controls = band(0, 29), band(29, 91), band(91, 123), band(123, 163)
    # The point icon on a dim completed card can produce a stray OCR character.
    reward = [w for w in reward if w.score >= 0.84]
    text = "".join(w.text for w in title).replace("（", "(").replace("）", ")")
    key = next((name for name, pattern in _TITLES[period] if re.fullmatch(pattern, text)), "")
    unknown = ParkCard(period, key, text[:64])
    progress = _progress(counter)
    reward_pattern = r"\d{1,3}点" if period == "weekly" else r"宝箱钥匙\d{1,2}把"
    if (not key or not progress or len(counter) != 1 or len(reward) != 1
            or not re.fullmatch(reward_pattern, reward[0].text)
            or any(w.score < 0.90 for w in title) or len(controls) > 1):
        return unknown
    current, total = progress
    expected = re.search(r"(\d+)(?:天|次)", text)
    if total != (int(expected[1]) if expected else 1):
        return unknown
    control = controls[0] if controls else None
    label = control.text.lstrip("✓√✔").rstrip(">＞") if control else ""
    if control and (label not in _CONTROLS or control.score < (0.75 if label == "完成" else 0.85)):
        return unknown
    point = None
    if current == total:
        if label not in {"", "已完成", "完成", "已领取", "领取", "领取奖励", "可领取"}:
            return unknown
        state = ("claimed" if label == "已领取" else "claimable" if "领取" in label else "complete")
    elif not label or label in _LINKS:
        state = "incomplete"
        if control and label == _SHORTCUTS.get(key) and control.score >= 0.95:
            point = control.center
    else:
        return unknown
    return ParkCard(period, key, text, state, current, total, reward[0].text, label, point)


def _remaining(words: list[Word]) -> str:
    reads = [m[1] for w in words if (m := re.fullmatch(
        r"剩余时间[♀:：]?((?:\d{1,3}(?:天|小时|分钟|分|秒)){1,4})", w.text))]
    return reads[0] if len(reads) == 1 else ""


def read_board(region: Callable[[str, float], list[Word]], regions: dict, cues: frozenset[str]) -> ParkBoard:
    cards = []
    if any(w.text == "每周任务" for w in region("park_weekly_header", 0.95)):
        for slot in range(1, 7):
            name = f"park_weekly_{slot}"
            cards.append(_card("weekly", region(name, 0.45), regions[name][1]))
    for name in ("park_daily_entry", "park_daily_2"):
        cards.append(_card("daily", region(name, 0.45), regions[name][1]))
    summary = region("park_weekly_points", 0.90)
    points = _progress(summary) if any(w.text == "本周获得点数" for w in summary) else None
    row = region("park_weekly_rewards", 0.79)
    milestones = []
    for word in sorted(row, key=lambda w: w.center[0]):
        threshold = re.fullmatch(r"[↓✓√]?(\d{1,3})", word.text)
        amounts = [int(m[1]) for other in row if abs(word.center[0] - other.center[0]) <= 25
                   and other.center[1] < word.center[1] and (m := re.fullmatch(r"[×xX](\d+)", other.text))]
        if threshold and word.center[1] >= regions["park_weekly_rewards"][1] + 26:
            checked = any(abs(regions[k][0] + regions[k][2]//2 - word.center[0]) <= 22
                          for k in cues if k.startswith("park_tick_") and k in regions)
            milestones.append(Milestone(int(threshold[1]), amounts[0] if len(amounts) == 1 else None, checked))
    held = region("park_keys", 0.95)
    counts = [int(w.text) for w in held if re.fullmatch(r"\d{1,4}", w.text)]
    keys = counts[0] if len(counts) == 1 and any(w.text == "持有" for w in held) else None
    return ParkBoard(tuple(cards), points, tuple(milestones), keys,
                     _remaining(region("park_weekly_time", 0.90)), _remaining(region("park_daily_time", 0.90)))
