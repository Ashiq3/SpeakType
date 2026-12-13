from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from settings import (
    APP_DIR_NAME,
    DEFAULT_PORT,
    LEGACY_APP_DIR_NAME,
    SETTINGS_FILENAME,
    AppSettings,
    app_dir,
    migrate_legacy_app_dir,
)


class AppSettingsTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.directory = Path(self._temporary.name)
        self.path = self.directory / "settings.json"

    def tearDown(self) -> None:
        self._temporary.cleanup()

    def test_defaults_when_file_missing(self) -> None:
        settings = AppSettings.load(self.path)
        self.assertEqual(settings, AppSettings())

    def test_round_trip_preserves_values(self) -> None:
        original = AppSettings(
            port=51234,
            typing_delay_ms=25,
            show_notifications=False,
            start_minimized=True,
            start_with_windows=True,
            theme="light",
        )
        original.save(self.path)
        self.assertEqual(AppSettings.load(self.path), original)

    def test_corrupt_json_returns_defaults(self) -> None:
        self.path.write_text("{not json", encoding="utf-8")
        self.assertEqual(AppSettings.load(self.path), AppSettings())

    def test_non_dict_json_returns_defaults(self) -> None:
        self.path.write_text("[1, 2, 3]", encoding="utf-8")
        self.assertEqual(AppSettings.load(self.path), AppSettings())

    def test_unknown_keys_ignored_and_missing_keys_defaulted(self) -> None:
        self.path.write_text('{"port": 48770, "bogus": 1}', encoding="utf-8")
        settings = AppSettings.load(self.path)
        self.assertEqual(settings.port, 48770)
        self.assertEqual(settings.theme, "dark")
        self.assertTrue(settings.show_notifications)

    def test_out_of_range_values_fall_back_to_defaults(self) -> None:
        self.path.write_text(
            '{"port": 80, "typing_delay_ms": 5000, "theme": "neon"}',
            encoding="utf-8",
        )
        settings = AppSettings.load(self.path)
        self.assertEqual(settings.port, DEFAULT_PORT)
        self.assertEqual(settings.typing_delay_ms, 0)
        self.assertEqual(settings.theme, "dark")

    def test_numeric_strings_are_accepted(self) -> None:
        self.path.write_text('{"port": "51234", "typing_delay_ms": "40"}', encoding="utf-8")
        settings = AppSettings.load(self.path)
        self.assertEqual(settings.port, 51234)
        self.assertEqual(settings.typing_delay_ms, 40)

    def test_boolean_values_coerce(self) -> None:
        self.path.write_text(
            '{"show_notifications": false, "start_minimized": true, "start_with_windows": "yes"}',
            encoding="utf-8",
        )
        settings = AppSettings.load(self.path)
        self.assertFalse(settings.show_notifications)
        self.assertTrue(settings.start_minimized)
        self.assertFalse(settings.start_with_windows)

    def test_save_creates_missing_directory_without_temp_leftovers(self) -> None:
        nested = self.directory / "nested" / "settings.json"
        AppSettings(port=52000).save(nested)
        self.assertTrue(nested.exists())
        leftovers = list(nested.parent.glob("*.tmp"))
        self.assertEqual(leftovers, [])

    def test_settings_path_lives_inside_app_dir(self) -> None:
        self.assertEqual(AppSettings.settings_path().parent, app_dir())
        self.assertEqual(AppSettings.settings_path().name, SETTINGS_FILENAME)

    def test_theme_is_case_insensitive(self) -> None:
        self.path.write_text('{"theme": "LIGHT"}', encoding="utf-8")
        self.assertEqual(AppSettings.load(self.path).theme, "light")


class AppDirMigrationTests(unittest.TestCase):
    """The pre-rebrand %LOCALAPPDATA%\\SpeakType folder migrates to VoiceBeam intact."""

    FILES = {
        "settings.json": b'{"port": 51234}',
        "server-cert.pem": b"cert-bytes",
        "server-key.pem": b"key-bytes",
        "session-token.dpapi": b"token-bytes",
        "delivered-ids.json": b'{"m1": "done"}',
        "speaktype.apk": b"apk-bytes",
    }

    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.base = Path(self._temporary.name)
        self.new_dir = self.base / APP_DIR_NAME
        self.legacy_dir = self.base / LEGACY_APP_DIR_NAME

    def tearDown(self) -> None:
        self._temporary.cleanup()

    def _write_legacy_files(self, directory: Path | None = None) -> Path:
        directory = directory or self.legacy_dir
        directory.mkdir(parents=True, exist_ok=True)
        for name, content in self.FILES.items():
            (directory / name).write_bytes(content)
        return directory

    def test_app_dir_renames_legacy_dir_with_all_files_intact(self) -> None:
        self._write_legacy_files()
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": str(self.base)}):
            result = app_dir()
        self.assertEqual(result, self.new_dir)
        self.assertFalse(self.legacy_dir.exists(), "legacy folder should be renamed away")
        for name, content in self.FILES.items():
            self.assertEqual((self.new_dir / name).read_bytes(), content, name)
        # Migrated settings still load through the normal path.
        self.assertEqual(AppSettings.load(self.new_dir / SETTINGS_FILENAME).port, 51234)

    def test_migrated_certificate_pair_keeps_its_fingerprint_via_helper(self) -> None:
        self._write_legacy_files()
        result = migrate_legacy_app_dir(self.new_dir, self.legacy_dir)
        self.assertEqual(result, self.new_dir)
        self.assertEqual((self.new_dir / "server-cert.pem").read_bytes(), b"cert-bytes")
        self.assertEqual((self.new_dir / "session-token.dpapi").read_bytes(), b"token-bytes")

    def test_both_dirs_exist_uses_new_and_leaves_legacy_untouched(self) -> None:
        self._write_legacy_files()
        self.new_dir.mkdir(parents=True)
        (self.new_dir / "settings.json").write_bytes(b'{"port": 52000}')
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": str(self.base)}):
            result = app_dir()
        self.assertEqual(result, self.new_dir)
        self.assertEqual((self.new_dir / "settings.json").read_bytes(), b'{"port": 52000}')
        self.assertTrue(self.legacy_dir.exists())
        for name, content in self.FILES.items():
            self.assertEqual((self.legacy_dir / name).read_bytes(), content, name)

    def test_failed_rename_falls_back_to_copying_files(self) -> None:
        self._write_legacy_files()
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": str(self.base)}), mock.patch.object(
            Path, "rename", side_effect=OSError("folder locked")
        ):
            result = app_dir()
        self.assertEqual(result, self.new_dir)
        for name, content in self.FILES.items():
            self.assertEqual((self.new_dir / name).read_bytes(), content, name)
        # The legacy folder is left in place when the copy fallback runs.
        self.assertTrue((self.legacy_dir / "settings.json").exists())

    def test_neither_dir_exists_returns_new_path_without_creating_it(self) -> None:
        with mock.patch.dict(os.environ, {"LOCALAPPDATA": str(self.base)}):
            result = app_dir()
        self.assertEqual(result, self.new_dir)
        self.assertFalse(self.new_dir.exists())


if __name__ == "__main__":
    unittest.main()
