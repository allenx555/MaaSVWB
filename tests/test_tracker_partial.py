from __future__ import annotations

import sys
import unittest
from dataclasses import replace
from pathlib import Path
from typing import cast
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent"))

from battle_engine.models import CardCatalog
from battle_engine.observer import HandText
from runtime.backend import MaaBackend
from runtime.tracker_runner import TrackerRunner
from runtime.tracker_session import DeckTrackingSession
from test_deck_tracker import _make_catalog
from test_tracker_session import ReadOnlyBackend, observation
from tracker import DeckTracker


class PartialHandTests(unittest.TestCase):
    def setUp(self):
        self.catalog = _make_catalog(("alpha", "aaa"), ("beta", "bbb"), ("outside", "xxx"))
        self.start_session()
        self.events = patch("runtime.tracker_session.emit_deck_update").start()
        self.addCleanup(patch.stopall)

    def start_session(self):
        self.deck = DeckTracker({"alpha": 3, "beta": 2})
        self.session = DeckTrackingSession(self.deck, self.catalog, "standalone")
        self.session.can_switch = True

    def partial(self, *ids, total=None, repeats=2, count=7):
        sample = replace(observation(*ids), complete=False, hand_count=count, deck_count=total)
        for _ in range(repeats):
            self.assertFalse(self.session.observe(sample))

    def full(self, *ids, total=None):
        sample = replace(observation(*ids), deck_count=total)
        self.session.observe(sample)
        self.assertTrue(self.session.observe(sample))

    def draws(self, cid):
        return sum(e["count"] for e in self.session.history if e["kind"] == "draw" and e["card_id"] == cid)

    def test_four_of_seven_with_repeated_one_glyph_error_then_card_leaves(self):
        # The rightmost title matches despite 灭 being read as 天. Other
        # overlapping cards are not legible until after this copy is gone.
        cards = dict(self.catalog.cards)
        cards["beta"] = replace(cards["beta"], name="人灭执事")
        backend = ReadOnlyBackend()
        backend.count = 7
        backend.names = ["alpha", "alpha", "alpha", "人天执事"]
        code = "2.1." + ".".join(["aaa"] * 39 + ["bbb"])
        runner = TrackerRunner(cast(MaaBackend, backend), CardCatalog(cards), code)
        self.session = runner.session
        for _ in range(5):
            runner.tick(object())
        self.assertIsNone(runner._first_hand)
        self.assertFalse(self.session.opening_hand)
        self.assertFalse(self.session.can_switch)
        self.assertEqual(self.session.tracker.ranges["beta"], [0, 0])
        backend.names.pop()
        backend.count = 3
        runner.tick(object())
        runner.tick(object())
        self.assertEqual(self.draws("beta"), 1)
        self.assertEqual(self.session.tracker.total_remaining, 36)
        self.assertEqual(self.session.history[-1]["kind"], "left_hand")

    def test_intersection_ignores_positions_and_other_changing_names(self):
        self.partial("alpha", "beta", repeats=1)
        self.assertFalse(self.session.history)
        self.partial("outside", "alpha", repeats=1)
        self.assertEqual(self.deck.hand_snapshot, {"alpha": 1})
        self.partial("outside")
        self.assertEqual(self.deck.total_remaining, 4)
        self.assertEqual(len(self.session.history), 1)
        self.full("alpha", "beta", total=3)
        self.assertEqual((self.draws("alpha"), self.draws("beta")), (1, 1))
        self.assertEqual(self.deck.unknown_count, 0)

    def test_same_name_uses_confirmed_multiplicity_not_number_of_frames(self):
        self.full("alpha", total=4)
        self.partial("alpha", "alpha", total=3, repeats=1)
        self.partial("alpha", total=3)
        self.assertEqual(self.draws("alpha"), 1)
        self.partial("alpha", "alpha", total=3, repeats=5)
        self.partial("alpha", total=3)
        self.session.invalidate("opponent")
        self.partial("alpha", "alpha", total=3)
        self.full("alpha", "alpha", total=3)
        self.assertEqual(self.draws("alpha"), 2)
        self.assertTrue(all(e["kind"] == "draw" for e in self.session.history))
        self.full("alpha", total=3)
        self.partial("alpha", "alpha", total=2)
        self.assertEqual(self.draws("alpha"), 3)

    def test_full_hand_equal_to_old_full_hand_proves_departure(self):
        self.full("beta")
        self.partial("alpha")
        self.full("beta")
        self.assertEqual(self.deck.hand_snapshot, {"beta": 1})
        self.partial("alpha")
        self.assertEqual(self.draws("alpha"), 2)

    def test_defer_unknown_losses_until_full_and_never_charge_twice(self):
        self.partial("alpha", total=3)
        self.assertEqual((self.deck.total_remaining, self.deck.unknown_count), (4, 0))
        self.partial("beta", total=3)
        self.full("beta", "alpha", total=3)
        self.assertEqual((self.deck.total_remaining, self.deck.unknown_count), (3, 0))
        self.assertEqual((self.draws("alpha"), self.draws("beta")), (1, 1))
        self.full("beta", "alpha", total=2)
        self.partial("alpha", "alpha", total=1)
        self.full("alpha", "alpha", "beta", total=1)
        self.assertEqual((self.deck.pending_loss, self.deck.pending_gain), (1, 0))

    def test_invalid_frames_break_streak_and_no_deck_drop_blocks_debit(self):
        self.partial("alpha", repeats=1)
        self.session.invalidate("failed")
        self.partial("alpha", repeats=1)
        self.partial("alpha", "beta", count=1)
        self.partial("alpha", repeats=1)
        self.partial()
        self.partial("alpha", total=5)
        self.assertEqual(self.deck.total_remaining, 5)
        self.assertTrue(self.session.can_switch)
        self.assertFalse(self.session.history)

    def test_weak_fuzzy_matches_need_a_strong_read(self):
        card = observation("alpha").cards[0]
        weak = replace(card, title=HandText("alph", 300, 580, 65, 20, .87), score=.80)
        sample = replace(observation(), cards=(weak,), complete=False, hand_count=2)
        self.session.observe(sample)
        self.session.observe(sample)
        self.assertFalse(self.session.history)
        self.partial("alpha", repeats=1)
        self.assertEqual(self.draws("alpha"), 1)

    def test_manual_departure_with_stale_hand_and_undo(self):
        self.partial("alpha")
        self.session.apply_command({"kind": "played", "card_id": "alpha"})
        self.partial("alpha", "beta")
        self.full("alpha", "beta")
        self.assertEqual(self.draws("alpha"), 1)
        self.assertEqual(self.deck.hand_snapshot, {"beta": 1})
        self.session.apply_command({"kind": "undo"})
        self.assertEqual(self.deck.hand_snapshot, {"alpha": 1, "beta": 1})
        self.assertEqual((self.draws("alpha"), self.draws("beta")), (1, 1))

    def test_partial_draw_preserves_evidence_for_same_name_redraw(self):
        for partial in (False, True):
            self.start_session()
            self.full("alpha", total=4)
            self.session.apply_command({"kind": "played", "card_id": "alpha"})
            if partial:
                self.partial("beta", total=2, count=2)
                self.assertEqual(self.draws("beta"), 1)
            for turn in (1, 2):
                self.session.set_turn(turn)
                self.full("alpha", "beta", total=2)
                self.assertEqual((self.draws("alpha"), self.draws("beta")), (2, 1))
                self.assertEqual(self.deck.hand_snapshot, {"alpha": 1, "beta": 1})
                self.assertEqual((self.deck.total_remaining, self.deck.pending_loss), (2, 0))
                self.assertEqual(self.deck.ranges, {"alpha": [1, 1], "beta": [1, 1]})

    def test_manual_play_does_not_mask_new_same_name_draw(self):
        self.full("alpha", total=4)
        self.session.apply_command({"kind": "played", "card_id": "alpha"})
        self.partial("alpha", total=4)
        self.assertEqual(self.draws("alpha"), 1)
        self.full("alpha", total=3)
        self.assertEqual(self.draws("alpha"), 2)
        self.session.apply_command({"kind": "played", "card_id": "alpha"})
        self.session.set_turn(2)
        self.partial("alpha", total=2)
        self.full("alpha", total=2)
        self.assertEqual(self.draws("alpha"), 3)
        self.assertEqual(self.deck.unknown_count, 0)

    def test_undo_does_not_turn_an_unseen_generated_copy_into_a_draw(self):
        self.session.apply_command({"kind": "generated", "card_id": "alpha"})
        self.partial("beta")
        self.session.apply_command({"kind": "undo"})
        self.assertEqual(self.deck.hand_snapshot, {"beta": 1})
        self.assertEqual((self.draws("alpha"), self.draws("beta")), (0, 1))

    def test_undo_replays_a_seen_copy_previously_marked_generated(self):
        self.full("alpha", total=4)
        self.session.apply_command({"kind": "generated", "card_id": "beta"})
        self.partial("alpha", "beta", total=3, repeats=5)
        self.assertEqual(self.draws("beta"), 0)
        self.full("alpha", total=3)
        self.session.apply_command({"kind": "undo"})
        self.assertEqual(self.draws("beta"), 1)
        self.assertEqual(self.deck.hand_snapshot, {"alpha": 1})
        self.assertEqual((self.deck.total_remaining, self.deck.unknown_count), (3, 0))

    def test_undo_preserves_older_correction_against_repeated_full_frame(self):
        self.full("alpha", total=4)
        self.session.apply_command({"kind": "plus", "card_id": "beta"})
        self.session.apply_command({"kind": "opponent", "card_id": "outside"})
        self.session.apply_command({"kind": "undo"})
        self.full("alpha", total=4)
        self.assertEqual((self.deck.total_remaining, self.deck.unknown_count), (5, 0))

    def test_undo_reveals_partial_draw_before_identical_full_frame(self):
        self.full("alpha")
        self.session.apply_command({"kind": "generated", "card_id": "beta"})
        self.partial("alpha", "beta")
        self.session.apply_command({"kind": "undo"})
        self.full("alpha")
        self.assertEqual(self.draws("beta"), 1)
        self.assertEqual(self.deck.hand_snapshot, {"alpha": 1})
        self.assertEqual(self.session.history[-1]["kind"], "left_hand")

    def test_automatic_battle_does_not_commit_partial_observations(self):
        self.session = DeckTrackingSession(self.deck, self.catalog, "dungeon")
        self.partial("alpha", repeats=4, total=4)
        self.assertFalse(self.session.history)
        self.assertEqual(self.deck.total_remaining, 5)
