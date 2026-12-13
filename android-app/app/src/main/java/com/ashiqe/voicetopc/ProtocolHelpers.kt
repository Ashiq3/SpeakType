package com.ashiqe.voicetopc

import java.net.InetAddress
import java.util.Locale

/**
 * Pure wire-protocol helpers shared by [MainActivity], [DictationService] and [SpeechSession].
 *
 * Everything here is deliberately free of Android APIs so the rules for QR validation, update
 * candidates, send timeouts and PC error mapping can be unit-tested on the JVM.
 */

/** Port bounds mirror `windows/settings.py` (`MIN_PORT` / `MAX_PORT`). */
fun isValidPcPort(port: Int): Boolean = port in 1024..65535

/**
 * QR `app` field acceptance: the current name plus the legacy pre-rebrand name, so QR codes
 * printed by an older PC build still pair. Exact match, as before; anything else is rejected.
 */
fun isSupportedPairingApp(app: String?): Boolean =
    app == "voicebeam" || app == "speaktype"

private fun isStrictIpv4Literal(text: String): Boolean {
    val parts = text.split(".")
    if (parts.size != 4) return false
    return parts.all { part ->
        part.isNotEmpty() && part.length <= 3 && part.all { it in '0'..'9' } &&
            !(part.length > 1 && part[0] == '0') &&
            (part.toIntOrNull() ?: -1) in 0..255
    }
}

/**
 * Canonical IPv4-literal host, or null. The PC only generates IPv4 QR codes, so hostnames are
 * rejected outright instead of being resolved. Leading-zero octets are rejected because some
 * resolvers read them as octal; the returned [InetAddress.hostAddress] is the canonical form
 * used in URLs and when saving the connection.
 */
fun canonicalIpv4Host(host: String): String? {
    val trimmed = host.trim()
    if (!isStrictIpv4Literal(trimmed)) return null
    val canonical = try {
        InetAddress.getByName(trimmed).hostAddress ?: return null
    } catch (_: Exception) {
        return null
    }
    return if (isStrictIpv4Literal(canonical)) canonical else null
}

fun isValidSha256Hex(value: String?): Boolean =
    value != null && value.length == 64 && value.all { it in '0'..'9' || it in 'a'..'f' || it in 'A'..'F' }

/** Lowercase 64-hex SHA-256 with an optional `sha256:` prefix, or null when invalid (empty counts). */
fun normalizeSha256(value: String?): String? {
    if (value == null) return null
    val normalized = value.trim().lowercase(Locale.ROOT).removePrefix("sha256:")
    return if (isValidSha256Hex(normalized)) normalized else null
}

/**
 * Send read timeout: base 30 s plus the PC typing cost (`textLength x typing_delay_ms`, from
 * `/v1/health`; 0 when the PC did not report it) plus a 5 s margin. One policy for
 * [MainActivity] and [DictationService] so a long transcript typed slowly cannot time out.
 */
fun computeSendTimeoutMs(textLength: Int, typingDelayMs: Int): Long =
    30_000L + textLength.coerceAtLeast(0).toLong() * typingDelayMs.coerceAtLeast(0).toLong() + 5_000L

enum class UpdateSource { PC, GITHUB }

/**
 * A newer build found by one specific check. The candidate carries its own source, filename,
 * checksum, size and (for GitHub) download URL, created atomically by the check that found it;
 * install code must never re-guess the source from whatever connection happens to exist later.
 */
data class UpdateCandidate(
    val source: UpdateSource,
    val filename: String,
    val sha256: String,
    val size: Long,
    val versionCode: Long? = null,
    val url: String? = null,
)

data class GithubAsset(
    val name: String,
    val browserDownloadUrl: String,
    val size: Long,
    val digest: String,
)

/** The exact release asset only; the first `.apk` in the list is usually `app-debug.apk`. */
fun selectAppReleaseAsset(assets: List<GithubAsset>): GithubAsset? =
    assets.firstOrNull { it.name == "app-release.apk" }

