from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import check_update_compatibility as compat  # noqa: E402


class UpdateCompatibilityTests(unittest.TestCase):
    def test_local_selection_uses_stable_numeric_versions_and_requires_history(self):
        tags = "v0.28.0\nv0.28.9\nv0.28.10\nv0.29.0-beta.1\nv1.0.0-rc.1"
        with patch.object(compat, "git", side_effect=["false", tags]):
            self.assertEqual(compat.local_previous(), "v0.28.10")
        for history in (["true"], ["false", "v0.28.1"]):
            with patch.object(compat, "git", side_effect=history), self.assertRaises(ValueError):
                compat.local_previous()

    def test_baseline_pin_and_previous_stable_cannot_be_skipped(self):
        with patch.object(compat, "git", side_effect=[compat.BASELINE_COMMIT, "b" * 40]) as git:
            self.assertEqual(list(compat.installers("v0.28.1")), ["v0.28.0", "v0.28.1"])
            self.assertEqual([call.args[-1] for call in git.call_args_list],
                             ["refs/tags/v0.28.0^{commit}", "refs/tags/v0.28.1^{commit}"])
        with patch.object(compat, "git", return_value=compat.BASELINE_COMMIT) as git:
            self.assertEqual(list(compat.installers("v0.28.0")), ["v0.28.0"])
            git.assert_called_once()
        with patch.object(compat, "git", return_value="0" * 40):
            with self.assertRaisesRegex(ValueError, "Unexpected v0.28.0"):
                compat.installers("v0.28.1")
        for invalid in ("", "main", "v0.27.1", "v0.29.0-rc.1"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                compat.installers(invalid)

    def test_a_failed_upgrade_blocks_the_local_check_and_cleans_staging(self):
        with (patch.object(sys, "argv", ["check", "--local"]),
              patch.object(compat, "local_previous", return_value="v0.28.1"),
              patch.object(compat, "installers", return_value={"v0.28.0": "a", "v0.28.1": "b"}),
              patch.object(compat, "build_local", return_value=(Path("candidate.zip"), "v0.28.2-ci.0")),
              patch.object(compat, "check_installer", side_effect=[None, RuntimeError("incompatible")]) as check):
            with self.assertRaisesRegex(RuntimeError, "incompatible"):
                compat.main()
            self.assertEqual([call.args[1] for call in check.call_args_list], ["v0.28.0", "v0.28.1"])
            self.assertFalse(check.call_args_list[0].args[0].exists())

    def test_local_and_release_checks_gate_publication(self):
        script = (ROOT / "tools/test.ps1").read_text("utf-8")
        self.assertIn("Invoke-PythonStep tools/check_update_compatibility.py --local",
                      script.rsplit("if ($TagCI) {", 1)[1].split("}", 1)[0])
        workflow = (ROOT / ".github/workflows/install.yml").read_text("utf-8")
        install = workflow.split("\n  install:\n")[1].split("\n  changelog:\n")[0]
        self.assertIn("fetch-depth: 0", install)
        self.assertIn("rid: win-x64", install)
        self.assertIn("rid: win-arm64", install)
        self.assertIn("needs.changelog.outputs.previous_stable", install)
        self.assertIn("python tools/check_update_compatibility.py", install)
        self.assertIn("--archive \"build/downloaded-release/", install.split("tools/check_update_compatibility.py")[1])
        self.assertIn("needs: [meta, install, changelog]", workflow.split("\n  release:\n")[1])
