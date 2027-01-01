"""Direct claims for gifts and eligible battle pass rewards."""
from __future__ import annotations

from daily.screen import Screen
from routine.device import Blocked
from routine.runner import Outcome
from runtime.i18n import tr
from runtime.navigation import Navigator


_LABEL_KEYS = {"gift_box": "catalog.gift_box.label", "free_pass": "catalog.free_pass.label"}


def verify_reward(nav: Navigator, key: str, page: Screen) -> Outcome:
    label = tr(_LABEL_KEYS[key])
    if nav.journal.operations().get(key) != "pending":
        raise Blocked(tr("reward.missingRecord", label))
    receipt = page.page == "reward_receipt" and page.status == key
    if receipt:
        nav.input(page, "close_reward_receipt", page.button)
        page = nav.observe({key}, extra_reads=6)
    if page.page != key:
        raise Blocked("奖励回执来源不符，未继续操作")
    if page.status != "empty" and not receipt:
        nav.pause(0.8)
        page = nav.observe({key})
        if page.status != "empty":
            raise Blocked(tr("reward.notConfirmed", label))
    nav.journal.confirm(key, f"receipt={receipt} frame={page.frame}")
    if page.status != "empty":
        return Outcome("partial", tr("runner.receiptFoundCheckRemainingRewards", label) + page.notice,
                       "reward_remaining", page.frame)
    return Outcome("succeeded", tr("runner.claimedVerified", label), "reward_received", page.frame)


def collect_reward(nav: Navigator, key: str) -> Outcome:
    label = tr(_LABEL_KEYS[key])
    current = nav.observe()
    state = nav.journal.operations().get(key)
    if current.page == key:
        page = current
    else:
        home = current if current.page == "home" else nav.goto("home")
        point = dict(home.options).get(key)
        if not point:
            return Outcome("partial", tr("runner.couldNotConfirmEntry", label), "reward_entry_missing", home.frame)
        nav.input(home, "open_" + key, point)
        page = nav.observe({key}, extra_reads=6)
    if state == "pending":
        if page.status != "empty":
            raise Blocked(tr("reward.lastPending", label))
        return verify_reward(nav, key, page)
    if page.status == "empty":
        return Outcome("succeeded", tr("runner.hasNothingClaim", label), "reward_empty", page.frame)
    if state or page.status != "available" or not page.button:
        return Outcome("partial", tr("runner.checkManuallyClaimSkipped", label) + page.notice, "reward_manual", page.frame)
    nav.input(page, "claim_" + key, page.button, key)
    return verify_reward(nav, key, nav.observe({"reward_receipt", key}, extra_reads=6))
