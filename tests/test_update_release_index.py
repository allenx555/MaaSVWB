import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import update_release_index as index  # noqa: E402


def release(tag, *, date: str | None = "2026-12-01", **options):
    return {"tag_name": tag, "draft": False, "published_at": date, "prerelease": "-" in tag, **options}


def issue(body):
    return {"body": body, "number": index.ISSUE, "state": "open", "user": {"login": "allenx555"},
            "labels": [{"name": "announcement"}]}


class ReleaseIndexTests(unittest.TestCase):
    def test_latest_public_preview_only_and_old_tag_reruns(self):
        releases = [release("v0.9.0"), release("v0.10.0"), release("v0.11.0-rc.1", date="2026-12-02"),
                    release("v0.11.0-beta.3"), release("cards-20261230", prerelease=False),
                    release("v0.12.0", draft=True), release("v0.13.0", date=None),
                    release("v0.12.0-alpha"), release("v0.12.0-ci.123"), release("v0.12.0-preview.2")]
        summary = index.release_summary(releases, "v0.9.0")
        self.assertIn("[v0.10.0]", summary)
        self.assertIn("[v0.11.0-rc.1]", summary)
        self.assertEqual(summary.count("/releases/tag/"), 2)
        final = index.release_summary(releases + [release("v0.11.0")], "v0.11.0")
        self.assertIn("[v0.11.0]", final)
        self.assertNotIn("-rc.1", final)
        self.assertIn("暂无", final)

    def test_beta_does_not_replace_stable(self):
        summary = index.release_summary([release("v1.0.0"), release("v1.1.0-beta2")], "v1.1.0-beta2")
        self.assertIn("[v1.0.0]", summary.splitlines()[0])
        self.assertIn("[v1.1.0-beta2]", summary.splitlines()[1])

    def test_wrong_channel_or_incomplete_release_list_cannot_replace_summary(self):
        for tag in ["cards-12", "v0.3.0-dev", "v0.3.0-rc.2", "v0.3.0"]:
            with self.subTest(tag=tag), self.assertRaises(ValueError):
                index.release_summary([release("v0.2.0"), release(tag, prerelease=False, draft=tag == "v0.3.0")], tag)
        with self.assertRaises(ValueError):
            index.release_summary([release("v1.1.0-beta")], "v1.1.0-beta")

    def test_only_managed_lines_are_changed(self):
        for newline in ("\n", "\r\n"):
            body = newline.join(["维护公告", index.START, "old", index.END, "游戏兼容与已知问题"])
            expected = body.replace("old", "first" + newline + "second")
            self.assertEqual(index.update_body(issue(body), "first\nsecond"), expected)
            self.assertEqual(index.update_body(issue(expected), "first\nsecond"), expected)

    def test_wrong_issue_or_damaged_markers_abort(self):
        for body in ("", index.START, index.END + index.START, index.START * 2 + index.END,
                     index.START + index.END * 2):
            with self.assertRaises(ValueError):
                index.update_body(issue(body), "new")
        for field in ({"number": 4}, {"state": "closed"}, {"user": {"login": "other"}},
                      {"labels": []}, {"pull_request": {}}):
            with self.assertRaises(ValueError):
                index.update_body(issue(index.START + index.END) | field, "new")

    @patch.dict(os.environ, GITHUB_REPOSITORY=index.REPOSITORY, GITHUB_REF_TYPE="tag", GITHUB_REF_NAME="v0.9.0")
    @patch.object(index, "fetch_releases", return_value=[release("v0.9.0")])
    @patch.object(index, "announcement")
    def test_write_once_skip_noop_and_stop_on_manual_edit(self, api, _):
        original = issue(f"{index.START}\nold\n{index.END}\nmanual")
        expected = index.update_body(original, index.release_summary([release("v0.9.0")], "v0.9.0"))
        api.side_effect = [original, original, issue(expected)]
        index.main()
        api.assert_called_with(expected)
        api.reset_mock()
        api.side_effect = [issue(expected)]
        index.main()
        api.assert_called_once_with()
        api.reset_mock()
        api.side_effect = [original, issue(original["body"] + " edits")]
        with self.assertRaises(RuntimeError):
            index.main()
        self.assertTrue(all(not call.args for call in api.call_args_list))


if __name__ == "__main__":
    unittest.main()
