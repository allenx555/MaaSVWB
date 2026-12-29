from __future__ import annotations

from contextlib import chdir
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from release_notes import fetch_releases, prepare  # noqa: E402
import release_notes  # noqa: E402


def published(tag: str, **options):
    return {"tag_name": tag, "draft": False, "prerelease": False,
            "published_at": "2026-10-18T09:00:00Z", **options}


class ReleaseFormatTests(unittest.TestCase):
    def test_version_classification_rejects_unknown_tags_and_contradictory_flags(self):
        for tag in ("v1.2.0", "v1.2.0-rc.1", "v1.2.0-preview.1", "v1.2.0-beta", "v1.2.0-dev.5"):
            self.assertEqual(release_notes.is_prerelease(tag), "-" in tag)
            with self.assertRaises(ValueError):
                prepare([], tag, "-" not in tag)
        for tag in ("v1.2", "v1.2.0-", "v1.2.3-rc..1", "v1.2.3-rc.1\nnext=true", "v1.2.3-unrecognized"):
            with self.subTest(tag=tag), self.assertRaises(ValueError):
                release_notes.is_prerelease(tag)


class ReleaseNotesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        cls.enterClassContext(chdir(cls.root))
        cls.git("init", "-q")
        cls.git("config", "user.name", "Release Test")
        cls.git("config", "user.email", "release@example.test")
        cls.commit("v1.0.0")
        cls.commit("v1.1.0")  # tag with a failed build, no Release
        cls.commit("v1.1.1-rc.1")
        cls.commit("v1.1.1")

    def isolate_history(self):
        temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(chdir(shutil.copytree(self.root, temp / "repo")))

    @staticmethod
    def git(*arguments):
        return subprocess.check_output(["git", *arguments], text=True, encoding="utf-8").strip()

    @classmethod
    def commit(cls, tag):
        cls.git("commit", "--allow-empty", "-qm", f"feat: {tag}")
        cls.git("tag", tag)

    def test_failed_tags_and_prereleases_are_folded_into_stable_release(self):
        assets = [{"name": "MaaSVWB-win-x86_64-v1.0.0.zip", "size": 42}]
        result = prepare([published("v1.0.0", assets=assets), published("v1.1.1-rc.1", prerelease=True),
                          published("v1.1.1")], "v1.1.1", False)
        self.assertEqual(json.loads(result["previous_sizes"]), {"x86_64": 42, "aarch64": 0})
        self.assertEqual(result["base"], "v1.0.0")
        self.assertEqual(len(self.git("rev-list", result["range"]).splitlines()), 3)
        self.assertEqual(result["tag_pattern"], r"^v1\.1\.1$")

    def test_two_tags_on_same_commit_keep_the_exact_event_ref_and_previous_ancestor(self):
        self.isolate_history()
        self.git("tag", "-a", "v1.1.1-preview.1", "-m", "preview")
        releases = [published("v1.0.0"), published("v1.1.1"), published("v1.1.1-preview.1", prerelease=True)]
        for tag, pre in (("v1.1.1", False), ("v1.1.1-preview.1", True)):
            with self.subTest(tag=tag):
                result = prepare(releases, tag, pre)
                self.assertEqual(result["base"], "v1.0.0")
                metadata = release_notes.build_metadata("tag", tag)
                self.assertEqual(metadata, {"tag": tag, "is_release": "true", "is_prerelease": str(pre).lower()})
        with self.assertRaises(ValueError):
            release_notes.build_metadata("tag", "v1.0.0")

    def test_branch_even_exactly_on_a_tag_gets_only_a_development_build(self):
        metadata = release_notes.build_metadata("branch", "v1.1.1")
        self.assertEqual(metadata["is_release"], "false")
        self.assertEqual(metadata["is_prerelease"], "true")
        self.assertRegex(metadata["tag"], r"^v1\.1\.1-ci\.[0-9]+\.g[0-9a-f]+$")
        self.assertEqual(prepare([], metadata["tag"], True)["base"], "")

    def test_workflow_metadata_uses_environment_without_a_second_tag_lookup(self):
        workflow = Path(release_notes.__file__).resolve().parents[1] / ".github/workflows/install.yml"
        source = workflow.read_text(encoding="utf-8")
        self.assertNotIn("git describe", source)
        self.assertIn("python tools/release_notes.py --metadata", source)
        self.assertIn("tag_name: ${{ needs.meta.outputs.tag }}", source)
        env = dict(os.environ, GITHUB_REF_TYPE="tag", GITHUB_REF_NAME="v1.1.1", GITHUB_OUTPUT=str(self.root / "out"))
        with (patch("os.environ", env), patch.object(sys, "argv", ["notes", "--metadata"]),
              patch("release_notes.fetch_releases", side_effect=AssertionError("unexpected API call"))):
            release_notes.main()
        self.assertIn("tag=v1.1.1", (self.root / "out").read_text().splitlines())

    def test_prerelease_can_use_previous_published_prerelease(self):
        result = prepare([published("v1.0.0"), published("v1.1.1-rc.1", prerelease=True)],
                         "v1.1.1-rc.2", True)
        self.assertEqual(result["base"], "v1.1.1-rc.1")

    def test_drafts_and_unrelated_branch_releases_are_ignored(self):
        self.isolate_history()
        self.git("checkout", "-qb", "unrelated", "v1.0.0")
        self.commit("v9.0.0")
        self.git("checkout", "-q", "v1.1.1")
        result = prepare([published("v1.0.0"), published("v1.1.0", draft=True),
                          published("v9.0.0")], "v1.1.1", False)
        self.assertEqual(result["base"], "v1.0.0")

    def test_first_release_includes_all_history(self):
        result = prepare([], "v1.1.1", False)
        self.assertEqual(result["base"], "")
        self.assertEqual(len(self.git("rev-list", result["range"]).splitlines()), 4)

    def test_closest_ancestor_wins_over_publication_order(self):
        result = prepare([published("v1.0.0", published_at="2027-01-01T00:00:00Z"),
                          published("v1.1.0")], "v1.1.1", False)
        self.assertEqual(result["base"], "v1.1.0")


class ReleaseApiTests(unittest.TestCase):
    def test_all_pages_are_fetched(self):
        pages = [[published("v1.0.0")] * 100, [published("v1.1.0")]]
        responses = []
        for page in pages:
            response = MagicMock()
            response.__enter__.return_value.read.return_value = json.dumps(page)
            responses.append(response)
        with patch("release_notes.urlopen", side_effect=responses) as request:
            self.assertEqual(len(fetch_releases("owner/repo")), 101)
        self.assertIn("page=2", request.call_args_list[1].args[0].full_url)

    def test_api_failure_is_not_treated_as_first_release(self):
        with patch("release_notes.urlopen", side_effect=OSError("API unavailable")):
            with self.assertRaisesRegex(OSError, "API unavailable"):
                fetch_releases("owner/repo")


if __name__ == "__main__":
    unittest.main()
