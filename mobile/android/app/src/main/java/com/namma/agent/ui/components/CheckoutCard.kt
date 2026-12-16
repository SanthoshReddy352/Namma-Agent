package com.namma.agent.ui.components

import android.annotation.SuppressLint
import android.view.WindowManager
import android.webkit.CookieManager
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.systemBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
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
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.compose.ui.window.DialogWindowProvider
import androidx.webkit.JavaScriptReplyProxy
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature
import com.namma.agent.LocalApp
import com.namma.agent.data.JsonCodec
import com.namma.agent.data.a
import com.namma.agent.data.b
import com.namma.agent.data.d
import com.namma.agent.data.jsonOf
import com.namma.agent.data.obj
import com.namma.agent.data.s
import com.namma.agent.data.strings
import com.namma.agent.device.CardCheckouts
import com.namma.agent.device.CheckoutFlow
import com.namma.agent.device.CheckoutPage
import com.namma.agent.device.CheckoutRules
import com.namma.agent.device.CheckoutStop
import com.namma.agent.device.NotificationTools
import com.namma.agent.device.SealedOtp
import com.namma.agent.ui.theme.NammaTheme
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.doubleOrNull
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.atomic.AtomicLong
import java.util.concurrent.atomic.AtomicReference

/**
 * [CheckoutPage] over a WebView. `assets/checkout_agent.js` is injected at document start
 * into the shop's own page and the payment providers' frames only (origin rules), and
 * talks to the app over a WebMessageListener: one command at a time, one answer back.
 * Each frame announces itself; whether it is the top frame and which site it is come
 * from WebView, not from the page. Card values go only to the frame showing the card field.
 */
class WebCheckoutPage(private val web: WebView, private val startUrl: String, private val debug: Boolean = false) : CheckoutPage {
    private class Frame(val fid: String, val proxy: JavaScriptReplyProxy, val main: Boolean, val provider: Boolean, val seq: Long)

    private val frames = ConcurrentHashMap<String, Frame>()
    private val waiting = ConcurrentHashMap<String, CompletableDeferred<JsonObject>>()
    private val seq = AtomicLong()

    fun install(script: String) {
        val rules = CheckoutRules.originRules(startUrl)
        WebViewCompat.addWebMessageListener(web, "nammaPay", rules) { _, message, origin, isMainFrame, proxy ->
            val o = runCatching { JsonCodec.parseToJsonElement(message.data.orEmpty()).obj() }.getOrNull() ?: return@addWebMessageListener
            when (o.s("t")) {
                "hi" -> o.s("fid").takeIf { it.isNotBlank() }?.let { fid ->
                    frames[fid] = Frame(fid, proxy, isMainFrame, CheckoutRules.isProvider(origin.host.orEmpty().lowercase()), seq.incrementAndGet())
                }
                "r" -> waiting.remove(o.s("id"))?.complete(o)
            }
        }
        WebViewCompat.addDocumentStartJavaScript(web, script, rules)
    }

    private suspend fun call(f: Frame, cmd: String, args: JsonObject = JsonObject(emptyMap()), timeoutMs: Long = 2_500): JsonElement? {
        val id = UUID.randomUUID().toString()
        val d = CompletableDeferred<JsonObject>()
        waiting[id] = d
        withContext(Dispatchers.Main) { runCatching { f.proxy.postMessage(jsonOf("id" to id, "cmd" to cmd, "args" to args).toString()) } }
        val r = withTimeoutOrNull(timeoutMs) { d.await() }
        if (r == null) { waiting.remove(id); frames.remove(f.fid); return null }   // a frame that went away
        return if (r.b("ok")) r["v"] else null
    }

    private fun main(): Frame? = frames.values.filter { it.main }.maxByOrNull { it.seq }
    private fun providers(): List<Frame> = frames.values.filter { !it.main && it.provider }.sortedByDescending { it.seq }
    private fun all(): List<Frame> = listOfNotNull(main()) + providers()
    private fun JsonElement?.isTrue() = (this as? JsonPrimitive)?.booleanOrNull == true

    private var lastLog = ""