fun githubUpdateCandidate(assets: List<GithubAsset>, installedSha256: String?): UpdateCandidate? {
    val asset = selectAppReleaseAsset(assets) ?: return null
    val sha256 = normalizeSha256(asset.digest) ?: return null
    if (asset.browserDownloadUrl.isBlank() || asset.size <= 0L) return null
    if (installedSha256 != null && sha256.equals(installedSha256, ignoreCase = true)) return null
    return UpdateCandidate(
        source = UpdateSource.GITHUB,
        filename = asset.name,
        sha256 = sha256,
        size = asset.size,
        url = asset.browserDownloadUrl,
    )
}

fun pcUpdateCandidate(
    sha256Raw: String?,
    size: Long,
    installedSha256: String?,
    filename: String = "app-release.apk",
): UpdateCandidate? {
    val sha256 = normalizeSha256(sha256Raw) ?: return null
    if (size <= 0L || filename.isBlank()) return null
    if (installedSha256 != null && sha256.equals(installedSha256, ignoreCase = true)) return null
    return UpdateCandidate(
        source = UpdateSource.PC,
        filename = filename.trim(),
        sha256 = sha256,
        size = size,
    )
}

/** A non-2xx PC response parsed from its JSON body (`error` code plus the `uncertain` flag). */
class PcHttpException(
    val status: Int,
    val errorCode: String,
    val uncertain: Boolean,
) : IllegalStateException(
    "HTTP $status: ${errorCode.ifBlank { "unknown_error" }}${if (uncertain) "; uncertain=true" else ""}",
)

enum class PcSendErrorKind {
    SECURE_DESKTOP_OR_NO_WINDOW,
    DELIVERY_UNCERTAIN,
    AUTH_REQUIRED,
    ZERO_INSERTION_RETRYABLE,
    OTHER,
}

/**
 * Maps a PC error onto send behaviour. `uncertain` (partial insertion, HTTP 409) wins over every
 * code: the same message id must never be resent. A 500 with no insertion is retryable as-is.
 */
fun classifyPcSendError(status: Int, errorCode: String, uncertain: Boolean): PcSendErrorKind {
    val code = errorCode.trim().lowercase(Locale.ROOT)
    return when {
        uncertain || code == "delivery_uncertain" -> PcSendErrorKind.DELIVERY_UNCERTAIN
        code == "secure_desktop" || code == "no_foreground_window" ->
            PcSendErrorKind.SECURE_DESKTOP_OR_NO_WINDOW
        status == 401 || code == "not_paired" -> PcSendErrorKind.AUTH_REQUIRED
        status >= 500 -> PcSendErrorKind.ZERO_INSERTION_RETRYABLE
        else -> PcSendErrorKind.OTHER
    }
}

fun pcSendErrorGuidance(kind: PcSendErrorKind): String = when (kind) {
    PcSendErrorKind.SECURE_DESKTOP_OR_NO_WINDOW ->
        "Click a text field in a normal window on the PC (not a sign-in, lock, or UAC screen), then try again."
    PcSendErrorKind.DELIVERY_UNCERTAIN ->
        "This may have been partly typed on the PC. Check the text field first, then send it as a new message. Do not resend with the same message id."
    PcSendErrorKind.AUTH_REQUIRED ->
        "The PC rejected the pairing. Pair with the PC again with a fresh QR code, then retry."
    PcSendErrorKind.ZERO_INSERTION_RETRYABLE ->
        "Nothing was typed on the PC. Fix the problem and retry."
    PcSendErrorKind.OTHER ->
        "The PC did not accept the text. Fix the problem and retry."
}

/** An unsent transcript kept after a failed send: same id/text/output, plus the uncertain flag. */
data class RetainedTranscript(
    val id: String,
    val text: String,
    val output: String,
    val uncertain: Boolean,
)

/**
 * Single in-memory hand-off point for a transcript whose owner stopped (the shade service after
 * its retry window ends). [MainActivity] adopts it into its pending retry/discard flow when the
 * app next opens, so a transcript is never silently lost with the service.
 */
object PendingTranscriptHolder {
    @Volatile
    private var retained: RetainedTranscript? = null

    @Synchronized
    fun put(transcript: RetainedTranscript) {
        retained = transcript
    }

    @Synchronized
    fun peek(): RetainedTranscript? = retained

    @Synchronized
    fun take(): RetainedTranscript? {
        val current = retained
        retained = null
        return current
    }

    @Synchronized
    fun clear(id: String? = null) {
        if (id == null || retained?.id == id) retained = null
    }
}
