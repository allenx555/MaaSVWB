from __future__ import annotations

import sys
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import cast
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent"))

from battle_engine.models import CardCatalog
from pipeline_nodes import (
    BATTLE_MULLIGAN, BATTLE_MULLIGAN_NAMES, BATTLE_OPPONENT_TURN, BATTLE_PLAYER_TURN, BATTLE_VICTORY,
)
from runtime.backend import MaaBackend
from runtime.tracker_runner import TrackerRunner
from test_deck_tracker import _make_catalog
from test_tracker_session import ReadOnlyBackend


class Titles(ReadOnlyBackend):
    def recognize(self, node, *, frame, override=None):
        y = {BATTLE_MULLIGAN: 400, BATTLE_OPPONENT_TURN: 168}.get(self.scene, 580)
        return SimpleNamespace(hit=True, all_results=[
            SimpleNamespace(text=name, box=[200 + 150 * i, y, 112, 20], score=.96)
            for i, name in enumerate(self.names)
        ])


class TrackerObservationTests(unittest.TestCase):
    def setUp(self):
        self.backend = Titles()
        self.catalog = _make_catalog(("alpha", "aaa"), ("beta", "bbb"), ("gamma", "ccc"))
        self.first = "2.1." + ".".join(["aaa"] * 20 + ["bbb"] * 20)
        self.second = self.first.replace("bbb", "ccc")
        self.runner = TrackerRunner(cast(MaaBackend, self.backend), self.catalog, self.first)
        self.start_patch = patch("runtime.tracker_session.emit_deck_update")
        self.events = self.start_patch.start()
        self.addCleanup(self.start_patch.stop)

    def frames(self, scene, names=(), repeats=3):
        self.backend.scene = scene
        self.backend.names = list(names)
        self.backend.count = len(names)
        for _ in range(repeats):
            self.runner.tick(object())

    def edit(self, kind, **values):
        self.runner.apply_input(dict(kind=kind, session_id=self.runner.session.session_id, **values))

    def test_mulligan_requires_two_full_sightings_and_does_not_debit(self):
        self.frames(BATTLE_MULLIGAN, ["alpha"] * 3)
        self.assertFalse(self.runner.session.opening_hand)
        self.frames(BATTLE_MULLIGAN, ["alpha"] * 4, 1)
        self.assertFalse(self.runner.session.opening_hand)
        self.frames(BATTLE_MULLIGAN, ["gamma"] * 3 + ["alpha"], 2)
        session = self.runner.session
        self.assertEqual(session.opening_hand, {"alpha": 1, "gamma": 3})
        self.assertEqual(session.tracker.total_remaining, 40)
        self.edit("select", code=self.first)
        self.assertEqual(self.events.call_args.kwargs["state"], "mulligan")
        self.assertEqual(self.runner.session.selected_code, self.first)
        self.edit("select", code=self.second)
        self.assertEqual(self.events.call_args.kwargs["state"], "mulligan")
        self.runner.tick(None)
        self.frames("overlay")
        self.assertEqual(self.events.call_args.kwargs["state"], "mulligan")
        self.assertEqual(session.session_id, self.runner.session.session_id)
        self.frames(BATTLE_PLAYER_TURN, ["gamma", "alpha"])
        self.assertEqual(self.runner.session.tracker.remaining, {"alpha": 19, "gamma": 19})
        self.assertEqual(self.runner.session.opening_hand, session.opening_hand)
        self.frames(BATTLE_VICTORY)
        self.frames(BATTLE_OPPONENT_TURN)
        self.assertNotEqual(session.session_id, self.runner.session.session_id)
        self.assertEqual(self.runner.session.selected_code, self.first)
        self.assertEqual(self.runner.session.history, [])

    def test_first_visible_hand_can_include_a_different_saved_deck(self):
        self.frames(BATTLE_PLAYER_TURN, ["gamma", "alpha"])
        self.assertEqual(self.runner.session.opening_hand, {"gamma": 1, "alpha": 1})
        self.edit("select", code=self.second)
        self.frames(BATTLE_PLAYER_TURN, ["gamma", "alpha"])
        self.assertEqual(self.runner.session.tracker.total_remaining, 38)
        self.frames(BATTLE_PLAYER_TURN, ["gamma"])
        self.assertFalse(self.runner.session.can_switch)
        self.edit("select", code=self.first)
        self.assertEqual(self.runner.session.selected_code, self.second)

    def repeated_title_runner(self, code):
        cards = dict(self.catalog.cards)
        for cid in ("alpha", "gamma"):
            cards[cid] = replace(cards[cid], name="混沌诅咒")
        return TrackerRunner(cast(MaaBackend, self.backend), CardCatalog(cards), code)

    def test_mulligan_rereads_an_unknown_title_on_the_same_frame_then_resolves_the_deck_id(self):
        self.runner = self.repeated_title_runner(self.first)
        names = ["beta", "beta", "beta", "混沌祖咒", "2"]
        original = self.backend.recognize
        frames = []
        scores = iter((.89, .94, .94))

        def read(node, *, frame, override=None):
            if not override:
                frames.append(frame)
                return original(node, frame=frame)
            self.assertIs(frame, frames[-1])
            self.assertEqual(node, BATTLE_MULLIGAN_NAMES)
            self.assertTrue(override[node]["only_rec"])
            self.assertEqual(override[node]["roi"], [646, 397, 120, 26])
            return SimpleNamespace(hit=True, all_results=[
                SimpleNamespace(text="混沌诅咒", box=override[node]["roi"], score=next(scores))])

        with patch.object(self.backend, "recognize", side_effect=read):
            # The first reread is below threshold. Only the last two may agree.
            self.frames(BATTLE_MULLIGAN, names, 3)
            self.assertFalse(self.runner.session.opening_hand)
            self.frames(BATTLE_MULLIGAN, names, 1)
        self.assertEqual(self.runner.session.opening_hand, {"alpha": 1, "beta": 3})
        self.assertEqual(self.runner.session.tracker.total_remaining, 40)
        self.frames(BATTLE_OPPONENT_TURN, ["混沌诅咒"])
        self.assertFalse(self.runner.session.opponent_hint)

    def test_mulligan_never_guesses_between_duplicate_ids_or_exceeds_deck_copies(self):
        for copies in (["aaa", "ccc"], [], ["aaa"]):
            with self.subTest(copies=copies):
                code = "2.1." + ".".join(copies + ["bbb"] * (40 - len(copies)))
                self.runner = self.repeated_title_runner(code)
                self.frames(BATTLE_MULLIGAN, ["混沌诅咒", "混沌诅咒", "beta", "beta"])
                self.assertFalse(self.runner.session.opening_hand)
        self.runner = self.repeated_title_runner(self.first.replace("aaa", "ccc"))
        self.frames(BATTLE_MULLIGAN, ["混沌诅咒", "混沌诅咒", "beta", "beta"])
        self.assertEqual(self.runner.session.opening_hand, {"gamma": 2, "beta": 2})

    def test_mulligan_cannot_use_a_deck_contradicted_by_another_card_to_resolve_a_duplicate(self):
        self.runner = self.repeated_title_runner("2.1." + ".".join(["aaa"] * 40))
        self.frames(BATTLE_MULLIGAN, ["混沌诅咒", "beta", "beta", "beta"])
        self.assertFalse(self.runner.session.opening_hand)

    def test_public_candidate_only_enters_history_on_confirmation(self):
        self.frames(BATTLE_PLAYER_TURN, ["alpha"])
        session = self.runner.session
        self.frames(BATTLE_OPPONENT_TURN, ["beta", "gamma"])
        self.assertFalse(session.opponent_hint)
        self.frames(BATTLE_OPPONENT_TURN, ["beta"], 1)
        self.assertFalse(session.opponent_hint)
        self.frames(BATTLE_OPPONENT_TURN, ["beta"], 1)
        self.assertEqual(session.opponent_hint, "beta")
        self.edit("confirm_opponent", card_id="alpha")
        self.assertFalse(any(e["kind"] == "opponent" for e in session.history))
        self.edit("confirm_opponent", card_id="beta")
        self.frames(BATTLE_OPPONENT_TURN, ["beta"])
        self.assertEqual(session.opponent_hint, "")
        self.assertEqual([e["card_id"] for e in session.history if e["kind"] == "opponent"], ["beta"])
        self.assertEqual(session.tracker.total_remaining, 39)
        self.frames("overlay")
        self.frames(BATTLE_PLAYER_TURN, ["alpha"])
        self.assertEqual(session.turn, 2)
        self.frames("overlay")
        self.frames(BATTLE_PLAYER_TURN, ["alpha"])
        self.assertEqual(session.turn, 2)

    def test_ended_stays_locked_until_next_confirmed_match(self):
        self.frames(BATTLE_PLAYER_TURN, ["alpha"])
        self.frames(BATTLE_VICTORY)
        previous = self.runner.session
        sequence = previous.sequence
        self.runner.tick(None)
        self.frames("overlay")
        self.frames(BATTLE_PLAYER_TURN, ["alpha"], 1)
        self.assertEqual(previous.sequence, sequence)
        self.assertEqual(self.events.call_args.kwargs["state"], "ended")
        self.frames(BATTLE_PLAYER_TURN, ["alpha"], 2)
        self.assertIsNot(self.runner.session, previous)
        self.assertEqual(self.events.call_args.kwargs["state"], "tracking")

    def test_confirmed_opponent_first_stays_in_turn_one_until_next_pair(self):
        self.frames(BATTLE_OPPONENT_TURN)
        self.frames(BATTLE_PLAYER_TURN, ["alpha"])
        self.assertEqual(self.runner.session.turn, 1)
        self.frames(BATTLE_OPPONENT_TURN)
        self.assertEqual(self.runner.session.turn, 2)
        self.frames(BATTLE_VICTORY)
        self.edit("opponent", card_id="alpha")
        self.assertFalse(any(e["kind"] == "opponent" for e in self.runner.session.history))
