"""Pure interpretation of one 1280x720 OCR read. Never export the raw screen."""
from __future__ import annotations

from pathlib import Path
import re
from typing import Iterable

from daily.dungeon_deck import active_format, deck_decide_button, deck_dialog_text, deck_label, visible_decks
from daily.dungeon_pages import dungeon_intro, scrolled_list
from daily.park_board import read_board
from daily.park_pages import read_activity
from daily.reward_pages import pass_entry, read_rewards
from daily.screen import DIALOG_DANGER, LineReader, Mission, Point, Screen, Word, unique_button
from daily.session import ACCOUNT_LINK, DOWNLOAD, OPTIMIZE, RECONNECT, TITLE, boot_scene
from routine import Platform, digest
from solution_engine.layout import BoardLayout, Rect

COMPUTER_LABELS = {"电脑对战", "电脑對战"}
_PACK_CONFLICT = re.compile("取消|确认|确定|支付|消费|消耗|充值|钻石|水晶|金币|卢比|卡包券|收费|付费|扣除|花费|点券")
LEGACY_DEFER_LABELS = {
    "稍后", "稍後", "稍后检测", "稍後檢測", "稍后再说", "稍後再說", "稍后再试", "稍後再試",
    "暂不检测", "暫不檢測", "以后再说", "以後再說", "晚点再说", "晚點再說",
}
BEGINNER_DISMISS_LABELS = {
    "好的", "关闭", "關閉", "下一页", "下一頁", "下一步", "知道了", "我知道了",
    "确定", "確定", "继续", "繼續",
}


def _promotion_text(words: list[Word], titles: list[Word], links: list[Word]) -> str:
    # These captions are printed inside the artwork. Keep scanning everything
    # else, including any separate claim button or maintenance notice.
    captions = {
        ("欧丝正在发放新年红包", "影之诗乐园"): ("去影之诗乐园领取新年红包吧！", 640, 463),
        ("赠送牌组庆典", "庆典一览"): ("举办期间：第12弹维护前", 1061, 539),
    }
    panel = [w for w in words if w.score >= .45 and 45 <= w.center[1] < 665]
    if len(titles) == len(links) == 1 and (caption := captions.get((titles[0].text, links[0].text))):
        text, x, y = caption
        matches = [w for w in panel if w.text == text and w.score >= .9
                   and abs(w.center[0] - x) <= 16 and abs(w.center[1] - y) <= 10]
        if len(matches) == 1:
            panel.remove(matches[0])
    return "".join(w.text for w in panel)


