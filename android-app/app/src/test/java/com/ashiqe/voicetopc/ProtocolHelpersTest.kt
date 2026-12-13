package com.ashiqe.voicetopc

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ProtocolHelpersTest {

    // ---- QR host / port validation ----

    @Test
    fun canonicalIpv4HostAcceptsLiteral() {
        assertEquals("192.168.1.42", canonicalIpv4Host("192.168.1.42"))
        assertEquals("10.0.0.255", canonicalIpv4Host(" 10.0.0.255 "))
        assertEquals("0.0.0.0", canonicalIpv4Host("0.0.0.0"))
    }

    @Test
    fun canonicalIpv4HostRejectsNonLiterals() {
        assertNull(canonicalIpv4Host("example.com"))
        assertNull(canonicalIpv4Host("pc.local"))
        assertNull(canonicalIpv4Host("::1"))
        assertNull(canonicalIpv4Host("192.168.1"))
        assertNull(canonicalIpv4Host("192.168.1.1.1"))
        assertNull(canonicalIpv4Host(""))
        assertNull(canonicalIpv4Host("192.168.1.256"))
        assertNull(canonicalIpv4Host("192.168.1.-1"))
        assertNull(canonicalIpv4Host("192.168.1.1x"))
        // Leading-zero octets are ambiguous (octal in some resolvers), so they are rejected.
        assertNull(canonicalIpv4Host("192.168.001.1"))
        assertNull(canonicalIpv4Host("010.0.0.1"))
    }

    @Test
    fun pairingAppAcceptsVoiceBeamAndLegacySpeakType() {
        assertTrue(isSupportedPairingApp("voicebeam"))
        // Legacy pre-rebrand QR codes must still pair.
        assertTrue(isSupportedPairingApp("speaktype"))
        // Exact match only, as before the rebrand.
        assertFalse(isSupportedPairingApp("VoiceBeam"))
        assertFalse(isSupportedPairingApp("SpeakType"))
        assertFalse(isSupportedPairingApp("voicebeam "))
        assertFalse(isSupportedPairingApp(""))
        assertFalse(isSupportedPairingApp(null))
        assertFalse(isSupportedPairingApp("other"))
    }

    @Test
    fun pcPortBoundsMirrorWindowsSettings() {
        assertFalse(isValidPcPort(0))
        assertFalse(isValidPcPort(1023))
        assertTrue(isValidPcPort(1024))
        assertTrue(isValidPcPort(48765))
        assertTrue(isValidPcPort(65535))
        assertFalse(isValidPcPort(65536))
        assertFalse(isValidPcPort(-1))
    }

    // ---- SHA-256 validation ----

    private val validSha = "a".repeat(64)

    @Test
    fun shaValidationRequiresSixtyFourHex() {
        assertTrue(isValidSha256Hex(validSha))
        assertTrue(isValidSha256Hex(validSha.uppercase()))
        assertFalse(isValidSha256Hex(""))
        assertFalse(isValidSha256Hex(null))
        assertFalse(isValidSha256Hex("a".repeat(63)))
        assertFalse(isValidSha256Hex("a".repeat(65)))
        assertFalse(isValidSha256Hex("g".repeat(64)))
    }

    @Test
    fun shaNormalizationStripsPrefixAndCase() {
        assertEquals(validSha, normalizeSha256(validSha.uppercase()))
        assertEquals(validSha, normalizeSha256("sha256:" + "A".repeat(64)))
        assertEquals(validSha, normalizeSha256("  $validSha "))
        assertNull(normalizeSha256(""))
        assertNull(normalizeSha256(null))
        assertNull(normalizeSha256("sha256:"))
        assertNull(normalizeSha256("not-a-hash"))
    }

    // ---- Update candidate selection ----

    private fun asset(name: String, digest: String, size: Long = 1000L, url: String = "https://example.invalid/$name") =
        GithubAsset(name = name, browserDownloadUrl = url, size = size, digest = digest)

    @Test
    fun githubAssetSelectionIsExactNameOnly() {
        val assets = listOf(
            asset("app-debug.apk", "sha256:$validSha"),
            asset("app-release.apk", "sha256:${"b".repeat(64)}"),
            asset("something.apk", "sha256:${"c".repeat(64)}"),
        )
        assertEquals("app-release.apk", selectAppReleaseAsset(assets)?.name)
        assertNull(selectAppReleaseAsset(listOf(asset("app-debug.apk", "sha256:$validSha"))))
        assertNull(selectAppReleaseAsset(emptyList()))
    }

    @Test
    fun githubCandidateRejectsMissingDigestAndSameBuild() {
        val release = asset("app-release.apk", "sha256:${"b".repeat(64)}")
        val candidate = githubUpdateCandidate(listOf(release), installedSha256 = validSha)
        assertNotNull(candidate)
        assertEquals(UpdateSource.GITHUB, candidate?.source)
        assertEquals("app-release.apk", candidate?.filename)
        assertEquals("b".repeat(64), candidate?.sha256)
        assertEquals(release.browserDownloadUrl, candidate?.url)

        // Absent digest parses as "" upstream and must never become a candidate.
        assertNull(githubUpdateCandidate(listOf(asset("app-release.apk", "")), validSha))
        // Same build as installed.
        assertNull(
            githubUpdateCandidate(
                listOf(asset("app-release.apk", "sha256:$validSha")),
                installedSha256 = validSha,
            ),
        )
        // Zero size / blank url.
        assertNull(githubUpdateCandidate(listOf(release.copy(size = 0L)), validSha))
        assertNull(githubUpdateCandidate(listOf(release.copy(browserDownloadUrl = "")), validSha))
    }

    @Test
    fun pcCandidateRequiresNewValidChecksum() {
        val candidate = pcUpdateCandidate(validSha.uppercase(), size = 2048L, installedSha256 = "b".repeat(64))
        assertNotNull(candidate)
        assertEquals(UpdateSource.PC, candidate?.source)
        assertEquals("app-release.apk", candidate?.filename)
        assertEquals(validSha, candidate?.sha256)
        assertNull(candidate?.url)

        assertNull(pcUpdateCandidate("", size = 2048L, installedSha256 = null))
        assertNull(pcUpdateCandidate(validSha, size = 0L, installedSha256 = null))
        assertNull(pcUpdateCandidate(validSha, size = 2048L, installedSha256 = validSha))
    }

    // ---- PC error mapping ----

    @Test
    fun secureDesktopErrorsPointAtTheWindowNotTheConnection() {
        val secure = classifyPcSendError(409, "secure_desktop", uncertain = false)
        val noWindow = classifyPcSendError(409, "no_foreground_window", uncertain = false)
        assertEquals(PcSendErrorKind.SECURE_DESKTOP_OR_NO_WINDOW, secure)
        assertEquals(PcSendErrorKind.SECURE_DESKTOP_OR_NO_WINDOW, noWindow)
        val guidance = pcSendErrorGuidance(secure)
        assertTrue(guidance.contains("text field"))
        assertTrue(guidance.contains("normal window"))
    }

    @Test
    fun uncertainDeliveryIsNeverARetryWithTheSameId() {
        assertEquals(
            PcSendErrorKind.DELIVERY_UNCERTAIN,
            classifyPcSendError(409, "delivery_uncertain", uncertain = true),
        )
        assertEquals(
            PcSendErrorKind.DELIVERY_UNCERTAIN,
            classifyPcSendError(409, "input_failed", uncertain = true),
        )
        assertEquals(
            PcSendErrorKind.DELIVERY_UNCERTAIN,
            classifyPcSendError(409, "delivery_uncertain", uncertain = false),
        )
        assertTrue(pcSendErrorGuidance(PcSendErrorKind.DELIVERY_UNCERTAIN).contains("new message"))
    }

    @Test
    fun zeroInsertionAndAuthErrorsClassifySeparately() {
        assertEquals(
            PcSendErrorKind.ZERO_INSERTION_RETRYABLE,
            classifyPcSendError(500, "input_failed", uncertain = false),
        )
        assertEquals(
            PcSendErrorKind.AUTH_REQUIRED,
            classifyPcSendError(401, "not_paired", uncertain = false),
        )
        assertEquals(PcSendErrorKind.OTHER, classifyPcSendError(400, "invalid_text", uncertain = false))
    }

    // ---- Send timeout scaling ----

    @Test
    fun sendTimeoutScalesWithTypingDelay() {
        assertEquals(35_000L, computeSendTimeoutMs(textLength = 0, typingDelayMs = 0))
        assertEquals(35_000L, computeSendTimeoutMs(textLength = 500, typingDelayMs = 0))
        assertEquals(36_000L, computeSendTimeoutMs(textLength = 100, typingDelayMs = 10))
        assertEquals(1_235_000L, computeSendTimeoutMs(textLength = 12_000, typingDelayMs = 100))
        // Negative inputs clamp rather than producing a nonsense timeout.
        assertEquals(35_000L, computeSendTimeoutMs(textLength = -5, typingDelayMs = -20))
    }

    // ---- Retained transcript holder ----

    @Test
    fun retainedTranscriptRoundTripsAndClearsById() {
        val retained = RetainedTranscript(id = "id-1", text = "hello", output = "roman", uncertain = false)
        PendingTranscriptHolder.put(retained)
        assertEquals(retained, PendingTranscriptHolder.peek())
        PendingTranscriptHolder.clear(id = "other-id")
        assertEquals(retained, PendingTranscriptHolder.peek())
        PendingTranscriptHolder.clear(id = "id-1")
        assertNull(PendingTranscriptHolder.peek())

        PendingTranscriptHolder.put(retained)
        assertEquals(retained, PendingTranscriptHolder.take())
        assertNull(PendingTranscriptHolder.peek())
    }
}
