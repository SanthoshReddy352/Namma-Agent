package com.namma.agent.device

import android.os.Build
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import com.namma.agent.data.JsonCodec
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import java.security.KeyFactory
import java.security.KeyPairGenerator
import java.security.KeyStore
import java.security.MessageDigest
import java.security.PrivateKey
import java.security.PublicKey
import java.security.SecureRandom
import java.security.Signature
import java.security.spec.ECGenParameterSpec
import java.security.spec.X509EncodedKeySpec
import java.util.concurrent.ConcurrentHashMap

/**
 * Phase 23.1: biometric-signed approvals. The phone holds an EC P-256 key in the
 * Android Keystore (StrongBox where the phone has one) that signs only after a
 * fingerprint, face or screen-lock check. A risky approval — a payment, and every
 * destructive step when the user asks for that — is confirmed by signing a challenge
 * (the action's hash + a one-time nonce). The verifier (the on-device agent here,
 * the server for a linked phone: `core/approval_signing.py`) checks the signature
 * before the action runs, so a tap on "Allow" alone can't approve it.
 *
 * What is signed: `namma-approval-v1|<nonce>|<sha256 hex of the canonical action>`.
 */
object ApprovalKey {
    const val ALIAS = "namma_approval_v1"
    private const val STORE = "AndroidKeyStore"

    /** BiometricPrompt with a CryptoObject needs Android 9; older phones confirm in-app and with their UPI PIN. */
    val supported: Boolean get() = Build.VERSION.SDK_INT >= 28

    private fun store() = KeyStore.getInstance(STORE).apply { load(null) }

    @Volatile private var usableCache: Boolean? = null

    /** True when this phone holds (or can create) the approval key; checked once. */
    fun usable(): Boolean = if (testPublicKey != null) true else usableCache ?: (publicKey() != null).also { usableCache = it }

    fun exists(): Boolean = runCatching { store().containsAlias(ALIAS) }.getOrDefault(false)

    /** The key's public half (X.509, base64), creating the key the first time. Null where the phone can't hold one. */
    /** Tests only: a public key (base64 X.509) standing in for the Keystore key, which JVM tests don't have. */
    @Volatile internal var testPublicKey: String? = null

    fun publicKey(): String? {
        testPublicKey?.let { return it }
        if (!supported) return null
        return runCatching {
            val ks = store()
            if (!ks.containsAlias(ALIAS)) create()
            Base64.encodeToString(ks.getCertificate(ALIAS).publicKey.encoded, Base64.NO_WRAP)
        }.getOrNull()
    }

    /** A new key (after a new fingerprint was enrolled, Android invalidates the old one). */
    fun reset(): String? { runCatching { store().deleteEntry(ALIAS) }; usableCache = null; return publicKey() }

    private fun create() {
        fun spec(strongBox: Boolean) = KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_SIGN)
            .setAlgorithmParameterSpec(ECGenParameterSpec("secp256r1"))
            .setDigests(KeyProperties.DIGEST_SHA256)
            .setUserAuthenticationRequired(true)
            .apply {
                // Every signature needs its own check (no "valid for N seconds" window).
                if (Build.VERSION.SDK_INT >= 30) setUserAuthenticationParameters(0,
                    KeyProperties.AUTH_BIOMETRIC_STRONG or KeyProperties.AUTH_DEVICE_CREDENTIAL)
                if (Build.VERSION.SDK_INT >= 28 && strongBox) setIsStrongBoxBacked(true)
            }.build()
        val gen = KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, STORE)
        try {
            gen.initialize(spec(strongBox = true)); gen.generateKeyPair()
        } catch (e: Exception) {
            // No StrongBox on this phone (StrongBoxUnavailableException): the TEE-backed key is used.
            gen.initialize(spec(strongBox = false)); gen.generateKeyPair()
        }
    }

    /** A Signature ready for BiometricPrompt's CryptoObject, or null (no key / invalidated). */
    fun signer(): Signature? = runCatching {
        val ks = store()
        if (!ks.containsAlias(ALIAS)) create()
        Signature.getInstance("SHA256withECDSA").apply { initSign(ks.getKey(ALIAS, null) as PrivateKey) }
    }.getOrElse { e ->
        // KeyPermanentlyInvalidatedException: a fingerprint was added or removed. Make a new
        // key; the caller re-registers it (the old signatures can't be made any more).
        if (e.javaClass.simpleName == "KeyPermanentlyInvalidatedException") { reset(); null } else null
    }
}

