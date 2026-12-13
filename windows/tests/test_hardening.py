from __future__ import annotations

import http.client
import json
import ssl
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import speaktype as helper
from settings import AppSettings


def _tls_connection(port: int) -> http.client.HTTPSConnection:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    return http.client.HTTPSConnection("127.0.0.1", port, context=context, timeout=5)


class _ServiceHarness:
    """Minimal copy of the test_service.py harness for the new hardening tests."""

    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.original_type = helper.type_unicode_text
        self.original_desktop_check = helper.on_interactive_desktop
        self.original_foreground = helper.ctypes.windll.user32.GetForegroundWindow
        self.typed: list[tuple[str, float]] = []
        helper.type_unicode_text = lambda text, delay_ms=0.0: self._fake_type(text, delay_ms)
        helper.on_interactive_desktop = lambda: True
        try:
            helper.ctypes.windll.user32.GetForegroundWindow = lambda: 1
        except Exception:  # pragma: no cover - depends on the host
            self.skipTest("cannot stub GetForegroundWindow on this machine")

    def tearDown(self) -> None:
        helper.type_unicode_text = self.original_type
        helper.on_interactive_desktop = self.original_desktop_check
        helper.ctypes.windll.user32.GetForegroundWindow = self.original_foreground
        self._temporary.cleanup()

    def _fake_type(self, text: str, delay_ms: float = 0.0) -> int:
        self.typed.append((text, delay_ms))
        return len(text.encode("utf-16-le"))

    def _make_service(self, **overrides) -> helper.SpeakTypeService:
        service = helper.SpeakTypeService(
            AppSettings(port=0, **overrides),
            app_dir_path=Path(self._temporary.name),
            release_sources=(),
        )
        service.start()
        self.addCleanup(service.stop)
        return service

    @staticmethod
    def _port_of(service: helper.SpeakTypeService) -> int:
        return service.server.server_address[1]

    def _request(
        self, port, method, path, body=None, token=None
    ) -> tuple[int, dict]:
        connection = _tls_connection(port)
        try:
            headers = {"Content-Type": "application/json"} if body is not None else {}
            if token:
                headers["Authorization"] = f"Bearer {token}"
            connection.request(
                method,
                path,
                body=json.dumps(body) if body is not None else None,
                headers=headers,
            )
            response = connection.getresponse()
            raw = response.read()
            payload = json.loads(raw.decode("utf-8")) if raw else {}
            return response.status, payload
        finally:
            connection.close()

    def _paired(self, service: helper.SpeakTypeService) -> tuple[int, str]:
        port = self._port_of(service)
        pairing = service.new_pairing()
        status, payload = self._request(port, "POST", "/v1/pair", body={"code": pairing["code"]})
        self.assertEqual(status, 200)
        return port, payload["session_token"]


