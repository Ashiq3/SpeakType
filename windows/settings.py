"""Persistent user settings for VoiceBeam for Windows."""
from __future__ import annotations

import datetime
import json
import os
import shutil
from dataclasses import dataclass, fields
from pathlib import Path

SETTINGS_FILENAME = "settings.json"
APP_DIR_NAME = "VoiceBeam"
LEGACY_APP_DIR_NAME = "SpeakType"
DEFAULT_PORT = 48765
MIN_PORT = 1024
MAX_PORT = 65535
MAX_TYPING_DELAY_MS = 100
THEMES = ("dark", "light")


def migrate_legacy_app_dir(new_dir: Path, legacy_dir: Path) -> Path:
    """Move the pre-rebrand data folder to the new name so pairing data survives.

    Renames the whole folder when the new one does not exist yet (settings,
    certificate/key, DPAPI token, delivery ledger). When both folders exist the
    new one wins and the legacy folder is left untouched. If the rename fails
    (permissions, a locked file), fall back to copying the legacy files into the
    new folder; if that also fails, continue with the new folder alone rather
    than blocking startup.
    """
    try:
        if new_dir.exists() or not legacy_dir.exists():
            return new_dir
    except OSError:
        return new_dir
    try:
        legacy_dir.rename(new_dir)
        return new_dir
    except OSError:
        pass
    try:
        new_dir.mkdir(parents=True, exist_ok=True)
        for source in legacy_dir.rglob("*"):
            if source.is_file():
                target = new_dir / source.relative_to(legacy_dir)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
    except OSError:
        pass
    return new_dir


def app_dir() -> Path:
    """Local application data folder shared with the app's certificate and pairing token.

    The LOCALAPPDATA base (or the home folder when it is unset) still wins; the
    folder inside it is ``VoiceBeam``, migrated from the legacy ``SpeakType``
    folder on first use.
    """
    base = Path(os.environ.get("LOCALAPPDATA", Path.home()))
    return migrate_legacy_app_dir(base / APP_DIR_NAME, base / LEGACY_APP_DIR_NAME)


def _as_int(value: object, default: int) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return default
    return default


def _as_bool(value: object, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    return default


def _preserve_bad_settings(target: Path) -> None:
    """Move an unreadable settings file aside instead of silently discarding it."""
    try:
        if not target.exists():
            return
        backup = target.with_name(target.name + ".bad")
        if backup.exists():
            stamp = datetime.datetime.now().strftime("%Y%m%d%H%M%S%f")
            backup = target.with_name(f"{target.name}.bad-{stamp}")
        os.replace(target, backup)
    except OSError:
        pass


@dataclass
class AppSettings:
    port: int = DEFAULT_PORT
    typing_delay_ms: int = 0
    show_notifications: bool = True
    start_minimized: bool = False
    start_with_windows: bool = True
    theme: str = "dark"

    @classmethod
    def settings_path(cls) -> Path:
        return app_dir() / SETTINGS_FILENAME

    @classmethod
    def load(cls, path: Path | None = None) -> "AppSettings":
        target = path or cls.settings_path()
        try:
            text = target.read_text(encoding="utf-8")
        except FileNotFoundError:
            return cls()
        except (OSError, UnicodeError):
            _preserve_bad_settings(target)
            return cls()
        try:
            raw = json.loads(text)
        except json.JSONDecodeError:
            _preserve_bad_settings(target)
            return cls()
        if not isinstance(raw, dict):
            _preserve_bad_settings(target)
            return cls()
        known = {field.name for field in fields(cls)}
        values = {key: value for key, value in raw.items() if key in known}
        settings = cls(**values)
        return settings.sanitized()

    def sanitized(self) -> "AppSettings":
        port = _as_int(self.port, DEFAULT_PORT)
        if not MIN_PORT <= port <= MAX_PORT:
            port = DEFAULT_PORT
        delay = _as_int(self.typing_delay_ms, 0)
        if not 0 <= delay <= MAX_TYPING_DELAY_MS:
            delay = 0
        theme = self.theme.strip().lower() if isinstance(self.theme, str) else "dark"
        if theme not in THEMES:
            theme = "dark"
        return AppSettings(
            port=port,
            typing_delay_ms=delay,
            show_notifications=_as_bool(self.show_notifications, True),
            start_minimized=_as_bool(self.start_minimized, False),
            start_with_windows=_as_bool(self.start_with_windows, False),
            theme=theme,
        )

    def save(self, path: Path | None = None) -> None:
        target = path or self.settings_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(target.name + ".tmp")
        payload = {field.name: getattr(self, field.name) for field in fields(self)}
        temporary.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        os.replace(temporary, target)
