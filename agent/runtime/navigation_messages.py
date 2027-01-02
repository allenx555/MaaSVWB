"""Describe daily navigation failures using known controls, never raw OCR text."""
from __future__ import annotations

from daily.screen import Screen
from runtime.i18n import tr


_PAGES = {
    "home": "navigation.home", "solo": "navigation.solo", "computer": "navigation.computer",
    "missions": "navigation.missions", "change_dialog": "navigation.changeMission",
    "login": "catalog.login_rewards.label", "gift_box": "catalog.gift_box.label",
    "free_pass": "navigation.battlePass", "reward_receipt": "navigation.rewardReceipt",
    "shop": "navigation.shop", "packs": "navigation.packs", "pack_result": "navigation.packResult",
    "login_pack_confirm": "navigation.packConfirm", "login_pack_result": "navigation.packResult",
    "pack_animation": "navigation.packAnimation",
    "dungeon": "navigation.dungeonList", "dungeon_welcome": "navigation.dungeonWelcome",
    "stage": "navigation.stageDetails", "deck_choice": "navigation.deckChoice",
    "deck_confirm": "navigation.deckConfirm",
    "park_lobby": "navigation.parkLobby", "park": "navigation.plaza", "park_tasks": "navigation.parkTasks",
    "park_receipt": "navigation.keyReceipt", "park_chat": "navigation.parkChat",
    "park_menu": "navigation.parkMenu", "park_exit": "navigation.parkExit",
    "park_battle_menu": "navigation.parkBattle", "park_spectators": "navigation.spectatorList",
    "park_spectator_room": "navigation.spectatorRoom", "park_watching": "navigation.spectating",
    "park_spectator_menu": "navigation.spectatorMenu", "park_spectator_end": "navigation.endSpectating",
    "park_room_exit": "navigation.leaveRoom",
}

_BUTTONS = {
    "home": "navigation.homeButton", "dungeon": "catalog.dungeon_once.label",
    "next_dungeon_intro": "navigation.nextPage", "close_dungeon_intro": "navigation.closeIntro",
    "dungeon_first": "navigation.firstStage", "challenge_stage": "navigation.challenge",
    "open_deck_list": "navigation.deckCover", "play_dungeon": "navigation.startMatch",
}


def button_label(action: str) -> str:
    key = _BUTTONS.get(action) or _PAGES.get(action)
    return tr(key) if key else ""


def page_label(page: str, status: str | None = None) -> str:
    if page == "deck_choice" and status in ("ranked", "unlimited"):
        return tr("navigation.deckFormat", tr("deck.ranked" if status == "ranked" else "hub.unlimited"))
    return tr(_PAGES[page]) if page in _PAGES else ""


def after_action(action: str, message: str) -> str:
    if action == "scroll_dungeon":
        return tr("navigation.afterScroll", message)
    if action == "select_deck":
        return tr("navigation.afterDeckSelection", message)
    if action == "switch_deck_format":
        return tr("navigation.afterFormatSwitch", message)
    if button := button_label(action):
        return tr("navigation.afterTap", button, message)
    return message


def page_timeout(pages: set[str] | None, status: str | None, action: str, last: Screen | None) -> str:
    if not pages:
        message = tr("navigation.currentTimeout")
    elif pages == {"dungeon_shop_intro"}:
        message = tr("navigation.introTimeout")
    elif pages == {"free_pass"}:
        message = tr("navigation.passTimeout")
    elif pages == {"home", "solo", "computer", "park", "dungeon"}:
        # Settlement uses a separate return button outside Navigator.input.
        return tr("navigation.settlementTimeout")
    elif pages == {action} and action in _PAGES and action not in _BUTTONS:
        message = tr("navigation.samePageTimeout")
    else:
        target = tr("navigation.or").join(page_label(p, status) for p in sorted(pages) if p in _PAGES)
        if "dungeon" in pages:
            message = tr("navigation.dungeonTimeout", target)
        else:
            message = tr("navigation.targetTimeout", target) if target else tr("navigation.currentTimeout")
    message = after_action(action, message)
    if last and (not pages or last.page not in pages or status and last.status != status):
        if label := page_label(last.page, last.status):
            message = tr("navigation.lastPage", message, label)
    return message
