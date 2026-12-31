"""Recognize the CN manual liquefaction UI. No input or confirmation actions here."""
from __future__ import annotations

from dataclasses import dataclass, field
import re

import numpy as np

from daily.screen import LineReader, Word
from solution_engine.layout import BoardLayout


@dataclass(frozen=True)
class View:
    scene: str
    row: int = 0
    page: int = 0
    pages: int = 0
    gain: int = 0
    slots: tuple[str, ...] = ()
    filtered: bool = False
    counts: tuple[int, ...] = ()
    remaining: tuple[int, ...] = ()
    balance: int | None = None
    projected: int | None = None
    more: bool = False
    art: tuple[bytes, ...] = field(default=(), compare=False, repr=False)

    @property
    def candidates(self) -> tuple[int, ...]:
        return tuple(i for i, state in enumerate(self.slots, 1) if state == "available")


def _tick(image: np.ndarray, x: int, y: int) -> bool | None:
    # The grey check mark is painted even on an unchecked box.
    patch = image[y-10:y+10, x-10:x+10, :3]
    b, g, r = np.median(patch, axis=(0, 1))
    if b - r > 90 and g > 100 and (patch.min(axis=2) > 165).sum() >= 8:
        return True
    if 25 < r < 85 and 0 < b - r < 32 and g < 90:
        return False
    return None


def _slot(image: np.ndarray, words: list[Word], x: int, read_overlay: LineReader | None) -> str:
    labels = {w.text for w in words if abs(w.center[0] - x) < 55 and 477 < w.center[1] < 537 and w.score >= .88}
    if read_overlay and not labels & {"持有张数", "选择上限", "选择中"}:
        # Full-frame detection can split 选择中 into 选择 and a fragment of the artwork.
        labels.update(w.text for w in read_overlay((x-42, 485, 84, 21)) if w.score >= .9)
    if "持有张数" in labels or labels & {"3张以下", "3张以"}:
        return "locked"
    if "选择上限" in labels:
        return "limit"
    if "选择中" in labels:
        return "selecting"
    # A lost OCR label must not turn a dimmed, red-overlaid card into a candidate.
    b, g, r = image[484:526, x-44:x+44, :3].astype(np.int16).transpose(2, 0, 1)
    badge = image[408:424, x+24:x+60, :3]
    cost = image[422:451, x-70:x-41, :3]
    # Orange highlights on bright card art also have a large red/green difference.
    if ((r > 120) & (g < 80) & (b < 70) & (r - g > 75) & (r - b > 65)).sum() > 220:
        return "unknown"
    if (badge.min(axis=2) > 160).sum() >= 8 and (cost.min(axis=2) > 150).sum() >= 5:
        return "available"
    if int(np.ptp(badge, axis=0).max()) < 50 and (cost.min(axis=2) > 140).sum() == 0:
        return "empty"
    return "unknown"


def _quantity(group: list[Word]) -> int:
    if len(group) == 1 and .83 <= group[0].score <= 1:
        if match := re.fullmatch(r"[×Xx]([1-9]\d{0,2})", group[0].text):
            return int(match[1])
    return 0


def _normal_left(line: LineReader, x: int) -> int:
    """The badge counts remaining copies of this printing, not the total including foils."""
    count = _quantity(line((x+26, 406, 34, 19)))
    if not count:
        count = _quantity(line((x+15, 404, 45, 22)))
    if not count:
        return 0
    # Verify independently without the multiplication sign. A missing or clipped
    # digit must never make the first three normal copies selectable.
    width = 16 + 12 * (len(str(count)) - 1)
    digits = line((x+56-width, 405, width, 21))
    if len(digits) == 1 and .95 <= digits[0].score <= 1 and digits[0].text == str(count):
        return count
    return 0


def _selected_count(words: list[Word], line: LineReader, x: int) -> int:
    hits = [w for w in words if abs(w.center[0] - x) < 34 and 505 <= w.center[1] <= 526]
    return _quantity(hits) or _quantity(line((x-43, 503, 88, 24))) or _quantity(line((x-23, 504, 46, 23)))


def _art(image: np.ndarray, x: int, y: int) -> bytes:
    # Both the unselected card and its confirmation tile show the same art at this scale.
    patch = image[y-40:y+40, x-48:x+48, :3]
    return patch.reshape(8, 10, 12, 8, 3).mean(axis=(1, 3)).astype(np.uint8).tobytes()


def same_card(first: bytes, second: bytes) -> bool:
    if len(first) != 288 or len(second) != 288:
        return False
    a, b = (np.frombuffer(key, dtype=np.uint8).astype(np.int16) for key in (first, second))
    return bool(np.abs(a - b).mean() <= 16)


