from __future__ import annotations

import hashlib
import socket
import ssl
import tempfile
import unittest
from pathlib import Path

import speaktype as helper
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from settings import AppSettings


def _pair_matches(directory: Path) -> bool:
    certificate = x509.load_pem_x509_certificate((directory / "server-cert.pem").read_bytes())
    key = serialization.load_pem_private_key(
        (directory / "server-key.pem").read_bytes(), password=None
    )
    encode = serialization.Encoding.DER
    subject_public = serialization.PublicFormat.SubjectPublicKeyInfo
    return (
        certificate.public_key().public_bytes(encode, subject_public)
        == key.public_key().public_bytes(encode, subject_public)
    )


class CertificateTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.directory = Path(self._temporary.name)

    def tearDown(self) -> None:
        self._temporary.cleanup()

    def test_new_certificate_uses_voicebeam_common_name(self) -> None:
        _, _, fingerprint = helper.ensure_certificate(self.directory)
        certificate = x509.load_pem_x509_certificate((self.directory / "server-cert.pem").read_bytes())
        cn = certificate.subject.get_attributes_for_oid(x509.NameOID.COMMON_NAME)
        self.assertEqual([attr.value for attr in cn], ["VoiceBeam"])
        # A pre-existing pair is kept as-is, whatever CN it was minted with.
        self.assertEqual(helper.ensure_certificate(self.directory)[2], fingerprint)

    def test_corrupt_key_only_regenerates_both_files(self) -> None:
        _, _, fingerprint = helper.ensure_certificate(self.directory)
        (self.directory / "server-key.pem").write_bytes(b"not a key")

        _, _, regenerated = helper.ensure_certificate(self.directory)

        self.assertNotEqual(regenerated, fingerprint)
        self.assertTrue(_pair_matches(self.directory))
        # The regenerated pair is valid, so the next call keeps it.
        self.assertEqual(helper.ensure_certificate(self.directory)[2], regenerated)
        self.assertEqual(list(self.directory.glob("*.tmp")), [])

    def test_corrupt_cert_only_regenerates_both_files(self) -> None:
        _, _, fingerprint = helper.ensure_certificate(self.directory)
        (self.directory / "server-cert.pem").write_bytes(b"not a cert")

        _, _, regenerated = helper.ensure_certificate(self.directory)

        self.assertNotEqual(regenerated, fingerprint)
        self.assertTrue(_pair_matches(self.directory))
        self.assertEqual(helper.ensure_certificate(self.directory)[2], regenerated)

    def test_mismatched_keypair_regenerates_both_files(self) -> None:
        _, _, fingerprint = helper.ensure_certificate(self.directory)
        other = self.directory / "other"
        helper.ensure_certificate(other)
        (self.directory / "server-key.pem").write_bytes((other / "server-key.pem").read_bytes())
        self.assertFalse(_pair_matches(self.directory))

        _, _, regenerated = helper.ensure_certificate(self.directory)

        self.assertNotEqual(regenerated, fingerprint)
        self.assertTrue(_pair_matches(self.directory))
        self.assertEqual(helper.ensure_certificate(self.directory)[2], regenerated)

    def test_regenerate_while_stopped_does_not_start_server(self) -> None:
        service = helper.SpeakTypeService(
            AppSettings(port=0),
            app_dir_path=self.directory,
            release_sources=(),
        )
        self.addCleanup(service.stop)
        service.start()
        first = service.fingerprint()
        service.stop()

        regenerated = service.regenerate_certificate()

        self.assertNotEqual(regenerated, first)
        self.assertEqual(service.fingerprint(), regenerated)
        self.assertFalse(service.is_running)
        self.assertIsNone(service.server)

    def test_regenerate_while_running_restarts_tls_with_new_fingerprint(self) -> None:
        service = helper.SpeakTypeService(
            AppSettings(port=0),
            app_dir_path=self.directory,
            release_sources=(),
        )
        service.start()
        self.addCleanup(service.stop)
        old_fingerprint = service.fingerprint()
        self.assertTrue(old_fingerprint)

        new_fingerprint = service.regenerate_certificate()

        self.assertNotEqual(new_fingerprint, old_fingerprint)
        self.assertEqual(service.fingerprint(), new_fingerprint)
        self.assertTrue(service.is_running)
        port = service.server.server_address[1]

        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        with socket.create_connection(("127.0.0.1", port), timeout=5) as raw:
            with context.wrap_socket(raw, server_hostname="127.0.0.1") as tls:
                peer_sha256 = hashlib.sha256(tls.getpeercert(binary_form=True)).hexdigest()
                self.assertEqual(peer_sha256, new_fingerprint)
                tls.sendall(
                    b"GET /v1/health HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n"
                )
                response = b""
                while True:
                    chunk = tls.recv(4096)
                    if not chunk:
                        break
                    response += chunk
        self.assertIn(b'"ok": true', response)
        self.assertIn(b'"typing_delay_ms": 0', response)


if __name__ == "__main__":
    unittest.main()
