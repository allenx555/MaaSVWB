"""Pure interpretation of one 1280x720 OCR read. Never export the raw screen."""
from __future__ import annotations

from pathlib import Path
import re
from typing import Iterable

from runtime.game_text import game_labels, game_pattern
from daily.dungeon_deck import active_format, deck_decide_button, deck_dialog_text, deck_label, visible_decks
from daily.dungeon_pages import cleared_pc_stage, dungeon_intro, scrolled_list
from daily.park_board import read_board
from daily.park_pages import read_activity
from daily.reward_pages import pass_entry, read_rewards
from daily.screen import LineReader, Mission, Point, Screen, Word, unique_button
from daily.session import ACCOUNT_LINK, DOWNLOAD, OPTIMIZE, RECONNECT, TITLE, boot_scene
from routine import Platform, digest
from solution_engine.layout import BoardLayout, Rect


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
    candidates = [word for word in words if word.text in game_labels("computer")]
    if len(candidates) != 1 or not .84 <= candidates[0].score < .95:
        return None
    cx, cy = candidates[0].center
    x, y, width, height = roi
    if abs(cx - (x + width // 2)) > 8 or not y + 16 <= cy <= y + height - 16:
        return None
    hits = read_line((x, cy - 16, width, 32))
    if len(hits) == 1 and hits[0].text in game_labels("computer") and .95 <= hits[0].score <= 1:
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
        amounts = [w for w in words if 340 <= w.center[1] <= 425 and game_pattern("observation.coins").fullmatch(w.text)]
        if len(amounts) == 1 and amounts[0].score >= 0.95 and amounts[0].center[1] <= 410:
            coins = int(amounts[0].text[:-2])
        vials = [w for w in words if 340 <= w.center[1] <= 425 and game_pattern("observation.vials").fullmatch(w.text)]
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
    pattern = game_pattern("park_board.progress")
    progress = [m for t in text if (m := pattern.fullmatch(t))]
    title = "".join(t for t in text if t not in controls | {"进度", "挑战"} and not pattern.fullmatch(t))
    title = re.sub(r"\d{7,}", "…", title)
    unknown = Mission(title[:80] or "内容未识别", "unknown", confidence=confidence)
    if not title or len(title) > 80 or len(progress) != 1 or not game_pattern("observation.missionAction").search(title):
        return unknown
    current, total = map(int, progress[0].groups())
    if not 0 <= current <= total or not total:
        return unknown
    mode = ("pvp" if game_pattern("observation.multiplayer").search(title)
            else "practice" if "练习" in title else "dungeon" if "地城" in title
            else "quest" if game_pattern("observation.solo").search(title)
            else "solo" if "单人" in title else "battle" if game_pattern("observation.objective").search(title)
            else "unknown")
    button = unique_button(words, game_labels("claim"))
    state = "manual"
    if current == total:
        if set(text) & {"已领取", "已领取奖励"} and not button:
            state = "claimed"
        elif button and not game_pattern("observation.refresh").search("".join(text)):
            state = "claimable"
        elif not button:
            state = "complete"
        else:
            return unknown
    elif set(text) & (controls - {"变更", "更换"}):
        return unknown
    change = unique_button([w for w in words if 505 <= w.center[1] <= 550], game_labels("refresh"))
    return Mission(title, state, digest(f"{title}/{total}"), current, total, mode, confidence, button, change, coins)


def _regular_pack_shop(offers: list[Word], icon: list[Word]) -> bool:
    """Evidence for a post-receipt check only. Never return a purchase point."""
    purchase = unique_button(offers, game_labels("buy"))
    if not purchase or purchase[0] < 850:
        return False
    labels = {w.text for w in offers}
    if labels <= {"购买", "用卡包券购买"} and len(offers) == len(labels) and all(w.score >= 0.95 for w in offers):
        return True
    # On the three-column shop the coupon action replaces the login offer.
    # Prices alone, or even a faint leftover free label, cannot confirm it.
    coupon = unique_button(offers, game_labels("ticket"))
    limit = unique_button(offers, game_labels("onePack"))
    daily = unique_button(offers, game_labels("oncePerDay"))
    if not (coupon and limit and daily and 650 <= coupon[0] <= 790 and 870 <= purchase[0] <= 990
            and min(limit[0], daily[0]) >= 1040 and abs(coupon[1] - purchase[1]) <= 12):
        return False
    for w in offers:
        if game_pattern("observation.purchase").fullmatch(w.text):
            continue
        # The small coupon icon below its label can produce low-score OCR noise.
        if not (icon == [w] and w.score < 0.4 and not game_pattern("observation.freeMarker").search(w.text)):
            return False
    return all(sum(w.text == label for w in offers) == 1 for label in ("用卡包券购买", "购买", "限购1包", "1天1次"))


def park_key_status(words: list[Word], card: Point, active: bool) -> tuple[str, Point | None]:
    """Only the upper daily card. The second key requires a multiplayer match."""
    labels = [w.text for w in words if w.score >= 0.95]
    if (labels.count("进入乐园") != 1 or labels.count("宝箱钥匙1把") != 1
            or any(game_pattern("observation.parkGoal").search(w.text) for w in words)):
        return "unknown", None
    progress = [s for s in labels if s.startswith("进度")]
    done = any(game_pattern("observation.done").fullmatch(w.text) and w.score >= 0.8 for w in words)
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
            for key in ("floor", "shifted_stage_1", "shifted_stage_clear", "shifted_stage_3",
                        "rewound_stage_1", "rewound_stage_clear", "rewound_stage_2", "rewound_stage_3"):
                self.layout.regions[key] = pc.region(key)
        self.regions = self.layout.regions
        self.points = self.layout.fixed

    @property
    def international(self) -> bool:
        return self.platform.international

    def read(self, words: Iterable[Word], frame: int, captured: float, nav_lit: bool,
             park_card_active: bool = False, cues: frozenset[str] = frozenset(), *,
             solo_target: str = "", read_line: LineReader | None = None,
             read_region: LineReader | None = None) -> Screen:
        all_words = [w for w in words if w.text]

        def region(key: str, minimum: float = 0.84) -> list[Word]:
            x, y, w, h = self.regions[key]
            return [t for t in all_words if t.score >= minimum
                    and x <= t.center[0] < x+w and y <= t.center[1] < y+h]

        def has(key: str, pattern: re.Pattern[str]) -> bool:
            return any(pattern.fullmatch(w.text) for w in region(key))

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
            if (nav_lit or game_pattern("screen.dialogDanger").search(text) or game_pattern("observation.packConflict").search(text)
                    or game_pattern("observation.promotionDialog").search(text)
                    or len(icons) > 1 or (icons and icons[0].text not in {"X", "x", "×", "✕"})
                    or len(links) > 1 or (links and links[0].text in game_labels("dismiss"))):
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
        danger = game_pattern("screen.dialogDanger").search(middle)
        actions = region("dialog_action", 0.45)
        overlay_actions = [w for w in all_words if w.score >= 0.45
                           and 300 <= w.center[0] < 980 and 420 <= w.center[1] < 680]
        heading = "".join(w.text for w in all_words if w.score >= 0.8
                          and 60 <= w.center[1] < 250 and 300 <= w.center[0] < 980)
        body = "".join(w.text for w in region("dialog_text", 0.6))
        if (game_pattern("observation.legacyCheck").search(heading)
                and game_pattern("observation.legacyClient").search(body) and game_pattern("observation.campaignReward").search(body)
                and not danger):
            button = unique_button(overlay_actions, game_labels("defer"))
            return screen("legacy_progress", "defer", button) if button else screen("blocked")
        # The onboarding panel has centered instructions and one centered control.
        # Never pair background mission text with a different dialog's action.
        instructions = "".join(w.text for w in region("dialog_text", 0.75)
                               if 400 <= w.center[0] <= 880 and 225 <= w.center[1] < 420)
        if game_pattern("observation.beginnerTask").search(instructions):
            if (danger or game_pattern("observation.beginnerDanger").search(heading + middle)
                    or len(overlay_actions) != 1 or abs(overlay_actions[0].center[0] - 640) > 90
                    or not game_pattern("observation.reward").search(instructions)
                    or not game_pattern("observation.prebuiltDeck").search(instructions)):
                return screen("blocked")
            button = unique_button(actions, game_labels("dismiss"))
            return screen("beginner_mission", "dismiss", button) if button else screen("blocked")
        if game_pattern("observation.manualLogin").search(middle):
            return screen("blocked")
        if has("dialog_title", game_pattern("page.beginner")) and has("dialog_title", game_pattern("page.beginnerTitle")):
            # The blue footer opens the mission list. Only the X in the
            # same header as the title dismisses this promotional panel.
            icons = region("promotion_close", 0.45)
            if (nav_lit or danger or game_pattern("observation.calendarDanger").search(middle)
                    or not has("panel_footer", game_pattern("page.beginner"))
                    or not has("dialog_action", game_pattern("page.beginnerReward"))
                    or len(icons) != 1 or icons[0].text not in {"X", "×"} or icons[0].score < 0.85):
                return screen("blocked")
            return screen("beginner_preview", "dismiss", icons[0].center)
        if has("dialog_title", game_pattern("page.loginBonus")):
            # This event calendar sits over the home screen. Its day labels
            # overlap the usual button region. It is not a daily receipt.
            days = [w for w in all_words if 485 <= w.center[1] <= 525 and 270 <= w.center[0] < 1010
                    and w.score >= .95 and game_pattern("observation.calendarDay").fullmatch(w.text)]
            blocked = screen("blocked", "无法确认特别登录奖励弹窗可安全关闭，请手动检查")
            if (nav_lit or danger or len({w.text for w in days if w in actions}) < 3
                    or not has("dialog_text", game_pattern("page.expiry"))):
                return blocked
            stamps: set[Word] = set()
            if self.platform == Platform.WINDOWS and read_line:
                stamps = _calendar_stamps(all_words, days, read_line)
            controls = [w for w in actions if w not in days and w not in stamps]
            close = unique_button(controls, game_labels("close"))
            # Steam shows an already-claimed stamp above the calendar. Keep
            # rejecting claim prompts, including labels split across OCR boxes.
            calendar = "".join(w.text for w in region("dialog_text", 0.5) + actions
                               if w not in stamps and not (self.international and w.text == "已领取"
                                                          and w.score >= .95 and 270 <= w.center[1] <= 360))
            if (game_pattern("observation.rewardAction").search(calendar)
                    or len(controls) != 1 or not close
                    or abs(close[0] - 640) > 60 or not 540 <= close[1] <= 605):
                return blocked
            return screen("special_login", "dismiss", close)
        activity = read_activity(screen("unknown"), region, self.points, cues)
        if "确定要" in middle and (not activity or activity.page != "park_room_exit"):
            return screen("blocked")
        # The plaza controls remain visible behind tutorials and the paid chest.
        # Never dismiss the tutorial or choose an appearance on the user's behalf.
        if has("park_chest", game_pattern("page.chest")):
            return screen("blocked")
        if has("park_intro_title", game_pattern("page.park")):
            if (has("park_intro_text", game_pattern("page.plazaIntro"))
                    and has("park_intro_button", game_pattern("page.next"))):
                return screen("park_setup", "welcome")
            if (has("park_intro_text", game_pattern("page.guildNotice"))
                    and has("park_intro_button", game_pattern("page.ok"))):
                return screen("park_setup", "intro")
        if (has("park_intro_title", game_pattern("page.createAvatar")) and has("park_intro_text", game_pattern("page.avatarIntro"))
                and has("park_intro_button", game_pattern("page.ok"))):
            return screen("park_setup", "create")
        if (has("title", game_pattern("page.editAvatar")) and has("park_editor", game_pattern("page.body"))
                and has("park_editor", game_pattern("page.skin")) and has("park_decide", game_pattern("page.decide"))):
            return screen("park_setup", "editor")
        if (has("park_header", game_pattern("page.battleEntry")) and
                (has("park_guide", game_pattern("page.entryIntro")) or has("park_guide", game_pattern("page.battleIntro")))):
            return screen("park_setup", "guide")
        if activity:
            if game_pattern("observation.payment").search(middle):
                return screen("blocked")
            return activity
        rewards = read_rewards(screen("unknown"), region, nav_lit, cues, reread)
        if "park_board_dimmed" in cues and (not rewards or rewards.page == "park_bingo"):
            # Wait out a fade or overlay. A verified key receipt above the board takes precedence.
            return screen("unknown", "loading")
        if rewards:
            return rewards
        if (has("title", game_pattern("page.missions")) and has("park_tasks_tab", game_pattern("page.parkMissions"))
                and has("park_daily_header", game_pattern("page.daily")) and not game_pattern("observation.claimConflict").search(middle)):
            status, point = park_key_status(region("park_daily_entry", 0.4), self.points["park_entry_card"],
                                            park_card_active)
            if status == "claimable" and "park_daily_entry_dimmed" in cues:
                status, point = "unknown", None
            board = read_board(region, self.regions, cues)
            options = [(card.key, card.point) for card in board.cards if card.point and board.find(card.key)]
            return Screen("park_tasks", frame, captured, status=status, button=point,
                          options=tuple(options), park=board)
        if (nav_lit and has("title", game_pattern("page.park")) and has("nav_park", game_pattern("page.parkTab"))
                and has("nav_home", game_pattern("page.home")) and has("park_lobby_header", game_pattern("page.lobbies"))
                and not game_pattern("observation.freeConflict").search(middle)):
            point = unique_button(region("park_lobby_header"), game_labels("parkMissions"))
            ready = has("park_plaza_label", game_pattern("page.plaza")) or (
                has("solo_options", game_pattern("page.guildLounge")) and has("solo_options", game_pattern("page.private")))
            if not ready or "plaza_dimmed" in cues or (self.platform.pc and not point):
                return screen("park_lobby", "loading")
            if "park_entry_dimmed" in cues:
                return screen("park_setup", "restricted")
            return screen("park_lobby", "ready", point)
        if (has("dialog_title", game_pattern("page.reward")) and has("dialog_text", game_pattern("page.chestKey"))
                and not game_pattern("observation.packCost").search(middle)):
            return screen("park_receipt", "received", unique_button(actions, game_labels("dismissReward")))
        if not nav_lit and has("dialog_title", game_pattern("page.refresh")):
            if (danger or game_pattern("observation.ticketCost").search(middle)
                    or any(w.text not in {"取消", "免费变更"} for w in actions)):
                return screen("blocked")
            change = unique_button(actions, game_labels("freeRefresh"))
            return screen("change_dialog", "free", change) if change else screen("blocked")
        if (not nav_lit and has("dialog_title", game_pattern("page.login"))
                and has("dialog_text", game_pattern("page.freePack"))):
            visit = unique_button(actions, game_labels("go"))
            if danger or game_pattern("observation.packConflict").search(middle) or len(actions) > 1:
                return screen("blocked")
            if not visit or abs(visit[0] - 640) > 60:
                return screen("unknown", "loading")
            return screen("login", "pack_link", visit)
        if has("title", game_pattern("page.packs")) and has("details", game_pattern("page.details")):
            offers = region("pack_actions", 0)
            outside = "".join(w.text for w in dialog_words if w not in offers)
            if nav_lit and game_pattern("observation.packConflict").search(outside):
                return screen("blocked")
            if nav_lit and has("dialog_title", game_pattern("page.packs")):
                return screen("unknown", "loading")
            login = unique_button(offers, game_labels("loginReward"))
            buy = unique_button(offers, game_labels("buyFree"))
            tabs = has("nav_home", game_pattern("page.home")) and has("nav_shop", game_pattern("page.shop"))
            if (nav_lit and tabs and len(offers) == 2 and offers == actions and login and buy
                    and abs(login[0] - buy[0]) <= 24 and 15 <= buy[1] - login[1] <= 45
                    and not game_pattern("screen.dialogDanger").search(outside)):
                return screen("packs", "login_pack", buy)
            if (not nav_lit and has("dialog_title", game_pattern("page.packs"))
                    and any(w.score >= 0.97 and game_pattern("observation.freePack").fullmatch(w.text)
                            for w in region("dialog_text"))
                    and not game_pattern("observation.packConflict").search(middle) and "兑换" not in middle
                    and len(offers) == 1 and offers == actions and buy and abs(buy[0] - 640) <= 60):
                return screen("login_pack_confirm", "free_one", buy)
            # During the fade the regular shop can be readable before the card
            # receipt appears. Only ignore prices inside the verified offer row.
            if (not nav_lit and tabs and has("pack_actions", game_pattern("page.onePack"))
                    and _regular_pack_shop(offers, region("pack_coupon_icon", 0))
                    and not game_pattern("screen.dialogDanger").search(outside) and not game_pattern("observation.packConflict").search(outside)):
                return screen("unknown", "loading")
        if (has("pack_animation", game_pattern("observation.tapHint")) and not has("nav_home", game_pattern("page.home"))
                and not has("nav_shop", game_pattern("page.shop")) and not danger):
            # Flashes from the book can illuminate all four navigation crops.
            # On a restart require the actual skip icon and an isolated hint.
            isolated = all(w.score < .7 or len(w.text) < 2 or game_pattern("observation.tapHint").fullmatch(w.text)
                           for w in all_words)
            status = "skip_verified" if "pack_skip" in cues and isolated else "skip"
            return screen("pack_animation", status, self.points["skip_pack_animation"])
        if not nav_lit and has("deck_title", game_pattern("page.cards")):
            if not danger and not game_pattern("observation.packConflict").search(middle):
                ok = unique_button(region("pack_animation"), game_labels("ok"))
                footer = [w for w in overlay_actions if w.center[1] >= self.regions["pack_animation"][1]]
                if ok and abs(ok[0] - 640) <= 60 and len(footer) == 1 and footer[0].center == ok:
                    return screen("login_pack_result", "received", ok)
                return screen("unknown", "loading")
            # The store behind the fading-in receipt can still be readable.
            if has("pack_actions", game_pattern("page.useTicket")) and not game_pattern("observation.checkout").search(middle):
                return screen("unknown")
        if (has("dialog_title", game_pattern("page.returnHome")) and has("dialog_text", game_pattern("page.exitPark"))
                and has("dialog_action", game_pattern("page.cancel")) and not danger):
            return screen("park_exit", "confirm_home", unique_button(actions, game_labels("returnHome")))
        if has("park_footer", game_pattern("page.homeMenu")) and has("park_footer", game_pattern("page.otherMenu")):
            return screen("park_menu", "exit", unique_button(region("park_footer"), game_labels("returnHome")))
        if (has("park_header", game_pattern("page.messages")) and has("park_header", game_pattern("page.parkMissions"))
                and has("park_header", game_pattern("page.battleEntry")) and not game_pattern("observation.cancel").search(middle)):
            if "park_entry_dimmed" in cues:
                # During the guide even the normal menu is replaced by a skip button.
                return screen("park_setup", "restricted")
            point = unique_button(region("park_header"), game_labels("parkMissions"))
            if self.platform.pc and not point:
                return screen("unknown", "loading")
            return screen("park", "menu", point)
        close = unique_button(actions, game_labels("closeOrHome"))
        if not nav_lit:
            if not solo_target and not danger and has("dialog_title", game_pattern("page.dungeon")):
                if intro := dungeon_intro(screen("unknown"), region):
                    return intro
            if has("deck_title", game_pattern("page.selectDeck")):
                if game_pattern("observation.actionDialog").search(middle):
                    return screen("blocked")
                current = active_format(region("deck_series", .90))
                if not current:
                    return screen("blocked") if danger else screen("deck_choice", "loading")
                options = visible_decks(all_words, self.regions, cues, read_line)
                if danger and game_pattern("screen.dialogDanger").search(deck_dialog_text(dialog_words, options)):
                    return screen("blocked")
                tabs = (("unlimited", unique_button(region("deck_unlimited"), game_labels("deckUnlimited"))),
                        ("ranked", unique_button(region("deck_ranked"), game_labels("ranked"))))
                return Screen("deck_choice", frame, captured, status=current,
                              deck_tabs=tuple((key, point) for key, point in tabs if point),
                              options=options)
            if (has("deck_title", game_pattern("page.confirmDeck")) and has("dialog_text", game_pattern("page.deckPrompt"))
                    and unique_button(region("deck_buttons"), game_labels("cancel"))):
                label = deck_label(all_words, self.regions["deck_confirm_name"], read_line)
                if danger and (not label or game_pattern("screen.dialogDanger").search(deck_dialog_text(dialog_words, (label,)))):
                    return screen("blocked")
                if not label:
                    return screen("deck_confirm", "unavailable")
                decide = deck_decide_button(region("deck_buttons", .45), self.regions["deck_decide"], read_line)
                return screen("deck_confirm", "ready", decide, deck_name=label[0])
        if has("title", game_pattern("page.dungeon")) and has("nav_solo", game_pattern("page.solo")):
            if danger or game_pattern("observation.returnDialog").search(middle):
                return screen("blocked")
            # A missed first label must not turn the rest of the leftmost row
            # into permission to drag. Only the complete row may authorize a tap.
            rewound = self.platform.pc and (
                has("rewound_stage_1", game_pattern("page.stageOne"))
                or any(w.text in game_labels("stage2") for w in region("rewound_stage_2"))
                or any(w.text in game_labels("stage3") for w in region("rewound_stage_3"))
            )

            def unselected() -> Screen:
                unknown = screen("unknown")
                can_scroll = not solo_target or (solo_target == "dungeon" and self.platform.pc)
                # At the left limit an incomplete row needs a fresh read, never another drag.
                if rewound or not can_scroll or not nav_lit or "dungeon_tab_lit" not in cues:
                    return unknown
                return scrolled_list(unknown, region)

            floor = game_pattern("page.floor") if solo_target == "dungeon" and not rewound else game_pattern("page.floorOne")
            if not has("floor", floor):
                return unselected()
            if has("selected_stage", game_pattern("page.stageOne")) and has("solo_options", game_pattern("page.clearReward")):
                if self.platform.pc:
                    # Overlapping labels during the transition cannot confirm a selection.
                    floors = [w for w in region("floor", .45) if game_pattern("page.floor").fullmatch(w.text)]
                    stages = [w for w in region("selected_stage", .45)
                              if game_pattern("dungeon_pages.stage").fullmatch(w.text)]
                    if len(floors) != 1 or len(stages) != 1:
                        return screen("unknown")
                return screen("stage", "ready", unique_button(region("dungeon_challenge"), game_labels("challenge")))
            if self.platform.pc and nav_lit and (rewound or has("shifted_stage_1", game_pattern("page.stageOne"))):
                if left := cleared_pc_stage(all_words, region, reread, rewound=rewound):
                    return screen("dungeon", "ready", left)
                return unselected()
            first = [w for w in region("first_stage") if w.text == "关卡1"]
            if nav_lit and len(first) == 1 and not has("first_stage", game_pattern("page.unlock")):
                # The tap point is fixed. Compare the actual label across frames
                # so entering the crop during a drag does not look like a stop.
                return Screen("dungeon", frame, captured, status="ready", button=self.points["dungeon_first"],
                              dungeon_row=(("关卡1", first[0].center),))
            # Closing the stage panel can leave the list scrolled. The old
            # centre point now lies on locked stage 2.
            if (nav_lit and not self.platform.pc and not game_pattern("observation.stageReward").search(middle)
                    and len([w for w in all_words if game_pattern("observation.stageNumber").fullmatch(w.text)]) == 3
                    and unique_button(region("shifted_stage_lock"), game_labels("unlock"))
                    and unique_button(region("shifted_stage_2"), game_labels("stage2"))
                    and unique_button(region("shifted_stage_3"), game_labels("stage3"))
                    and (left := unique_button(region("shifted_stage_1"), game_labels("stage1")))):
                return screen("dungeon", "ready", left)
            return unselected()
        for mode, names in (("practice", {"练习", "练习对战"}), ("quest", {"单人任务", "Quest"}),
                            ("dungeon", {"地城试炼"})):
            if not nav_lit and mode != "dungeon":
                for status, suffix in (("victory", "胜利"), ("defeat", "失败")):
                    if has("dialog_title", re.compile(f"({'|'.join(sorted(names))}){suffix}")):
                        return screen(mode + "_result", status, unique_button(actions, game_labels("returnSolo")))
            if nav_lit and any(w.text in names for w in region("title")):
                if game_pattern("observation.shopDanger").search(middle):
                    return screen(mode, "unavailable")
                button = unique_button(actions, game_labels("freeStart"))
                return screen(mode, "free" if button else "unknown", button)
        if not nav_lit:
            if game_pattern("observation.refreshDanger").search(middle):
                return screen("blocked")
            if has("dialog_title", game_pattern("page.loginReceipt")) and len(actions) == 1:
                if has("dialog_text", game_pattern("page.claimed")) and close:
                    included = has("dialog_text", game_pattern("page.packOpened"))
                    return screen("login", "received_with_pack" if included else "received", close)
                if has("dialog_text", game_pattern("page.todayReward")):
                    return screen("login", "available", unique_button(actions, game_labels("claim")))
            if has("dialog_title", game_pattern("page.dailyPack")) and has("dialog_text", game_pattern("page.result")) and close:
                return screen("pack_result", "received", close)
            if has("dialog_title", game_pattern("page.notice")) and close and len(actions) == 1:
                return screen("notice", "dismiss", close)
            return screen("unknown")

        if (not has("nav_home", game_pattern("page.home"))
                or game_pattern("observation.prompt").search(middle)):
            return screen("unknown")
        level = has("level", game_pattern("page.collection"))
        banner = has("pass", game_pattern("page.pass"))
        home = level and banner
        solo = has("title", game_pattern("page.solo"))
        computer_menu = has("title", game_pattern("page.computer"))
        missions = ()
        if (has("title", game_pattern("page.missions")) and has("regular", game_pattern("page.regular"))
                and has("refresh", game_pattern("page.nextMission"))):
            missions = tuple(read_mission(region(f"mission_{i}", 0)) for i in range(1, 4))
        if not has("nav_shop", game_pattern("page.shop")):
            # A partial tab is not evidence of a menu. Require independent
            # landmarks and the complete label on this frame.
            daily_menu = (home or ((solo or computer_menu) and "solo_tab_lit" in cues)) and not danger
            if missions and "home_tab_lit" in cues:
                # Exclude only the coin preview verified on that mission card.
                previews = {w for i, mission in enumerate(missions, 1) if mission.coins is not None
                            for w in region(f"mission_{i}", .95)
                            if 340 <= w.center[1] <= 410 and w.text == f"{mission.coins}金币"}
                daily_menu = not game_pattern("screen.dialogDanger").search("".join(w.text for w in dialog_words if w not in previews))
            shop = [w.text for w in sorted(region("nav_shop", 0), key=lambda w: w.center[0])]
            if (not (solo_target or daily_menu)
                    or shop not in ([], ["商"], ["店"], ["商店"], ["商", "店"])
                    or not unique_button(region("nav_home"), game_labels("home"))
                    or not unique_button(region("nav_solo"), game_labels("solo"))):
                return screen("unknown")
            hits = reread("nav_shop_label")
            if len(hits) != 1 or hits[0].text != "商店" or not .95 <= hits[0].score <= 1:
                return screen("unknown")
        if solo_target:
            if danger or not has("nav_solo", game_pattern("page.solo")):
                return screen("unknown")
            if solo_target in {"puzzle", "tutorial"}:
                if solo:
                    return screen("solo", "guide", unique_button(region("battle_guide"), game_labels("battleGuide")))
                if has("title", game_pattern("page.guide")):
                    labels = game_labels("puzzles") if solo_target == "puzzle" else game_labels("tutorials")
                    return screen("guide", solo_target, unique_button(region(solo_target + "_option"), labels))
        if missions:
            return screen("missions", missions=missions)
        if solo and not danger:
            options = []
            for key, labels in (("practice", game_labels("practice")), ("quest", game_labels("quest")),
                                ("dungeon", game_labels("dungeon"))):
                point = unique_button(region("solo_options"), labels)
                if point:
                    options.append((key, point))
            if has("nav_solo", game_pattern("page.solo")):
                computer = unique_button(region("computer"), game_labels("computer"))
                if not computer and not options and read_line and "solo_tab_lit" in cues:
                    computer = _reread_computer_button(all_words, self.regions["computer"], read_line)
                if computer:
                    return screen("solo", "computer", computer)
            if options:
                return Screen("solo", frame, captured, options=tuple(options))
        if computer_menu and has("nav_solo", game_pattern("page.solo")) and not danger:
            return screen("computer", "dungeon", unique_button(region("dungeon_option"), game_labels("dungeon")))
        if has("title", game_pattern("page.shop")) and has("shop_packs", game_pattern("page.packs")) and has("cosmetics", game_pattern("page.cosmetics")):
            return screen("shop")
        if has("title", game_pattern("page.packs")) and has("details", game_pattern("page.details")):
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
            if any(game_pattern("observation.rewardDanger").search(label) for label in other):
                return screen("packs", "paid")
            return screen("packs", "unknown")
        if not (level or banner) or has("home_center", game_pattern("page.center")):
            return screen("unknown")
        if (not home and read_region and solo_target in ("", "dungeon") and not danger
                and unique_button(region("nav_home"), game_labels("home"))
                and unique_button(region("nav_solo"), game_labels("solo"))
                and unique_button(region("nav_shop"), game_labels("shop"))):
            # Use the crop only for page identity, never as a new reward button.
            key, pattern = ("pass", "reward_pages.pass") if level else ("level", "page.collection")
            crop = read_region(self.regions[key])
            # A successful crop cannot clear a warning in either original landmark.
            # Check each area separately, including labels split across OCR boxes.
            if any(game_pattern("screen.dialogDanger").search("".join(w.text for w in area if w.score >= .45))
                   for area in (region("level", .45), region("pass", .45), crop)):
                return screen("unknown")
            hits = [w for w in crop if game_pattern(pattern).fullmatch(w.text)]
            home = len(hits) == 1 and .95 <= hits[0].score <= 1
            if not home and solo_target == "dungeon":
                # The ranked tile is normal here. Wait for complete Home reads
                # before routing instead of treating it as a battle conflict.
                return screen("home", "loading")
        if home:
            if solo_target:
                return screen("home", "solo", unique_button(region("nav_solo"), game_labels("solo")))
            options = []
            if "gift_icon" in cues:
                options.append(("gift_box", self.points["open_gift_box"]))
            if point := pass_entry(region("pass", .45), read_line):
                options.append(("free_pass", point))
            return Screen("home", frame, captured, options=tuple(options))
        return screen("unknown")
