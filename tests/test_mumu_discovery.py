from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent"))

from runtime.mumu_discovery import detect_mumu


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