/** What the phone signs for one approval. */
data class ApprovalChallenge(val nonce: String, val actionHash: String, val expires: Long) {
    val message: String get() = ApprovalVerifier.message(nonce, actionHash)
}

/**
 * Issues and checks approval challenges (pure JVM; the same rules as the server's
 * `core/approval_signing.py`): a nonce is single-use and expires, the action hash
 * must match the action that will actually run, and the signature must come from
 * the registered key.
 */
class ApprovalVerifier(private val publicKeyB64: () -> String?, private val clock: () -> Long = System::currentTimeMillis) {
    private val open = ConcurrentHashMap<String, ApprovalChallenge>()
    private val used = ConcurrentHashMap.newKeySet<String>()

    fun issue(action: JsonObject, ttlMs: Long = TTL_MS): ApprovalChallenge {
        val nonce = ByteArray(16).also { SecureRandom().nextBytes(it) }.joinToString("") { "%02x".format(it) }
        return ApprovalChallenge(nonce, actionHash(action), clock() + ttlMs).also { open[nonce] = it }
    }

    sealed interface Result {
        data object Ok : Result
        data class Refused(val reason: String) : Result
    }

    fun verify(nonce: String, action: JsonObject, signatureB64: String): Result {
        if (nonce in used) return Result.Refused("That approval was already used (replayed nonce).")
        val ch = open[nonce] ?: return Result.Refused("Unknown approval challenge.")
        if (clock() > ch.expires) { open.remove(nonce); return Result.Refused("The approval expired; ask again.") }
        if (ch.actionHash != actionHash(action)) return Result.Refused("The action changed after it was approved.")
        val key = publicKeyB64() ?: return Result.Refused("No approval key is registered on this phone.")
        val ok = runCatching { verifySignature(key, ch.message, Base64Codec.decode(signatureB64)) }.getOrDefault(false)
        if (!ok) return Result.Refused("The signature doesn't match this phone's approval key.")
        open.remove(nonce); used += nonce
        return Result.Ok
    }

    companion object {
        const val TTL_MS = 5 * 60_000L

        fun message(nonce: String, actionHash: String) = "namma-approval-v1|$nonce|$actionHash"

        /** SHA-256 of the action with keys sorted at every level, so field order never matters. */
        fun actionHash(action: JsonObject): String =
            MessageDigest.getInstance("SHA-256").digest(canonical(action).toByteArray()).joinToString("") { "%02x".format(it) }

        fun canonical(e: JsonElement): String = when (e) {
            is JsonObject -> e.entries.sortedBy { it.key }.joinToString(",", "{", "}") { (k, v) -> JsonCodec.encodeToString(JsonElement.serializer(), kotlinx.serialization.json.JsonPrimitive(k)) + ":" + canonical(v) }
            is kotlinx.serialization.json.JsonArray -> e.joinToString(",", "[", "]") { canonical(it) }
            else -> e.toString()
        }

        fun verifySignature(publicKeyB64: String, message: String, sig: ByteArray): Boolean {
            val pub: PublicKey = KeyFactory.getInstance("EC").generatePublic(X509EncodedKeySpec(Base64Codec.decode(publicKeyB64)))
            return Signature.getInstance("SHA256withECDSA").run { initVerify(pub); update(message.toByteArray()); verify(sig) }
        }
    }
}

/** java.util.Base64 (JVM tests have no android.util.Base64). */
object Base64Codec {
    fun decode(s: String): ByteArray = java.util.Base64.getDecoder().decode(s.trim())
    fun encode(b: ByteArray): String = java.util.Base64.getEncoder().encodeToString(b)
}
