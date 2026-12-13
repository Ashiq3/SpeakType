from __future__ import annotations

import ctypes
import datetime
import hashlib
import hmac
import http.server
import inspect
import ipaddress
import json
import os
import secrets
import socket
import ssl
import subprocess
import sys
import threading
import time
import winreg
from ctypes import wintypes
from pathlib import Path
from typing import Callable
import qrcode
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from PIL import Image
import textnorm
from settings import AppSettings, app_dir


APP_NAME = "VoiceBeam"
APP_DIR = app_dir()
PORT = 48765
MAX_BODY = 64 * 1024
MAX_TEXT = 12_000
PAIR_TTL_SECONDS = 180
MAX_DELIVERED_IDS = 512
APP_RELEASE_NAME = "speaktype.apk"
PREVIEW_TTL_SECONDS = 6.0
RELEASE_WATCH_SECONDS = 2.0
# Backstop for the (mtime, size) APK caches: a same-size rewrite inside one filesystem
# timestamp tick would otherwise look "unchanged" forever, so entries are re-verified
# by hash once they are this old.
RELEASE_CACHE_TTL_SECONDS = 30.0
MIN_APK_BYTES = 64 * 1024
# The Gradle output, so a fresh build is served without running publish-apk.bat.
BUILD_APK_PATH = (
    Path(__file__).resolve().parent.parent
    / "android-app"
    / "app"
    / "build"
    / "outputs"
    / "apk"
    / "debug"
    / "app-debug.apk"
)
STARTUP_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
STARTUP_ENTRY = "VoiceBeam"
LEGACY_STARTUP_ENTRY = "SpeakType"
FIREWALL_RULE_NAME = "VoiceBeam"
LEGACY_FIREWALL_RULE_NAME = "SpeakType"
FIREWALL_FLAG = "--allow-firewall"
# Status messages (by prefix) that also deserve a tray toast via notify().
NOTIFY_TRIGGERS = (
    "Text was typed",
    "Phone paired",
    "Pairing failed",
    "Text input failed",
    "Text input may have failed",
    "Certificate replaced",
)


