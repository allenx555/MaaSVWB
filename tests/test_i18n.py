"""Check assistant localization without a game client or production profile."""
from __future__ import annotations

import ctypes
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets"
sys.path.insert(0, str(ROOT / "agent"))

from daily.park_board import _TITLES  # noqa: E402
from runtime import i18n  # noqa: E402
from runtime.game_text import load_ocr_aliases, recognition  # noqa: E402
from runtime.languages import game_packs, interface_languages, system_locale, ui_packs  # noqa: E402
from solution_engine.models import SolutionError  # noqa: E402
from solution_engine.repository import SolutionRepository  # noqa: E402


def strings(locale: str) -> dict[str, str]:
    def unique(pairs):
        result = dict(pairs)
        if len(pairs) != len(result):
            raise ValueError(f"Duplicate translation in {locale}")
        return result

    path = ASSETS / "i18n" / "ui" / f"{locale}.json"
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)


class LanguageTests(unittest.TestCase):
    def test_resources_cover_code_catalog_and_interface(self):
        zh = strings("zh-Hans")
        languages = interface_languages(ASSETS / "i18n")
        self.assertTrue({"zh-Hans", "en", "ja"}.issubset(i18n.UI_LOCALES))
        self.assertCountEqual(i18n.UI_LOCALES, [Path(path).stem for path in languages.values()])
        for locale in i18n.UI_LOCALES:
            with self.subTest(locale=locale):
                ui = strings(locale)
                self.assertEqual(zh.keys(), ui.keys())
                for key, value in zh.items():
                    self.assertTrue(ui[key].strip(), key)
                    self.assertEqual(sorted(re.findall(r"{[^}]+}", value)),
                                     sorted(re.findall(r"{[^}]+}", ui[key])), key)
                self.assertEqual(ui["capture.saved"], ui["log.screenshotSaved"] + "{0}")
                self.assertEqual(ui["log.statusLine"], ui["log.statusPrefix"] + "{0}")
                self.assertEqual(ui["diagnostics.missingOcr"],
                                 ui["log.errorLine"].format("OCR model is missing or empty:"))
                self.assertEqual(len(ui["schedule.dayNames"].split("|")), 7)

        interface = json.loads((ASSETS / "interface.json").read_text(encoding="utf-8"))
        self.assertEqual(interface["languages"], languages)
        self.assertEqual(interface["resource"][0]["path"], ["./resource", "./i18n/game/zh-Hans"])
        for path in interface["languages"].values():
            self.assertTrue((ASSETS / path).is_file(), path)
        references = set(re.findall(r'"\$([a-zA-Z][\w.]+)"', json.dumps(interface)))
        self.assertIn("pi.android", references)
        gui = ROOT / "gui" / "MaaSVWB.Desktop"
        for path in (*gui.rglob("*.cs"), *gui.rglob("*.axaml"), *(ROOT / "agent").rglob("*.py"),
                     ROOT / "tools" / "run_android.py"):
            if "bin" in path.parts or "obj" in path.parts:
                continue
            source = path.read_text(encoding="utf-8")
            references.update(re.findall(r'\b[Tt]r\("([\w.]+)"', source))
            references.update(re.findall(r'\{loc:Tr ([\w.]+)\}', source))
        self.assertEqual(references - zh.keys(), set())

        catalog = json.loads((ASSETS / "catalog" / "automation_tasks.json").read_text(encoding="utf-8"))
        for item in catalog["tasks"] + catalog["refresh_strategies"]:
            for field in ("label", "description"):
                if field in item:
                    self.assertEqual(item[field], f"$catalog.{item['id']}.{field}")
                    self.assertIn(item[field][1:], zh)

    def test_discovery_is_independent_and_never_enables_placeholders(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            packs = root / "i18n"
            shutil.copytree(ASSETS / "i18n", packs)
            base = strings("zh-Hans")
            base.update({"locale.name": "Français", "locale.maa": "fr_fr", "run.started": "Démarrage"})
            (packs / "ui/fr.json").write_text(json.dumps(base), encoding="utf-8")
            (packs / "ui/de.json").write_text('{"locale.name":"Deutsch"}', encoding="utf-8")
            (packs / "ui/bad-name.json").write_text(json.dumps(base), encoding="utf-8")
            self.assertEqual(set(ui_packs(packs)), {*i18n.UI_LOCALES, "fr"})
            self.assertEqual(interface_languages(packs)["fr_fr"], "./i18n/ui/fr.json")
            self.assertNotIn("fr", game_packs(packs))
            self.assertEqual(system_locale("fr_CA", ("fr",)), "fr")
            self.assertEqual(system_locale("zh-TW", ("zh-Hans", "zh-Hant")), "zh-Hant")
            code = ("from runtime.i18n import configure, tr, GAME_LOCALES; configure('fr'); "
                    "assert tr('run.started') == 'Démarrage' and 'fr' not in GAME_LOCALES")
            subprocess.run([sys.executable, "-B", "-c", code], cwd=ROOT, check=True,
                           env={**os.environ, "PYTHONPATH": str(ROOT / "agent"), "MAASVWB_ROOT": tmp})
            (packs / "ui/fr.json").write_text('{"key":"one","key":"two"}', encoding="utf-8")
            self.assertNotIn("fr", ui_packs(packs))
            with self.assertRaises(ValueError):
                interface_languages(packs)

    def test_game_pack_requires_complete_resources_and_resolves_text_before_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            packs = root / "i18n"
            shutil.copytree(ASSETS / "i18n/game", packs / "game")
            game = packs / "game/zh-Hans"
            folder = root / "resource/solutions"
            folder.mkdir(parents=True)
            shutil.copy(ASSETS / "resource/solutions/puzzle_001.json", folder)
            repository = SolutionRepository.for_project(root)
            current = repository.document("puzzle_001")
            self.assertIn("守护", current["navigation"]["display_name"])
            self.assertNotIn("$game.", json.dumps(current))
            # Simulate a newly installed complete pack only in the temporary project.
            other = packs / "game/fr"
            shutil.copytree(game, other)
            self.assertEqual(game_packs(packs)["fr"], other)
            translation = json.loads((other / "solutions.json").read_text(encoding="utf-8"))
            translation["puzzle_001"]["title"] = "Test stage"
            (other / "solutions.json").write_text(json.dumps(translation), encoding="utf-8")
            with (patch.object(i18n, "_games", game_packs(packs)), patch.object(i18n, "_game", "zh-Hans"),
                  patch.object(i18n, "GAME_LOCALES", tuple(game_packs(packs)))):
                i18n.select_game("fr")
                self.assertEqual(repository.document("puzzle_001")["navigation"]["display_name"], "Test stage")
                self.assertEqual(i18n.locale_fields()["game_locale"], "fr")
                self.assertEqual(i18n.game_folder(root), other)
                with self.assertRaises(ValueError):
                    i18n.select_game("../fr")
            (other / "pipeline/battle.json").unlink()
            self.assertNotIn("fr", game_packs(packs))
            data = json.loads((game / "solutions.json").read_text(encoding="utf-8"))
            del data["puzzle_001"]["title"]
            (game / "solutions.json").write_text(json.dumps(data), encoding="utf-8")
            with self.assertRaisesRegex(SolutionError, "Missing game text"):
                repository.load("puzzle_001")
            (game / "pipeline/tutorial.json").unlink()
            with self.assertRaisesRegex(SolutionError, "incomplete game"):
                repository.load("puzzle_001")

    def test_ocr_aliases_belong_to_one_game_pack_and_do_not_change_matching(self):
        game = ASSETS / "i18n/game"
        with patch.object(i18n, "_locale", "ja"):
            aliases = recognition(i18n.game_folder()).ocr_aliases
            self.assertEqual(aliases["奧"], "奥")
            self.assertNotIn("奥", aliases)
            self.assertNotIn("zh-Hant", i18n.GAME_LOCALES)
            self.assertEqual(load_ocr_aliases(game / "zh-Hant"), {v: k for k, v in aliases.items()})
            self.assertEqual(load_ocr_aliases(game / "ja"), {})
            repo = SolutionRepository.for_project(ROOT)
            nav = repo.document("tutorial_unlimited_03_leo_witch")["navigation"]
            self.assertEqual(nav["display_name"], "莱奥巫师")
            # The Leo tutorial explicitly accepts both glyphs. Other titles keep their own patterns.
            self.assertRegex("莱奧巫师", nav["name_pattern"])
            strict = repo.document("tutorial_spec_evolution_essence_ougi")["navigation"]
            self.assertRegex("奥义", strict["name_pattern"])
            self.assertNotRegex("奧義", strict["name_pattern"])

    def test_ocr_aliases_reject_invalid_rules(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for invalid in ('{"":"字"}', '{"字":""}', '{"字":2}', '{"a":"b","a":"c"}',
                            '{"a":"b","b":"c"}', '{"a":"b","b":"a"}'):
                with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                    (folder / "ocr_aliases.json").write_text(invalid, encoding="utf-8")
                    load_ocr_aliases(folder)

    def test_tutorial_tab_ids_are_independent_of_the_installed_language(self):
        repo = SolutionRepository.for_project(ROOT)
        catalog = json.loads((ASSETS / "catalog/tutorial_catalog.json").read_text(encoding="utf-8"))
        ids = {"指定系列": "rotation", "无限制": "unlimited", "基础系列": "basic"}
        for item in catalog["items"]:
            with self.subTest(solution=item["id"]):
                navigation = repo.document(item["id"])["navigation"]
                tab, = [c for c in navigation["categories"] if c["scope"] == "tab"]
                self.assertEqual(tab["tab_id"], ids[item["series"]])
                self.assertEqual(tab["display_name"], item["series"])
                self.assertRegex(item["series"], tab["pattern"])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            game = root / "i18n/game/zh-Hant"
            shutil.copytree(ASSETS / "i18n/game/zh-Hans", game)
            path = game / "recognition.json"
            data = json.loads(path.read_text(encoding="utf-8"))
            data["tutorial_tabs"]["unlimited"] = {"display_name": "無限制", "pattern": "^無限制$"}
            path.write_text(json.dumps(data), encoding="utf-8")
            folder = root / "resource/solutions"
            folder.mkdir(parents=True)
            name = "tutorial_unlimited_03_leo_witch"
            shutil.copy(ASSETS / f"resource/solutions/{name}.json", folder)
            repo = SolutionRepository.for_project(root)
            with patch.object(i18n, "_game", "zh-Hant"):
                tab = repo.document(name)["navigation"]["categories"][0]
                self.assertEqual(tab, dict(scope="tab", tab_id="unlimited", display_name="無限制", pattern="^無限制$"))
                source = folder / f"{name}.json"
                source.write_text(source.read_text(encoding="utf-8").replace('"unlimited"', '"invalid"'),
                                  encoding="utf-8")
                with self.assertRaises(SolutionError):
                    repo.load(name)

    def test_ocr_patterns_are_defined_and_localized_nodes_are_disjoint(self):
        sources = [p.read_text(encoding="utf-8") for p in (ROOT / "agent").rglob("*.py")]
        references = set(re.findall(r'game_pattern\("([^"]+)"\)', "\n".join(sources)))
        references.update(f"park_board.{name}" for period in _TITLES.values() for name in period)
        buttons = set(re.findall(r'game_labels\("([^"]+)"\)', "\n".join(sources)))
        for locale, path in game_packs(ASSETS / "i18n").items():
            with self.subTest(locale=locale):
                resources = recognition(path)
                self.assertEqual(references, resources.patterns.keys())
                self.assertEqual(buttons, resources.labels.keys())
                seen = set()
                for bundle in (ASSETS / "resource", path):
                    for file in (bundle / "pipeline").glob("*.json"):
                        nodes = json.loads(file.read_text(encoding="utf-8"))
                        self.assertFalse(seen.intersection(nodes), file)
                        seen.update(nodes)

    def test_unattended_preferences_and_missing_translation(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            self.assertEqual(i18n.scheduled_languages(folder), ("zh-Hans", "zh-Hans"))
            path = folder / "languages.json"
            path.write_text(json.dumps({"UiLocale": "en", "GameLocales": {"steam": "en"}}), encoding="utf-8")
            self.assertEqual(i18n.scheduled_languages(folder), ("en", "zh-Hans"))
            path.write_text(json.dumps({"UiLocale": "en", "GameLocales": {"android": "ja"}}), encoding="utf-8")
            self.assertEqual(i18n.scheduled_languages(folder), ("en", "ja"))
        with patch.object(i18n, "_locale", "en"), patch.object(
                i18n, "_strings", side_effect=lambda locale: {} if locale == "en" else {"fallback": "原文 {0}"}):
            message = i18n.tr("fallback", 5)
            self.assertEqual(message, "原文 5")
            self.assertEqual(i18n.message_fields(message), {"message_key": "fallback", "message_args": ("5",)})
            self.assertEqual(i18n.message_fields("legacy"), {})

    def test_scheduled_system_language_follows_windows_ui_only(self):
        with (tempfile.TemporaryDirectory() as tmp, patch.object(sys, "platform", "win32"),
              patch.object(ctypes, "windll", create=True) as windll):
            folder = Path(tmp)
            path = folder / "languages.json"
            path.write_text('{"UiLocale": "system"}', encoding="utf-8")
            for langid, expected in ((0x0411, "ja"), (0x0409, "en"), (0x040C, "zh-Hans")):
                windll.kernel32.GetUserDefaultUILanguage.return_value = langid
                self.assertEqual(i18n.scheduled_languages(folder), (expected, "zh-Hans"))

    def runner(self, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
        with tempfile.TemporaryDirectory() as tmp:
            clean = {k: v for k, v in os.environ.items() if not k.startswith("MAASVWB_")}
            return subprocess.run([sys.executable, "tools/run_android.py", *args], cwd=ROOT,
                                  env={**clean, "APPDATA": tmp, "PYTHONUTF8": "1", **env}, timeout=30,
                                  encoding="utf-8", capture_output=True)

    def test_replay_keeps_game_actions_and_outcomes(self):
        args = ("--task", "daily", "--preset", "scan", "--plan-only", "tests/fixtures/daily_scan.json")
        zh = self.runner(*args)
        en = self.runner(*args, "--game-locale", "zh-Hans", MAASVWB_UI_LOCALE="en")
        ja = self.runner(*args, "--ui-locale", "ja", MAASVWB_UI_LOCALE="en")
        self.assertEqual(zh.returncode, 0, zh.stderr)
        self.assertEqual(en.returncode, zh.returncode, en.stderr)
        self.assertEqual(ja.returncode, zh.returncode, ja.stderr)

        def events(output: str, locale: str) -> list[dict]:
            prefix = "@maasvwb-event "
            stream = [json.loads(line[len(prefix):]) for line in output.splitlines() if line.startswith(prefix)]
            self.assertEqual([event["event"] for event in stream], [
                "run_started", "item_started", "missions_observed", "item_finished", "run_finished"])
            for event in stream:
                self.assertEqual(event.pop("ui_locale"), locale)
                self.assertEqual(event["game_locale"], "zh-Hans")
                self.assertTrue(event["replay"])
                self.assertIn("message_key", event)
                for name in ("run_id", "timestamp", "message"):
                    event.pop(name)
            final = stream[-1]
            self.assertEqual(final["state"], "succeeded")
            self.assertEqual(final["mission_summary"]["goals"][0]["label"], "完成")
            self.assertEqual(final["items"]["scan_missions"].pop("message"), strings(locale)["missions.scanned"])
            return stream

        self.assertIn("Selected tasks completed", en.stdout)
        self.assertIn("所选项目已完成", zh.stdout)
        self.assertIn("選択した項目が完了しました", ja.stdout)
        baseline = events(zh.stdout, "zh-Hans")
        self.assertEqual(baseline, events(en.stdout, "en"))
        self.assertEqual(baseline, events(ja.stdout, "ja"))

    def test_cli_help_and_unsupported_game_language(self):
        for locale in ("en", "ja"):
            help_text = self.runner("--help", "--ui-locale", locale)
            self.assertEqual(help_text.returncode, 0)
            self.assertIn(strings(locale)["cli.description"], " ".join(help_text.stdout.split()))
            self.assertIn("--puzzle-list-order", help_text.stdout)
            self.assertIn("".join(strings(locale)["cli.help.puzzle_list_order"].split()), "".join(help_text.stdout.split()))
        args = ("--ui-locale", "en", "--task", "daily", "--plan-only", "tests/fixtures/daily_scan.json")
        for result in (self.runner(*args, "--game-locale", "en"), self.runner(*args, MAASVWB_GAME_LOCALE="ja"),
                       self.runner("--ui-locale", "ja", "--game-locale", "ja", "--help")):
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertNotIn("@maasvwb-event", result.stdout)


if __name__ == "__main__":
    unittest.main()
