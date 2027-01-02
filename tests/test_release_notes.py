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
        self.assertEqual(result["previous_stable"], "v1.0.0")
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

    def render_changelog(self, tag):
        if not shutil.which("git-cliff"):
            self.skipTest("requires git-cliff for offline rendering")
        config = Path(release_notes.__file__).resolve().parents[1] / ".github/cliff.toml"
        result = prepare([published("v1.0.0")], tag, release_notes.is_prerelease(tag))
        return subprocess.check_output(
            ["git-cliff", "--offline", "--config", str(config), "--strip", "header", "--tag", tag,
             "--tag-pattern", result["tag_pattern"], result["range"]], text=True, encoding="utf-8",
        )

    def test_chinese_tag_summary_precedes_commits_and_uses_the_exact_tag(self):
        self.isolate_history()
        notes = "- 新增两道解谜关卡。\n- 改进地城选牌。\n\n### 注意事项\n\n请检查牌组名。"
        self.git("tag", "-a", "v1.2.0", "--cleanup=whitespace", "-m", "新增解谜关卡", "-m", notes)
        self.git("tag", "-a", "v1.2.0-rc.1", "-m", "测试地城选牌")
        stable = self.render_changelog("v1.2.0")
        release_notes.verify_changelog("v1.2.0", stable)
        self.assertIn("## v1.2.0 · 新增解谜关卡", stable)
        self.assertIn(f"### 本次更新\n\n{notes}\n\n## 详细变更", stable)
        self.assertLess(stable.index("## 详细变更"), stable.index("### ✨ 新功能"))
        self.assertIn("V1.1.0", stable)
        self.assertNotIn("测试地城选牌", stable)
        preview = self.render_changelog("v1.2.0-rc.1")
        self.assertIn("## v1.2.0-rc.1 · 测试地城选牌", preview)
        self.assertNotIn("本次更新", preview)
        self.assertNotIn("新增解谜关卡", preview)

    def test_tag_build_checks_the_actual_summary_before_the_commit_list(self):
        self.isolate_history()
        tag = "v1.2.0-rc.1"
        notes = "- 新增解谜关卡。\n- 改进地城选牌。"
        self.git("tag", "-a", tag, "-m", "更新关卡", "-m", notes)
        details = "### ✨ 新功能\n\n- Add puzzles"
        body = f"## {tag} · 更新关卡 (2026-12-31)\n\n### 本次更新\n\n{notes}\n\n## 详细变更\n\n{details}"
        with (patch("os.environ", {"GITHUB_REF_NAME": tag, "RELEASE_BODY": body}),
              patch.object(sys, "argv", ["notes", "--verify-changelog"]),
              patch("release_notes.fetch_releases", side_effect=AssertionError("unexpected API call"))):
            release_notes.main()
        for invalid in ("", f"## 1.2.0-rc.1 (2026-12-31)\n\n{details}", body.replace(tag, "v1.2.0"),
                        body.replace(notes, "- 其他更新。"), body.replace(notes, "") + "\n" + notes):
            with self.subTest(body=invalid), self.assertRaisesRegex(ValueError, "Generated release notes"):
                release_notes.verify_changelog(tag, invalid)

        # Reproduce checkout replacing the tag object with the same commit SHA.
        self.git("update-ref", f"refs/tags/{tag}", "HEAD")
        with self.assertRaisesRegex(ValueError, "annotated release tag"):
            release_notes.verify_changelog(tag, body)

    def test_chinese_title_or_heading_alone_is_not_a_release_summary(self):
        self.isolate_history()
        self.git("tag", "-a", "v1.2.0", "-m", "更新关卡", "-m", "### 本次更新\n\n- Add puzzles")
        with self.assertRaisesRegex(ValueError, "Missing Chinese summary"):
            release_notes.verify_changelog("v1.2.0", "")

    def test_version_subject_and_existing_heading_are_not_repeated(self):
        self.isolate_history()
        self.git("tag", "-a", "v1.2.0", "--cleanup=whitespace", "-m", "MaaSVWB v1.2.0",
                 "-m", "### 本次更新\n\n- 新增解谜关卡。")
        body = self.render_changelog("v1.2.0")
        release_notes.verify_changelog("v1.2.0", body)
        self.assertEqual(body.count("v1.2.0"), 1)
        self.assertEqual(body.count("### 本次更新"), 1)
        self.assertIn("- 新增解谜关卡。", body)

    def test_tags_without_chinese_notes_keep_the_original_changelog(self):
        self.isolate_history()
        self.git("tag", "-a", "v1.1.2", "-m", "MaaSVWB v1.1.2")
        self.git("tag", "-a", "v1.1.3", "-m", "v1.1.3")
        self.git("tag", "-a", "v1.1.4", "-m", "English release title")
        for tag in ("v1.1.1", "v1.1.2", "v1.1.3", "v1.1.4"):
            with self.subTest(tag=tag):
                body = self.render_changelog(tag)
                self.assertIn(f"## {tag[1:]} (", body)
                self.assertIn("### ✨ 新功能", body)
                self.assertNotIn("本次更新", body)
                self.assertNotIn("详细变更", body)

    def test_workflow_preserves_annotated_tags_and_validates_the_published_output(self):
        workflow = Path(release_notes.__file__).resolve().parents[1] / ".github/workflows/install.yml"
        source = workflow.read_text(encoding="utf-8")
        changelog, release = source.split("\n  changelog:\n")[1].split("\n  release:\n")
        checkout = changelog.split("uses: actions/setup-python")[0]
        self.assertIn("ref: ${{ github.sha }}", checkout)
        self.assertIn("fetch-depth: 0", checkout)
        self.assertIn("if: needs.meta.outputs.is_release == 'true'", changelog)
        self.assertIn("RELEASE_BODY: ${{ steps.git-cliff.outputs.content }}", changelog)
        self.assertEqual(changelog.count("--history release_history.json"), 2)
        self.assertLess(changelog.index("python tools/release_notes.py --verify-changelog --history"),
                        changelog.index("name: desktop-release-history"))
        install = source.split("\n  install:\n")[1].split("\n  changelog:\n")[0]
        self.assertLess(install.index("./tools/package.ps1"), install.index("name: desktop-release-history"))
        self.assertLess(install.index("path: install/catalog"), install.index("python tools/archive_release.py"))
        self.assertLess(release.index("if: needs.changelog.outputs.release_body == ''"), release.index("id: publish"))
        self.assertIn("body: ${{ needs.changelog.outputs.release_body }}", release)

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
        self.assertEqual(result["previous_stable"], "v1.0.0")

    def test_drafts_and_unrelated_branch_releases_are_ignored(self):
        self.isolate_history()
        self.git("checkout", "-qb", "unrelated", "v1.0.0")
        self.commit("v9.0.0")
        self.git("checkout", "-q", "v1.1.1")
        result = prepare([published("v1.0.0"), published("v1.1.0", draft=True),
                          published("v9.0.0")], "v1.1.1", False)
        self.assertEqual(result["base"], "v1.0.0")

    def test_desktop_history_uses_published_ancestors_and_the_verified_body(self):
        self.isolate_history()
        self.git("checkout", "-qb", "other", "v1.0.0")
        self.commit("v1.0.1")
        self.git("checkout", "-q", "v1.1.1")
        tag = "v1.2.0"
        self.git("commit", "--allow-empty", "-qm", "fix: repair update")
        self.git("tag", "-a", tag, "-m", "更新助手", "-m", "- 修复更新。")
        path = Path("release_history.json")
        old = "## v1.0.0\n" + "旧" * 5000
        releases = [
            published("v1.0.0", body=old), published("v1.0.1", body="other branch"),
            published("v1.1.0", draft=True), published("v1.1.1-rc.1", prerelease=True, body="preview"),
            published("v1.1.1", body="stable", assets=[{"name": "irrelevant"}]),
            published("cards-123"), published("v1.1.2", published_at=None), published(tag, body="stale"),
        ]
        body = f"## {tag} · 更新助手\n\n- 修复更新。\n\n## 详细变更\n" + "新" * 5000
        with (patch("os.environ", {"GITHUB_REF_NAME": tag, "RELEASE_BODY": body}),
              patch("release_notes.fetch_releases", return_value=releases) as fetch):
            with patch.object(sys, "argv", ["notes", "--tag", tag, "--history", str(path)]):
                release_notes.main()
            with patch.object(sys, "argv", ["notes", "--verify-changelog", "--history", str(path)]):
                release_notes.main()
            fetch.assert_called_once()
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")),
                         {"v1.0.0": old, "v1.1.1": "stable", tag: body})
        prepare(releases[:-1], "v1.2.0-beta.1", True, history=path)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")),
                         {"v1.0.0": old, "v1.1.1-rc.1": "preview", "v1.1.1": "stable"})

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
