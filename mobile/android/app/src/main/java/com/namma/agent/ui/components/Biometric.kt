package com.namma.agent.ui.components

import android.content.Context
import android.hardware.biometrics.BiometricManager
import android.hardware.biometrics.BiometricPrompt
import android.os.Build
import android.os.CancellationSignal
import com.namma.agent.device.ApprovalKey
import com.namma.agent.device.Base64Codec
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlin.coroutines.resume

/** How a fingerprint (or face / screen lock) confirmation ended. */
sealed interface Signed {
    data class Ok(val signature: String) : Signed
    data object Cancelled : Signed
    data class Unavailable(val reason: String) : Signed
}

/**
 * Phase 23.1: confirm an approval with the phone's biometric check, signing [message]
 * with the Keystore approval key (it only signs after the check passes). Android 11+
 * also accepts the screen lock (PIN/pattern) when no fingerprint is enrolled.
 */
suspend fun signWithBiometric(context: Context, title: String, subtitle: String, message: String): Signed {
    if (Build.VERSION.SDK_INT < 28) return Signed.Unavailable("This Android version can't sign approvals.")
    val signer = ApprovalKey.signer() ?: return Signed.Unavailable(
        "The approval key isn't ready (a fingerprint may have been added or removed). Try again; a new key was made.")
    return suspendCancellableCoroutine { cont ->
        val cancel = CancellationSignal()
        cont.invokeOnCancellation { cancel.cancel() }
        val builder = BiometricPrompt.Builder(context).setTitle(title).setSubtitle(subtitle)
            .setDescription("Your fingerprint signs this approval on the phone. Nothing is sent until it checks out.")
        if (Build.VERSION.SDK_INT >= 30) {
            builder.setAllowedAuthenticators(BiometricManager.Authenticators.BIOMETRIC_STRONG or BiometricManager.Authenticators.DEVICE_CREDENTIAL)
        } else {
            builder.setNegativeButton("Cancel", context.mainExecutor) { _, _ -> if (cont.isActive) cont.resume(Signed.Cancelled) }
        }
        val callback = object : BiometricPrompt.AuthenticationCallback() {
            override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) {
                val sig = runCatching {
                    result.cryptoObject.signature!!.run { update(message.toByteArray()); Base64Codec.encode(sign()) }
                }.getOrNull()
                if (cont.isActive) cont.resume(if (sig != null) Signed.Ok(sig) else Signed.Unavailable("The phone couldn't sign the approval."))
            }

            override fun onAuthenticationError(code: Int, msg: CharSequence) {
                if (!cont.isActive) return
                cont.resume(when (code) {
                    BiometricPrompt.BIOMETRIC_ERROR_USER_CANCELED, BiometricPrompt.BIOMETRIC_ERROR_CANCELED -> Signed.Cancelled
                    BiometricPrompt.BIOMETRIC_ERROR_NO_BIOMETRICS, BiometricPrompt.BIOMETRIC_ERROR_HW_NOT_PRESENT,
                    BiometricPrompt.BIOMETRIC_ERROR_HW_UNAVAILABLE -> Signed.Unavailable("Set up a fingerprint or a screen lock on the phone first ($msg).")
                    else -> Signed.Unavailable(msg.toString())
                })
            }
        }
        runCatching { builder.build().authenticate(BiometricPrompt.CryptoObject(signer), cancel, context.mainExecutor, callback) }
            .onFailure { if (cont.isActive) cont.resume(Signed.Unavailable(it.message ?: "The fingerprint check couldn't start.")) }
    }
}
