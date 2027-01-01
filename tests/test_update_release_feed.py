from contextlib import chdir
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import update_release_feed as feed  # noqa: E402


def release(tag: str, **fields) -> dict:
    return {
        "tag_name": tag, "draft": False, "prerelease": "-" in tag, "published_at": "2026-12-30",
        "body": "### 本次更新\n- 说明", "url": "https://untrusted.invalid",
        "assets": [
            {"name": f"MaaSVWB-win-{arch}-{tag}.zip", "state": "uploaded", "size": 123,
             "digest": "sha256:" + "a" * 64, "browser_download_url": "https://untrusted.invalid"}
            for arch in ("x86_64", "aarch64")
        ],
        **fields,
    }


class UpdateFeedTests(unittest.TestCase):
    def test_rebuild_on_old_tag_preserves_latest_stable_and_newest_preview_candidates(self):
        releases = [
            release("v1.2.0"), release("v1.11.0-beta.10"), release("v1.11.0-beta.2"),
            release("v2.0.0", draft=True), release("v3.0.0", published_at=None), release("cards-123"),
            release("v1.10.0"), release("v1.9.0"), release("v1.10.0-rc.1"),
            release("v4.0.0", prerelease=True), release("v5.0.0-preview.1", prerelease=False),
        ]
        data = feed.build_feed(releases, "v1.2.0")
        self.assertEqual(data, feed.build_feed(releases[::-1], "v1.11.0-beta.2"))
        self.assertNotIn(b"untrusted", data)
        catalog = json.loads(data)
        self.assertEqual(catalog["schema_version"], 1)
        stable, *previews = catalog["releases"]
        self.assertEqual(stable["tag_name"], "v1.10.0")
        self.assertEqual(stable["body"], "### 本次更新\n- 说明")
        self.assertFalse(stable["prerelease"])
        self.assertEqual([a["name"] for a in stable["assets"]],
                         ["MaaSVWB-win-x86_64-v1.10.0.zip", "MaaSVWB-win-aarch64-v1.10.0.zip"])
        self.assertEqual({item["tag_name"] for item in previews}, {"v1.11.0-beta.2", "v1.11.0-beta.10"})
        self.assertTrue(all(item["prerelease"] for item in previews))
        releases.append(release("v1.11.0", body="更" * 9000))
        final, = json.loads(feed.build_feed(releases, "v1.11.0"))["releases"]
        self.assertEqual(final["tag_name"], "v1.11.0")
        self.assertEqual(len(final["body"]), 4001)

    def test_incomplete_or_unpublished_release_never_replaces_catalog(self):
        stable = release("v1.0.0")
        tag = "v1.1.0-rc.1"
        assets = release(tag)["assets"]
        for bad in ([stable], [release(tag)], [stable, release(tag, draft=True)],
                    [stable, release(tag, assets=assets[:1])], [stable, release(tag, assets=assets * 2)]):
            with self.assertRaises(ValueError):
                feed.build_feed(bad, tag)
        for invalid in ({"state": "new"}, {"size": 0}, {"size": 512 * 1024 * 1024 + 1},
                        {"digest": None}, {"digest": "sha256:" + "z" * 64}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                feed.build_feed([stable, release(tag, assets=[assets[0], assets[1] | invalid])], tag)

    def test_local_branch_first_publish_noop_and_competing_push(self):
        with tempfile.TemporaryDirectory() as folder, chdir(folder), patch.object(feed, "fetch_releases") as fetch:
            feed.git("init", "-q", "--bare", "remote.git")
            feed.git("init", "-q")
            feed.git("remote", "add", "origin", str(Path(folder) / "remote.git"))
            fetch.return_value = [release("v1.0.0")]
            first = feed.prepare_commit("v1.0.0")
            self.assertEqual(feed.git("rev-list", "--parents", "-1", first), first)
            self.assertEqual(feed.git("ls-tree", "--name-only", first), "version.json")
            feed.git("push", "-q", "--no-follow-tags", "origin", f"{first}:{feed.BRANCH}")
            self.assertEqual(feed.prepare_commit("v1.0.0"), "")
            fetch.return_value.append(release("v1.1.0-beta"))
            stale = feed.prepare_commit("v1.1.0-beta")
            fetch.return_value.append(release("v1.1.0"))
            latest = feed.prepare_commit("v1.1.0")
            self.assertEqual(feed.git("rev-parse", f"{latest}^"), first)
            feed.git("push", "-q", "--no-follow-tags", "origin", f"{latest}:{feed.BRANCH}")
            rejected = subprocess.run(["git", "push", "--no-follow-tags", "origin", f"{stale}:{feed.BRANCH}"],
                                      capture_output=True)
            self.assertNotEqual(rejected.returncode, 0)
            self.assertEqual(feed.prepare_commit("v1.0.0"), "")
            self.assertEqual(feed.git("ls-remote", "--refs", "origin"), f"{latest}\t{feed.BRANCH}")
            self.assertEqual(feed.git("ls-files"), "")


if __name__ == "__main__":
    unittest.main()
