package com.namma.agent.ui.components

import android.app.Activity
import android.content.ActivityNotFoundException
import android.content.Intent
import android.net.Uri
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.window.Dialog
import androidx.core.graphics.drawable.toBitmap
import com.namma.agent.device.Upi
import com.namma.agent.device.UpiHandoff
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.namma.agent.LocalApp
import com.namma.agent.data.JsonCodec
import com.namma.agent.data.b
import com.namma.agent.data.d
import com.namma.agent.data.friendly
import com.namma.agent.data.jsonOf
import com.namma.agent.data.o
import com.namma.agent.data.obj
import com.namma.agent.data.s
import com.namma.agent.ui.theme.NammaTheme
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject

/** The amount as Indian rupees with grouping (₹1,20,000.00). */
internal fun rupees(amount: Double): String {
    val whole = amount.toLong()
    val paise = Math.round((amount - whole) * 100).toInt().coerceIn(0, 99)
    val digits = whole.toString()
    val grouped = if (digits.length <= 3) digits else {
        val last3 = digits.takeLast(3); val rest = digits.dropLast(3)
        rest.reversed().chunked(2).joinToString(",").reversed() + "," + last3
    }
    return "₹$grouped.${"%02d".format(paise)}"
}

/**
 * Phase 23.3: the `payment` card. The agent prepared a UPI payment; the user pays it:
 * Pay → fingerprint (23.1, signs the exact payee, amount and reference) → the payment goes
 * to the user's UPI app as a QR (UPI apps decline a payment to a person that another app
 * starts with a link; [UpiHandoff]); they enter the PIN there and tell the card how it went. A shop can
 * still be paid with the `upi://pay` link. The outcome goes into the ledger (Settings → Spending).
 */