class SendHardeningTests(_ServiceHarness, unittest.TestCase):
    def test_health_reports_typing_delay(self) -> None:
        service = self._make_service(typing_delay_ms=37)
        status, payload = self._request(self._port_of(service), "GET", "/v1/health")
        self.assertEqual(status, 200)
        self.assertEqual(payload["typing_delay_ms"], 37)

    def test_send_authenticates_before_validating_payload(self) -> None:
        service = self._make_service()
        # Unpaired + invalid body: auth wins (401, not 400).
        status, payload = self._request(
            self._port_of(service), "POST", "/v1/send", body={"id": "", "text": ""}
        )
        self.assertEqual(status, 401)
        self.assertEqual(payload["error"], "not_paired")

    def test_send_rejects_empty_whitespace_and_overlong_ids(self) -> None:
        service = self._make_service()
        port, token = self._paired(service)
        for message_id in ("", "   ", "\t\n", "x" * 81):
            status, payload = self._request(
                port, "POST", "/v1/send", body={"id": message_id, "text": "hi"}, token=token
            )
            self.assertEqual(status, 400, f"id={message_id!r}")
            self.assertEqual(payload["error"], "invalid_text")
        self.assertEqual(self.typed, [])

    def test_send_strips_message_id(self) -> None:
        service = self._make_service()
        port, token = self._paired(service)
        status, _ = self._request(
            port, "POST", "/v1/send", body={"id": "  padded-1  ", "text": "hi"}, token=token
        )
        self.assertEqual(status, 200)
        self.assertIn("padded-1", service.state.delivered_ids)

    def test_concurrent_sends_never_interleave_typing(self) -> None:
        service = self._make_service()
        port, token = self._paired(service)

        intervals: list[tuple[float, float, str]] = []
        record_lock = threading.Lock()

        def slow_type(text: str, delay_ms: float = 0.0) -> int:
            started = time.monotonic()
            time.sleep(0.25)
            with record_lock:
                intervals.append((started, time.monotonic(), text))
            return len(text.encode("utf-16-le"))

        helper.type_unicode_text = slow_type
        results: dict[str, int] = {}

        def send(message_id: str, text: str) -> None:
            status, _ = self._request(
                port, "POST", "/v1/send", body={"id": message_id, "text": text}, token=token
            )
            results[message_id] = status

        threads = [
            threading.Thread(target=send, args=("c1", "first")),
            threading.Thread(target=send, args=("c2", "second")),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=15)

        self.assertEqual(results, {"c1": 200, "c2": 200})
        self.assertEqual(len(intervals), 2)
        intervals.sort()
        # The second typer started only after the first one finished.
        self.assertGreaterEqual(intervals[1][0], intervals[0][1] - 0.01)


class PairPersistenceTests(_ServiceHarness, unittest.TestCase):
    def test_pair_save_failure_returns_500_and_keeps_code_usable(self) -> None:
        service = self._make_service()
        port = self._port_of(service)
        pairing = service.new_pairing()

        with mock.patch.object(
            helper, "save_session_token", side_effect=OSError("disk full")
        ):
            status, payload = self._request(
                port, "POST", "/v1/pair", body={"code": pairing["code"]}
            )
        self.assertEqual(status, 500)
        self.assertEqual(payload["error"], "pair_save_failed")
        self.assertFalse(service.paired())

        # The bootstrap code was not consumed: the same code pairs once saving works.
        status, payload = self._request(
            port, "POST", "/v1/pair", body={"code": pairing["code"]}
        )
        self.assertEqual(status, 200)
        self.assertIn("session_token", payload)
        self.assertTrue(service.paired())

    def test_post_typing_save_failure_preserves_reply_and_memory_state(self) -> None:
        service = self._make_service()
        port, token = self._paired(service)

        state = service.state
        original_save = state._save_delivery_states
        calls = {"count": 0}

        def flaky_save() -> None:
            calls["count"] += 1
            if calls["count"] == 1:
                original_save()
            else:
                raise OSError("disk gone")

        state._save_delivery_states = flaky_save  # type: ignore[method-assign]
        self.addCleanup(lambda: state.__dict__.pop("_save_delivery_states", None))

        status, _ = self._request(
            port, "POST", "/v1/send", body={"id": "persist-1", "text": "hello"}, token=token
        )

        self.assertEqual(status, 200)
        self.assertEqual(state.delivered_ids["persist-1"], "done")
        self.assertTrue(any("could not be saved" in event for event in state.events))

        # A duplicate in this session is still recognised from memory, not retyped.
        status, payload = self._request(
            port, "POST", "/v1/send", body={"id": "persist-1", "text": "hello"}, token=token
        )
        self.assertEqual(status, 200)
        self.assertTrue(payload["duplicate"])


class DeliveryStateUnitTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.state = helper.AppState(Path(self._temporary.name))

    def tearDown(self) -> None:
        self._temporary.cleanup()

    def test_finish_delivery_swallows_oserror_and_keeps_terminal_state(self) -> None:
        self.state.delivered_ids["m1"] = "sending"
        with mock.patch.object(
            self.state, "_save_delivery_states", side_effect=OSError("nope")
        ):
            self.state.finish_delivery("m1", "done")  # must not raise
        self.assertEqual(self.state.delivered_ids["m1"], "done")
        self.assertTrue(any("could not be saved" in e for e in self.state.events))

    def test_forget_delivery_swallows_oserror_and_keeps_removal(self) -> None:
        self.state.delivered_ids["m1"] = "sending"
        with mock.patch.object(
            self.state, "_save_delivery_states", side_effect=OSError("nope")
        ):
            self.state.forget_delivery("m1")  # must not raise
        self.assertNotIn("m1", self.state.delivered_ids)

    def test_status_callback_exception_is_guarded(self) -> None:
        def boom(message: str) -> None:
            raise RuntimeError("gui gone")

        self.state.status_callback = boom
        self.state.status("hello")  # must not raise
        self.assertTrue(any("hello" in e for e in self.state.events))

    def test_typing_lock_exists_and_is_a_real_lock(self) -> None:
        self.assertTrue(self.state.typing_lock.acquire(blocking=False))
        self.state.typing_lock.release()


class TypingGuardUnitTests(unittest.TestCase):
    def test_delayed_typing_aborts_as_uncertain_when_foreground_changes(self) -> None:
        sent_foreground = iter([111, 111, 222])
        with mock.patch.object(
            helper, "_send_input", side_effect=lambda events: len(events)
        ), mock.patch.object(
            helper, "_foreground_window", side_effect=lambda: next(sent_foreground)
        ):
            with self.assertRaises(helper.ForegroundChangedDuringTyping) as raised:
                helper.type_unicode_text("abcd", delay_ms=10, foreground_hwnd=111)
        # Two characters (4 keyboard events) went in before the change was seen.
        self.assertEqual(raised.exception.inserted_events, 4)

    def test_zero_delay_typing_is_a_single_batch_without_foreground_checks(self) -> None:
        batches: list[int] = []

        def fake_send(events) -> int:
            batches.append(len(events))
            return len(events)

        def forbidden_foreground() -> int:
            raise AssertionError("delay-0 path must not recheck the foreground")

        with mock.patch.object(helper, "_send_input", side_effect=fake_send), mock.patch.object(
            helper, "_foreground_window", side_effect=forbidden_foreground
        ):
            inserted = helper.type_unicode_text("ab", delay_ms=0, foreground_hwnd=111)
        self.assertEqual(batches, [4])
        self.assertEqual(inserted, 4)


class NotificationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.service = helper.SpeakTypeService(
            AppSettings(port=0),
            app_dir_path=Path(self._temporary.name),
            release_sources=(),
        )

    def tearDown(self) -> None:
        self._temporary.cleanup()

    def test_typed_and_paired_events_notify_but_listening_does_not(self) -> None:
        sent: list[str] = []
        self.service.notifier = sent.append
        self.service.state.status("Text was typed on the PC")
        self.service.state.status("Phone paired successfully")
        self.service.state.status("Listening on 192.168.1.9:48765")
        self.assertEqual(
            sent, ["Text was typed on the PC", "Phone paired successfully"]
        )

    def test_notifications_respect_the_setting(self) -> None:
        sent: list[str] = []
        self.service.notifier = sent.append
        self.service.settings.show_notifications = False
        self.service.state.status("Text was typed on the PC")
        self.assertEqual(sent, [])

    def test_broken_notifier_and_on_event_do_not_break_status(self) -> None:
        def boom(message: str) -> None:
            raise RuntimeError("tray gone")

        captured: list[str] = []
        self.service.on_event = boom
        self.service.state.status("Text was typed on the PC")  # must not raise
        self.service.notifier = boom
        self.service.state.status("Text was typed on the PC")  # must not raise
        self.service.on_event = captured.append
        self.service.notifier = boom
        self.service.state.status("Phone paired successfully")
        self.assertEqual(captured, ["Phone paired successfully"])


