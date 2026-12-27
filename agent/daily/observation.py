"""Pure interpretation of one 1280x720 OCR read. Never export the raw screen."""
from __future__ import annotations

from dataclasses import dataclass
from math import dist
from pathlib import Path
import re
from typing import Iterable

from routine.journal import digest
from solution_engine.layout import BoardLayout

Point = tuple[int, int]


@dataclass(frozen=True)
class Word:
    text: str
    score: float
    center: Point

    @classmethod
    def from_ocr(cls, box, score, text) -> Word:
        x, y, w, h = box
        return cls(re.sub(r"\s+", "", text), float(score), (int(x + w // 2), int(y + h // 2)))


@dataclass(frozen=True)
class Mission:
    label: str
    state: str
    target_id: str = ""
    current: int | None = None
    total: int | None = None
    mode: str = "unknown"
    confidence: float = 0
    button: Point | None = None


@dataclass(frozen=True)
class Screen:
    page: str
    frame: int
    captured: float
    account: str = ""
    missions: tuple[Mission, ...] = ()
    status: str = ""
    button: Point | None = None

    def signature(self):
        # Scores and coordinates jitter. Compare intent, not exact OCR rectangles.
        return (self.page, self.account, self.status, self.button is not None,
                tuple((m.label, m.state, m.current, m.total) for m in self.missions))

    def agrees_with(self, other: Screen) -> bool:
        if self.signature() != other.signature():
            return False
        first = [self.button, *(m.button for m in self.missions)]
        second = [other.button, *(m.button for m in other.missions)]
        return all(a == b or (a is not None and b is not None and dist(a, b) <= 8)
                   for a, b in zip(first, second))


def unique_button(words: list[Word], labels: set[str]) -> Point | None:
    matches = [w.center for w in words if w.text in labels and w.score >= 0.95]
    return matches[0] if len(matches) == 1 else None


def read_mission(words: list[Word]) -> Mission:
    confidence = min((w.score for w in words), default=0)
    text = [w.text for w in words]
    if text == ["完成"]:
        return Mission("完成", "complete", confidence=confidence)
    if text in (["已领取"], ["已领取奖励"]):
        return Mission("已领取", "claimed", confidence=confidence)
    controls = {"领取", "领取奖励", "已领取", "已领取奖励", "完成", "已完成", "变更", "更换"}
    progress = [m for t in text if (m := re.fullmatch(r"(\d{1,3})/(\d{1,3})", t))]
    title = "".join(t for t in text if t not in controls and not re.fullmatch(r"[\d/]+", t))
    title = re.sub(r"\d{7,}", "…", title)[:80]
    unknown = Mission(title or "内容未识别", "unknown", confidence=confidence)
    if not title or len(progress) != 1 or not re.search(r"对战|胜利|使用|完成|进行|获胜|卡包|造成|破坏", title):
        return unknown
    current, total = map(int, progress[0].groups())
    if not 0 <= current <= total or not total:
        return unknown
    mode = ("pvp" if re.search("阶位|自由对战|房间对战|匹配", title)
            else "solo" if re.search("单人|练习", title) else "unknown")
    button = unique_button(words, {"领取", "领取奖励"})
    state = "manual"
    if current == total:
        if set(text) & {"已领取", "已领取奖励"} and not button:
            state = "claimed"
        elif button and not re.search("变更|更换|消耗|消费|确认|购买|钻石|已领取|重置", "".join(text)):
            state = "claimable"
        elif not button:
            state = "complete"
        else:
            return unknown
    elif set(text) & (controls - {"变更", "更换"}):
        return unknown
    return Mission(title, state, digest(f"{title}/{total}"), current, total, mode, confidence, button)


class Reader:
    def __init__(self, layout: Path) -> None:
        self.layout = BoardLayout.load(layout)
        self.regions = self.layout.regions
        self.points = self.layout.fixed

    def read(self, words: Iterable[Word], frame: int, captured: float, nav_lit: bool) -> Screen:
        all_words = [w for w in words if w.text]

        def region(key: str, minimum: float = 0.84) -> list[Word]:
            x, y, w, h = self.regions[key]
            return [t for t in all_words if t.score >= minimum
                    and x <= t.center[0] < x+w and y <= t.center[1] < y+h]

        def has(key: str, pattern: str) -> bool:
            return any(re.fullmatch(pattern, w.text) for w in region(key))

        ids = [m[1] for w in region("account", 0.95) if (m := re.search(r"ID(\d{12})$", w.text))]
        account = digest(ids[0]) if len(ids) == 1 else ""

        def screen(page: str, status: str = "", button: Point | None = None,
                   missions: tuple[Mission, ...] = ()) -> Screen:
            return Screen(page, frame, captured, account, missions, status, button)

        middle = "".join(w.text for w in region("dialog_text", 0.5) + region("dialog_action", 0.5))
        if re.search("账号验证|安全验证|重新登录|验证码|确认购买|是否|确定要|网络异常|连接失败|发生错误", middle):
            return screen("blocked")
        actions = region("dialog_action", 0.45)
        close = unique_button(actions, {"关闭", "返回主页"})
        if not nav_lit:
            if re.search("消耗|消费|购买|钻石|支付|兑换|卡包券|取消|确认|充值", middle):
                return screen("blocked")
            if has("dialog_title", "登录奖励|每日登录奖励"):
                if has("dialog_text", "今日已领取|已获得今日登录奖励|今日登录奖励已领取") and close:
                    included = has("dialog_text", "今日免费卡包已开启|今日免费开包资格已用")
                    return screen("login", "received_with_pack" if included else "received", close)
                if has("dialog_text", "今日登录奖励|今日奖励"):
                    return screen("login", "available", unique_button(actions, {"领取", "领取奖励"}))
            if has("dialog_title", "每日免费卡包") and has("dialog_text", "开包结果|获得卡牌") and close:
                return screen("pack_result", "received", close)
            if has("dialog_title", "游戏公告|更新公告") and close:
                return screen("notice", "dismiss", close)
            return screen("unknown")

        if (not has("nav_home", "主界面") or not has("nav_shop", "商店")
                or re.search(r"确认|取消|关闭|注意事项|登录奖励|点击空白|公告|维护中|重新连接", middle)):
            return screen("unknown")
        if has("title", "任务") and has("regular", "常规") and has("refresh", "离下一个任务更新还有.*"):
            missions = tuple(read_mission(region(f"mission_{i}")) for i in range(1, 4))
            return screen("missions", missions=missions)
        if has("title", "商店") and has("shop_packs", "购买卡包") and has("cosmetics", "装饰商店"):
            return screen("shop")
        if has("title", "购买卡包") and has("details", "详情"):
            offers = region("pack_actions", 0.3)
            labels = {w.text for w in offers}
            if labels & {"今日免费已用", "今日免费次数已用完", "今日已免费开启", "今日免费已领取"}:
                return screen("packs", "used")
            free = {"每日免费1包", "每日免费开1包", "今日免费1包"}
            button = unique_button(offers, free)
            if button and len(offers) == 1:
                return screen("packs", "available", button)
            if re.search("购买|券|消费|消耗|限购|钻石|水晶|金币|卢比|付费|价格|[0-9]", "".join(labels)):
                return screen("packs", "paid")
            return screen("packs", "unknown")
        if has("level", "收藏等级") and has("pass", "对战通行证.*"):
            if has("home_center", ".{2,}"):
                return screen("unknown")
            return screen("home")
        return screen("unknown")
