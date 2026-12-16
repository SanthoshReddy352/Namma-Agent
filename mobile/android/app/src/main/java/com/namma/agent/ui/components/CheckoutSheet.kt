package com.namma.agent.ui.components

import android.annotation.SuppressLint
import android.content.pm.ApplicationInfo
import android.view.WindowManager
import android.webkit.CookieManager
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.compose.ui.window.DialogWindowProvider
import com.namma.agent.LocalApp
import com.namma.agent.data.a
import com.namma.agent.data.b
import com.namma.agent.data.d
import com.namma.agent.data.s
import com.namma.agent.data.strings
import com.namma.agent.device.CheckoutFlow
import com.namma.agent.device.CheckoutRules
import com.namma.agent.device.CheckoutStop
import com.namma.agent.device.NotificationTools
import com.namma.agent.device.SealedOtp
import com.namma.agent.ui.theme.NammaTheme
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import java.util.concurrent.atomic.AtomicReference

/** The steps the user sees, in order. */
private enum class Step(val title: String) {
    Read("Amount checked on the shop's page"), Approve("Approved with your fingerprint"), Fill("Card details filled in"),
    Cvc("Security code"), Pay("Payment sent"), Bank("Bank's one-time code"), Confirm("Order confirmed"),
}

/**
 * Phase 23.4 on the phone: the checkout itself. The shop's page loads in a WebView
 * underneath, but the user sees a summary and one step at a time (owner feedback
 * 2026-12-16: the bare page "took me to another browser", the CVC entry and layout were
 * hard to use). "Show the page" lifts the summary to look at, or finish, the page.
 * No screenshots or screen recording of this window: a card number is on it.
 */