def _confirmation_cards(image: np.ndarray, line: LineReader, layout: BoardLayout) -> tuple[tuple[int, ...], tuple[bytes, ...]]:
    counts, art = [], []
    for i, (x, y) in enumerate(layout.indexed["confirmation"][7]):
        # Reject gaps and unreadable badges. Empty tiles have neither a cost nor a count.
        badge = image[178:192, x+18:x+56]
        if (badge.min(axis=2) > 125).sum() < 8:
            if (image[188:346, x-60:x+60].min(axis=2) > 145).sum() > 50:
                return (), ()
            continue
        count = (_quantity(line((x+19, 175, 40, 20))) or _quantity(line((x+22, 174, 39, 22)))
                 or _quantity(line((x+7, 174, 54, 22))))
        if not count or len(counts) != i:
            return (), ()
        counts.append(count)
        art.append(_art(image, x, y))
    return tuple(counts), tuple(art)


def _filter_button_blue(image: np.ndarray, layout: BoardLayout) -> bool:
    # Filter "决定" occupies the exact same position as the irreversible red "分解".
    x, y, w, h = layout.region("dialog_button")
    b, g, r = np.median(image[y:y+h, x:x+w, :3], axis=(0, 1))
    return bool(b > 165 and g > 125 and b - r > 110)


def can_apply_filter(image: np.ndarray, layout: BoardLayout, row: int) -> bool:
    """Recheck the button and both boxes on the last frame before tapping."""
    return (image.shape == (720, 1280, 3) and 208 < row < 550 and _filter_button_blue(image, layout)
            and _tick(image, layout.fixed_point("normal")[0], row) is True
            and _tick(image, layout.fixed_point("foil")[0], row) is False)