    private suspend fun states(): List<Pair<Frame, JsonObject>> = coroutineScope {
        all().map { f -> async { f to (call(f, "state") as? JsonObject) } }.awaitAll().mapNotNull { (f, s) -> s?.let { f to it } }
    }.also { st ->
        // Debug builds only: which frames are there and what each shows — sites and yes/no, never a value.
        if (debug) {
            val line = st.joinToString(" | ") { (f, s) ->
                (if (f.main) "main " else "") + CheckoutRules.host(s.s("url")) + " " +
                    listOf("number", "filled", "otp", "captcha", "ok", "failed").filter { s.b(it) }.joinToString(",") +
                    ((s.d("options") ?: 0.0).takeIf { it > 0 }?.let { " options=${it.toInt()}" } ?: "")
            }
            if (line != lastLog) { lastLog = line; android.util.Log.d("NammaCheckout", "frames: $line") }
        }
    }

    fun log(msg: String) { if (debug) android.util.Log.d("NammaCheckout", msg) }

    /** The frame showing the card-number field: a provider's frame before the shop's own page. */
    private suspend fun cardFrame(): Frame? {
        val st = states().filter { it.second.b("number") }
        return (st.firstOrNull { !it.first.main } ?: st.firstOrNull())?.first
    }

    override suspend fun url(): String = withContext(Dispatchers.Main) { web.url.orEmpty() }

    override suspend fun total(): Pair<Double?, String> {
        val o = main()?.let { call(it, "total") } as? JsonObject ?: return null to ""
        return (o["amount"] as? JsonPrimitive)?.doubleOrNull to o.s("currency")
    }

    override suspend fun text(): String = (main()?.let { call(it, "text") } as? JsonPrimitive)?.content.orEmpty()

    override suspend fun openCardForm(): Boolean {
        val until = System.currentTimeMillis() + 15_000                  // the provider's frame loads after the page
        while (System.currentTimeMillis() < until) {
            if (states().any { (f, s) -> s.b("number") || (!f.main && (s.d("options") ?: 0.0) > 0) }) break
            delay(500)
        }
        val tried = mutableListOf<String>()
        repeat(8) {
            if (states().any { it.second.b("number") }) return true
            var picked: String? = null
            for (f in providers()) {
                val k = call(f, "pickCard", jsonOf("tried" to tried.toList())) as? JsonPrimitive
                if (k != null && k.isString) { picked = k.content; break }
            }
            if (picked == null) return states().any { it.second.b("number") }
            tried += picked
            delay(1_500)
        }
        return states().any { it.second.b("number") }
    }

    override suspend fun fill(part: String, value: String): Boolean {
        val f = cardFrame() ?: return false
        return call(f, "fill", jsonOf("part" to part, "value" to value)).isTrue().also { delay(250) }
    }

    override suspend fun numberFilled(): Boolean = states().any { it.second.b("filled") }

    override suspend fun unsave(): Int = all().sumOf { (call(it, "unsave") as? JsonPrimitive)?.content?.toDoubleOrNull()?.toInt() ?: 0 }

    override suspend fun submit() {
        delay(600)                                                       // let the page take the typed code in
        val card = cardFrame()
        val order = listOfNotNull(card) + all().filter { it.fid != card?.fid }
        order.firstOrNull { f -> call(f, "pay", jsonOf("main" to f.main)).isTrue() }
            ?: throw CheckoutStop("Couldn't find the pay button; stopped.")
        repeat(16) {
            delay(500)
            val st = states()
            if (st.any { it.second.b("captcha") }) throw CheckoutStop(CAPTCHA)
            if (all().any { call(it, "noSave").isTrue() }) return          // "save this card?": always no
            if (st.any { it.second.b("otp") }) return
        }
    }

    override suspend fun otpShown(): Boolean = states().let { st -> st.isEmpty() || st.any { it.second.b("otp") } }

    override suspend fun otpNeeded(): Boolean {
        repeat(40) {
            val st = states()
            if (st.any { it.second.b("captcha") }) throw CheckoutStop(CAPTCHA)
            if (st.any { it.second.b("otp") }) return true
            if (st.any { (f, s) -> f.main && (s.b("ok") || s.b("failed")) }) return false
            delay(500)
        }
        return false
    }

    override suspend fun fillOtp(code: String) {
        val f = states().firstOrNull { it.second.b("otp") }?.first ?: throw CheckoutStop("The OTP field disappeared; stopped.")
        if (!call(f, "fillOtp", jsonOf("code" to code)).isTrue()) throw CheckoutStop("Couldn't type the code into the bank's page; stopped.")
        delay(800)                                                       // the page needs a moment before Continue
        call(f, "otpSubmit")
    }

    override suspend fun order(): JsonObject {
        var last = JsonObject(emptyMap())
        repeat(180) {                                                    // up to 3 min: the bank's own page may need the user
            (main()?.let { call(it, "order") } as? JsonObject)?.let { last = it }
            if (last.b("success") || last.b("failed")) return last
            delay(1_000)
        }
        return last
    }

