from __future__ import annotations

import sys
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent"))

from battle_engine.deck_tracker import DeckTracker
from battle_engine.models import ObservedCard
from battle_engine.observer import ObservedHandCard
from runtime.hand_observer import HandObservation
from runtime.tracker_session import DeckTrackingSession
from test_deck_tracker import _make_catalog


class DeckRangeTests(unittest.TestCase):
    def test_shared_losses_do_not_destroy_possible_copies(self):
        deck = DeckTracker({**{str(i): 3 for i in range(13)}, "last": 1})
        for lost in (1, 2, 3, 5):
            deck.reconcile_total(40 - lost)
            deck.reconcile_total(40 - lost)
            self.assertEqual(deck.total_remaining, 40 - lost)
            self.assertEqual(deck.pending_loss, lost)
            self.assertEqual(deck.unknown_count, lost)
            self.assertEqual(deck.ranges["0"], [max(0, 3 - lost), 3])
            self.assertEqual(deck.ranges["last"], [0, 1])
        deck.reconcile_total(1)
        self.assertTrue(all(bounds == [0, 1] for bounds in deck.ranges.values()))
        deck.reconcile_total(0)
        self.assertEqual(deck.total_remaining, 0)
        self.assertEqual(deck.unknown_count, 0)
        self.assertEqual(len(deck.ranges), 14)
        self.assertTrue(all(bounds == [0, 0] for bounds in deck.ranges.values()))

    def test_later_named_return_was_not_a_candidate_for_earlier_loss(self):
        deck = DeckTracker({"a": 2, "b": 2})
        deck.reconcile_total(3)
        deck.record_returned("x")
        self.assertEqual(deck.ranges["x"], [1, 1])
        self.assertEqual(deck.total_remaining, 4)
        deck.correct("a", -1)
        self.assertEqual(deck.ranges, {"a": [1, 1], "b": [2, 2], "x": [1, 1]})
        self.assertEqual(deck.total_remaining, 4)

    def test_unidentified_return_does_not_cancel_an_unidentified_loss(self):
        deck = DeckTracker({"a": 1, "b": 2})
        deck.reconcile_total(2)
        deck.reconcile_total(3)
        self.assertEqual((deck.pending_loss, deck.pending_gain), (1, 1))
        self.assertEqual(deck.ranges["a"], [0, 2])
        deck.correct("a", -1)
        deck.correct("b", 1)
        self.assertEqual(deck.ranges, {"a": [0, 0], "b": [3, 3]})
        self.assertEqual(deck.observed_total, 3)
        self.assertEqual(deck.unknown_count, 0)

    def test_unknown_only_deck_uses_the_observed_size(self):
        deck = DeckTracker({}, unknown_count=40)
        for total in (36, 35, 38, 0):
            deck.reconcile_total(total)
            self.assertEqual(deck.total_remaining, total)
            self.assertEqual(deck.unknown_count, total)
            self.assertEqual(deck.ranges, {})

    def test_short_code_printings_are_grouped_by_base_card(self):
        catalog = replace(_make_catalog(("base", "cfTu")), deck_code_aliases={"fKNE": "base"})
        code = "2.5." + ".".join(["cfTu", "fKNE"] * 20)
        self.assertEqual(DeckTracker.from_validated_code(code, catalog).initial_counts, {"base": 40})


