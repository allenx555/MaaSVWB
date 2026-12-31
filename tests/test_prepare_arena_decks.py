from __future__ import annotations

import hashlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from contextlib import chdir, redirect_stdout
from datetime import datetime
from email.message import Message
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import arena_deck_feed as daily  # noqa: E402
import prepare_arena_decks as arena  # noqa: E402


WHEN = datetime(2026, 12, 30, 23, 59, tzinfo=arena.BEIJING)
CARDS = {i: arena.Card(f"A{i:03}", int(i > 1), f"卡牌{i}") for i in range(1, 17)}
POOL = arena.CardPool({c.code: i for i, c in CARDS.items()} | {"B001": 1}, CARDS)
IDS = [cid for cid in range(1, 14) for _ in range(3)] + [14]


def agent(rank: int, ids: list[int]) -> dict:
    return {
        "rank": str(rank), "name": f"AI {rank}", "ownerName": f"作者{rank}",
        "ownerUserId": "PRIVATE_OWNER_ID", "agentId": str(UUID(int=rank)),
        "deckClass": "エルフ", "deckCardIds": list(reversed(ids)),
        "deckCards": [{"cardId": str(cid), "count": str(n)} for cid, n in Counter(ids).items()],
    }


def snapshot(size: int = 20) -> dict:
    return {
        "season": str(arena.SEASON), "currentSeason": arena.SEASON, "restricted": False,
        "page": 1, "pageSize": size, "totalCount": size,
        "items": [agent(rank, IDS) for rank in range(1, size + 1)],
    }


def baseline() -> bytes:
    # The first revision matches the rankings via a reprint. The latest does not.
    original = "1.1." + ".".join(CARDS[c].code for c in IDS).replace("A001", "B001")
    old = {"id": "SV-0048", "revision": 1, "name": "旧牌表", "code": original, "source_tag": "超凡"}
    latest = dict(old, revision=2, code=original.replace("A014", "A015"))
    return json.dumps({"schema": 1, "version": 2026123003, "decks": [latest, old]}).encode()


