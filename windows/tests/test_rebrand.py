from __future__ import annotations

import unittest
from unittest import mock

import speaktype as helper


class _FakeKey:
    """Stand-in for a winreg key handle: remembers nothing, the fake registry does."""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _FakeRegistry:
    """In-memory Run-key values exercising autostart migration without touching the real registry."""

    def __init__(self, values):
        self.values = dict(values)  # name -> (data, type)

    def open_key(self, *args, **kwargs):
        return _FakeKey()

    def query(self, key, name):
        if name not in self.values:
            raise FileNotFoundError(name)
        return self.values[name]

    def set_value(self, key, name, reserved, value_type, data):
        self.values[name] = (data, value_type)

    def delete(self, key, name):
        if name not in self.values:
            raise FileNotFoundError(name)
        del self.values[name]

    def patches(self):
        return [
            mock.patch.object(helper.winreg, "OpenKey", self.open_key),
            mock.patch.object(helper.winreg, "QueryValueEx", self.query),
            mock.patch.object(helper.winreg, "SetValueEx", self.set_value),
            mock.patch.object(helper.winreg, "DeleteValue", self.delete),
        ]


class RebrandConstantTests(unittest.TestCase):
    def test_display_and_stable_names(self) -> None:
        self.assertEqual(helper.APP_NAME, "VoiceBeam")
        self.assertEqual(helper.STARTUP_ENTRY, "VoiceBeam")
        self.assertEqual(helper.LEGACY_STARTUP_ENTRY, "SpeakType")
        self.assertEqual(helper.FIREWALL_RULE_NAME, "VoiceBeam")
        self.assertEqual(helper.LEGACY_FIREWALL_RULE_NAME, "SpeakType")
        self.assertEqual(helper._SINGLE_INSTANCE_MUTEX, r"Local\VoiceBeam.SingleInstance")
        # Internal identifiers stay stable across the rebrand.
        self.assertEqual(helper.APP_RELEASE_NAME, "speaktype.apk")
        self.assertTrue(hasattr(helper, "SpeakTypeService"))


class AutostartMigrationTests(unittest.TestCase):
    def _run_with_registry(self, registry: _FakeRegistry, fn):
        patches = registry.patches()
        for patch in patches:
            patch.start()
        try:
            return fn()
        finally:
            for patch in patches:
                patch.stop()

    def test_legacy_value_migrates_to_new_name_preserving_data(self) -> None:
        registry = _FakeRegistry({"SpeakType": (r'"C:\old\SpeakType.exe"', 1)})
        enabled = self._run_with_registry(registry, helper.autostart_enabled)
        self.assertTrue(enabled)
        self.assertEqual(registry.values, {"VoiceBeam": (r'"C:\old\SpeakType.exe"', 1)})

    def test_no_legacy_value_means_no_migration(self) -> None:
        registry = _FakeRegistry({})
        enabled = self._run_with_registry(registry, helper.autostart_enabled)
        self.assertFalse(enabled)
        self.assertEqual(registry.values, {})

    def test_existing_new_value_wins_and_legacy_is_removed(self) -> None:
        registry = _FakeRegistry(
            {"SpeakType": ('"old"', 1), "VoiceBeam": ('"new"', 1)}
        )
        enabled = self._run_with_registry(registry, helper.autostart_enabled)
        self.assertTrue(enabled)
        self.assertEqual(registry.values, {"VoiceBeam": ('"new"', 1)})

    def test_set_autostart_enabled_writes_new_name_and_removes_legacy(self) -> None:
        registry = _FakeRegistry({"SpeakType": ('"old"', 1)})
        self._run_with_registry(registry, lambda: helper.set_autostart(True))
        self.assertIn("VoiceBeam", registry.values)
        self.assertNotIn("SpeakType", registry.values)
        self.assertIn("speaktype.py", registry.values["VoiceBeam"][0])

    def test_set_autostart_disabled_removes_new_and_legacy(self) -> None:
        registry = _FakeRegistry({"SpeakType": ('"old"', 1), "VoiceBeam": ('"new"', 1)})
        self._run_with_registry(registry, lambda: helper.set_autostart(False))
        self.assertEqual(registry.values, {})


if __name__ == "__main__":
    unittest.main()