def _reread_computer_button(words: list[Word], roi: Rect, read_line: LineReader) -> Point | None:
    # The animated tile can read as 电脑對战. Confirm the text without moving
    # the tap point to the centre of the (wider) recognition crop.
    candidates = [word for word in words if word.text in COMPUTER_LABELS]
    if len(candidates) != 1 or not .84 <= candidates[0].score < .95:
        return None
    cx, cy = candidates[0].center
    x, y, width, height = roi
    if abs(cx - (x + width // 2)) > 8 or not y + 16 <= cy <= y + height - 16:
        return None
    hits = read_line((x, cy - 16, width, 32))
    if len(hits) == 1 and hits[0].text in COMPUTER_LABELS and .95 <= hits[0].score <= 1:
        return cx, cy
    return None


def read_mission(words: list[Word]) -> Mission:
    words = sorted((w for w in words if not w.text.startswith("离下一个任务更新还有")),
                   key=lambda w: (w.center[1], w.center[0]))
    # The live card puts progress above the title, then a reward preview
    # and two independent controls. Never use the challenge link for routing.
    controls = {"领取", "领取奖励", "已领取", "已领取奖励", "完成", "已完成", "变更", "更换"}
    coins = None
    if any(w.text.startswith("进度") and w.center[1] < 190 for w in words):
        amounts = [w for w in words if 340 <= w.center[1] <= 425 and re.fullmatch(r"\d{1,3}金币", w.text)]
        if len(amounts) == 1 and amounts[0].score >= 0.95 and amounts[0].center[1] <= 410:
            coins = int(amounts[0].text[:-2])
        vials = [w for w in words if 340 <= w.center[1] <= 425 and re.fullmatch(r"乙太\d{1,4}个", w.text)]
        # On HD the amount on the right icon can be detected separately from 乙太80个.
        vial = vials[0] if len(vials) == 1 and vials[0].score >= .95 and 390 <= vials[0].center[1] <= 415 else None
        # Only discard known reward previews. A qualifier or cost on a separate
        # line must not turn a conditional goal into an unconditional one.
        words = [w for w in words if not (
            (248 <= w.center[1] <= 290 and w.text in {"奖励", "奖励一", "一奖励"})
            or (335 <= w.center[1] <= 355 and coins is not None and w.text in {str(coins), f"×{coins}"})
            or (vial and 335 <= w.center[1] <= 355 and 65 <= w.center[0] - vial.center[0] <= 100
                and w.score >= .95 and w.text.removeprefix("×") == vial.text[2:-1])
            or w in amounts or w in vials
        )]
    confidence = min((w.score for w in words), default=0)
    # The glow of the challenge button sometimes adds a leading dot. Keep
    # the original score and never strip punctuation from a mission title.
    text = ["挑战" if w.text == ".挑战" and 445 <= w.center[1] <= 480 else w.text for w in words]
    if text == ["完成"]:
        return Mission("完成", "complete", confidence=confidence)
    if text in (["已领取"], ["已领取奖励"]):
        return Mission("已领取", "claimed", confidence=confidence)
    pattern = r"(?:进度[:：]?)?(\d{1,3})/(\d{1,3})"
    progress = [m for t in text if (m := re.fullmatch(pattern, t))]
    title = "".join(t for t in text if t not in controls | {"进度", "挑战"} and not re.fullmatch(pattern, t))
    title = re.sub(r"\d{7,}", "…", title)
    unknown = Mission(title[:80] or "内容未识别", "unknown", confidence=confidence)
    if not title or len(title) > 80 or len(progress) != 1 or not re.search(r"对战|胜利|使用|完成|进行|获胜|卡包|造成|破坏|通关|练习|地城|Quest|进化|抽|胜场", title):
        return unknown
    current, total = map(int, progress[0].groups())
    if not 0 <= current <= total or not total:
        return unknown
    mode = ("pvp" if re.search("随机对战|阶位|自由对战|房间|匹配|好友|竞技场|玩家|排位|对人|公会", title)
            else "practice" if "练习" in title else "dungeon" if "地城" in title
            else "quest" if re.search("Quest|单人任务", title)
            else "solo" if "单人" in title else "battle" if re.search("使用|进化|对战|胜利|获胜|造成|破坏|抽|胜场", title)
            else "unknown")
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
    change = unique_button([w for w in words if 505 <= w.center[1] <= 550], {"变更"})
    return Mission(title, state, digest(f"{title}/{total}"), current, total, mode, confidence, button, change, coins)


def _regular_pack_shop(offers: list[Word], icon: list[Word]) -> bool:
    """Evidence for a post-receipt check only. Never return a purchase point."""
    purchase = unique_button(offers, {"购买"})
    if not purchase or purchase[0] < 850:
        return False
    labels = {w.text for w in offers}
    if labels <= {"购买", "用卡包券购买"} and len(offers) == len(labels) and all(w.score >= 0.95 for w in offers):
        return True
    # On the three-column shop the coupon action replaces the login offer.
    # Prices alone, or even a faint leftover free label, cannot confirm it.
    coupon = unique_button(offers, {"用卡包券购买"})
    limit = unique_button(offers, {"限购1包"})
    daily = unique_button(offers, {"1天1次"})
    if not (coupon and limit and daily and 650 <= coupon[0] <= 790 and 870 <= purchase[0] <= 990
            and min(limit[0], daily[0]) >= 1040 and abs(coupon[1] - purchase[1]) <= 12):
        return False
    for w in offers:
        if re.fullmatch(r"用卡包券购买|购买|消费|1天1次|限购1包|\d{1,5}", w.text):
            continue
        # The small coupon icon below its label can produce low-score OCR noise.
        if not (icon == [w] and w.score < 0.4 and not re.search("免|费|登|奖", w.text)):
            return False
    return all(sum(w.text == label for w in offers) == 1 for label in ("用卡包券购买", "购买", "限购1包", "1天1次"))


def park_key_status(words: list[Word], card: Point, active: bool) -> tuple[str, Point | None]:
    """Only the upper daily card. The second key requires a multiplayer match."""
    labels = [w.text for w in words if w.score >= 0.95]
    if (labels.count("进入乐园") != 1 or labels.count("宝箱钥匙1把") != 1
            or any(re.search("对战|宝箱开启|开启宝箱|购买|消耗|支付|兑换|钻石", w.text) for w in words)):
        return "unknown", None
    progress = [s for s in labels if s.startswith("进度")]
    done = any(re.fullmatch(r"[✓✔√]?(?:已?完成|已领取)", w.text) and w.score >= 0.8 for w in words)
    claims = {"领取", "领取奖励"}
    has_claim = any(w.text in claims for w in words)
    if (done and has_claim) or (progress == ["进度0/1"] and (done or has_claim)):
        return "unknown", None
    if progress == ["进度0/1"]:
        return "visit", None
    if progress != ["进度1/1"] or any("前往" in w.text for w in words):
        return "unknown", None
    if done:
        return "done", None
    claim = unique_button(words, claims)
    if claim:
        return "claimable", claim
    # The card itself can be tapped. Require a bright active card and a
    # complete, unambiguous read so a missing checkmark cannot cause a click.
    if active and len(words) == len(labels) == 3:
        return "claimable", card
    return "unknown", None


def _calendar_stamps(words: list[Word], days: list[Word], read_line: LineReader) -> set[Word]:
    """Only discount text on a reward icon if its full stamp reads 已领取 on this frame."""
    bonus = any(w.text == "额外" and w.score >= .95 and abs(w.center[0] - 677) <= 12
                and abs(w.center[1] - 282) <= 8 for w in words)
    stamps: set[Word] = set()
    for word in words:
        x, y = word.center
        claim = word.text in {"已领取", "领取"}
        fragment = .45 <= word.score < .5 and re.fullmatch("[A-Za-z]{1,2}", word.text)
        if claim and bonus and abs(x - 533) <= 14 and abs(y - 310) <= 8:
            roi = (500, 298, 66, 24)
        elif (claim or fragment) and abs(y - 451) <= 8:
            # The small stamps are centred above their day, not on the partial OCR box.
            columns = [d.center[0] for d in days if abs(d.center[0] - x) <= 18]
            if len(columns) != 1:
                continue
            roi = (columns[0] - 25, 442, 50, 19)
        else:
            continue
        hits = read_line(roi)
        if len(hits) == 1 and hits[0].text == "已领取" and .95 <= hits[0].score <= 1:
            stamps.add(word)
    return stamps


class Reader:
    def __init__(self, layout: Path, *, platform: Platform = Platform.ANDROID) -> None:
        self.platform = Platform(platform)
        self.layout = BoardLayout.load(layout)
        self.ocr_mask: Rect | None = None
        if self.platform == Platform.ANDROID:
            self.ocr_mask = self.layout.region("android_ocr_mask")
        else:
            # PC clients must never fall back to Android stage regions.
            pc = BoardLayout.load(layout.with_name("daily_pc.json"))
            if self.platform == Platform.WINDOWS:
                self.ocr_mask = pc.region("hd_ocr_mask")
            for key in ("floor", "shifted_stage_1", "shifted_stage_clear", "shifted_stage_3"):
                self.layout.regions[key] = pc.region(key)
        self.regions = self.layout.regions
        self.points = self.layout.fixed

    @property
    def international(self) -> bool:
        return self.platform.international

    def read(self, words: Iterable[Word], frame: int, captured: float, nav_lit: bool,
             park_card_active: bool = False, cues: frozenset[str] = frozenset(), *,
             solo_target: str = "", read_line: LineReader | None = None) -> Screen:
        all_words = [w for w in words if w.text]

        def region(key: str, minimum: float = 0.84) -> list[Word]:
            x, y, w, h = self.regions[key]
            return [t for t in all_words if t.score >= minimum
                    and x <= t.center[0] < x+w and y <= t.center[1] < y+h]

        def has(key: str, pattern: str) -> bool:
            return any(re.fullmatch(pattern, w.text) for w in region(key))

        def reread(key: str) -> list[Word]:
            return read_line(self.regions[key]) if read_line else []

        def screen(page: str, status: str = "", button: Point | None = None,
                   missions: tuple[Mission, ...] = (), *, deck_name: str = "") -> Screen:
            return Screen(page, frame, captured, missions=missions, status=status, button=button, deck_name=deck_name)

        session = boot_scene(all_words, platform=self.platform)
        if session:
            if session.name == ACCOUNT_LINK:
                return screen("account_link", "defer", session.button)
            if session.name == RECONNECT:
                return screen("reconnect", session.page, session.button)
            if session.name == TITLE:
                return screen("title", button=session.button)
            if session.name in (DOWNLOAD, OPTIMIZE):
                return screen("startup", "loading")
            return screen("blocked", session.name)
        if "promotion" in cues:
            # The image verifies the X even when OCR misses it. Reject competing
            # controls and any prompt layered over the promotional panel.
            titles = region("promotion_title", .45)
            icons = region("promotion_close", .45)
            links = region("promotion_footer", .45)
            text = _promotion_text(all_words, titles, links)
            if (nav_lit or DIALOG_DANGER.search(text) or _PACK_CONFLICT.search(text)
                    or re.search("账号|登录|验证|是否|同意|退出|决定|领取|兑换|提示|重试|维护|关闭|错误|异常|失败", text)
                    or len(icons) > 1 or (icons and icons[0].text not in {"X", "x", "×", "✕"})
                    or len(links) > 1 or (links and links[0].text in BEGINNER_DISMISS_LABELS)):
                return screen("blocked", "无法确认宣传弹窗可安全关闭，请手动检查")
            if any(len(row) != 1 or row[0].score < .9 or len(row[0].text) < 2
                   or abs(row[0].center[0] - 640) > 45 for row in (titles, links)):
                return screen("unknown", "loading")
            x, y, width, height = self.regions["promotion_close"]
            # Include the changing copy in the two-frame comparison without
            # putting raw screen text into the observed state.
            identity = digest(f"{titles[0].text}\n{links[0].text}")
            return screen("promotion", identity, (x + width // 2, y + height // 2))
        dialog_words = region("dialog_text", 0.5) + region("dialog_action", 0.5)
        middle = "".join(w.text for w in dialog_words)
        danger = DIALOG_DANGER.search(middle)
        actions = region("dialog_action", 0.45)
        overlay_actions = [w for w in all_words if w.score >= 0.45
                           and 300 <= w.center[0] < 980 and 420 <= w.center[1] < 680]
        heading = "".join(w.text for w in all_words if w.score >= 0.8
                          and 60 <= w.center[1] < 250 and 300 <= w.center[0] < 980)
        body = "".join(w.text for w in region("dialog_text", 0.6))
        if (re.search(r"是否[检檢][测測][怀懷][旧舊]服[进進]度[?？]?", heading)
                and re.search(r"[怀懷][旧舊]服", body) and re.search(r"[奖獎][励勵]", body)
                and not danger):
            button = unique_button(overlay_actions, LEGACY_DEFER_LABELS)
            return screen("legacy_progress", "defer", button) if button else screen("blocked")
        # The onboarding panel has centered instructions and one centered control.
        # Never pair background mission text with a different dialog's action.
        instructions = "".join(w.text for w in region("dialog_text", 0.75)
                               if 400 <= w.center[0] <= 880 and 225 <= w.center[1] < 420)
        if re.search("完成这些新手任务|完成這些新手任務", instructions):
            if (danger or re.search("退出|取消|是否|确认|確認|确定要|確定要|購買|消費|付費|鑽石|金幣|兌換|花费|花費",
                                    heading + middle)
                    or len(overlay_actions) != 1 or abs(overlay_actions[0].center[0] - 640) > 90
                    or not re.search("奖励|獎勵", instructions)
                    or not re.search("卡牌预组|卡牌預組|不要忘了", instructions)):
                return screen("blocked")
            button = unique_button(actions, BEGINNER_DISMISS_LABELS)
            return screen("beginner_mission", "dismiss", button) if button else screen("blocked")
        if re.search("账号验证|安全验证|重新登录|验证码|确认购买|是否|网络异常|连接失败|发生错误", middle):
            return screen("blocked")
        if has("dialog_title", "新手任务") and has("dialog_title", "完成任务[，,]获得虹卡吧[!！]"):
            # The blue footer opens the mission list. Only the X in the
            # same header as the title dismisses this promotional panel.
            icons = region("promotion_close", 0.45)
            if (nav_lit or danger or re.search("取消|确认|确定|领取|退出|充值", middle)
                    or not has("panel_footer", "新手任务")
                    or not has("dialog_action", "完成所有任务可获得1套卡牌套装和价值5包卡包的奖励[!！]")
                    or len(icons) != 1 or icons[0].text not in {"X", "×"} or icons[0].score < 0.85):
                return screen("blocked")
            return screen("beginner_preview", "dismiss", icons[0].center)
        if has("dialog_title", "特[别別]登录奖励"):
            # This event calendar sits over the home screen. Its day labels
            # overlap the usual button region. It is not a daily receipt.
            days = [w for w in all_words if 485 <= w.center[1] <= 525 and 270 <= w.center[0] < 1010
                    and w.score >= .95 and re.fullmatch(r"第\d{1,2}天", w.text)]
            blocked = screen("blocked", "无法确认特别登录奖励弹窗可安全关闭，请手动检查")
            if (nav_lit or danger or len({w.text for w in days if w in actions}) < 3
                    or not has("dialog_text", r"开放期限[：:]\d{4}/\d{1,2}/\d{1,2}(?:[01]\d|2[0-3]):[0-5]\d为止")):
                return blocked
            stamps: set[Word] = set()
            if self.platform == Platform.WINDOWS and read_line:
                stamps = _calendar_stamps(all_words, days, read_line)
            controls = [w for w in actions if w not in days and w not in stamps]
            close = unique_button(controls, {"关闭"})
            # Steam shows an already-claimed stamp above the calendar. Keep
            # rejecting claim prompts, including labels split across OCR boxes.
            calendar = "".join(w.text for w in region("dialog_text", 0.5) + actions
                               if w not in stamps and not (self.international and w.text == "已领取"
                                                          and w.score >= .95 and 270 <= w.center[1] <= 360))
            if (re.search("取消|确认|确定|领取|退出|充值|兑换", calendar)
                    or len(controls) != 1 or not close
                    or abs(close[0] - 640) > 60 or not 540 <= close[1] <= 605):
                return blocked
            return screen("special_login", "dismiss", close)
        activity = read_activity(screen("unknown"), region, self.points, cues)
        if "确定要" in middle and (not activity or activity.page != "park_room_exit"):
            return screen("blocked")
        # The plaza controls remain visible behind tutorials and the paid chest.
        # Never dismiss the tutorial or choose an appearance on the user's behalf.
        if has("park_chest", "打开乐园宝箱"):
            return screen("blocked")
        if has("park_intro_title", "影之诗乐园"):
            if (has("park_intro_text", "在【广场】中可以操作虚拟形象")
                    and has("park_intro_button", "下一页")):
                return screen("park_setup", "welcome")
            if (has("park_intro_text", "提升公会等级后，可解锁户外运动区域。")
                    and has("park_intro_button", "好的")):
                return screen("park_setup", "intro")
        if (has("park_intro_title", "创建虚拟形象") and has("park_intro_text", "在影之诗乐园中创建您的分身吧[!！]")
                and has("park_intro_button", "好的")):
            return screen("park_setup", "create")
        if (has("title", "编辑虚拟形象") and has("park_editor", "体型")
                and has("park_editor", "肤色") and has("park_decide", "决定")):
            return screen("park_setup", "editor")
        if (has("park_header", "对战入口") and
                (has("park_guide", "首先是“对战入口”。从这里") or has("park_guide", "可以打开乐园卡牌对战画面。"))):
            return screen("park_setup", "guide")
        if activity:
            if re.search("消费|支付|消耗|充值|确认购买|确定匹配|匹配中|开始匹配|加入房间", middle):
                return screen("blocked")
            return activity
        rewards = read_rewards(screen("unknown"), region, nav_lit, cues, reread)
        if "park_board_dimmed" in cues and (not rewards or rewards.page == "park_bingo"):
            # Wait out a fade or overlay. A verified key receipt above the board takes precedence.
            return screen("unknown", "loading")
        if rewards:
            return rewards
        if (has("title", "任务") and has("park_tasks_tab", "乐园任务")
                and has("park_daily_header", "每日任务") and not re.search("取消|确认|关闭|消耗|购买", middle)):
            status, point = park_key_status(region("park_daily_entry", 0.4), self.points["park_entry_card"],
                                            park_card_active)
            if status == "claimable" and "park_daily_entry_dimmed" in cues:
                status, point = "unknown", None
            board = read_board(region, self.regions, cues)
            options = [(card.key, card.point) for card in board.cards if card.point and board.find(card.key)]
            return Screen("park_tasks", frame, captured, status=status, button=point,
                          options=tuple(options), park=board)
        if (nav_lit and has("title", "影之诗乐园") and has("nav_park", "乐园")
                and has("nav_home", "主界面") and has("park_lobby_header", "广场一览")
                and not re.search("取消|确认|关闭|购买|消耗|退出", middle)):
            point = unique_button(region("park_lobby_header"), {"乐园任务"})
            ready = has("park_plaza_label", "广场") or (
                has("solo_options", "公会休闲区") and has("solo_options", "私人"))
            if not ready or "plaza_dimmed" in cues or (self.platform.pc and not point):
                return screen("park_lobby", "loading")
            if "park_entry_dimmed" in cues:
                return screen("park_setup", "restricted")
            return screen("park_lobby", "ready", point)
        if (has("dialog_title", "获得奖励|获得道具|领取奖励") and has("dialog_text", "宝箱钥匙(?:[×xX]?1把?)?")
                and not re.search("消耗|购买|支付|兑换|钻石|取消|开启宝箱", middle)):
            return screen("park_receipt", "received", unique_button(actions, {"好的", "关闭"}))
        if not nav_lit and has("dialog_title", "变更任务|任务变更"):
            if (danger or re.search("卢比|收费|扣除|兑换|花费|点券|付出", middle)
                    or any(w.text not in {"取消", "免费变更"} for w in actions)):
                return screen("blocked")
            change = unique_button(actions, {"免费变更"})
            return screen("change_dialog", "free", change) if change else screen("blocked")
        if (not nav_lit and has("dialog_title", "(每日)?登录奖励")
                and has("dialog_text", "获取今天的免费卡包吧[！!]")):
            visit = unique_button(actions, {"立刻前往"})
            if danger or _PACK_CONFLICT.search(middle) or len(actions) > 1:
                return screen("blocked")
            if not visit or abs(visit[0] - 640) > 60:
                return screen("unknown", "loading")
            return screen("login", "pack_link", visit)
        if has("title", "购买卡包") and has("details", "详情"):
            offers = region("pack_actions", 0)
            outside = "".join(w.text for w in dialog_words if w not in offers)
            if nav_lit and _PACK_CONFLICT.search(outside):
                return screen("blocked")
            if nav_lit and has("dialog_title", "购买卡包"):
                return screen("unknown", "loading")
            login = unique_button(offers, {"登录奖励"})
            buy = unique_button(offers, {"免费购买"})
            tabs = has("nav_home", "主界面") and has("nav_shop", "商店")
            if (nav_lit and tabs and len(offers) == 2 and offers == actions and login and buy
                    and abs(login[0] - buy[0]) <= 24 and 15 <= buy[1] - login[1] <= 45
                    and not DIALOG_DANGER.search(outside)):
                return screen("packs", "login_pack", buy)
            if (not nav_lit and has("dialog_title", "购买卡包")
                    and any(w.score >= 0.97 and re.fullmatch("可以免费购买1包[一-龥·]{2,16}卡包。", w.text)
                            for w in region("dialog_text"))
                    and not _PACK_CONFLICT.search(middle) and "兑换" not in middle
                    and len(offers) == 1 and offers == actions and buy and abs(buy[0] - 640) <= 60):
                return screen("login_pack_confirm", "free_one", buy)
            # During the fade the regular shop can be readable before the card
            # receipt appears. Only ignore prices inside the verified offer row.
            if (not nav_lit and tabs and has("pack_actions", "限购1包")
                    and _regular_pack_shop(offers, region("pack_coupon_icon", 0))
                    and not DIALOG_DANGER.search(outside) and not _PACK_CONFLICT.search(outside)):
                return screen("unknown", "loading")
        if (has("pack_animation", "心?点击心?") and not has("nav_home", "主界面")
                and not has("nav_shop", "商店") and not danger):
            # Flashes from the book can illuminate all four navigation crops.
            # On a restart require the actual skip icon and an isolated hint.
            isolated = all(w.score < .7 or len(w.text) < 2 or re.fullmatch("心?点击心?", w.text)
                           for w in all_words)
            status = "skip_verified" if "pack_skip" in cues and isolated else "skip"
            return screen("pack_animation", status, self.points["skip_pack_animation"])
        if not nav_lit and has("deck_title", "获得卡牌"):
            if not danger and not _PACK_CONFLICT.search(middle):
                ok = unique_button(region("pack_animation"), {"好的"})
                footer = [w for w in overlay_actions if w.center[1] >= self.regions["pack_animation"][1]]
                if ok and abs(ok[0] - 640) <= 60 and len(footer) == 1 and footer[0].center == ok:
                    return screen("login_pack_result", "received", ok)
                return screen("unknown", "loading")
            # The store behind the fading-in receipt can still be readable.
            if has("pack_actions", "用?卡包券购买") and not re.search("确认|取消|充值|支付|消耗", middle):
                return screen("unknown")
        if (has("dialog_title", "返回主界面") and has("dialog_text", "要退出影之诗乐园并返回主界面吗[?？]")
                and has("dialog_action", "取消") and not danger):
            return screen("park_exit", "confirm_home", unique_button(actions, {"返回主界面"}))
        if has("park_footer", "主界面菜单") and has("park_footer", "其他菜单"):
            return screen("park_menu", "exit", unique_button(region("park_footer"), {"返回主界面"}))
        if (has("park_header", "消息") and has("park_header", "乐园任务")
                and has("park_header", "对战入口") and not re.search("取消|确认|关闭|退出", middle)):
            if "park_entry_dimmed" in cues:
                # During the guide even the normal menu is replaced by a skip button.
                return screen("park_setup", "restricted")
            point = unique_button(region("park_header"), {"乐园任务"})
            if self.platform.pc and not point:
                return screen("unknown", "loading")
            return screen("park", "menu", point)
        close = unique_button(actions, {"关闭", "返回主页"})
        if not nav_lit:
            if not solo_target and not danger and has("dialog_title", "地城试炼"):
                if intro := dungeon_intro(screen("unknown"), region):
                    return intro
            if has("deck_title", "选择牌组[·・]?地城试炼"):
                if re.search("确认|取消|关闭|决定|充值|兑换", middle):
                    return screen("blocked")
                current = active_format(region("deck_series", .90))
                if not current:
                    return screen("blocked") if danger else screen("deck_choice", "loading")
                options = visible_decks(all_words, self.regions, cues, read_line)
                if danger and DIALOG_DANGER.search(deck_dialog_text(dialog_words, options)):
                    return screen("blocked")
                tabs = (("unlimited", unique_button(region("deck_unlimited"), {"无限制", "無限制"})),
                        ("ranked", unique_button(region("deck_ranked"), {"指定系列"})))
                return Screen("deck_choice", frame, captured, status=current,
                              deck_tabs=tuple((key, point) for key, point in tabs if point),
                              options=options)
            if (has("deck_title", "确认牌组") and has("dialog_text", "使用以下牌组进行对战。?")
                    and unique_button(region("deck_buttons"), {"取消"})):
                label = deck_label(all_words, self.regions["deck_confirm_name"], read_line)
                if danger and (not label or DIALOG_DANGER.search(deck_dialog_text(dialog_words, (label,)))):
                    return screen("blocked")
                if not label:
                    return screen("deck_confirm", "unavailable")
                decide = deck_decide_button(region("deck_buttons", .45), self.regions["deck_decide"], read_line)
                return screen("deck_confirm", "ready", decide, deck_name=label[0])
        if has("title", "地城试炼") and has("nav_solo", "单人模式"):
            if danger or re.search("确认|取消|关闭|注意事项|公告|维护中|重新连接", middle):
                return screen("blocked")

            def unselected() -> Screen:
                unknown = screen("unknown")
                if solo_target or not nav_lit or "dungeon_tab_lit" not in cues:
                    return unknown
                return scrolled_list(unknown, region)

            # Standalone trials use the current floor. Daily missions require floor one.
            if not has("floor", r"第\d+[层層]" if solo_target == "dungeon" else "第1层"):
                return unselected()
            if has("selected_stage", "关卡1") and has("solo_options", "通关奖励"):
                return screen("stage", "ready", unique_button(region("dungeon_challenge"), {"挑战"}))
            first = [w for w in region("first_stage") if w.text == "关卡1"]
            if nav_lit and len(first) == 1 and not has("first_stage", ".*解锁.*"):
                # The tap point is fixed. Compare the actual label across frames
                # so entering the crop during a drag does not look like a stop.
                return Screen("dungeon", frame, captured, status="ready", button=self.points["dungeon_first"],
                              dungeon_row=(("关卡1", first[0].center),))
            # Closing the stage panel can leave the list scrolled. The old
            # centre point now lies on locked stage 2.
            if (nav_lit and not self.platform.pc and not re.search("通关奖励|挑战", middle)
                    and len([w for w in all_words if re.fullmatch(r"关卡\d+", w.text)]) == 3
                    and unique_button(region("shifted_stage_lock"), {"完成上一关卡后解锁"})
                    and unique_button(region("shifted_stage_2"), {"关卡2"})
                    and unique_button(region("shifted_stage_3"), {"关卡3"})
                    and (left := unique_button(region("shifted_stage_1"), {"关卡1"}))):
                return screen("dungeon", "ready", left)
            # A cleared stage can scroll to the left, leaving stage 2 in
            # the normal stage-1 slot. Use only the verified first label.
            if self.platform.pc and nav_lit and not re.search("解锁|通关奖励|挑战", middle):
                stages = [word for word in all_words if re.fullmatch(r"关卡\d+", word.text)]
                if (len(stages) == 3 and has("shifted_stage_clear", "完成")
                        and unique_button(region("first_stage"), {"关卡2"})
                        and unique_button(region("shifted_stage_3"), {"关卡3"})
                        and (left := unique_button(region("shifted_stage_1"), {"关卡1"}))):
                    return screen("dungeon", "ready", left)
            return unselected()
        for mode, names in (("practice", {"练习", "练习对战"}), ("quest", {"单人任务", "Quest"}),
                            ("dungeon", {"地城试炼"})):
            if not nav_lit and mode != "dungeon":
                for status, suffix in (("victory", "胜利"), ("defeat", "失败")):
                    if has("dialog_title", f"({'|'.join(sorted(names))}){suffix}"):
                        return screen(mode + "_result", status, unique_button(actions, {"返回单人模式"}))
            if nav_lit and any(w.text in names for w in region("title")):
                if re.search("购买|消费|支付|钥匙|卡包券|钻石|消耗|匹配|阶位|房间|未开放|已结束", middle):
                    return screen(mode, "unavailable")
                button = unique_button(actions, {"免费挑战", "免费开始"})
                return screen(mode, "free" if button else "unknown", button)
        if not nav_lit:
            if re.search("消耗|消费|购买|钻石|支付|兑换|卡包券|取消|确认|充值", middle):
                return screen("blocked")
            if has("dialog_title", "登录奖励|每日登录奖励") and len(actions) == 1:
                if has("dialog_text", "今日已领取|已获得今日登录奖励|今日登录奖励已领取") and close:
                    included = has("dialog_text", "今日免费卡包已开启|今日免费开包资格已用")
                    return screen("login", "received_with_pack" if included else "received", close)
                if has("dialog_text", "今日登录奖励|今日奖励"):
                    return screen("login", "available", unique_button(actions, {"领取", "领取奖励"}))
            if has("dialog_title", "每日免费卡包") and has("dialog_text", "开包结果|获得卡牌") and close:
                return screen("pack_result", "received", close)
            if has("dialog_title", "游戏公告|更新公告") and close and len(actions) == 1:
                return screen("notice", "dismiss", close)
            return screen("unknown")

        if (not has("nav_home", "主界面")
                or re.search(r"确认|取消|关闭|注意事项|登录奖励|点击空白|公告|维护中|重新连接", middle)):
            return screen("unknown")
        home = has("level", "收藏等级") and has("pass", "对战通行证.*")
        solo = has("title", "单人模式")
        computer_menu = has("title", "电脑[对對]战")
        missions = ()
        if has("title", "任务") and has("regular", "常规") and has("refresh", "离下一个任务更新还有.*"):
            missions = tuple(read_mission(region(f"mission_{i}", 0)) for i in range(1, 4))
        if not has("nav_shop", "商店"):
            # A partial tab is not evidence of a menu. Require independent
            # landmarks and the complete label on this frame.
            daily_menu = (home or ((solo or computer_menu) and "solo_tab_lit" in cues)) and not danger
            if missions and "home_tab_lit" in cues:
                # Exclude only the coin preview verified on that mission card.
                previews = {w for i, mission in enumerate(missions, 1) if mission.coins is not None
                            for w in region(f"mission_{i}", .95)
                            if 340 <= w.center[1] <= 410 and w.text == f"{mission.coins}金币"}
                daily_menu = not DIALOG_DANGER.search("".join(w.text for w in dialog_words if w not in previews))
            shop = [w.text for w in sorted(region("nav_shop", 0), key=lambda w: w.center[0])]
            if (not (solo_target or daily_menu)
                    or shop not in ([], ["商"], ["店"], ["商店"], ["商", "店"])
                    or not unique_button(region("nav_home"), {"主界面"})
                    or not unique_button(region("nav_solo"), {"单人模式"})):
                return screen("unknown")
            hits = reread("nav_shop_label")
            if len(hits) != 1 or hits[0].text != "商店" or not .95 <= hits[0].score <= 1:
                return screen("unknown")
        if solo_target:
            if danger or not has("nav_solo", "单人模式"):
                return screen("unknown")
            if solo_target in {"puzzle", "tutorial"}:
                if solo:
                    return screen("solo", "guide", unique_button(region("battle_guide"), {"对战指南", "對戰指南"}))
                if has("title", "[对對][战戰]指南"):
                    labels = ({"盘面解谜", "盘面解密", "盤面解謎", "盤面解密"} if solo_target == "puzzle"
                              else {"对战教程", "對戰教程"})
                    return screen("guide", solo_target, unique_button(region(solo_target + "_option"), labels))
        if missions:
            return screen("missions", missions=missions)
        if solo and not danger:
            options = []
            for key, labels in (("practice", {"练习", "练习对战"}), ("quest", {"单人任务", "Quest"}),
                                ("dungeon", {"地城试炼"})):
                point = unique_button(region("solo_options"), labels)
                if point:
                    options.append((key, point))
            if has("nav_solo", "单人模式"):
                computer = unique_button(region("computer"), COMPUTER_LABELS)
                if not computer and not options and read_line and "solo_tab_lit" in cues:
                    computer = _reread_computer_button(all_words, self.regions["computer"], read_line)
                if computer:
                    return screen("solo", "computer", computer)
            if options:
                return Screen("solo", frame, captured, options=tuple(options))
        if computer_menu and has("nav_solo", "单人模式") and not danger:
            return screen("computer", "dungeon", unique_button(region("dungeon_option"), {"地城试炼"}))
        if has("title", "商店") and has("shop_packs", "购买卡包") and has("cosmetics", "装饰商店"):
            return screen("shop")
        if has("title", "购买卡包") and has("details", "详情"):
            offers = region("pack_actions", 0)
            labels = {w.text for w in offers}
            used = {"今日免费已用", "今日免费次数已用完", "今日已免费开启", "今日免费已领取"}
            if len(offers) == 1 and unique_button(offers, used):
                return screen("packs", "used")
            free = {"每日免费1包", "每日免费开1包", "今日免费1包"}
            button = unique_button(offers, free)
            if button and len(offers) == 1:
                return screen("packs", "available", button)
            if _regular_pack_shop(offers, region("pack_coupon_icon", 0)):
                return screen("packs", "regular_purchase")
            other = labels - used - free - {"免费购买", "登录奖励"}
            if any(re.search("购买|券|消费|消耗|限购|钻石|水晶|金币|卢比|付费|价格|[0-9]", label) for label in other):
                return screen("packs", "paid")
            return screen("packs", "unknown")
        if home:
            if has("home_center", ".{2,}"):
                return screen("unknown")
            if solo_target:
                return screen("home", "solo", unique_button(region("nav_solo"), {"单人模式"}))
            options = []
            if "gift_icon" in cues:
                options.append(("gift_box", self.points["open_gift_box"]))
            if point := pass_entry(region("pass", .45), read_line):
                options.append(("free_pass", point))
            return Screen("home", frame, captured, options=tuple(options))
        return screen("unknown")
