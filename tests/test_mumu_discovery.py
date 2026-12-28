from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent"))

from runtime.mumu_discovery import HD_PACKAGE, detect_hd_mumu, detect_mumu


class MuMuDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.cli = self.root / "nx_main" / "mumu-cli.exe"
        self.adb = self.root / "nx_device" / "12.0" / "shell" / "adb.exe"
        self.main = self.cli.with_name("adb.exe")
        for path in (self.cli, self.adb, self.main):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        self.serial = "127.0.0.1:23456"
        self.roots = self.enterContext(patch("runtime.mumu_discovery._registered_roots", return_value={self.root}))
        self.enterContext(patch.dict(os.environ, APPDATA=str(self.root / "user"), ProgramFiles=str(self.root)))
        self.history = self.root / "user/Netease/MuMuPlayer/data/RunningData/AppRunningData.json"

    def configure(self, index: str, port: object, version: str = "12.0", **options) -> Path:
        path = self.root / "vms" / f"MuMuPlayer-{version}-{index}" / "configs" / "vm_config.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {"vm": {"nat": {"port_forward": {"adb": {"host_port": port, **options}}}}}
        path.write_text(json.dumps(data), encoding="utf-8-sig")
        return path

    def test_select_only_the_primary_adb_port_from_either_explicit_path(self):
        self.configure("0", 12345, guest_port="23456")
        path = self.configure("7", "23456")
        old = path.parents[1] / "data" / "exportLogs" / "configs" / "current_vm" / path.name
        old.parent.mkdir(parents=True)
        old.write_bytes(path.read_bytes())
        for adb in (self.adb, self.main):
            with self.subTest(adb=adb.name):
                self.assertEqual(detect_mumu(adb, self.serial), (self.cli, 7))
                self.assertEqual(detect_mumu(adb, "127.0.0.1:12345"), (self.cli, 0))
                self.assertIsNone(detect_mumu(adb, "127.0.0.1:16384"))

    def test_hd_single_vm_uses_actual_index_without_adb_or_run_history(self):
        self.assertIsNone(detect_hd_mumu())
        self.adb.unlink()
        self.main.unlink()
        path = self.configure("7", 23456)
        path.write_text('{"vm":{}}', encoding="utf-8")
        self.assertIsNone(detect_hd_mumu())
        path.write_text('{"vm":{"cpu":4}}', encoding="utf-8")
        self.assertEqual(detect_hd_mumu(), (self.cli, 7))
        self.cli.unlink()
        self.assertIsNone(detect_hd_mumu())

    def test_hd_uses_only_one_local_installation_and_known_default_if_unregistered(self):
        self.configure("4", 23456)
        self.roots.return_value = set()
        self.assertIsNone(detect_hd_mumu())
        default = self.root / "Netease/MuMuPlayer-12.0"
        cli = default / "nx_main/mumu-cli.exe"
        cli.parent.mkdir(parents=True)
        cli.touch()
        vm = default / "vms/MuMuPlayer-12.0-0/configs/vm_config.json"
        vm.parent.mkdir(parents=True)
        vm.write_text('{"vm":{"cpu":4}}', encoding="utf-8")
        self.assertEqual(detect_hd_mumu(), (cli, 0))
        self.roots.return_value = {self.root}
        self.assertEqual(detect_hd_mumu(), (self.cli, 4))
        self.roots.return_value = {default, self.root}
        self.assertIsNone(detect_hd_mumu())
        for invalid in (Path("relative"), default / ".." / default.name):
            self.roots.return_value = {invalid}
            self.assertIsNone(detect_hd_mumu())

    def test_hd_multi_vm_needs_one_exact_package_record_for_an_existing_vm(self):
        self.configure("0", 23456)
        self.configure("5", 23457)
        self.assertIsNone(detect_hd_mumu())
        self.history.parent.mkdir(parents=True)
        for records in ({}, {"0": {"com.netease.yzs": 1}, "5": {HD_PACKAGE + ".other": 1}},
                        {"8": {HD_PACKAGE: 1}}, {"0": {HD_PACKAGE: 1}, "5": {HD_PACKAGE: 0}},
                        {"0": [HD_PACKAGE], "5": {HD_PACKAGE: 0}}, None):
            self.history.write_text(json.dumps({"running_app": records}), encoding="utf-8")
            self.assertIsNone(detect_hd_mumu())
        records = {"0": {"com.netease.yzs": 1}, "5": {HD_PACKAGE: 0}}
        self.history.write_text(json.dumps({"running_app": records}), encoding="utf-8-sig")
        self.assertEqual(detect_hd_mumu(), (self.cli, 5))
        self.assertEqual(detect_mumu(self.main, self.serial), (self.cli, 0))

    def test_hd_does_not_guess_after_corrupt_config_or_duplicate_instance(self):
        self.configure("3", 23456)
        path = self.configure("6", 23457)
        for value in ("{", "[]", "{}", '{"vm": null}', '{"vm": {}, "vm": {}}'):
            path.write_text(value, encoding="utf-8")
            self.assertIsNone(detect_hd_mumu())
        self.configure("6", 23457)
        self.configure("3", 24567, "13.0")
        self.history.parent.mkdir(parents=True)
        self.history.write_text(json.dumps({"running_app": {"6": {HD_PACKAGE: 1}}}), encoding="utf-8")
        self.assertIsNone(detect_hd_mumu())

    def test_unknown_installation_or_missing_executable_never_selects_a_vm(self):
        self.configure("0", "23456")
        other = self.root / "adb.exe"
        other.touch()
        for adb in (None, Path("nx_main/adb.exe"), self.cli, other, self.main.with_name("missing.exe")):
            self.assertIsNone(detect_mumu(adb, self.serial))
        self.adb.unlink()
        self.assertIsNone(detect_mumu(self.adb, self.serial))
        self.cli.unlink()
        self.assertIsNone(detect_mumu(self.main, self.serial))

    def test_nonlocal_or_malformed_addresses_are_rejected(self):
        self.configure("1", "23456")
        for serial in ("localhost:23456", "192.0.2.1:23456", "127.0.0.1:023456", "127.0.0.1:0",
                       "127.0.0.1:65536", "127.0.0.1:23456 ", ""):
            self.assertIsNone(detect_mumu(self.adb, serial))
        self.configure("1", "23456", host_ip="0.0.0.0")
        self.assertIsNone(detect_mumu(self.adb, self.serial))

    def test_duplicate_port_or_instance_is_ambiguous(self):
        self.configure("2", "23456")
        self.configure("4", 23456)
        self.assertIsNone(detect_mumu(self.main, self.serial))
        self.configure("4", 12345)
        self.configure("2", 12346, "13.0")
        self.assertIsNone(detect_mumu(self.main, self.serial))

    def test_invalid_index_or_mismatched_device_version_is_not_a_match(self):
        self.configure("1", "23456", "13.0")
        self.assertEqual(detect_mumu(self.main, self.serial), (self.cli, 1))
        self.assertIsNone(detect_mumu(self.adb, self.serial))
        for index in ("base", "01", "-1", "2147483648"):
            self.configure(index, "12345")
            self.assertIsNone(detect_mumu(self.adb, "127.0.0.1:12345"))

    def test_missing_or_malformed_config_cannot_establish_unique_ownership(self):
        self.configure("0", 23456)
        for value in (None, True, 0, -1, 70000, "23456 ", [], {}):
            self.configure("1", value)
            self.assertIsNone(detect_mumu(self.adb, self.serial))
        path = self.configure("1", 12345)
        for text in ("{", "[]", "{}", path.read_text(encoding="utf-8-sig").replace(
                '"host_port": 12345', '"host_port": 23456, "host_port": 12345')):
            path.write_text(text, encoding="utf-8")
            self.assertIsNone(detect_mumu(self.adb, self.serial))
        path.unlink()
        self.assertIsNone(detect_mumu(self.adb, self.serial))