def asset_path(name: str) -> Path:
    """Find a bundled asset in both a source checkout and a PyInstaller one-file build."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / "assets" / name
DEVICE_NAME = socket.gethostname()

KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
INPUT_KEYBOARD = 1
UOI_NAME = 2
DESKTOP_READOBJECTS = 0x0001


class DataBlob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
user32 = ctypes.WinDLL("user32", use_last_error=True)
crypt32.CryptProtectData.argtypes = (
    ctypes.POINTER(DataBlob), wintypes.LPCWSTR, ctypes.POINTER(DataBlob),
    wintypes.LPVOID, wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(DataBlob),
)
crypt32.CryptProtectData.restype = wintypes.BOOL
crypt32.CryptUnprotectData.argtypes = (
    ctypes.POINTER(DataBlob), ctypes.POINTER(wintypes.LPWSTR),
    ctypes.POINTER(DataBlob), wintypes.LPVOID, wintypes.LPVOID,
    wintypes.DWORD, ctypes.POINTER(DataBlob),
)
crypt32.CryptUnprotectData.restype = wintypes.BOOL
kernel32.LocalFree.argtypes = (wintypes.HLOCAL,)
kernel32.LocalFree.restype = wintypes.HLOCAL
user32.OpenInputDesktop.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
user32.OpenInputDesktop.restype = wintypes.HANDLE
user32.GetUserObjectInformationW.argtypes = (
    wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID,
    wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
)
user32.GetUserObjectInformationW.restype = wintypes.BOOL
user32.CloseDesktop.argtypes = (wintypes.HANDLE,)
user32.CloseDesktop.restype = wintypes.BOOL
user32.GetForegroundWindow.argtypes = ()
user32.GetForegroundWindow.restype = wintypes.HWND


def _as_blob(data: bytes):
    buffer = ctypes.create_string_buffer(data)
    blob = DataBlob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    return blob, buffer


def protect_for_current_user(data: bytes) -> bytes:
    """Use Windows DPAPI so the saved phone token is readable only by this user."""
    source, keep_alive = _as_blob(data)
    destination = DataBlob()
    if not crypt32.CryptProtectData(
        ctypes.byref(source), None, None, None, None, 0x1, ctypes.byref(destination)
    ):
        raise ctypes.WinError()
    try:
        return ctypes.string_at(destination.pbData, destination.cbData)
    finally:
        kernel32.LocalFree(destination.pbData)


def unprotect_for_current_user(data: bytes) -> bytes:
    source, keep_alive = _as_blob(data)
    destination = DataBlob()
    if not crypt32.CryptUnprotectData(
        ctypes.byref(source), None, None, None, None, 0x1, ctypes.byref(destination)
    ):
        raise ctypes.WinError()
    try:
        return ctypes.string_at(destination.pbData, destination.cbData)
    finally:
        kernel32.LocalFree(destination.pbData)


def save_session_token(token: str, app_dir_path: Path | None = None) -> None:
    directory = app_dir_path or APP_DIR
    directory.mkdir(parents=True, exist_ok=True)
    temporary = directory / "session-token.tmp"
    temporary.write_bytes(protect_for_current_user(token.encode("utf-8")))
    os.replace(temporary, directory / "session-token.dpapi")


def load_session_token(app_dir_path: Path | None = None) -> str | None:
    try:
        return unprotect_for_current_user(
            (app_dir_path or APP_DIR).joinpath("session-token.dpapi").read_bytes()
        ).decode("utf-8")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeError):
        return None


def delete_session_token(app_dir_path: Path | None = None) -> None:
    try:
        (app_dir_path or APP_DIR).joinpath("session-token.dpapi").unlink()
    except FileNotFoundError:
        pass


def ensure_certificate(app_dir_path: Path | None = None) -> tuple[str, str, str]:
    """Create a local self-signed certificate; the Android app pins its fingerprint."""
    directory = app_dir_path or APP_DIR
    key_path = directory / "server-key.pem"
    cert_path = directory / "server-cert.pem"
    directory.mkdir(parents=True, exist_ok=True)
    if key_path.exists() and cert_path.exists():
        try:
            certificate = x509.load_pem_x509_certificate(cert_path.read_bytes())
            loaded_key = serialization.load_pem_private_key(
                key_path.read_bytes(), password=None
            )
            certificate_public = certificate.public_key().public_bytes(
                serialization.Encoding.DER,
                serialization.PublicFormat.SubjectPublicKeyInfo,
            )
            key_public = loaded_key.public_key().public_bytes(
                serialization.Encoding.DER,
                serialization.PublicFormat.SubjectPublicKeyInfo,
            )
            if certificate_public == key_public:
                fingerprint = certificate.fingerprint(hashes.SHA256()).hex()
                return str(key_path), str(cert_path), fingerprint
        except Exception:
            # Corrupt, unreadable, or mismatched pair: regenerate BOTH files below.
            pass

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, APP_NAME)])
    now = datetime.datetime.now(datetime.timezone.utc)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(private_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=3650))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False
        )
        .sign(private_key, hashes.SHA256())
    )
    key_tmp = directory / "server-key.pem.tmp"
    cert_tmp = directory / "server-cert.pem.tmp"
    key_tmp.write_bytes(
        private_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    cert_tmp.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    os.replace(cert_tmp, cert_path)
    os.replace(key_tmp, key_path)
    return (
        str(key_path),
        str(cert_path),
        certificate.fingerprint(hashes.SHA256()).hex(),
    )


_LAN_RANKS = (
    (ipaddress.ip_network("192.168.0.0/16"), 0),
    (ipaddress.ip_network("10.0.0.0/8"), 1),
    (ipaddress.ip_network("172.16.0.0/12"), 2),
)


def _lan_candidate(address: str) -> tuple[int, str] | None:
    """Rank an address the phone can reach; VPN (100.64/10), link-local and loopback are not."""
    try:
        parsed = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return None
    if parsed.version != 4 or parsed.is_loopback or parsed.is_link_local:
        return None
    for network, rank in _LAN_RANKS:
        if parsed in network:
            return rank, str(parsed)
    return None


_LOCAL_IPV4_TTL_SECONDS = 5.0
_local_ipv4_cache_lock = threading.Lock()
_local_ipv4_cached_value: str | None = None
_local_ipv4_cached_at = 0.0


def local_ipv4_address() -> str:
    """Cached wrapper: discovery touches sockets and is called on every GUI tick."""
    global _local_ipv4_cached_value, _local_ipv4_cached_at
    now = time.monotonic()
    with _local_ipv4_cache_lock:
        if (
            _local_ipv4_cached_value is not None
            and now - _local_ipv4_cached_at < _LOCAL_IPV4_TTL_SECONDS
        ):
            return _local_ipv4_cached_value
    value = _discover_local_ipv4_address()
    with _local_ipv4_cache_lock:
        _local_ipv4_cached_value = value
        _local_ipv4_cached_at = time.monotonic()
    return value


def _discover_local_ipv4_address() -> str:
    """Discover the LAN address the phone can reach.

    While a VPN is connected the default route points at its adapter and yields a
    shared 100.64.0.0/10 address, which the phone refuses; fall back to the host's
    registered private IPv4 addresses, preferring ordinary home LAN ranges.
    """
    candidates: list[str] = []
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("192.0.2.1", 9))
        candidates.append(sock.getsockname()[0])
    except OSError:
        pass
    finally:
        sock.close()
    try:
        candidates.extend(socket.gethostbyname_ex(socket.gethostname())[2])
    except OSError:
        pass
    ranked = [entry for entry in (_lan_candidate(value) for value in candidates) if entry]
    if not ranked:
        return "127.0.0.1"
    return min(ranked, key=lambda entry: entry[0])[1]


def client_is_private(address: str) -> bool:
    try:
        parsed = ipaddress.ip_address(address.split("%", 1)[0])
        return parsed.is_private or parsed.is_loopback or parsed.is_link_local
    except ValueError:
        return False


def apk_looks_complete(path: Path) -> bool:
    """A real APK is a ZIP with a central directory at the end; a half-written build is not."""
    try:
        size = path.stat().st_size
        if size < MIN_APK_BYTES:
            return False
        with path.open("rb") as handle:
            if handle.read(4) != b"PK\x03\x04":
                return False
            handle.seek(max(0, size - 66560))
            return b"PK\x05\x06" in handle.read()
    except OSError:
        return False


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def newest_apk(paths) -> Path | None:
    """The freshest complete APK wins, so a Gradle build needs no publish step."""
    newest: tuple[Path, int] | None = None
    for path in paths:
        if not apk_looks_complete(path):
            continue
        try:
            mtime = path.stat().st_mtime_ns
        except OSError:
            continue
        if newest is None or mtime > newest[1]:
            newest = (path, mtime)
    return newest[0] if newest else None


def frozen_exe_apk_paths() -> list[Path]:
    """APKs placed beside the frozen exe (dist/VoiceBeam.exe), when running frozen."""
    if not getattr(sys, "frozen", False):
        return []
    try:
        exe_dir = Path(sys.executable).resolve().parent
    except Exception:
        return []
    return [exe_dir / "app-debug.apk", exe_dir / "app-release.apk"]


def on_interactive_desktop() -> bool:
    """Reject lock/UAC secure desktops before inserting any characters."""
    desktop = user32.OpenInputDesktop(0, False, DESKTOP_READOBJECTS)
    if not desktop:
        return False
    try:
        buffer = ctypes.create_unicode_buffer(128)
        needed = wintypes.DWORD()
        ok = user32.GetUserObjectInformationW(
            desktop, UOI_NAME, buffer, ctypes.sizeof(buffer), ctypes.byref(needed)
        )
        return bool(ok and buffer.value.casefold() == "default")
    finally:
        user32.CloseDesktop(desktop)


ULONG_PTR = wintypes.WPARAM


class KeyboardInput(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class InputUnion(ctypes.Union):
    _fields_ = [
        ("ki", KeyboardInput),
        # INPUT's union is sized by MOUSEINPUT on Windows, larger than KEYBDINPUT.
        ("padding", ctypes.c_byte * (32 if ctypes.sizeof(ctypes.c_void_p) == 8 else 24)),
    ]


class InputEvent(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("union", InputUnion)]


def _events_for_text(text: str) -> list[InputEvent]:
    units = text.encode("utf-16-le", errors="strict")
    events: list[InputEvent] = []
    for offset in range(0, len(units), 2):
        unit = int.from_bytes(units[offset : offset + 2], "little")
        down = InputEvent()
        down.type = INPUT_KEYBOARD
        down.union.ki = KeyboardInput(0, unit, KEYEVENTF_UNICODE, 0, 0)
        up = InputEvent()
        up.type = INPUT_KEYBOARD
        up.union.ki = KeyboardInput(
            0, unit, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0, 0
        )
        events.extend((down, up))
    return events


def _send_input(events: list[InputEvent]) -> int:
    if not events:
        return 0
    array_type = InputEvent * len(events)
    array = array_type(*events)
    send_input = ctypes.windll.user32.SendInput
    send_input.argtypes = (wintypes.UINT, ctypes.POINTER(InputEvent), ctypes.c_int)
    send_input.restype = wintypes.UINT
    return int(send_input(len(events), array, ctypes.sizeof(InputEvent)))


class ForegroundChangedDuringTyping(Exception):
    """The focused window changed mid-typing; ``inserted_events`` were already sent."""

    def __init__(self, inserted_events: int = 0) -> None:
        super().__init__("Foreground window changed during typing")
        self.inserted_events = inserted_events


def _foreground_window() -> int:
    try:
        return int(ctypes.windll.user32.GetForegroundWindow() or 0)
    except Exception:
        return 0


def _invoke_typer(text: str, delay_ms: float, foreground_hwnd: int) -> int:
    """Call the (possibly test-stubbed) typer, passing the foreground only if it accepts it."""
    typer = type_unicode_text
    try:
        parameters = inspect.signature(typer).parameters
    except (TypeError, ValueError):
        parameters = {}
    accepts_foreground = "foreground_hwnd" in parameters or any(
        parameter.kind is inspect.Parameter.VAR_KEYWORD
        for parameter in parameters.values()
    )
    if accepts_foreground:
        return typer(text, delay_ms, foreground_hwnd=foreground_hwnd)
    return typer(text, delay_ms)


def type_unicode_text(
    text: str, delay_ms: float = 0.0, foreground_hwnd: int | None = None
) -> int:
    """Type Unicode into the currently focused Windows control without the clipboard.

    With a delay each character is sent separately and the foreground window is
    rechecked before every character; a change aborts via
    :class:`ForegroundChangedDuringTyping` instead of typing into the wrong window.
    The zero-delay path stays a single batch.
    """
    if delay_ms <= 0:
        return _send_input(_events_for_text(text))
    sent = 0
    pause = delay_ms / 1000.0
    for character in text:
        if foreground_hwnd is not None and _foreground_window() != foreground_hwnd:
            raise ForegroundChangedDuringTyping(sent)
        sent += _send_input(_events_for_text(character))
        time.sleep(pause)
    return sent


def firewall_program() -> str:
    """The executable Windows Firewall has to allow: the process that owns the socket."""
    return str(Path(sys.executable).resolve())


def _netsh(args: list[str]) -> str:
    completed = subprocess.run(
        ["netsh", "advfirewall", "firewall", *args],
        capture_output=True,
        timeout=25,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    raw = (completed.stdout or b"") + (completed.stderr or b"")
    # netsh writes in the OEM code page, so decode with mbcs and never fail on a stray byte.
    return raw.decode("mbcs", errors="replace") if raw else ""


def _comparable_path(value: str) -> str:
    """Lower-case and unify separators so a path compares equal however it was written."""
    return value.replace("/", "\\").lower()


def _firewall_port(port: int | None = None) -> int:
    if port is not None:
        try:
            return int(port)
        except (TypeError, ValueError):
            return PORT
    try:
        return int(AppSettings.load().port)
    except Exception:
        return PORT


def _firewall_output_is_scoped(text: str, target: str, port: int) -> bool:
    """True when verbose netsh output shows this program scoped to port + local subnet."""
    compact = _comparable_path(text).replace(" ", "").replace("\t", "")
    return (
        target in compact
        and f"localport:{port}" in compact
        and "localsubnet" in compact
    )


def _firewall_scan_is_scoped(text: str, target: str, port: int) -> bool:
    """Scoped check over netsh output that may list many rules, block by block.

    Each rule is a block headed by ``Rule Name:``. Checking per block stops one
    rule's program path combining with another rule's port/subnet, and a block
    still carrying the legacy ``SpeakType`` rule name never counts on its own:
    the new scoped ``VoiceBeam`` rule must be created (which deletes the legacy
    one) before presence is reported. Output without rule-name headers (older
    netsh, test fixtures) falls back to the whole-text check.
    """
    blocks: list[list[str]] = []
    current: list[str] | None = None
    for line in text.splitlines():
        if line.strip().lower().startswith("rule name:"):
            if current is not None:
                blocks.append(current)
            current = [line]
        elif current is not None:
            current.append(line)
    if current is not None:
        blocks.append(current)
    if not blocks:
        return _firewall_output_is_scoped(text, target, port)
    for block in blocks:
        rule_name = block[0].split(":", 1)[1].strip() if ":" in block[0] else ""
        if rule_name.casefold() == LEGACY_FIREWALL_RULE_NAME.casefold():
            continue
        if _firewall_output_is_scoped("\n".join(block), target, port):
            return True
    return False


def firewall_rule_present(program: str | None = None, port: int | None = None) -> bool:
    """True when the scoped inbound rule for this executable already exists.

    The rule name alone is not enough: a rule created by the Windows prompt carries a
    different name, so the fallback scan looks for the program path in every inbound
    rule. A legacy broad rule (program only, any port/remote) does not count, and
    neither does a rule still carrying the legacy ``SpeakType`` name, so the scoped
    ``VoiceBeam`` replacement gets created. Only the new rule name is queried by name.
    """
    target = _comparable_path(program or firewall_program())
    resolved_port = _firewall_port(port)
    try:
        fast = _netsh(["show", "rule", f"name={FIREWALL_RULE_NAME}", "verbose"])
        if _firewall_scan_is_scoped(fast, target, resolved_port):
            return True
        full = _netsh(["show", "rule", "name=all", "dir=in", "verbose"])
        return _firewall_scan_is_scoped(full, target, resolved_port)
    except (OSError, subprocess.SubprocessError):
        # If the firewall cannot be inspected, stay quiet rather than nagging the user.
        return True


def add_firewall_rule(program: str | None = None, port: int | None = None) -> bool:
    """Create the scoped inbound allow rule. Only succeeds in an elevated process.

    Scoped to the configured TCP port and the local subnet on every profile; the
    legacy ``SpeakType``-named rule and any same-named stale rule are deleted first
    so neither broad predecessor can linger.
    """
    target = program or firewall_program()
    resolved_port = _firewall_port(port)
    try:
        # Delete the legacy-named rule first (pre-rebrand migration), then any
        # same-named rule left behind by an older install path.
        _netsh(["delete", "rule", f"name={LEGACY_FIREWALL_RULE_NAME}"])
        _netsh(["delete", "rule", f"name={FIREWALL_RULE_NAME}"])
        completed = subprocess.run(
            [
                "netsh", "advfirewall", "firewall", "add", "rule",
                f"name={FIREWALL_RULE_NAME}",
                "dir=in",
                "action=allow",
                f"program={target}",
                "enable=yes",
                "profile=any",
                "protocol=TCP",
                f"localport={resolved_port}",
                "remoteip=localsubnet",
            ],
            capture_output=True,
            timeout=25,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return completed.returncode == 0


def request_firewall_rule() -> bool:
    """Ask Windows for elevation and add the rule; False when the user declines."""
    if getattr(sys, "frozen", False):
        executable = sys.executable
        params = FIREWALL_FLAG
    else:
        executable = sys.executable
        params = f'"{Path(__file__).resolve()}" {FIREWALL_FLAG}'
    try:
        shell32 = ctypes.windll.shell32
        shell32.ShellExecuteW.restype = wintypes.HINSTANCE
        result = shell32.ShellExecuteW(None, "runas", executable, params, None, 1)
    except Exception:
        return False
    return int(result or 0) > 32  # ShellExecute returns >32 on success, an error code otherwise


def _read_startup_value(key, name: str):
    try:
        return winreg.QueryValueEx(key, name)
    except FileNotFoundError:
        return None


def _migrate_legacy_autostart(key) -> None:
    """Carry a legacy ``SpeakType`` Run value over to ``VoiceBeam``, preserving its data."""
    legacy = _read_startup_value(key, LEGACY_STARTUP_ENTRY)
    if legacy is None:
        return
    if _read_startup_value(key, STARTUP_ENTRY) is None:
        winreg.SetValueEx(key, STARTUP_ENTRY, 0, legacy[1], legacy[0])
    try:
        winreg.DeleteValue(key, LEGACY_STARTUP_ENTRY)
    except FileNotFoundError:
        pass


def autostart_enabled() -> bool:
    access = winreg.KEY_SET_VALUE | winreg.KEY_QUERY_VALUE
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, STARTUP_RUN_KEY, 0, access) as key:
        try:
            _migrate_legacy_autostart(key)
        except OSError:
            pass  # best effort: the legacy value below still counts as enabled
        if _read_startup_value(key, STARTUP_ENTRY) is not None:
            return True
        return _read_startup_value(key, LEGACY_STARTUP_ENTRY) is not None


def set_autostart(enabled: bool) -> None:
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, STARTUP_RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            if getattr(sys, "frozen", False):
                command = f'"{sys.executable}"'
            else:
                command = f'"{sys.executable}" "{__file__}"'
            winreg.SetValueEx(key, STARTUP_ENTRY, 0, winreg.REG_SZ, command)
        else:
            try:
                winreg.DeleteValue(key, STARTUP_ENTRY)
            except FileNotFoundError:
                pass
        # Setting autostart under the new name supersedes the legacy value either way.
        try:
            winreg.DeleteValue(key, LEGACY_STARTUP_ENTRY)
        except FileNotFoundError:
            pass


class AppState:
    def __init__(self, app_dir_path: Path | None = None) -> None:
        self.lock = threading.RLock()
        # Serializes the actual keyboard insertion so two dictations never interleave.
        self.typing_lock = threading.Lock()
        self.app_dir = app_dir_path or APP_DIR
        self.settings: AppSettings | None = None
        self.session_token = load_session_token(self.app_dir)
        self.bootstrap_code: str | None = None
        self.bootstrap_expires = 0.0
        self.fingerprint = ""
        self.delivered_ids = self._load_delivered_ids()
        self.status_callback = None
        self.preview_callback: Callable[[], None] | None = None
        self.preview_text = ""
        self.preview_updated = 0.0
        self._release_source: tuple[tuple[str, int, int], float] | None = None
        self._release_cache: tuple[tuple[int, int], dict, float] | None = None
        self.events: list[str] = []
        self._last_probe: tuple[str, float] = ("", 0.0)

    def note_probe(self, address: str) -> None:
        """Record that a device reached this PC; proves the phone's path through the network."""
        now = time.monotonic()
        with self.lock:
            if address == self._last_probe[0] and now - self._last_probe[1] < 60:
                return
            self._last_probe = (address, now)
        self.status(f"{address} can reach this PC")

    @property
    def delivered_path(self) -> Path:
        return self.app_dir / "delivered-ids.json"

    @property
    def app_release_path(self) -> Path:
        """APK the phone can install; publish-apk.bat copies a new build here."""
        return self.app_dir / APP_RELEASE_NAME

    def app_release(self) -> dict | None:
        """Metadata for the served APK, hashed only when (mtime_ns, size) changes."""
        path = self.app_release_path
        try:
            stat = path.stat()
        except OSError:
            self._release_cache = None
            return None
        cache_key = (stat.st_mtime_ns, stat.st_size)
        if (
            self._release_cache is not None
            and self._release_cache[0] == cache_key
            and time.monotonic() - self._release_cache[2] < RELEASE_CACHE_TTL_SECONDS
        ):
            return dict(self._release_cache[1])
        try:
            data = path.read_bytes()
        except OSError:
            return None
        result = {
            "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "modified": int(stat.st_mtime),
        }
        self._release_cache = (cache_key, result, time.monotonic())
        return dict(result)

    def release_sources(self) -> list[Path]:
        """Where a build may appear: served copy, Gradle output, and beside the frozen exe."""
        return [self.app_release_path, BUILD_APK_PATH, *frozen_exe_apk_paths()]

    def sync_app_release(self, sources=None) -> dict | None:
        """Copy the newest complete build into the served path; None when nothing changed."""
        newest = newest_apk(self.release_sources() if sources is None else sources)
        if newest is None:
            return None
        try:
            stat = newest.stat()
        except OSError:
            return None
        signature = (str(newest), stat.st_mtime_ns, stat.st_size)
        if (
            self._release_source is not None
            and self._release_source[0] == signature
            and time.monotonic() - self._release_source[1] < RELEASE_CACHE_TTL_SECONDS
        ):
            return None

        target = self.app_release_path
        try:
            unchanged = target.exists() and (
                target.samefile(newest)
                or (
                    target.stat().st_size == stat.st_size
                    and sha256_file(target) == sha256_file(newest)
                )
            )
        except OSError:
            unchanged = False
        if unchanged:
            self._release_source = (signature, time.monotonic())
            return None

        try:
            data = newest.read_bytes()
            self.app_dir.mkdir(parents=True, exist_ok=True)
            temporary = target.with_name(APP_RELEASE_NAME + ".tmp")
            temporary.write_bytes(data)
            os.replace(temporary, target)
        except OSError:
            return None
        self._release_source = (signature, time.monotonic())
        return {
            "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "name": newest.name,
        }

    def _load_delivered_ids(self) -> dict[str, str]:
        try:
            values = json.loads(self.delivered_path.read_text(encoding="utf-8"))
            if isinstance(values, dict):
                return {str(key): str(value) for key, value in list(values.items())[-MAX_DELIVERED_IDS:]}
            if isinstance(values, list):
                return {str(item): "done" for item in values[-MAX_DELIVERED_IDS:]}
        except (OSError, UnicodeError, json.JSONDecodeError):
            pass
        return {}

    def _save_delivery_states(self) -> None:
        self.delivered_ids = dict(list(self.delivered_ids.items())[-MAX_DELIVERED_IDS:])
        self.app_dir.mkdir(parents=True, exist_ok=True)
        temporary = self.app_dir / "delivered-ids.tmp"
        temporary.write_text(json.dumps(self.delivered_ids), encoding="utf-8")
        os.replace(temporary, self.delivered_path)

    def reserve_delivery(self, message_id: str) -> None:
        self.delivered_ids[message_id] = "sending"
        try:
            self._save_delivery_states()
        except OSError:
            # Nothing was typed yet, so roll the reservation back and let the caller reply 500.
            self.delivered_ids.pop(message_id, None)
            raise

    def finish_delivery(self, message_id: str, status: str) -> None:
        # Terminal state is set in memory first: a disk failure after typing must
        # neither lose the reply nor allow a duplicate retype in this session.
        self.delivered_ids[message_id] = status
        try:
            self._save_delivery_states()
        except OSError:
            self.status("Delivery state could not be saved to disk (kept for this session only)")

    def forget_delivery(self, message_id: str) -> None:
        self.delivered_ids.pop(message_id, None)
        try:
            self._save_delivery_states()
        except OSError:
            self.status("Delivery state could not be saved to disk (kept for this session only)")

    def set_preview(self, text: str) -> None:
        """Hold the in-progress transcript for the dashboard; nothing is typed for it."""
        with self.lock:
            self.preview_text = text
            self.preview_updated = time.monotonic()
        callback = self.preview_callback
        if callback:
            try:
                callback()
            except Exception:  # pragma: no cover - a broken GUI must not break delivery
                pass

    def clear_preview(self) -> None:
        self.set_preview("")

    def preview_snapshot(self) -> tuple[str, float]:
        with self.lock:
            text = self.preview_text
            updated = self.preview_updated
        age = time.monotonic() - updated if updated else float("inf")
        return text, age

    def status(self, message: str) -> None:
        self.events.append(f"{time.strftime('%H:%M:%S')}  {message}")
        if len(self.events) > 200:
            del self.events[: len(self.events) - 200]
        callback = self.status_callback
        if callback:
            try:
                callback(message)
            except Exception:  # pragma: no cover - a broken GUI must not break delivery
                pass