class ArenaDeckTests(unittest.TestCase):
    def test_first_twenty_only_preserve_other_sources_and_revisions(self) -> None:
        data = snapshot(21)
        del data["restricted"]  # Optional, defaults to false in the public API.
        data["items"][20] = agent(21, IDS[:-1] + [16])
        entries = arena.standings(data, POOL)
        result, review = arena.prepare(baseline(), entries, POOL, WHEN)
        self.assertEqual(result, baseline())
        self.assertIn("保留原来源「超凡」", review)
        self.assertIn("SV-0048@1", review)
        self.assertIn("同第 1 名", review)
        self.assertIn("#20 AI 20", review)
        self.assertNotIn("#21", review)
        self.assertEqual(review.count("https://sv-ai-arena.dev/agents/"), 20)

    def test_new_deck_grouped_once_and_idempotent_across_days(self) -> None:
        data = snapshot()
        for rank in (2, 5):
            data["items"][rank - 1] = agent(rank, IDS[:-1] + [16])
        entries = arena.standings(data, POOL)
        result, review = arena.prepare(baseline(), entries, POOL, WHEN)
        catalog = json.loads(result)
        self.assertEqual(catalog["version"], 2026123004)
        self.assertEqual(catalog["decks"][:-1], json.loads(baseline())["decks"])
        new = catalog["decks"][-1]
        self.assertEqual((new["id"], new["revision"], new["updated"]), ("SV-0049", 1, "2026-12-30"))
        self.assertEqual((new["source_tag"], new["author"], new["region"]), ("AI 竞技场", "作者2、作者5", "未核实"))
        self.assertEqual(POOL.fingerprint(new["code"]), entries[1].key)
        self.assertIn("#2 AI 2", new["credit"])
        self.assertIn("#5 AI 5", new["credit"])
        self.assertIn("同第 2 名", review)
        self.assertNotIn("PRIVATE_OWNER_ID", review + result.decode())
        again, report = arena.prepare(result, entries, POOL, WHEN.replace(day=31))
        self.assertEqual(again, result)
        self.assertIn("新增 0 套", report)

    def test_long_display_names_do_not_break_the_catalog_or_review(self) -> None:
        data = snapshot()
        data["items"][0]["ownerName"] = "🎲" * 50 + "\r\n伪造排名"
        data["items"][0]["name"] = "X" * 500
        entries = arena.standings(data, POOL)
        new = arena.draft(entries, POOL, 49, WHEN)
        for field, limit in (("credit", 500), ("author", 40), ("name", 48)):
            self.assertLessEqual(len(new[field].encode("utf-16-le")), 2 * limit)
        self.assertNotIn("\n", entries[0].label)
        self.assertIn(entries[0].url, new["credit"])

    def test_offline_candidate_can_reserve_withdrawn_numbers(self) -> None:
        with (tempfile.TemporaryDirectory() as temp, patch.object(arena, "load_pool", return_value=POOL),
              patch.object(arena, "validate"), patch.object(arena, "download") as fetch, redirect_stdout(io.StringIO())):
            root = Path(temp)
            data = snapshot()
            data["items"][0] = agent(1, IDS[:-1] + [16])
            (root / "snapshot.json").write_text(json.dumps(data), encoding="utf-8")
            (root / "library.json").write_bytes(baseline())
            argv = ["prepare_arena_decks.py", "--snapshot", str(root / "snapshot.json"),
                    "--catalog", str(root / "library.json"), "--highest-used", "49", "--output", str(root / "out")]
            with patch.object(sys, "argv", argv):
                self.assertEqual(arena.main(), 0)
            latest = json.loads((root / "out/library.json").read_bytes())
            self.assertEqual(latest["decks"][-1]["id"], "SV-0050")
            fetch.assert_not_called()

    def test_incomplete_restricted_or_stale_rankings_stop_the_batch(self) -> None:
        for change in ({"page": 2}, {"restricted": True}, {"season": arena.SEASON - 1},
                       {"currentSeason": arena.SEASON + 1}, {"items": []}, {"totalCount": 19}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                arena.standings(snapshot() | change, POOL)
        with self.assertRaises(ValueError):
            arena.standings(snapshot(19), POOL)

    def test_reject_bad_rows_without_substituting_rank_21(self) -> None:
        bad = agent(20, IDS)
        duplicate = bad["deckCards"] + bad["deckCards"][:1]
        for change in ({"rank": 21}, {"rank": True}, {"agentId": str(UUID(int=1))},
                       {"deckClass": "ドラゴン"}, {"deckClass": "?"}, {"deckCardIds": IDS[:-1]},
                       {"deckCards": duplicate}, {"deckCards": bad["deckCards"][:-1]},
                       agent(20, IDS[:-1] + [1]), agent(20, IDS[:-1] + [999])):
            data = snapshot(21)
            data["items"][19].update(change)
            with self.subTest(fields=list(change)), self.assertRaisesRegex(ValueError, "第 20 名"):
                arena.standings(data, POOL)

    def test_rotation_includes_reprints_but_excludes_expired_cards_and_tokens(self) -> None:
        with tempfile.TemporaryDirectory() as temp, patch.object(arena, "ROOT", Path(temp)):
            path = Path(temp) / "card_variants.csv"
            path.write_bytes(
                b"CardId,BaseCardId,FoilType,HashId,BaseClass,CardSetId\n"
                b"1,1,0,A001,0,10001\n2,1,0,B001,0,10008\n3,3,0,A003,1,10001\n4,4,0,A004,1,80000\n"
            )
            index = {
                "snapshot": "test",
                "variants_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "cards": [{"id": str(cid), "deck_code_id": key, "name": key}
                          for key, cid in (("A001", 1), ("B001", 1), ("A003", 3), ("A004", 4))],
            }
            source = Path(temp) / "assets/cards/index.json"
            source.parent.mkdir(parents=True)
            source.write_text(json.dumps(index), encoding="utf-8")
            pool = arena.load_pool(path)
            self.assertEqual(list(pool.rotation), [1])
            self.assertEqual(pool.rotation[1].code, "A001")
            self.assertEqual(pool.by_code["B001"], 1)
            with patch.object(arena, "POOL_PATH", Path(temp) / "pool.json"):
                arena.load_pool(path, write_pool=True)
                self.assertEqual(arena.load_pool(None), pool)
                with patch.object(arena, "SEASON", arena.SEASON + 1), self.assertRaisesRegex(ValueError, "赛季"):
                    arena.load_pool(None)
                source.write_text(json.dumps(index | {"variants_sha256": "different"}), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "卡牌索引"):
                    arena.load_pool(None)
            path.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "快照"):
                arena.load_pool(path)

    def test_bundled_pool_matches_index_and_supports_all_classes(self) -> None:
        pool = arena.load_pool(None)
        self.assertEqual({card.job for card in pool.rotation.values()}, set(range(len(arena.JOBS))))
        for cid, card in pool.rotation.items():
            self.assertEqual(pool.by_code[card.code], cid)
        for deck in json.loads(arena.BUNDLED.read_bytes())["decks"]:
            self.assertEqual(len(pool.fingerprint(deck["code"])[2]), 40)

    def test_online_baseline_only_falls_back_on_not_found(self) -> None:
        for code in (404, 503):
            error = HTTPError(arena.PUBLISHED, code, "error", Message(), None)
            with patch.object(arena, "download", side_effect=error):
                if code == 404:
                    self.assertEqual(arena.read_baseline(None, False)[0], arena.BUNDLED.read_bytes())
                else:
                    with self.assertRaises(HTTPError):
                        arena.read_baseline(None, False)

    def test_failed_validation_does_not_install_partial_files_or_overwrite_reviews(self) -> None:
        with tempfile.TemporaryDirectory() as temp, patch.object(arena, "load_pool", return_value=POOL):
            root = Path(temp)
            catalog = root / "source.json"
            catalog.write_bytes(baseline())
            saved = root / "standings.json"
            saved.write_text(json.dumps(snapshot()), encoding="utf-8")
            target = root / "review"
            error = subprocess.CalledProcessError(1, ["dotnet"])
            with (patch.object(arena, "download") as fetch, patch.object(arena, "validate") as validate,
                  redirect_stdout(io.StringIO())):
                validate.side_effect = error
                with self.assertRaises(subprocess.CalledProcessError):
                    arena.run(saved, catalog, None, target)
                self.assertFalse(target.exists())
                validate.side_effect = None
                arena.run(saved, catalog, None, target)
                self.assertEqual((target / "library.json").read_bytes(), catalog.read_bytes())
                self.assertIn("离线回放", (target / "review.txt").read_text(encoding="utf-8"))
                with self.assertRaises(FileExistsError):
                    arena.run(saved, catalog, None, target)
                fetch.assert_not_called()

    def test_daily_rerun_skips_both_downloads(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temp,
            patch.object(arena, "OUTPUT", Path(temp)),
            patch.object(arena, "load_pool", return_value=POOL),
            patch.object(arena, "validate"),
            patch.object(arena, "download", side_effect=[baseline(), json.dumps(snapshot()).encode()]) as fetch,
            redirect_stdout(io.StringIO()),
        ):
            arena.run(None, None, None, None)
            arena.run(None, None, None, None)
            self.assertEqual([c.args[0] for c in fetch.call_args_list], [arena.PUBLISHED, arena.LEADERBOARD])
            self.assertEqual(len(list(Path(temp).glob("*/library.json"))), 1)

    def test_daily_feed_initializes_then_only_appends_and_rejects_concurrent_updates(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temp, chdir(temp),
            patch.object(arena, "BUNDLED", Path(temp) / "library.json"),
            patch.object(arena, "load_pool", return_value=POOL),
            patch.object(arena, "validate") as validate,
            patch.object(arena, "download", return_value=json.dumps(snapshot()).encode()) as fetch,
            redirect_stdout(io.StringIO()),
        ):
            arena.BUNDLED.write_bytes(baseline())
            daily.git("init", "-q", "--bare", "remote.git")
            daily.git("init", "-q")
            daily.git("remote", "add", "origin", str(Path(temp) / "remote.git"))

            def build(run: str) -> tuple[str, int, int]:
                with patch.object(daily, "OUTPUT", Path(temp) / run / "daily"):
                    return daily.build_update()

            first, version, added = build("initial")
            self.assertEqual((version, added), (2026123003, 0))
            self.assertEqual(daily.git("ls-tree", "--name-only", first), "library.json")
            self.assertEqual(daily.git("rev-list", "--parents", "-1", first), first)
            daily.git("push", "-q", "--no-follow-tags", "origin", f"{first}:{daily.BRANCH}")
            self.assertEqual(build("unchanged"), ("", version, 0))

            data = snapshot()
            data["items"][0] = agent(1, IDS[:-1] + [16])
            fetch.return_value = json.dumps(data).encode()
            update, newer, added = build("append")
            self.assertGreater(newer, version)
            self.assertEqual(added, 1)
            self.assertEqual(daily.git("rev-parse", f"{update}^"), first)
            self.assertEqual(validate.call_count, 3)
            self.assertTrue(all(c.args[0] == arena.LEADERBOARD for c in fetch.call_args_list))

            data["items"][0] = agent(1, IDS[1:] + [16])
            fetch.return_value = json.dumps(data).encode()
            stale, _, _ = build("competing")
            daily.git("push", "-q", "--no-follow-tags", "origin", f"{update}:{daily.BRANCH}")
            rejected = subprocess.run(["git", "push", "--no-follow-tags", "origin", f"{stale}:{daily.BRANCH}"],
                                      capture_output=True)
            self.assertNotEqual(rejected.returncode, 0)
            self.assertEqual(daily.baseline(), (update, Path("append/daily/library.json").read_bytes()))
            self.assertEqual(daily.git("ls-remote", "--tags", "origin"), "")

            # A maintainer withdraws the highest ID. A fresh CI checkout has
            # neither the old snapshot nor a tag for the automated addition.
            removed = json.loads(baseline())
            removed["version"] = newer + 1
            blob = daily.git("hash-object", "-w", "--stdin", data=json.dumps(removed).encode())
            tree = daily.git("mktree", data=f"100644 blob {blob}\tlibrary.json\n".encode())
            withdrawal = daily.git("-c", "user.name=test", "-c", "user.email=test@example.invalid",
                                   "commit-tree", tree, "-p", update, "-m", "withdraw SV-0049")
            daily.git("push", "-q", "--no-follow-tags", "origin", f"{withdrawal}:{daily.BRANCH}")
            daily.git("init", "-q", "fresh")
            with chdir("fresh"):
                daily.git("remote", "add", "origin", str(Path(temp) / "remote.git"))
                next_commit, _, added = build("after-withdrawal")
                self.assertEqual(added, 1)
                self.assertEqual(daily.git("rev-parse", f"{next_commit}^"), withdrawal)
                latest = json.loads(daily.git("show", f"{next_commit}:library.json"))
                self.assertEqual(latest["decks"][:-1], removed["decks"])
                self.assertEqual(latest["decks"][-1]["id"], "SV-0050")
                self.assertEqual(daily.git("ls-tree", "--name-only", next_commit), "library.json")
                daily.git("fetch", "--depth=1", "--no-tags", "--no-write-fetch-head", "origin", withdrawal)
                with self.assertRaisesRegex(ValueError, "历史不完整"):
                    daily.highest_published_id(withdrawal)

    def test_missing_branch_with_existing_tags_is_not_a_first_run(self) -> None:
        with patch.object(daily, "git", return_value="a" * 40 + "\trefs/tags/decks-2026123003"):
            with self.assertRaisesRegex(ValueError, "资源分支"):
                daily.baseline()


if __name__ == "__main__":
    unittest.main()
