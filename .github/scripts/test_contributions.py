import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ci_scope import check_links, scope
from pr_title import valid
import triage


class ContributionTests(unittest.TestCase):
    def test_titles(self):
        for title in ("feat: add two new puzzle solutions", "fix(tracker): correct hand count after mulligan",
                      "doc: update installation instructions", "feat!: support a new solution format",
                      "feat(solution)!: require explicit targets", "chore(deps): update MaaFramework schemas"):
            self.assertTrue(valid(title), title)
        for title in ("更新一下", "修复bug", "Update README.md", "docs: update readme", "feat: Add new feature.",
                      "feat: add things.", "fix:  do something", "fix: 修复错误", "fix: trailing space ",
                      "fix: stop tracking\n::error::oops", "ci:"):
            self.assertFalse(valid(title), title)

    def test_scope(self):
        for paths, expected in [
            (None, (True, True, True)),
            ([".github/ISSUE_TEMPLATE/config.yml", "README.md"], (False, False, False)),
            (["gui/Desktop.cs"], (False, True, False)),
            (["agent/runtime/backend.py"], (True, True, False)),
            (["deps/tools/interface.schema.json"], (True, False, True)),
            (["assets/resource/solutions/foo.json", "gui/Panel.axaml"], (True, True, True)),
            ([".github/workflows/install.yml"], (True, True, True)),
            (["future-module/build.config"], (True, True, True)),
        ]:
            self.assertEqual(scope(paths), expected, paths)

    def test_links_ignore_external_urls_and_fenced_examples(self):
        with tempfile.TemporaryDirectory() as temp:
            doc = Path(temp) / "a.md"
            doc.write_text("[link](a.md#heading) [web](https://example.org)\n~~~\n[example](none)\n~~~",
                           encoding="utf-8")
            check_links(doc)
            doc.write_text("![missing](b.png)", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "b.png"):
                check_links(doc)

    def test_form_values_and_missing_fields(self):
        body = ("### 客户端\r\n\r\n国际服 Steam（简体中文）\r\n\r\n### 功能模块\r\n\r\n记牌器\r\n"
                "### 想完成的操作和遇到的问题\n查看记录\n### 已经尝试的方法和结果\n遇到报错")
        labels = {"platform: steam", "area: tracker"}
        self.assertEqual(triage.issue_labels(body, {"question"}), labels)
        self.assertEqual(triage.issue_labels(body, {"bug"}), labels | {triage.NEEDS})
        body = ("### Client\nCN Android\n### Area\nDungeon\n### Use case and problem\nA\n"
                "### Desired outcome\nB")
        self.assertEqual(triage.issue_labels(body, {"enhancement"}), {"platform: android", "area: dungeon"})
        self.assertEqual(triage.issue_labels("### Client\npriority: high", {"bug"}), {triage.NEEDS})

    def test_indexes_and_task_forms(self):
        for label in ("announcement", "guide", "roadmap"):
            item = {"number": 5, "labels": [{"name": label}], "body": "Community information"}
            with (patch.dict(os.environ, GITHUB_EVENT_PATH="event", GITHUB_REPOSITORY="owner/repo"),
                  patch.object(Path, "read_text", return_value=json.dumps({"issue": item})),
                  patch("triage.subprocess.run") as cli):
                triage.main()
            cli.assert_not_called()
        for body in ("### 客户端\n多端或不适用\n### 功能模块\n其他或不确定\n### 任务目标和范围\n测试\n### 验收条件\n通过",
                     "### Client\nMultiple\n### Area\nOther\n### Goal and scope\nTest\n### Acceptance criteria\nPass"):
            self.assertEqual(triage.issue_labels(body, {"task"}), set())
            self.assertEqual(triage.issue_labels(body.rsplit("###", 1)[0], {"task"}), {triage.NEEDS})
        self.assertEqual(triage.issue_labels("announcement", {"bug"}), {triage.NEEDS})
        self.assertEqual(scope([".github/DISCUSSION_TEMPLATE/使用提问-q-a.yml"]), (False, False, False))

    def test_pr_paths_and_pagination(self):
        event = {"pull_request": {"number": 15, "labels": [{"name": "priority: high"}]}}
        pages = [[{"filename": ".github/workflows/pr-title.yml"}],
                 [{"filename": "agent/runtime/windows_steam.py"}, {"filename": "docs/test.md"}]]
        with (patch.dict(os.environ, GITHUB_EVENT_PATH="event", GITHUB_REPOSITORY="owner/repo"),
              patch.object(Path, "read_text", return_value=json.dumps(event)),
              patch("triage.subprocess.check_output", return_value=json.dumps(pages)) as get,
              patch("triage.subprocess.run") as call):
            triage.main()
        self.assertIn("--paginate", get.call_args.args[0])
        call.assert_called_once()
        self.assertEqual(json.loads(call.call_args.kwargs["input"])["labels"],
                         ["area: ci", "documentation", "platform: steam"])

    def test_edit_preserves_human_decisions(self):
        body = "### Client\nCN Windows HD\n### Area\nPuzzle\n### Goal and question\nA\n### What you tried and what happened\nB"
        labels = ["question", "priority: high", "status: confirmed", "platform: steam", triage.NEEDS]
        event = {"issue": {"number": 5, "body": body, "labels": [{"name": name} for name in labels]},
                 "changes": {"body": {"from": "### Client\nGlobal Steam (Simplified Chinese)"}}}
        with (patch.dict(os.environ, GITHUB_EVENT_PATH="event", GITHUB_REPOSITORY="owner/repo"),
              patch.object(Path, "read_text", return_value=json.dumps(event)),
              patch("triage.subprocess.run") as call):
            triage.main()
        deleted = [c.args[0][2].split("/")[-1] for c in call.call_args_list if "DELETE" in c.args[0]]
        self.assertEqual(deleted, ["platform%3A%20steam", "status%3A%20needs-info"])


if __name__ == "__main__":
    unittest.main()