class VoiceRequestHandler(http.server.BaseHTTPRequestHandler):
    server_version = "VoiceBeam/1.0"

    @property
    def state(self) -> AppState:
        return self.server.state  # type: ignore[attr-defined]

    def log_message(self, fmt: str, *args) -> None:
        # Transcripts, tokens, and addresses are deliberately not written to logs.
        return

    def _reply(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _reply_bytes(self, status: int, content_type: str, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _authorised(self) -> bool:
        token = self.headers.get("Authorization", "")
        if not token.startswith("Bearer "):
            return False
        with self.state.lock:
            expected = self.state.session_token
        return bool(expected) and hmac.compare_digest(token[7:], expected)

    def _read_json(self) -> dict:
        raw_length = self.headers.get("Content-Length", "")
        if not raw_length.isdecimal() or int(raw_length) > MAX_BODY:
            raise ValueError("Request is too large")
        raw = self.rfile.read(int(raw_length))
        value = json.loads(raw.decode("utf-8"))
        if not isinstance(value, dict):
            raise ValueError("Expected a JSON object")
        return value

    def do_GET(self) -> None:
        if not client_is_private(self.client_address[0]):
            self._reply(403, {"ok": False, "error": "local_network_only"})
            return
        if self.path == "/v1/health":
            self.state.note_probe(self.client_address[0])
            with self.state.lock:
                paired = bool(self.state.session_token)
            typing_delay_ms = (
                int(getattr(self.state.settings, "typing_delay_ms", 0) or 0)
                if self.state.settings
                else 0
            )
            self._reply(
                200,
                {
                    "ok": True,
                    "paired": paired,
                    "hostname": DEVICE_NAME,
                    "typing_delay_ms": typing_delay_ms,
                },
            )
            return
        if self.path == "/v1/app-release":
            if not self._authorised():
                self._reply(401, {"ok": False, "error": "not_paired"})
                return
            release = self.state.app_release()
            if release is None:
                self._reply(404, {"ok": False, "error": "no_app_release"})
                return
            self._reply(200, {"ok": True, **release})
            return
        if self.path == "/v1/app.apk":
            if not self._authorised():
                self._reply(401, {"ok": False, "error": "not_paired"})
                return
            try:
                data = self.state.app_release_path.read_bytes()
            except OSError:
                self._reply(404, {"ok": False, "error": "no_app_release"})
                return
            self._reply_bytes(200, "application/vnd.android.package-archive", data)
            return
        self._reply(404, {"ok": False, "error": "not_found"})

    def do_POST(self) -> None:
        remote = self.client_address[0]
        if not client_is_private(remote):
            self._reply(403, {"ok": False, "error": "local_network_only"})
            return
        try:
            payload = self._read_json()
        except (ValueError, UnicodeError, json.JSONDecodeError):
            self._reply(400, {"ok": False, "error": "invalid_request"})
            return

        if self.path == "/v1/pair":
            self._pair(payload)
        elif self.path == "/v1/send":
            self._send_text(payload)
        elif self.path == "/v1/preview":
            self._preview(payload)
        else:
            self._reply(404, {"ok": False, "error": "not_found"})

    def _preview(self, payload: dict) -> None:
        """Live preview of speech in progress: dashboard only, never keyboard input."""
        if not self._authorised():
            self._reply(401, {"ok": False, "error": "not_paired"})
            return
        text = payload.get("text")
        output = payload.get("output", "native")
        if (
            not isinstance(text, str)
            or len(text) > MAX_TEXT
            or output not in ("native", "roman", "english")
        ):
            self._reply(400, {"ok": False, "error": "invalid_text"})
            return
        self.state.set_preview(textnorm.transform(text.strip(), output))
        self._reply(200, {"ok": True})

    def _pair(self, payload: dict) -> None:
        code = payload.get("code")
        token: str | None = None
        save_failed = False
        with self.state.lock:
            valid = (
                isinstance(code, str)
                and self.state.bootstrap_code is not None
                and time.monotonic() < self.state.bootstrap_expires
                and hmac.compare_digest(code, self.state.bootstrap_code)
            )
            if valid:
                token = secrets.token_urlsafe(32)
                try:
                    # Persist BEFORE consuming the code or assigning the token, so the
                    # phone is never told it paired when this PC did not keep the token.
                    save_session_token(token, self.state.app_dir)
                except OSError:
                    save_failed = True
                else:
                    self.state.bootstrap_code = None
                    self.state.bootstrap_expires = 0.0
                    self.state.session_token = token
        if save_failed:
            self.state.status(
                "Pairing could not be saved on this PC — scan the same QR code again."
            )
            self._reply(500, {"ok": False, "error": "pair_save_failed"})
            return
        if not valid:
            self.state.status(
                f"Pairing failed from {self.client_address[0]} — the QR code expired "
                "or was already used. Press “New QR code” and scan again."
            )
            self._reply(401, {"ok": False, "error": "pair_code_expired"})
            return
        self.state.status("Phone paired successfully")
        self._reply(200, {"ok": True, "session_token": token, "hostname": DEVICE_NAME})

    def _send_text(self, payload: dict) -> None:
        # Authenticate FIRST, before any payload validation.
        if not self._authorised():
            self._reply(401, {"ok": False, "error": "not_paired"})
            return
        raw_message_id = payload.get("id")
        text = payload.get("text")
        output = payload.get("output", "native")
        if (
            not isinstance(raw_message_id, str)
            or not raw_message_id.strip()
            or len(raw_message_id) > 80
            or not isinstance(text, str)
            or not text.strip()
            or len(text) > MAX_TEXT
            or output not in ("native", "roman", "english")
        ):
            self._reply(400, {"ok": False, "error": "invalid_text"})
            return
        message_id = raw_message_id.strip()
        text = textnorm.transform(text, output)

        with self.state.lock:
            previous = self.state.delivered_ids.get(message_id)
            if previous == "done":
                self._reply(200, {"ok": True, "duplicate": True})
                return
            if previous in {"sending", "uncertain"}:
                self._reply(409, {"ok": False, "uncertain": True, "error": "delivery_uncertain"})
                return
            if not on_interactive_desktop():
                self._reply(409, {"ok": False, "error": "secure_desktop"})
                return
            if not _foreground_window():
                self._reply(409, {"ok": False, "error": "no_foreground_window"})
                return

            safe_text = text.replace("\r", " ").replace("\n", " ").replace("\t", " ")
            safe_text = "".join(
                ch for ch in safe_text
                if (ch >= " " or ch == "\u00a0") and not 0xD800 <= ord(ch) <= 0xDFFF
            )
            if not safe_text:
                self._reply(400, {"ok": False, "error": "empty_text"})
                return
            # Consecutive dictations must not stick together in the target field.
            if not safe_text.endswith((" ", " ")):
                safe_text += " "
            try:
                self.state.reserve_delivery(message_id)
            except OSError:
                self._reply(500, {"ok": False, "error": "delivery_state_unavailable"})
                return

        # Typing runs outside state.lock so a slow delay never freezes the GUI, but
        # under typing_lock so two dictations can never interleave character by character.
        expected_events = len(safe_text.encode("utf-16-le"))
        delay_ms = getattr(self.state.settings, "typing_delay_ms", 0) if self.state.settings else 0
        inserted = 0
        foreground_changed = False
        input_failed = False
        no_foreground = False
        with self.state.typing_lock:
            foreground_hwnd = _foreground_window()
            if not foreground_hwnd:
                no_foreground = True
            else:
                try:
                    inserted = _invoke_typer(safe_text, delay_ms, foreground_hwnd)
                except ForegroundChangedDuringTyping as exc:
                    inserted = exc.inserted_events
                    foreground_changed = True
                except Exception:
                    input_failed = True

        if no_foreground:
            with self.state.lock:
                self.state.forget_delivery(message_id)
            self._reply(409, {"ok": False, "error": "no_foreground_window"})
            return
        if input_failed:
            with self.state.lock:
                self.state.forget_delivery(message_id)
            self._reply(500, {"ok": False, "error": "input_failed"})
            return

        if inserted == 0:
            with self.state.lock:
                self.state.forget_delivery(message_id)
            self._reply(500, {"ok": False, "error": "input_failed"})
            self.state.status("Text input failed — nothing was typed")
            return
        uncertain = foreground_changed or inserted != expected_events
        with self.state.lock:
            if uncertain:
                self.state.finish_delivery(message_id, "uncertain")
            else:
                self.state.finish_delivery(message_id, "done")

        if uncertain:
            self._reply(409, {"ok": False, "uncertain": True, "error": "input_failed"})
            self.state.status("Text input may have failed or may be incomplete")
            return
        self.state.clear_preview()
        self.state.status("Text was typed on the PC")
        self._reply(200, {"ok": True, "duplicate": False})


class VoiceHTTPServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, handler, state: AppState):
        self.state = state
        super().__init__(address, handler)


class SpeakTypeService:
    """Owns the TLS server, pairing state, and certificate lifecycle for the GUI."""

    def __init__(
        self,
        settings: AppSettings,
        app_dir_path: Path | None = None,
        release_sources: tuple[Path, ...] | None = None,
    ) -> None:
        self.settings = settings
        self.app_dir = app_dir_path or APP_DIR
        # None keeps the defaults; an empty tuple disables build detection (used by tests).
        self.release_sources = release_sources
        self._release_stop = threading.Event()
        self._release_thread: threading.Thread | None = None
        self.state = AppState(self.app_dir)
        self.state.settings = settings
        self.server: VoiceHTTPServer | None = None
        self.server_thread: threading.Thread | None = None
        self.on_event: Callable[[str], None] | None = None
        self.notifier: Callable[[str], None] | None = None
        # Route every status line to on_event (GUI refresh) and, for selected
        # events, to the tray notifier. Both are re-read dynamically and guarded.
        self.state.status_callback = self._handle_state_status

    def _handle_state_status(self, message: str) -> None:
        on_event = self.on_event
        if on_event:
            try:
                on_event(message)
            except Exception:  # pragma: no cover - a broken GUI must not break delivery
                pass
        if message.startswith(NOTIFY_TRIGGERS):
            self.notify(message)

    @property
    def is_running(self) -> bool:
        return self.server is not None

    def fingerprint(self) -> str:
        return self.state.fingerprint

    def paired(self) -> bool:
        return bool(self.state.session_token)

    def start(self) -> None:
        """Bind the TLS server on the configured port; raises OSError if taken."""
        if self.server is not None:
            return
        key_path, cert_path, fingerprint = ensure_certificate(self.app_dir)
        self.state.fingerprint = fingerprint
        server = VoiceHTTPServer(("0.0.0.0", self.settings.port), VoiceRequestHandler, self.state)
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.minimum_version = ssl.TLSVersion.TLSv1_2
        tls.load_cert_chain(certfile=cert_path, keyfile=key_path)
        server.socket = tls.wrap_socket(server.socket, server_side=True)
        self.server = server
        self.server_thread = threading.Thread(target=server.serve_forever, daemon=True)
        self.server_thread.start()
        self._start_release_watch()
        self.state.status(f"Listening on {local_ipv4_address()}:{self.settings.port}")

    def _start_release_watch(self) -> None:
        if self.release_sources is not None and not self.release_sources:
            return
        self.publish_newest_build()
        if self._release_thread is not None and self._release_thread.is_alive():
            return
        self._release_stop.clear()
        self._release_thread = threading.Thread(target=self._watch_releases, daemon=True)
        self._release_thread.start()

    def _watch_releases(self) -> None:
        while not self._release_stop.wait(RELEASE_WATCH_SECONDS):
            try:
                self.publish_newest_build()
            except Exception:  # pragma: no cover - a bad build must not kill the watcher
                continue

    def publish_newest_build(self) -> bool:
        """Serve the newest APK on disk, so a fresh Gradle build reaches the phone by itself."""
        changed = self.state.sync_app_release(self.release_sources)
        if not changed:
            return False
        self.state.status(
            f"New Android build ready ({changed['size'] // 1024} KB) "
            "— tap Check for app update on the phone"
        )
        return True

    def stop(self) -> None:
        self._release_stop.set()
        watcher = self._release_thread
        self._release_thread = None
        if watcher is not None:
            watcher.join(timeout=2.0)
        server = self.server
        self.server = None
        thread = self.server_thread
        self.server_thread = None
        if server is None:
            return
        try:
            server.shutdown()
            server.server_close()
        except OSError:
            pass
        if thread is not None:
            thread.join(timeout=2.0)
        self.state.status("Stopped")

    def new_pairing(self) -> dict:
        """Issue a fresh one-time pairing code and return the QR payload for it."""
        with self.state.lock:
            code = secrets.token_urlsafe(24)
            self.state.bootstrap_code = code
            self.state.bootstrap_expires = time.monotonic() + PAIR_TTL_SECONDS
        return {
            "app": "voicebeam",
            "host": local_ipv4_address(),
            "port": self.settings.port,
            "code": code,
            "fingerprint": self.state.fingerprint,
        }

    def qr_image(self, payload: dict, size: int = 280) -> Image.Image:
        qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=6, border=3)
        qr.add_data(json.dumps(payload, separators=(",", ":")))
        qr.make(fit=True)
        image = qr.make_image(fill_color="black", back_color="white").convert("RGB")
        return image.resize((size, size), Image.Resampling.NEAREST)

    def unpair(self) -> None:
        try:
            delete_session_token(self.app_dir)
        except OSError:
            # The DPAPI file would resurrect the pairing on restart, so do not clear
            # the in-memory token or claim a clean unpair; the user can retry.
            self.state.status(
                "Phone unpairing failed — the saved pairing token could not be removed; "
                "the phone is still paired on this PC"
            )
            return
        save_failed = False
        with self.state.lock:
            self.state.session_token = None
            self.state.delivered_ids = {}
            try:
                self.state._save_delivery_states()
            except OSError:
                save_failed = True
        if save_failed:
            self.state.status("Phone unpaired, but the delivery ledger could not be saved")
        else:
            self.state.status("Phone unpaired")

    def regenerate_certificate(self) -> str:
        """Replace the certificate (invalidating any paired phone) and return its fingerprint.

        When the TLS server is running it is stopped first and restarted afterwards,
        so the new certificate is actually served without an app restart.
        """
        was_running = self.server is not None
        if was_running:
            self.stop()
        for name in ("server-key.pem", "server-cert.pem"):
            try:
                (self.app_dir / name).unlink()
            except FileNotFoundError:
                pass
        self.unpair()
        _, _, fingerprint = ensure_certificate(self.app_dir)
        with self.state.lock:
            self.state.fingerprint = fingerprint
        self.state.status("Certificate replaced; pair the phone again")
        if was_running:
            self.start()
        return fingerprint

    def open_data_folder(self) -> None:
        self.app_dir.mkdir(parents=True, exist_ok=True)
        os.startfile(self.app_dir)  # noqa: S601 - fixed, locally generated path

    def notify(self, message: str) -> None:
        if not self.settings.show_notifications:
            return
        notifier = self.notifier
        if notifier:
            try:
                notifier(message)
            except Exception:  # pragma: no cover - a broken tray must not break delivery
                pass