@SuppressLint("SetJavaScriptEnabled")
@Composable
internal fun CheckoutSheet(id: String, onClose: () -> Unit) {
    val t = NammaTheme.tokens
    val app = LocalApp.current
    val ctx = LocalContext.current
    val agent = app.device
    val row = remember(id) { runCatching { agent.checkouts.get(id) }.getOrNull() }
    if (row == null) { LaunchedEffect(Unit) { onClose() }; return }
    val debug = remember { (ctx.applicationInfo.flags and ApplicationInfo.FLAG_DEBUGGABLE) != 0 }
    val scope = rememberCoroutineScope()
    val script = remember { ctx.assets.open("checkout_agent.js").bufferedReader().use { it.readText() } }
    val amount = row.d("amount") ?: 0.0
    val last4 = row.s("last4")
    val site = CheckoutRules.host(row.s("url"))

    var phase by remember { mutableStateOf("loading") }      // loading · review · working · cvc · otp · confirm · done · stopped
    var step by remember { mutableStateOf(Step.Read) }
    var note by remember { mutableStateOf("Opening the shop's checkout page…") }
    var err by remember { mutableStateOf("") }
    var page by remember { mutableStateOf<WebCheckoutPage?>(null) }
    var pageAmount by remember { mutableStateOf<Double?>(null) }
    var pageCurrency by remember { mutableStateOf("") }
    var pageText by remember { mutableStateOf("") }
    var showPage by remember { mutableStateOf(false) }
    var cvc by remember { mutableStateOf("") }
    var cvcLen by remember { mutableStateOf(3) }
    var cvcAnswer by remember { mutableStateOf<CompletableDeferred<String?>?>(null) }
    var otp by remember { mutableStateOf("") }
    var typeHere by remember { mutableStateOf(false) }
    // Typed in the approval panel before the fingerprint (as Nod does); handed over once, then dropped.
    val readyCvc = remember { AtomicReference<String?>(null) }
    val typedOtp = remember { AtomicReference<String?>(null) }
    var job by remember { mutableStateOf<Job?>(null) }
    var afterPay by remember { mutableStateOf(false) }
    var result by remember { mutableStateOf<JsonObject?>(null) }
    var busy by remember { mutableStateOf(false) }

    fun close() {
        job?.takeIf { it.isActive }?.let {
            it.cancel()
            runCatching { agent.checkouts.stopped(id, "You closed the checkout.", afterPay) }
        }
        cvcAnswer?.complete(null)
        onClose()
    }

    fun run(p: WebCheckoutPage, token: String) {
        phase = "working"; step = Step.Fill
        job = scope.launch {
            try {
                result = CheckoutFlow(agent.checkouts, p).pay(id, token,
                    askCvc = { _ ->
                        cvc = ""
                        readyCvc.getAndSet(null) ?: run {
                            val d = CompletableDeferred<String?>()
                            cvcAnswer = d; phase = "cvc"; step = Step.Cvc; showPage = false
                            d.await().also { cvcAnswer = null; cvc = ""; phase = "working" }
                        }
                    },
                    bankMessages = { since -> NotificationTools(ctx).sealedOtpTexts(since).map { SealedOtp.Msg(it.from, it.text, it.time / 1000.0) } },
                    typedOtp = { typedOtp.getAndSet(null) },
                    status = { s ->
                        note = s; p.log("step: $s")
                        when {
                            s.startsWith("Paying") -> { afterPay = true; step = Step.Pay; phase = "working" }
                            s.startsWith("Waiting for your bank") -> { step = Step.Bank; phase = "otp"; otp = ""; typeHere = false; showPage = true }
                            s.startsWith("Entering the bank") -> phase = "working"
                            s.startsWith("Waiting for the shop") -> { step = Step.Confirm; phase = "confirm" }
                        }
                    })
                phase = "done"; showPage = false
            } catch (e: CancellationException) {
                throw e
            } catch (e: CheckoutStop) {
                err = e.message.orEmpty(); phase = "stopped"; showPage = false; p.log("stopped: $err")
            } catch (e: Exception) {
                err = "Card checkout stopped: ${e.message ?: e.javaClass.simpleName}"
                runCatching { agent.checkouts.stopped(id, err, afterPay) }
                phase = "stopped"; showPage = false; p.log("stopped: $err")
            }
        }
    }

    fun approve() {
        val p = page ?: return
        if (cvc.length != cvcLen) return
        readyCvc.set(cvc)
        busy = true; err = ""
        scope.launch {
            try {
                val ch = agent.checkouts.challenge(id, p.url(), pageAmount, pageCurrency, pageText)
                if (!ch.b("ok")) { err = ch.s("error"); return@launch }
                when (val s = signWithBiometric(ctx, "Pay ${rupees(amount)}", "at $site · card ••$last4", ch.s("message"))) {
                    is Signed.Ok -> {
                        val a = agent.checkouts.authorize(id, ch.s("nonce"), s.signature)
                        if (a.b("ok")) run(p, a.s("token")) else err = a.s("error").ifBlank { "Couldn't approve the payment." }
                    }
                    Signed.Cancelled -> readyCvc.set(null)
                    is Signed.Unavailable -> { readyCvc.set(null); err = s.reason }
                }
            } finally { busy = false; if (phase == "review" && err.isNotBlank()) readyCvc.set(null) }
        }
    }

    LaunchedEffect(page) {
        val p = page ?: return@LaunchedEffect
        val until = System.currentTimeMillis() + 25_000
        var read: Pair<Double?, String> = null to ""
        while (System.currentTimeMillis() < until) {
            read = p.total()
            if (read.first != null) break
            delay(700)
        }
        pageAmount = read.first; pageCurrency = read.second; pageText = p.text()
        p.log("page amount read: ${read.first != null}")
        if (phase == "loading") { phase = "review"; step = Step.Approve }
    }
    // Nothing the app can do on the bank's page: after a moment, show it so the user can finish there.
    LaunchedEffect(phase) { if (phase == "confirm") { delay(6_000); if (phase == "confirm") showPage = true } }

    Dialog(onDismissRequest = { close() }, properties = DialogProperties(usePlatformDefaultWidth = false, dismissOnClickOutside = false, decorFitsSystemWindows = false)) {
        val view = LocalView.current
        DisposableEffect(view) {
            (view.parent as? DialogWindowProvider)?.window?.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
            onDispose { }
        }
        Surface(Modifier.fillMaxSize(), color = t.bg) {
            Column(Modifier.fillMaxSize().statusBarsPadding().navigationBarsPadding().imePadding()) {
                // ── top bar ──
                Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.fillMaxWidth().padding(start = 4.dp, end = 8.dp, top = 4.dp, bottom = 4.dp)) {
                    IconButton(onClick = { close() }) { Icon(T.X, "Close") }
                    Column(Modifier.weight(1f)) {
                        Text("Card checkout", style = MaterialTheme.typography.titleMedium, color = t.fg)
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Icon(T.Lock, null, Modifier.size(12.dp), tint = t.success)
                            Spacer(Modifier.width(4.dp))
                            Text(site, style = MaterialTheme.typography.labelSmall, color = t.fgSubtle, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        }
                    }
                    if (phase != "loading") TextButton(onClick = { showPage = !showPage }) { Text(if (showPage) "Hide the page" else "Show the page") }
                }

                // ── the page underneath, the summary on top ──
                Box(Modifier.weight(1f).fillMaxWidth()) {
                    AndroidView(factory = { c ->
                        WebView(c).apply {
                            settings.javaScriptEnabled = true
                            settings.domStorageEnabled = true
                            settings.setSupportMultipleWindows(false)
                            CookieManager.getInstance().setAcceptThirdPartyCookies(this, true)
                            webViewClient = object : WebViewClient() {
                                // Stay on the web: no intent://, upi:// or app links out of the checkout.
                                override fun shouldOverrideUrlLoading(v: WebView, r: WebResourceRequest): Boolean = r.url.scheme !in setOf("http", "https")
                            }
                            if (!WebCheckoutPage.supported()) {
                                err = "This phone's Android System WebView is too old for card checkout. Update it from the Play Store and try again."
                                phase = "stopped"
                            } else {
                                val p = WebCheckoutPage(this, row.s("url"), debug)
                                p.install(script)
                                loadUrl(row.s("url"))
                                page = p
                            }
                        }
                    }, onRelease = { it.stopLoading(); it.destroy() }, modifier = Modifier.fillMaxSize())

                    if (!showPage) Surface(Modifier.fillMaxSize(), color = t.bg) {
                        Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 20.dp, vertical = 8.dp),
                            verticalArrangement = Arrangement.spacedBy(18.dp)) {
                            PayCard(amount, site, last4, row.a("items").strings().joinToString(", ").ifBlank { null })
                            Steps(step, phase, pageAmount, amount)
                        }
                    }
                    if (showPage && phase in setOf("confirm", "otp")) Surface(color = t.warning.copy(alpha = 0.95f), modifier = Modifier.fillMaxWidth().align(Alignment.TopCenter)) {
                        Text(if (phase == "otp") "You have control: finish the bank's step on this page." else "Finish anything the bank's page asks for. The app is waiting for the shop to confirm.",
                            style = MaterialTheme.typography.bodySmall, color = Color.Black, modifier = Modifier.padding(horizontal = 16.dp, vertical = 8.dp))
                    }
                }

                // ── the one thing to do now ──
                Surface(color = t.surfaceRaised, shape = RoundedCornerShape(topStart = 24.dp, topEnd = 24.dp), modifier = Modifier.fillMaxWidth()) {
                    Column(Modifier.padding(start = 20.dp, end = 20.dp, top = 18.dp, bottom = 14.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                        when (phase) {
                            "loading", "working" -> Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.heightIn(min = 48.dp)) {
                                CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp, color = t.accent)
                                Spacer(Modifier.width(14.dp))
                                Text(if (phase == "loading") (if (page != null) "Reading the amount on the shop's page…" else note) else note,
                                    style = MaterialTheme.typography.bodyLarge, color = t.fg)
                            }
                            "review" -> {
                                val pa = pageAmount
                                val matches = pa != null && Math.abs(pa - amount) < 0.005 && (pageCurrency.isBlank() || pageCurrency.equals(row.s("currency"), true))
                                if (!matches) Text(if (pa == null) "Couldn't read the amount on the shop's page, so it can't be paid here. Tap “Show the page” to look."
                                    else "The shop's page shows ${rupees(pa)}, not ${rupees(amount)}. Don't pay; ask the agent again.",
                                    style = MaterialTheme.typography.bodyMedium, color = t.danger)
                                if (matches) {
                                    Row(verticalAlignment = Alignment.CenterVertically) {
                                        Text("Security code of card ••$last4", style = MaterialTheme.typography.titleSmall, color = t.fg, modifier = Modifier.weight(1f))
                                        TextButton(onClick = { cvcLen = if (cvcLen == 3) 4 else 3; cvc = "" }) { Text(if (cvcLen == 3) "4 digits?" else "3 digits?") }
                                    }
                                    CodeBoxes(cvc, { cvc = it }, cvcLen, "Security code", secret = true, autoFocus = true, onDone = { approve() })
                                }
                                PrimaryButton(if (busy) "Waiting for your fingerprint…" else "Pay ${rupees(amount)}", T.Fingerprint,
                                    enabled = matches && !busy && cvc.length == cvcLen) { approve() }
                                Text("Used once for this payment, never saved. Your fingerprint approves ${rupees(amount)} at $site, once.",
                                    style = MaterialTheme.typography.labelMedium, color = t.fgSubtle, textAlign = TextAlign.Center, modifier = Modifier.fillMaxWidth())
                            }
                            "cvc" -> {
                                Text("Security code", style = MaterialTheme.typography.titleMedium, color = t.fg)
                                Text("The ${cvcLen} digits on the back of card ••$last4. Used once for this payment, never saved.",
                                    style = MaterialTheme.typography.bodySmall, color = t.fgMuted)
                                CodeBoxes(cvc, { cvc = it }, cvcLen, "Security code", secret = true,
                                    onDone = { if (cvc.length == cvcLen) cvcAnswer?.complete(cvc) })
                                PrimaryButton("Pay ${rupees(amount)}", T.Lock, enabled = cvc.length == cvcLen) { cvcAnswer?.complete(cvc) }
                                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                                    TextButton(onClick = { cvcAnswer?.complete(null) }) { Text("Cancel") }
                                    TextButton(onClick = { cvcLen = if (cvcLen == 3) 4 else 3; cvc = "" }) { Text(if (cvcLen == 3) "My card has 4 digits" else "My card has 3 digits") }
                                }
                            }
                            "otp" -> {
                                Text("You have control", style = MaterialTheme.typography.titleMedium, color = t.fg)
                                Row(verticalAlignment = Alignment.CenterVertically) {
                                    CircularProgressIndicator(Modifier.size(14.dp), strokeWidth = 2.dp, color = t.accent)
                                    Spacer(Modifier.width(10.dp))
                                    Text("Type your bank's code on the page above. The app also watches for the bank's message and carries on by itself.",
                                        style = MaterialTheme.typography.bodySmall, color = t.fgMuted)
                                }
                                if (!typeHere) TextButton(onClick = { typeHere = true }) { Text("Type the code here instead") }
                                else {
                                    CodeBoxes(otp, { otp = it }, 6, "Bank's one-time code", secret = false,
                                        onDone = { if (otp.length == 6) { typedOtp.set(otp); phase = "working"; note = "Entering the bank's code…" } })
                                    PrimaryButton("Continue", null, enabled = otp.length == 6) { typedOtp.set(otp); phase = "working"; note = "Entering the bank's code…"; showPage = false }
                                }
                            }
                            "confirm" -> Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.heightIn(min = 48.dp)) {
                                CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp, color = t.accent)
                                Spacer(Modifier.width(14.dp))
                                Text("Waiting for the shop to confirm. If the bank's page asks for anything, finish it there.",
                                    style = MaterialTheme.typography.bodyMedium, color = t.fg)
                            }
                            "done" -> {
                                val r = result
                                val (text, color) = when (r?.s("status")) {
                                    "success" -> ("Paid ${rupees(amount)}" + (r.s("order_id").takeIf { it.isNotBlank() }?.let { " · order $it" } ?: "")) to t.success
                                    "failure" -> "The shop said the payment failed. No order was placed." to t.danger
                                    else -> "Sent, but the shop didn't confirm it. Check your bank's message or the shop's order page." to t.warning
                                }
                                Text(text, style = MaterialTheme.typography.titleMedium, color = color)
                                PrimaryButton("Done", null) { close() }
                            }
                            else -> {
                                Text(err.ifBlank { "Stopped." }, style = MaterialTheme.typography.bodyMedium, color = t.danger)
                                PrimaryButton("Close", null) { close() }
                            }
                        }
                        if (err.isNotBlank() && phase == "review") Text(err, style = MaterialTheme.typography.bodySmall, color = t.danger)
                    }
                }
            }
        }
    }
}