def recognize(image: np.ndarray, words: list[Word], line: LineReader, layout: BoardLayout, *,
              read_remaining: bool = False, verify_batch: bool = False) -> View | None:
    """Match foreground landmarks together. The game leaves background text readable."""
    def at(pattern: str, x: int, y: int, dx: int = 46, dy: int = 16) -> bool:
        return any(abs(w.center[0] - x) <= dx and abs(w.center[1] - y) <= dy
                   and w.score >= .9 and re.fullmatch(pattern, w.text) for w in words)

    def crop(key: str) -> np.ndarray:
        x, y, w, h = layout.region(key)
        return image[y:y+h, x:x+w, :3]

    def field(key: str, pattern: str) -> re.Match[str] | None:
        results = line(layout.region(key))
        if len(results) == 1 and .85 <= results[0].score <= 1:
            return re.fullmatch(pattern, results[0].text)
        return None

    def ether(key: str) -> int | None:
        if not verify_batch:
            return None
        hits = line(layout.region(key))
        if len(hits) == 1 and .95 <= hits[0].score <= 1 and re.fullmatch(r"0|[1-9][0-9]{0,8}", hits[0].text):
            return int(hits[0].text)
        return None

    if any(re.search("加载中|通信中|重新连接|验证码|购买|支付|消耗|是否|确定要|分解后", w.text) for w in words):
        return None

    if at("一?键分解卡牌已完成", 640, 172) or at("卡牌已被一键分解。?", 635, 346):
        if (at("一?键分解卡牌已完成", 640, 172) and at("卡牌已被一键分解。?", 635, 346)
                and at("好的", 640, 534)):
            if verify_batch:
                b, g, r = np.median(crop("receipt_button"), axis=(0, 1))
                if b - r < 100 or g < 120:
                    return None
            return View("completed", balance=ether("balance"))
        return None

    if at("分解", 768, 635) or at("确定一键分解.*", 635, 449, 108):
        b, _, r = np.median(crop("dialog_button"), axis=(0, 1))
        if (r - b > 45 and at("分解所选卡牌", 640, 70) and at("取消", 510, 635) and at("分解", 768, 635)
                and at("确定一键分解以上卡牌吗[?？]?", 635, 449, 108)):
            for word in words:
                x, y = word.center
                if word.score >= .9 and abs(x - 640) < 85 and abs(y - 413) < 16:
                    if amount := re.fullmatch(r"可获得([1-9]\d{0,6})个乙太[,，]?", word.text):
                        if not verify_batch:
                            return View("confirmation", gain=int(amount[1]))
                        counts, art = _confirmation_cards(image, line, layout)
                        return View("confirmation", gain=int(amount[1]), balance=ether("before"),
                                    projected=ether("after"), counts=counts, art=art,
                                    more=bool((crop("more").min(axis=2) > 160).sum() > 70))
        return None

    if (at("分解所选卡牌", 640, 70) and at("好的", 640, 635)
            and at("可以一次性分解选择的复数卡牌.*持有卡牌一览.*", 608, 513, 105)
            and at("请将想要分解的卡牌上滑后选定.*下滑移除。?", 540, 543, 100)):
        return View("tutorial")

    if (_filter_button_blue(image, layout) and at("卡牌筛选/搜索", 640, 70)
            and at("通常", 227, 138) and at("详情", 493, 138)
            and at("初始化", 1092, 142) and at("取消", 510, 635) and at(r"\.?决定", 766, 635)):
        for word in words:
            x, y = word.center
            if word.text != "动画效果" or word.score < .9 or not (105 < x < 190 and 208 < y < 550):
                continue
            if not (at("普通", 565, y) and at("闪卡", 791, y)):
                return None
            normal = _tick(image, layout.fixed_point("normal")[0], y)
            foil = _tick(image, layout.fixed_point("foil")[0], y)
            if normal is True and foil is False and at("重置", 407, y):
                return View("plain", row=y)
            if normal is False and foil is False and at("全选", 407, y):
                return View("neutral", row=y)
            return None
        if at("形式", 127, 237) and at("费用", 127, 329):
            return View("filter_top")
        if at("卡牌风格", 149, 531, 45, 37) and at("卡包", 127, 339, 45, 65):
            return View("filter_bottom")
        return None

    if any(w.text in {"取消", "确定", "确认", "好的", "决定", "分解", "卡牌筛选/搜索"} for w in words):
        return None
    if (at("一?键分解卡牌", 645, 148) and at("请选择分解方法。?", 632, 306)
            and at("分解多余卡牌", 475, 373) and at("分解所选卡牌", 803, 373) and at("关闭", 639, 557)):
        return View("methods")
    if any(w.text == "关闭" for w in words):
        return None

    if at("分解所选卡牌", 176, 50) and at("分解所选卡牌", 143, 126) and at("获得", 319, 126):
        light = crop("filter_light")
        if not (at("筛选", 1186, 663) and at("筛选", 1178, 125) and at("搜索卡牌", 904, 664)
                and (light.min(axis=2) > 161).sum() >= 50):
            return None
        page = next((m for w in words if abs(w.center[0]-640) < 50 and abs(w.center[1]-665) < 15
                     and w.score >= .9 and (m := re.fullmatch(r"([1-9]\d{0,2})/([1-9]\d{0,2})页", w.text))), None)
        if not page:
            page = field("page", r"([1-9]\d{0,2})/([1-9]\d{0,2})")
        gain = next((m for w in words if 387 <= w.center[0] <= 448 and abs(w.center[1]-126) < 14
                     and w.score >= .95 and (m := re.fullmatch(r"[1-9]\d{0,6}", w.text))), None)
        if not gain:
            gain = field("gain", r"0|[1-9]\d{0,6}")
        if not page or int(page[1]) > int(page[2]) or not gain:
            return None
        # Refuse a pre-existing/hidden selection, even if one numeric read returned zero.
        occupied = (crop("tray").min(axis=2) > 161).sum() > 20
        enabled = (crop("preview_light").min(axis=2) > 161).sum() > 20
        if occupied != (int(gain[0]) > 0) or enabled != occupied:
            return None
        filtered = (light[:, :, 0].astype(int) - light[:, :, 2] > 83).sum() > 350
        centers = [x for x, _ in layout.indexed["owned"][8]]
        slots = tuple(_slot(image, words, x, line if occupied else None) for x in centers)
        counts = tuple(_selected_count(words, line, x) if state in ("limit", "selecting") else 0
                       for x, state in zip(centers, slots))
        if any(state in ("limit", "selecting") and (not occupied or not n) for state, n in zip(slots, counts)):
            return None
        remaining = ()
        if read_remaining and filtered:
            remaining = tuple(_normal_left(line, x) if state in ("available", "selecting", "limit") else 0
                              for x, state in zip(centers, slots))
        art = tuple(_art(image, x, 512) for x in centers) if verify_batch and filtered else ()
        return View("selection", page=int(page[1]), pages=int(page[2]), gain=int(gain[0]),
                    slots=slots, filtered=bool(filtered), counts=counts, remaining=remaining,
                    balance=ether("balance") if not occupied else None, art=art)

    if (at("卡牌一览", 150, 50) and at("持有卡牌", 170, 106) and at("制作模式", 433, 106)
            and at("一?键分解卡牌", 697, 105) and at("筛选", 1180, 105)
            and (image[90:122, 605:782].min(axis=2) > 150).sum() > 24):
        return View("collection")
    if (at("主界面", 639, 680) and at("单人模式", 269, 680)
            and (at("卡牌", 763, 680) or field("cards_tab", "卡牌"))):
        if (at("卡牌一览", 250, 488) and at("牌组编辑", 639, 488) and at("卡牌图鉴", 1029, 491)
                and (image[655:702, 710:820].min(axis=2) > 210).sum() > 50):
            return View("cards")
        if (at("收藏等级", 143, 74) and at("对战通行证.*", 179, 260, 110, 120)
                and (image[655:702, 580:697].min(axis=2) > 210).sum() > 50):
            return View("home")
    return None