class TrackerLedgerTests(unittest.TestCase):
    def setUp(self):
        catalog = _make_catalog(("a", "aaa"), ("b", "bbb"), ("x", "xxx"))
        self.deck = DeckTracker({"a": 2, "b": 3})
        self.session = DeckTrackingSession(self.deck, catalog, "standalone")
        self.emit = patch("runtime.tracker_session.emit_deck_update").start()
        self.addCleanup(patch.stopall)

    def observe(self, *ids: str, total: int | None = None, infer_plays: bool = True):
        sample = HandObservation(tuple(
            ObservedHandCard(ObservedCard(cid, i, True), cid, (0, 0), 1.0)
            for i, cid in enumerate(ids, 1)
        ), True, "ok", total)
        self.session.observe(sample, infer_plays=infer_plays)
        self.assertTrue(self.session.observe(sample, infer_plays=infer_plays))

    def edit(self, kind: str, cid: str | None = ""):
        self.session.apply_command({"kind": kind, "card_id": cid})

    def test_pending_loss_correction_zero_and_undo(self):
        self.observe("a", total=3)
        payload = self.emit.call_args.kwargs
        self.assertEqual(payload["ranges"], {"a": [0, 1], "b": [2, 3]})
        self.assertEqual(payload["deck_total"], 3)
        self.assertEqual(payload["pending_loss"], 1)
        self.assertFalse(payload["can_undo"])
        self.edit("minus", "a")
        self.assertEqual(self.deck.ranges["a"], [0, 0])
        self.assertEqual(self.deck.total_remaining, 3)
        self.assertTrue(self.emit.call_args.kwargs["can_undo"])
        self.edit("undo")
        self.assertIs(self.session.tracker, self.deck)
        self.assertEqual(self.deck.ranges, payload["ranges"])
        self.assertEqual(self.session.history, payload["history"])
        self.assertFalse(self.session.can_undo)

    def test_manual_adjustment_with_identical_frames_and_following_observations(self):
        self.observe("a", total=4)
        self.edit("plus", "a")
        self.observe("a", total=4)
        self.assertEqual(self.deck.total_remaining, 5)
        self.session.set_turn(2)
        self.observe("a", "b", total=3)
        self.edit("undo")
        self.assertEqual(self.deck.remaining, {"a": 1, "b": 2})
        self.assertEqual(self.deck.unknown_count, 0)
        self.assertEqual(self.session.turn, 2)
        self.assertEqual(self.session.opening_hand, {"a": 1})
        self.assertEqual(self.session.history[-1]["card_id"], "b")

    def test_opponent_and_turn_and_undo_do_not_modify_own_cards(self):
        self.edit("next_turn")
        self.edit("opponent", "x")
        self.assertEqual(self.emit.call_args.kwargs["history"][-1], {
            "kind": "opponent", "source": "manual", "name": "x", "turn": 2,
            "card_id": "x", "count": 1,
        })
        self.assertEqual(self.deck.total_remaining, 5)
        self.edit("undo")
        self.assertEqual(self.session.turn, 2)
        self.edit("undo")
        self.assertEqual(self.session.turn, 1)
        self.assertFalse(self.session.history)

    def test_hand_disappearance_is_not_a_confirmed_play(self):
        self.observe("a", "a", total=3)
        self.observe("a", total=3)
        self.assertEqual(self.deck.played_total, {})
        self.assertEqual(self.session.history[-1]["kind"], "left_hand")
        self.edit("played", "a")
        self.assertEqual(self.deck.played_total, {"a": 1})
        self.assertEqual(self.deck.hand_snapshot, {"a": 1})
        self.assertEqual(self.deck.total_remaining, 3)
        self.assertNotIn("left_hand", [e["kind"] for e in self.session.history])
        self.session.record_played("a")
        self.observe(total=3, infer_plays=False)
        self.assertEqual(self.deck.played_total, {"a": 2})
        self.assertEqual(self.session.history[-1]["source"], "confirmed")
        self.assertEqual(self.deck.total_remaining, 3)

    def test_overdraw_and_return_identify_previously_unexplained_changes(self):
        self.observe("a", total=3)
        self.assertNotIn("overdraw", [e["kind"] for e in self.session.history])
        self.edit("overdraw", "b")
        self.assertEqual(self.deck.remaining, {"a": 1, "b": 2})
        self.assertEqual(self.deck.total_remaining, 3)
        self.observe(total=4)
        self.edit("returned", "a")
        self.assertEqual(self.deck.remaining, {"a": 2, "b": 2})
        self.assertEqual(self.deck.observed_total, 4)
        self.assertEqual(self.deck.unknown_count, 0)
        self.assertEqual(self.deck.played_total, {})
        self.edit("undo")
        self.assertEqual(self.deck.pending_gain, 1)
        self.assertEqual(self.deck.total_remaining, 4)

    def test_generated_card_before_or_after_observation_does_not_reduce_deck(self):
        self.edit("generated", "x")
        self.observe("x", total=5)
        self.assertEqual(self.deck.total_remaining, 5)
        self.observe("a", "x", total=5)
        self.edit("generated", "a")
        self.assertEqual(self.deck.remaining, self.deck.initial_counts)
        self.assertEqual(self.deck.unknown_count, 0)
        self.assertEqual(self.deck.hand_snapshot, {"a": 1, "x": 1})
        self.edit("played", "a")
        self.observe("x", total=5)
        self.assertEqual(self.deck.total_remaining, 5)
        self.assertEqual(self.deck.played_total, {"a": 1})

    def test_new_generated_card_does_not_refund_an_earlier_played_copy(self):
        self.observe("a", total=4)
        self.edit("played", "a")
        self.edit("generated", "a")
        self.assertEqual(self.deck.hand_snapshot, {"a": 1})
        self.assertEqual(self.deck.total_remaining, 4)
        self.assertEqual([row["kind"] for row in self.session.history], ["draw", "played", "generated"])

    def test_undo_leaves_a_subsequent_confirmed_return_intact(self):
        self.edit("generated", "x")
        self.session.record_returned("x", source="hand")
        self.edit("undo")
        self.assertEqual(self.deck.ranges["x"], [1, 1])
        self.assertEqual(self.deck.total_remaining, 6)
        self.assertEqual([row["kind"] for row in self.session.history], ["returned"])

    def test_last_card_can_be_classified_as_overdraw_after_ocr_reports_zero(self):
        self.observe("a", "a", "b", "b", total=1)
        self.observe("a", "a", "b", "b", total=0)
        self.edit("overdraw", "b")
        self.assertEqual(self.deck.ranges["b"], [0, 0])
        self.assertEqual(self.deck.total_remaining, 0)
        self.assertEqual(self.session.history[-1]["kind"], "overdraw")
        self.edit("undo")
        self.assertEqual(self.deck.total_remaining, 0)
        self.assertEqual(self.session.history[-1]["kind"], "uncertain")

    def test_generated_token_estimate_is_distinct_from_a_manual_confirmation(self):
        cards = self.session.catalog.cards
        token = replace(cards["x"], traits=frozenset({"generated"}))
        catalog = replace(self.session.catalog, cards={**cards, "x": token})
        self.session = DeckTrackingSession(self.deck, catalog, "standalone")
        self.observe("x", total=5)
        self.assertEqual(self.session.history[-1]["source"], "estimated")
        self.assertEqual(self.session.history[-1]["kind"], "generated")
        self.edit("generated", "x")
        self.assertEqual(len(self.session.history), 1)
        self.assertEqual(self.session.history[-1]["source"], "manual")
        self.assertEqual(self.deck.total_remaining, 5)

    def test_opening_and_hint_change_publish_even_without_a_new_deck_count(self):
        self.session.opening_hand = {"b": 2}
        self.session.selected_code = "test-code"
        self.session.can_switch = True
        self.observe("a")
        self.assertEqual(self.emit.call_args.kwargs["opening_hand"], {"b": 2})
        self.assertTrue(self.emit.call_args.kwargs["can_switch"])
        self.assertEqual(self.emit.call_args.kwargs["selected_code"], "test-code")
        self.session.publish("waiting", "opponent")
        before = self.emit.call_count
        self.session.opponent_hint = "x"
        self.session.publish("waiting", "opponent")
        self.session.publish("waiting", "opponent")
        self.assertEqual(self.emit.call_count, before + 1)
        self.assertEqual(self.emit.call_args.kwargs["opponent_hint"], "x")
        self.assertNotIn("opponent", [e["kind"] for e in self.session.history])
        self.edit("opponent", "x")
        self.assertFalse(self.emit.call_args.kwargs["can_switch"])
        self.assertFalse(self.emit.call_args.kwargs["opponent_hint"])
        self.assertEqual(self.emit.call_count, before + 2)

    def test_invalid_commands_do_not_change_the_ledger(self):
        for kind, cid in (("bogus", "a"), ("opponent", "bogus"), ("minus", "x"),
                          ("plus", None), ("next", "a"), ("undo", "")):
            with self.subTest(kind=kind, cid=cid), self.assertRaises(ValueError):
                self.edit(kind, cid)
        self.assertFalse(self.session.can_undo)
        self.assertEqual(self.session.history, [])
        self.assertEqual(self.deck.total_remaining, 5)
        self.emit.assert_not_called()