_SINGLE_INSTANCE_MUTEX = "Local\\VoiceBeam.SingleInstance"
_single_instance_handle = None


def claim_single_instance() -> bool:
    """False when another VoiceBeam already owns the session mutex.

    Autostart and a manual run.bat would otherwise race for the port and show an
    error dialog that looks like a failure.
    """
    global _single_instance_handle
    try:
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateMutexW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        _single_instance_handle = kernel32.CreateMutexW(None, False, _SINGLE_INSTANCE_MUTEX)
        if not _single_instance_handle:
            return True
        return kernel32.GetLastError() != 183  # ERROR_ALREADY_EXISTS
    except Exception:  # pragma: no cover - never block startup on the guard
        return True


def main() -> None:
    if os.name != "nt":
        raise SystemExit("VoiceBeam is designed for Windows 10/11.")
    if FIREWALL_FLAG in sys.argv:
        # Elevated helper launched by request_firewall_rule(): add the rule and leave.
        raise SystemExit(0 if add_firewall_rule() else 1)
    if not claim_single_instance():
        from tkinter import messagebox

        messagebox.showinfo(
            APP_NAME, "VoiceBeam is already running. Open it from the tray icon."
        )
        return
    from gui.app import run_gui

    run_gui()


if __name__ == "__main__":
    main()