@Composable
private fun PrimaryButton(text: String, icon: androidx.compose.ui.graphics.vector.ImageVector?, enabled: Boolean = true, onClick: () -> Unit) {
    val t = NammaTheme.tokens
    Button(onClick = onClick, enabled = enabled,
        colors = ButtonDefaults.buttonColors(containerColor = t.accent, contentColor = t.accentFg),
        shape = RoundedCornerShape(16.dp), modifier = Modifier.fillMaxWidth().height(56.dp)) {
        if (icon != null) { Icon(icon, null, Modifier.size(20.dp)); Spacer(Modifier.width(10.dp)) }
        Text(text, style = MaterialTheme.typography.titleSmall)
    }
}

/** The payment at a glance: a card-shaped summary. */
@Composable
private fun PayCard(amount: Double, site: String, last4: String, items: String?) {
    val t = NammaTheme.tokens
    Box(Modifier.fillMaxWidth().clip(RoundedCornerShape(22.dp))
        .background(Brush.linearGradient(listOf(t.accent, t.accent.copy(alpha = 0.72f))))
        .padding(22.dp)) {
        Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text("You pay", style = MaterialTheme.typography.labelMedium, color = t.accentFg.copy(alpha = 0.8f))
            Text(rupees(amount), fontSize = 36.sp, fontWeight = FontWeight.SemiBold, color = t.accentFg)
            Text("at $site", style = MaterialTheme.typography.titleSmall, color = t.accentFg)
            if (items != null) Text(items, style = MaterialTheme.typography.bodySmall, color = t.accentFg.copy(alpha = 0.85f), maxLines = 2, overflow = TextOverflow.Ellipsis)
            Spacer(Modifier.height(10.dp))
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(T.CreditCard, null, Modifier.size(18.dp), tint = t.accentFg)
                Spacer(Modifier.width(8.dp))
                Text("•••• •••• •••• $last4", fontFamily = FontFamily.Monospace, fontSize = 16.sp, color = t.accentFg)
            }
        }
    }
}