@Composable
fun PaymentCard(source: String) {
    val t = NammaTheme.tokens
    val app = LocalApp.current
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val spec = remember(source) { runCatching { JsonCodec.parseToJsonElement(source).obj() }.getOrNull() }
    if (spec == null || spec.s("id").isBlank()) { CodeBlock("payment", source); return }
    val id = spec.s("id")
    var row by remember(id) { mutableStateOf<JsonObject?>(null) }
    var busy by remember { mutableStateOf(false) }
    var err by remember { mutableStateOf("") }
    var confirmKeyless by remember { mutableStateOf<String?>(null) }
    var viaLink by remember { mutableStateOf(false) }
    var pickApp by remember { mutableStateOf<List<UpiHandoff.App>?>(null) }
    var usedApp by remember { mutableStateOf(UpiHandoff.remembered(ctx)) }
    val api = app.link.value?.api

    LaunchedEffect(id) {
        runCatching { api?.get("/api/payments/$id") }.onSuccess { row = it?.o("payment") }
            .onFailure { err = "This payment card belongs to the agent on your phone. Open it there to pay." }
    }
    val status = row?.s("status").orEmpty().ifBlank { "pending" }

    val upiApp = rememberLauncherForActivityResult(ActivityResultContracts.StartActivityForResult()) { r ->
        val response = r.data?.getStringExtra("response") ?: r.data?.getStringExtra("Status")?.let { "Status=$it" }
        scope.launch {
            runCatching { api?.post("/api/payments/$id/result", jsonOf("response" to response,
                "cancelled" to (r.resultCode != Activity.RESULT_OK && response == null))) }
                .onSuccess { row = it?.o("payment") ?: row }.onFailure { err = it.friendly() }
            busy = false
        }
    }

    fun launch(uri: String) {
        val pay = Intent(Intent.ACTION_VIEW, Uri.parse(uri))
        try { upiApp.launch(Intent.createChooser(pay, "Pay with")) }
        catch (_: ActivityNotFoundException) { busy = false; err = "No UPI app on this phone. Install one (Google Pay, PhonePe, BHIM, Paytm…) and try again." }
    }

    /** This payment's link, rebuilt from the ledger row (same as the signed one). */
    fun link(): String {
        val r = row ?: spec
        return Upi.uri(r.s("vpa"), r.s("payee"), r.d("amount") ?: 0.0, r.s("note"), r.s("ref"))
    }

    fun handOff(app: UpiHandoff.App) {
        if (UpiHandoff.handOff(ctx, app, link(), spec.s("vpa"))) { UpiHandoff.remember(ctx, app.pkg); usedApp = app.pkg }
        else err = "Couldn't open ${app.label}. Open your UPI app yourself and pay to ${spec.s("vpa")}."
    }

    /** Paying a person: the payment QR goes to the user's UPI app (remembered after the first pick). */
    fun payInApp(choose: Boolean = false) {
        val apps = UpiHandoff.apps(ctx)
        val known = apps.firstOrNull { it.pkg == usedApp }
        when {
            apps.isEmpty() -> err = "No UPI app on this phone. Install one (Google Pay, PhonePe, BHIM, Paytm…) and try again."
            known != null && !choose -> handOff(known)
            apps.size == 1 -> handOff(apps[0])
            else -> pickApp = apps
        }
    }

    fun authorize(body: JsonObject) = scope.launch {
        val r = runCatching { api?.post("/api/payments/$id/authorize", body) }.getOrElse { err = it.friendly(); busy = false; return@launch }
        if (r?.b("ok") == true) { if (viaLink) launch(r.s("uri")) else { busy = false; payInApp() } }
        else { err = r?.s("error").orEmpty().ifBlank { "Couldn't approve the payment." }; busy = false }
        runCatching { api?.get("/api/payments/$id") }.getOrNull()?.o("payment")?.let { row = it }
    }

    fun report(paid: Boolean) {
        busy = true; err = ""
        scope.launch {
            runCatching { api?.post("/api/payments/$id/manual", jsonOf("paid" to paid)) }
                .onSuccess { row = it?.o("payment") ?: row }.onFailure { err = it.friendly() }
            busy = false
        }
    }

    fun pay(link: Boolean = false) {
        viaLink = link
        busy = true; err = ""
        scope.launch {
            val ch = runCatching { api?.post("/api/payments/$id/challenge") }.getOrElse { err = it.friendly(); busy = false; return@launch }
            if (ch?.b("ok") != true) { err = ch?.s("error").orEmpty().ifBlank { "Can't pay this card." }; busy = false; ch?.o("payment")?.let { row = it }; return@launch }
            if (!ch.b("signed")) { confirmKeyless = ch.s("nonce"); busy = false; return@launch }
            when (val s = signWithBiometric(ctx, "Pay ${rupees(spec.d("amount") ?: 0.0)}", "to ${spec.s("payee")} · ${spec.s("vpa")}", ch.s("message"))) {
                is Signed.Ok -> authorize(jsonOf("nonce" to ch.s("nonce"), "signature" to s.signature))
                Signed.Cancelled -> busy = false
                is Signed.Unavailable -> { err = s.reason; busy = false }
            }
        }
    }

    val amount = row?.d("amount") ?: spec.d("amount") ?: 0.0
    val (statusText, statusColor) = when (status) {
        "success" -> "Paid" to t.success
        "submitted" -> "Submitted — your bank will confirm" to t.warning
        "failure" -> "Payment failed — no money left your account" to t.danger
        "authorized" -> "" to t.fgMuted
        "unknown" -> "Outcome unknown — check your UPI app or bank SMS" to t.warning
        else -> "" to t.fgMuted
    }

    Surface(shape = RoundedCornerShape(20.dp), color = t.surfaceRaised, border = BorderStroke(1.dp, if (status == "success") t.success.copy(alpha = 0.5f) else t.border),
        modifier = Modifier.fillMaxWidth().semantics { liveRegion = LiveRegionMode.Polite }) {
        Column(Modifier.padding(18.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Box(Modifier.size(28.dp).clip(CircleShape).background(t.accentWash), contentAlignment = Alignment.Center) {
                    Icon(T.CurrencyRupee, null, Modifier.size(16.dp), tint = t.accent)
                }
                Spacer(Modifier.width(10.dp))
                Text("UPI PAYMENT", style = MaterialTheme.typography.labelSmall, color = t.accent, fontWeight = FontWeight.SemiBold)
                Spacer(Modifier.weight(1f))
                if (statusText.isNotBlank()) Text(if (status == "success") "✓ Paid" else status.replaceFirstChar { it.uppercase() },
                    style = MaterialTheme.typography.labelMedium, color = statusColor)
            }
            Text(rupees(amount), fontSize = 34.sp, fontWeight = FontWeight.SemiBold, color = t.fg)
            Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
                Text("to ${row?.s("payee") ?: spec.s("payee")}", style = MaterialTheme.typography.titleMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
                Text(spec.s("vpa"), style = MaterialTheme.typography.bodySmall.copy(fontFamily = FontFamily.Monospace), color = t.fgSubtle)
            }
            if (spec.s("note").isNotBlank()) Text("“${spec.s("note")}”", style = MaterialTheme.typography.bodyMedium, color = t.fgMuted)
            if (statusText.isNotBlank()) Text(statusText + (row?.s("txn_id")?.takeIf { it.isNotBlank() && it != "null" }?.let { " · Txn $it" } ?: ""),
                style = MaterialTheme.typography.bodySmall, color = statusColor)
            if (status == "authorized" && row != null) {
                Text("Your UPI app has this payment with ${spec.s("vpa")} and ${rupees(amount)} filled in. Check them, enter your PIN there, then come back and say how it went.",
                    style = MaterialTheme.typography.bodySmall, color = t.fgMuted)
                Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    Button(onClick = { report(true) }, enabled = !busy,
                        colors = ButtonDefaults.buttonColors(containerColor = t.accent, contentColor = t.accentFg),
                        shape = RoundedCornerShape(14.dp), modifier = Modifier.weight(1f).heightIn(min = 48.dp)) { Text("I paid") }
                    OutlinedButton(onClick = { report(false) }, enabled = !busy,
                        shape = RoundedCornerShape(14.dp), modifier = Modifier.weight(1f).heightIn(min = 48.dp)) { Text("It didn't go through") }
                }
                Row(verticalAlignment = Alignment.CenterVertically) {
                    TextButton(onClick = { payInApp() }) { Text("Open UPI app again") }
                    TextButton(onClick = { payInApp(choose = true) }) { Text("Use another app") }
                }
            }
            if (status in setOf("pending", "failure") && row != null) {
                Button(onClick = { pay() }, enabled = !busy && api != null,
                    colors = ButtonDefaults.buttonColors(containerColor = t.accent, contentColor = t.accentFg),
                    shape = RoundedCornerShape(14.dp), modifier = Modifier.fillMaxWidth().heightIn(min = 54.dp)) {
                    if (busy) CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp, color = t.accentFg)
                    else Icon(T.Fingerprint, null, Modifier.size(20.dp))
                    Spacer(Modifier.width(10.dp))
                    Text(if (status == "failure") "Try again" else "Pay ${rupees(amount)}", style = MaterialTheme.typography.titleSmall)
                }
                Text("You confirm with your fingerprint; your UPI app opens with this payment filled in and you enter your PIN there. The agent never sees your PIN and can't pay for you.",
                    style = MaterialTheme.typography.labelSmall, color = t.fgSubtle)
                TextButton(onClick = { pay(link = true) }, enabled = !busy && api != null) { Text("Paying a shop? Use a payment link instead") }
            }
            if (err.isNotBlank()) Text(err, style = MaterialTheme.typography.bodySmall, color = t.danger)
        }
    }

    confirmKeyless?.let { nonce ->
        AlertDialog(onDismissRequest = { confirmKeyless = null },
            title = { Text("Pay ${rupees(amount)}?") },
            text = { Text("To ${spec.s("payee")} (${spec.s("vpa")}). This phone can't sign approvals with a fingerprint, so you confirm here and with your UPI PIN.") },
            confirmButton = { TextButton(onClick = { confirmKeyless = null; busy = true; authorize(jsonOf("nonce" to nonce, "keyless" to true)) }) { Text("Continue to UPI app") } },
            dismissButton = { TextButton(onClick = { confirmKeyless = null }) { Text("Cancel") } })
    }

    pickApp?.let { apps ->
        Dialog(onDismissRequest = { pickApp = null }) {
            Surface(shape = RoundedCornerShape(24.dp), color = t.surfaceRaised, modifier = Modifier.fillMaxWidth()) {
                Column(Modifier.padding(vertical = 20.dp)) {
                    Text("Pay ${rupees(amount)} with", style = MaterialTheme.typography.titleMedium, color = t.fg,
                        modifier = Modifier.padding(horizontal = 24.dp))
                    Text("The app opens with the payee and amount filled in. You only enter your PIN.",
                        style = MaterialTheme.typography.bodySmall, color = t.fgMuted,
                        modifier = Modifier.padding(start = 24.dp, end = 24.dp, top = 4.dp, bottom = 12.dp))
                    apps.forEach { app ->
                        Row(verticalAlignment = Alignment.CenterVertically,
                            modifier = Modifier.fillMaxWidth().padding(horizontal = 12.dp).clip(RoundedCornerShape(14.dp))
                                .clickable { pickApp = null; handOff(app) }.padding(horizontal = 12.dp, vertical = 12.dp)) {
                            val icon = remember(app.pkg) { runCatching { app.icon?.toBitmap(96, 96)?.asImageBitmap() }.getOrNull() }
                            if (icon != null) Image(icon, null, Modifier.size(36.dp).clip(RoundedCornerShape(10.dp)))
                            else Box(Modifier.size(36.dp).clip(RoundedCornerShape(10.dp)).background(t.accentWash))
                            Spacer(Modifier.width(14.dp))
                            Text(app.label, style = MaterialTheme.typography.bodyLarge, color = t.fg, modifier = Modifier.weight(1f))
                        }
                    }
                    TextButton(onClick = { pickApp = null }, modifier = Modifier.align(Alignment.End).padding(end = 12.dp, top = 4.dp)) { Text("Cancel") }
                }
            }
        }
    }
}