    companion object {
        const val CAPTCHA = "A captcha appeared. The app doesn't solve captchas: finish this payment yourself on the shop's page, or try again later."
        fun supported(): Boolean = WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER) &&
            WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT)
    }
}

/**
 * Phase 23.4 on the phone: the `checkout` card the agent's `card_checkout` tool attaches.
 * "Review and pay" opens the shop's page on this card; the user approves the amount read
 * from that page with their fingerprint and types the CVC. The agent never sees the card.
 */
@Composable
fun CheckoutCard(source: String) {
    val t = NammaTheme.tokens
    val app = LocalApp.current
    val spec = remember(source) { runCatching { JsonCodec.parseToJsonElement(source).obj() }.getOrNull() }
    if (spec == null || spec.s("id").isBlank()) { CodeBlock("checkout", source); return }
    val id = spec.s("id")
    var row by remember(id) { mutableStateOf<JsonObject?>(null) }
    var open by remember { mutableStateOf(false) }
    fun reload() { row = runCatching { app.device.checkouts.get(id) }.getOrNull() }
    LaunchedEffect(id) { reload() }
    val status = row?.s("status").orEmpty().ifBlank { "pending" }
    val amount = row?.d("amount") ?: spec.d("amount") ?: 0.0
    val (statusText, statusColor) = when (status) {
        "success" -> ("Paid" + (row?.s("order_id")?.takeIf { it.isNotBlank() }?.let { " · order $it" } ?: "")) to t.success
        "failure" -> "The shop said the payment failed" to t.danger
        "unknown" -> "Submitted — check your bank's message or the shop" to t.warning
        "submitted", "authorized" -> "In progress" to t.warning
        else -> (row?.s("outcome")?.takeIf { it.isNotBlank() }?.let { "Not paid: $it" } ?: "") to t.fgMuted
    }

    Surface(shape = RoundedCornerShape(20.dp), color = t.surfaceRaised, border = BorderStroke(1.dp, if (status == "success") t.success.copy(alpha = 0.5f) else t.border),
        modifier = Modifier.fillMaxWidth().semantics { liveRegion = LiveRegionMode.Polite }) {
        Column(Modifier.padding(18.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Box(Modifier.size(28.dp).clip(CircleShape).background(t.accentWash), contentAlignment = Alignment.Center) {
                    Icon(T.CreditCard, null, Modifier.size(16.dp), tint = t.accent)
                }
                Spacer(Modifier.width(10.dp))
                Text("CARD CHECKOUT", style = MaterialTheme.typography.labelSmall, color = t.accent, fontWeight = FontWeight.SemiBold)
                Spacer(Modifier.weight(1f))
                if (status == "success") Text("✓ Paid", style = MaterialTheme.typography.labelMedium, color = t.success)
            }
            Text(rupees(amount), fontSize = 34.sp, fontWeight = FontWeight.SemiBold, color = t.fg)
            Text("at ${spec.s("merchant")} · card ••${spec.s("last4")}", style = MaterialTheme.typography.titleMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
            val items = spec.a("items").strings()
            if (items.isNotEmpty()) Text(items.joinToString(", "), style = MaterialTheme.typography.bodyMedium, color = t.fgMuted)
            if (statusText.isNotBlank()) Text(statusText, style = MaterialTheme.typography.bodySmall, color = statusColor)
            if (row == null) Text("This checkout belongs to the agent on your phone.", style = MaterialTheme.typography.bodySmall, color = t.fgMuted)
            if (row != null && status in CardCheckouts.PAYABLE) {
                Button(onClick = { open = true },
                    colors = ButtonDefaults.buttonColors(containerColor = t.accent, contentColor = t.accentFg),
                    shape = RoundedCornerShape(14.dp), modifier = Modifier.fillMaxWidth().heightIn(min = 54.dp)) {
                    Icon(T.Lock, null, Modifier.size(18.dp)); Spacer(Modifier.width(10.dp))
                    Text(if (status == "failure") "Try again" else "Review and pay ${rupees(amount)}", style = MaterialTheme.typography.titleSmall)
                }
                Text("Opens the shop's page here. You check the amount, approve with your fingerprint and type the card's security code. " +
                    "The app fills the card and reads your bank's code; the agent never sees them.",
                    style = MaterialTheme.typography.labelSmall, color = t.fgSubtle)
            }
        }
    }
    if (open) CheckoutSheet(id) { open = false; reload() }
}