class UnpairFailureTests(_ServiceHarness, unittest.TestCase):
    def test_unpair_delete_failure_is_surfaced_and_keeps_pairing(self) -> None:
        service = self._make_service()
        self._paired(service)
        self.assertTrue(service.paired())

        with mock.patch.object(
            helper, "delete_session_token", side_effect=OSError("locked")
        ):
            service.unpair()  # must not raise, must not claim a clean unpair

        self.assertTrue(service.paired())
        events = service.state.events
        self.assertTrue(any("still paired" in e for e in events))
        self.assertNotIn("Phone unpaired", events)

        service.unpair()
        self.assertFalse(service.paired())


class FirewallScopeTests(unittest.TestCase):
    PROGRAM = r"C:\Apps\VoiceBeam.exe"

    def test_legacy_broad_rule_is_not_recognised_as_scoped(self) -> None:
        legacy = (
            "Rule Name:  SpeakType\r\n"
            "Program:  C:\\Apps\\VoiceBeam.exe\r\n"
            "LocalPort:  Any\r\n"
            "RemoteAddress:  Any\r\n"
        )
        with mock.patch.object(helper, "_netsh", lambda args: legacy):
            self.assertFalse(helper.firewall_rule_present(self.PROGRAM, port=48765))

    def test_scoped_rule_for_a_different_port_is_not_recognised(self) -> None:
        other_port = (
            "Program:  C:\\Apps\\VoiceBeam.exe\r\n"
            "LocalPort:  9999\r\n"
            "RemoteAddress:  LocalSubnet\r\n"
        )
        with mock.patch.object(helper, "_netsh", lambda args: other_port):
            self.assertFalse(helper.firewall_rule_present(self.PROGRAM, port=48765))


class AppReleaseCacheTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.state = helper.AppState(Path(self._temporary.name))

    def tearDown(self) -> None:
        self._temporary.cleanup()

    def test_app_release_hashes_once_per_mtime_and_size(self) -> None:
        path = self.state.app_release_path
        path.write_bytes(b"fake-apk-bytes-v1")
        real_sha256 = helper.hashlib.sha256
        hashes = {"count": 0}

        def counting_sha256(data=b"", **kwargs):
            hashes["count"] += 1
            return real_sha256(data, **kwargs)

        with mock.patch.object(helper.hashlib, "sha256", counting_sha256):
            first = self.state.app_release()
            second = self.state.app_release()
            self.assertEqual(hashes["count"], 1)
            self.assertEqual(first, second)
            first["sha256"] = "mutated"
            self.assertNotEqual(self.state.app_release()["sha256"], "mutated")
            self.assertEqual(hashes["count"], 1)

            path.write_bytes(b"fake-apk-bytes-v2-longer")
            third = self.state.app_release()
            self.assertEqual(hashes["count"], 2)
            self.assertEqual(third["size"], len(b"fake-apk-bytes-v2-longer"))

    def test_local_ipv4_address_is_cached_for_a_few_seconds(self) -> None:
        helper._local_ipv4_cached_value = None
        helper._local_ipv4_cached_at = 0.0
        self.addCleanup(setattr, helper, "_local_ipv4_cached_value", None)
        self.addCleanup(setattr, helper, "_local_ipv4_cached_at", 0.0)
        with mock.patch.object(
            helper, "_discover_local_ipv4_address", return_value="192.168.1.9"
        ) as discover:
            self.assertEqual(helper.local_ipv4_address(), "192.168.1.9")
            self.assertEqual(helper.local_ipv4_address(), "192.168.1.9")
            self.assertEqual(discover.call_count, 1)
            helper._local_ipv4_cached_at = time.monotonic() - 9999
            self.assertEqual(helper.local_ipv4_address(), "192.168.1.9")
            self.assertEqual(discover.call_count, 2)


class FrozenApkSourceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.root = Path(self._temporary.name)

    def tearDown(self) -> None:
        self._temporary.cleanup()

    @staticmethod
    def _write_apk(path: Path) -> bytes:
        path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED) as archive:
            archive.writestr("AndroidManifest.xml", b"manifest")
            archive.writestr("classes.dex", b"x" * (80 * 1024))
        return path.read_bytes()

    def test_release_sources_only_include_frozen_paths_when_frozen(self) -> None:
        state = helper.AppState(self.root)
        exe_dir = self.root / "exe"
        missing_build = self.root / "nope" / "app-debug.apk"
        with mock.patch.object(helper, "BUILD_APK_PATH", missing_build), mock.patch.object(
            helper.sys, "frozen", True, create=True
        ), mock.patch.object(helper.sys, "executable", str(exe_dir / "VoiceBeam.exe")):
            sources = state.release_sources()
        # frozen_exe_apk_paths() resolves sys.executable, so compare resolved paths
        # (temp dirs may be given in 8.3 short form, e.g. RUNNER~1 on CI runners).
        resolved_exe_dir = exe_dir.resolve()
        self.assertIn(resolved_exe_dir / "app-debug.apk", sources)
        self.assertIn(resolved_exe_dir / "app-release.apk", sources)

        with mock.patch.object(helper.sys, "frozen", False, create=True):
            sources = state.release_sources()
        self.assertNotIn(resolved_exe_dir / "app-debug.apk", sources)

    def test_apk_beside_the_frozen_exe_is_published(self) -> None:
        exe_dir = self.root / "exe"
        payload = self._write_apk(exe_dir / "app-debug.apk")
        service = helper.SpeakTypeService(
            AppSettings(port=0),
            app_dir_path=self.root / "app",
            release_sources=None,
        )
        self.addCleanup(service.stop)
        missing_build = self.root / "nope" / "app-debug.apk"
        with mock.patch.object(helper, "BUILD_APK_PATH", missing_build), mock.patch.object(
            helper.sys, "frozen", True, create=True
        ), mock.patch.object(helper.sys, "executable", str(exe_dir / "VoiceBeam.exe")):
            self.assertTrue(service.publish_newest_build())
        self.assertEqual(service.state.app_release_path.read_bytes(), payload)


class SettingsCorruptionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.directory = Path(self._temporary.name)
        self.path = self.directory / "settings.json"

    def tearDown(self) -> None:
        self._temporary.cleanup()

    def test_corrupt_json_is_preserved_as_bad_and_defaults_used(self) -> None:
        self.path.write_text("{not json", encoding="utf-8")
        self.assertEqual(AppSettings.load(self.path), AppSettings())
        self.assertFalse(self.path.exists())
        self.assertEqual(
            (self.directory / "settings.json.bad").read_text(encoding="utf-8"), "{not json"
        )

    def test_non_object_json_is_preserved(self) -> None:
        self.path.write_text("[1, 2, 3]", encoding="utf-8")
        self.assertEqual(AppSettings.load(self.path), AppSettings())
        self.assertEqual(
            (self.directory / "settings.json.bad").read_text(encoding="utf-8"), "[1, 2, 3]"
        )

    def test_second_corruption_uses_a_timestamped_backup(self) -> None:
        self.path.write_text("{first", encoding="utf-8")
        AppSettings.load(self.path)
        self.path.write_text("{second", encoding="utf-8")
        AppSettings.load(self.path)

        self.assertEqual(
            (self.directory / "settings.json.bad").read_text(encoding="utf-8"), "{first"
        )
        timestamped = list(self.directory.glob("settings.json.bad-*"))
        self.assertEqual(len(timestamped), 1)
        self.assertEqual(timestamped[0].read_text(encoding="utf-8"), "{second")

    def test_missing_file_creates_no_backup(self) -> None:
        self.assertEqual(AppSettings.load(self.path), AppSettings())
        self.assertEqual(list(self.directory.glob("settings.json.bad*")), [])

    def test_invalid_utf8_is_preserved(self) -> None:
        self.path.write_bytes(b"\xff\xfe{")
        self.assertEqual(AppSettings.load(self.path), AppSettings())
        self.assertEqual((self.directory / "settings.json.bad").read_bytes(), b"\xff\xfe{")


if __name__ == "__main__":
    unittest.main()