/** Where the payment is: done, now, and still to come. */
@Composable
private fun Steps(now: Step, phase: String, pageAmount: Double?, amount: Double) {
    val t = NammaTheme.tokens
    val finished = phase == "done"
    val stopped = phase == "stopped"
    Column(verticalArrangement = Arrangement.spacedBy(0.dp)) {
        Step.entries.forEach { s ->
            val done = finished || s.ordinal < now.ordinal
            val current = !finished && s == now
            Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.fillMaxWidth().padding(vertical = 9.dp)) {
                Box(Modifier.size(28.dp).clip(CircleShape).background(when {
                    done -> t.success.copy(alpha = 0.18f); current && stopped -> t.danger.copy(alpha = 0.18f)
                    current -> t.accentWash; else -> t.surfaceSunken
                }), contentAlignment = Alignment.Center) {
                    when {
                        done -> Icon(T.Check, null, Modifier.size(16.dp), tint = t.success)
                        current && stopped -> Icon(T.X, null, Modifier.size(16.dp), tint = t.danger)
                        current -> CircularProgressIndicator(Modifier.size(14.dp), strokeWidth = 2.dp, color = t.accent)
                        else -> Text("${s.ordinal + 1}", style = MaterialTheme.typography.labelSmall, color = t.fgSubtle)
                    }
                }
                Spacer(Modifier.width(14.dp))
                Column(Modifier.weight(1f)) {
                    Text(s.title, style = MaterialTheme.typography.bodyLarge, color = if (done || current) t.fg else t.fgSubtle,
                        fontWeight = if (current) FontWeight.SemiBold else FontWeight.Normal)
                    if (s == Step.Read && pageAmount != null) Text(
                        if (Math.abs(pageAmount - amount) < 0.005) "The page shows ${rupees(pageAmount)}" else "The page shows ${rupees(pageAmount)} — doesn't match",
                        style = MaterialTheme.typography.bodySmall, color = if (Math.abs(pageAmount - amount) < 0.005) t.fgMuted else t.danger)
                }
            }
        }
    }
}
