package com.namma.agent.ui.screens

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsFocusedAsState
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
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
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.OffsetMapping
import androidx.compose.ui.text.input.TransformedText
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import com.namma.agent.data.a
import com.namma.agent.data.jsonOf
import com.namma.agent.data.s
import com.namma.agent.data.strings
import com.namma.agent.device.DeviceVault
import com.namma.agent.ui.components.SecureField
import com.namma.agent.ui.components.SecureWindow
import com.namma.agent.ui.components.T
import com.namma.agent.ui.theme.NammaTheme
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import java.time.YearMonth
import java.util.Locale

/**
 * Adding or editing a vault entry (owner feedback 2026-12-16: the old dialog forms were
 * cramped and unclear). A full screen with one form per kind: a card shows a live card
 * preview, groups the number in fours, checks it as you type, writes the expiry as MM/YY
 * for you, and takes the sites it may be used on as chips. Secret fields are never shown
 * back; when editing, blank keeps what's saved. [save] returns an error to show, or null.
 */
@Composable
internal fun VaultEditor(existing: JsonObject?, onDismiss: () -> Unit, save: suspend (JsonObject) -> String?) {
    val t = NammaTheme.tokens
    val scope = rememberCoroutineScope()
    val editing = existing != null
    var kind by remember { mutableStateOf(existing?.s("type") ?: "card") }
    var site by remember { mutableStateOf(existing?.a("domains")?.strings()?.firstOrNull().orEmpty()) }
    var username by remember { mutableStateOf("") }
    var password by remember { mutableStateOf("") }
    var number by remember { mutableStateOf("") }
    var expiry by remember { mutableStateOf("") }
    var name by remember { mutableStateOf("") }
    var sites by remember { mutableStateOf(if (existing?.s("type") == "card") existing.a("domains").strings() else emptyList()) }
    var seed by remember { mutableStateOf("") }
    var label by remember { mutableStateOf(existing?.s("label").orEmpty()) }
    var error by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    SecureWindow()

    val numberOk = number.isEmpty() && editing || (number.length in 12..19 && DeviceVault.luhnOk(number))
    val expiryProblem = expiryProblem(expiry, required = !editing)
    val valid = when (kind) {
        "card" -> numberOk && expiryProblem == null && sites.isNotEmpty() && (editing || number.isNotEmpty())
        "login" -> site.isNotBlank() && (editing || password.isNotEmpty())
        else -> site.isNotBlank() && (editing || seed.isNotBlank())
    }

    fun submit() {
        val body = when (kind) {
            "card" -> jsonOf("type" to "card", "number" to number, "expiry" to expiry, "name" to name.trim(), "domains" to sites.joinToString(", "))
            "login" -> jsonOf("type" to "login", "domain" to site.trim(), "username" to username.trim(), "password" to password)
            else -> jsonOf("type" to "totp", "domain" to site.trim(), "seed" to seed, "label" to label.trim())
        }
        // Editing: a blank field keeps what's saved.
        val sent = if (editing) JsonObject(body.filterValues { (it as? kotlinx.serialization.json.JsonPrimitive)?.content?.isNotBlank() != false }) else body
        busy = true; error = ""
        scope.launch { error = save(sent).orEmpty(); busy = false }
    }

    Dialog(onDismissRequest = onDismiss, properties = DialogProperties(usePlatformDefaultWidth = false, decorFitsSystemWindows = false)) {
        Surface(Modifier.fillMaxSize(), color = t.bg) {
            Column(Modifier.fillMaxSize().statusBarsPadding().navigationBarsPadding().imePadding()) {
                Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.fillMaxWidth().padding(4.dp)) {
                    IconButton(onClick = onDismiss) { Icon(T.X, "Close") }
                    Text(if (editing) "Edit ${KIND_LABEL[kind] ?: kind}" else "Add to vault", style = MaterialTheme.typography.titleLarge, color = t.fg)
                }
                Column(Modifier.weight(1f).verticalScroll(rememberScrollState()).padding(horizontal = 20.dp, vertical = 8.dp),
                    verticalArrangement = Arrangement.spacedBy(18.dp)) {
                    if (!editing) Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        KindTile("Card", "Pay at checkout", T.CreditCard, kind == "card", Modifier.weight(1f)) { kind = "card"; error = "" }
                        KindTile("Login", "Sign in to a site", T.Key, kind == "login", Modifier.weight(1f)) { kind = "login"; error = "" }
                        KindTile("Code", "2-step codes", T.Clock, kind == "totp", Modifier.weight(1f)) { kind = "totp"; error = "" }
                    }
                    when (kind) {
                        "card" -> {
                            CardPreview(number, existing?.s("last4").orEmpty(), expiry.ifBlank { existing?.s("expiry").orEmpty() }, name)
                            Field(number, { v -> number = v.filter { it.isDigit() }.take(19) }, "Card number",
                                placeholder = if (editing) "Saved — type to replace" else "1234 5678 9012 3456",
                                keyboard = KeyboardType.NumberPassword, transform = CardGrouping, mono = true,
                                helper = when {
                                    number.isEmpty() -> null
                                    number.length < 12 -> "${number.length} digits so far"
                                    DeviceVault.luhnOk(number) -> "✓ Looks right · ${brand(number)}"
                                    else -> null
                                },
                                error = if (number.length >= 12 && !DeviceVault.luhnOk(number) && number.length >= 15) "That number doesn't check out. Look at it again." else null)
                            Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                                Field(expiry, { v -> expiry = formatExpiry(v, expiry) }, "Expiry", Modifier.weight(1f),
                                    placeholder = if (editing) existing?.s("expiry").orEmpty() else "MM/YY", keyboard = KeyboardType.Number, mono = true,
                                    error = if (expiry.length == 5) expiryProblem else null)
                                Field(name, { name = it }, "Name on card", Modifier.weight(1.6f), placeholder = if (editing) "unchanged" else "As printed",
                                    caps = KeyboardCapitalization.Characters)
                            }
                            SitesField(sites) { sites = it }
                            Note("The security code (CVC) is never saved. You type it each time you pay.")
                        }
                        "login" -> {
                            Field(site, { site = it }, "Site", placeholder = "amazon.in", keyboard = KeyboardType.Uri, helper = "Only this site can use this login.")
                            Field(username, { username = it }, "Username or email", placeholder = if (editing) "unchanged" else "you@example.com", keyboard = KeyboardType.Email)
                            SecureField(password, { password = it }, "Password", saved = editing, modifier = Modifier.fillMaxWidth())
                        }
                        else -> {
                            Field(site, { site = it }, "Site", placeholder = "github.com", keyboard = KeyboardType.Uri)
                            SecureField(seed, { seed = it }, "Setup key", saved = editing, supporting = "The text key the site shows next to its QR code (letters A–Z and 2–7).",
                                modifier = Modifier.fillMaxWidth())
                            Field(label, { label = it }, "Label (optional)", placeholder = "Work account")
                        }
                    }
                }
                Column(Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    if (error.isNotBlank()) Text(error.replaceFirstChar { it.uppercase() }, style = MaterialTheme.typography.bodyMedium, color = t.danger)
                    Button(onClick = { submit() }, enabled = valid && !busy,
                        colors = ButtonDefaults.buttonColors(containerColor = t.accent, contentColor = t.accentFg),
                        shape = RoundedCornerShape(16.dp), modifier = Modifier.fillMaxWidth().height(56.dp)) {
                        if (busy) CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp, color = t.accentFg)
                        else Text(if (editing) "Save changes" else "Save ${KIND_LABEL[kind]?.lowercase() ?: ""}", style = MaterialTheme.typography.titleSmall)
                    }
                }
            }
        }
    }
}

private val KIND_LABEL = mapOf("card" to "Card", "login" to "Login", "totp" to "Code")

@Composable
private fun KindTile(title: String, sub: String, icon: ImageVector, selected: Boolean, modifier: Modifier, onClick: () -> Unit) {
    val t = NammaTheme.tokens
    Column(modifier.clip(RoundedCornerShape(16.dp)).background(if (selected) t.accentWash else t.surfaceRaised)
        .border(BorderStroke(if (selected) 2.dp else 1.dp, if (selected) t.accent else t.border), RoundedCornerShape(16.dp))
        .clickable(onClick = onClick).padding(12.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Icon(icon, null, Modifier.size(22.dp), tint = if (selected) t.accent else t.fgMuted)
        Text(title, style = MaterialTheme.typography.titleSmall, color = t.fg)
        Text(sub, style = MaterialTheme.typography.labelSmall, color = t.fgMuted, maxLines = 1)
    }
}

/** A card-shaped preview: brand, the last four only, expiry and name. */
@Composable
private fun CardPreview(number: String, savedLast4: String, expiry: String, name: String) {
    val t = NammaTheme.tokens
    val last4 = number.takeLast(4).takeIf { number.length >= 4 } ?: savedLast4
    Box(Modifier.fillMaxWidth().heightIn(min = 170.dp).clip(RoundedCornerShape(20.dp))
        .background(Brush.linearGradient(listOf(t.accent, t.accent.copy(alpha = 0.6f)))).padding(20.dp)) {
        Text(brand(number).ifBlank { "Card" }, style = MaterialTheme.typography.titleSmall, color = t.accentFg, fontWeight = FontWeight.SemiBold,
            modifier = Modifier.align(Alignment.TopEnd))
        Icon(T.CreditCard, null, Modifier.size(26.dp).align(Alignment.TopStart), tint = t.accentFg)
        Column(Modifier.align(Alignment.BottomStart), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Text("•••• •••• •••• ${last4.ifBlank { "····" }}", fontFamily = FontFamily.Monospace, fontSize = 20.sp, color = t.accentFg)
            Row {
                Text(name.ifBlank { "NAME ON CARD" }.uppercase(Locale.ROOT), style = MaterialTheme.typography.labelLarge, color = t.accentFg.copy(alpha = 0.9f),
                    modifier = Modifier.weight(1f), maxLines = 1)
                Text(expiry.ifBlank { "MM/YY" }, fontFamily = FontFamily.Monospace, color = t.accentFg.copy(alpha = 0.9f))
            }
        }
    }
}

/** One labelled field, the same look as the app's secure field. */
@Composable
private fun Field(value: String, onChange: (String) -> Unit, label: String, modifier: Modifier = Modifier, placeholder: String = "",
                  keyboard: KeyboardType = KeyboardType.Text, caps: KeyboardCapitalization = KeyboardCapitalization.None,
                  transform: VisualTransformation = VisualTransformation.None, mono: Boolean = false,
                  helper: String? = null, error: String? = null, onDone: (() -> Unit)? = null) {
    val t = NammaTheme.tokens
    val source = remember { MutableInteractionSource() }
    val focused by source.collectIsFocusedAsState()
    Column(modifier, verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text(label, style = MaterialTheme.typography.labelLarge, color = t.fg)
        Box(Modifier.fillMaxWidth().heightIn(min = 56.dp).clip(RoundedCornerShape(14.dp)).background(t.surfaceSunken)
            .border(BorderStroke(if (focused) 2.dp else 1.dp, if (error != null) t.danger else if (focused) t.accent else t.border), RoundedCornerShape(14.dp))
            .padding(horizontal = 14.dp, vertical = 16.dp)) {
            if (value.isEmpty()) Text(placeholder, style = MaterialTheme.typography.bodyLarge, color = t.fgSubtle)
            BasicTextField(value, onChange, singleLine = true, interactionSource = source, visualTransformation = transform,
                textStyle = MaterialTheme.typography.bodyLarge.copy(color = t.fg, fontFamily = if (mono) FontFamily.Monospace else FontFamily.Default),
                cursorBrush = SolidColor(t.accent),
                keyboardOptions = KeyboardOptions(keyboardType = keyboard, capitalization = caps, autoCorrectEnabled = false, imeAction = ImeAction.Next),
                keyboardActions = KeyboardActions(onDone = { onDone?.invoke() }),
                modifier = Modifier.fillMaxWidth())
        }
        (error ?: helper)?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = if (error != null) t.danger else t.fgMuted) }
    }
}

/** The sites a card may be used on, as chips: type one and tap Add. */
@Composable
private fun SitesField(sites: List<String>, onChange: (List<String>) -> Unit) {
    val t = NammaTheme.tokens
    var text by remember { mutableStateOf("") }
    fun add() {
        val s = cleanSite(text)
        if (s.isNotBlank() && s !in sites) onChange(sites + s)
        text = ""
    }
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text("Shops that may use this card", style = MaterialTheme.typography.labelLarge, color = t.fg)
        if (sites.isNotEmpty()) FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            sites.forEach { s ->
                Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.clip(RoundedCornerShape(50)).background(t.accentWash)
                    .padding(start = 14.dp, end = 4.dp)) {
                    Text(s, style = MaterialTheme.typography.labelLarge, color = t.accent)
                    IconButton(onClick = { onChange(sites - s) }, modifier = Modifier.size(36.dp)) { Icon(T.X, "Remove $s", Modifier.size(16.dp), tint = t.accent) }
                }
            }
        }
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            Box(Modifier.weight(1f)) {
                Field(text, { v -> if (v.endsWith(",") || v.endsWith(" ")) { text = v.dropLast(1); add() } else text = v }, "",
                    placeholder = if (sites.isEmpty()) "amazon.in" else "Add another", keyboard = KeyboardType.Uri, onDone = { add() })
            }
            Button(onClick = { add() }, enabled = cleanSite(text).isNotBlank(), shape = RoundedCornerShape(14.dp),
                colors = ButtonDefaults.buttonColors(containerColor = t.accentWash, contentColor = t.accent),
                modifier = Modifier.padding(top = 20.dp).height(56.dp)) { Text("Add") }
        }
        Text("Only these shops can use the card. For a test shop on this phone, add 127.0.0.1.", style = MaterialTheme.typography.bodySmall, color = t.fgMuted)
    }
}

@Composable
private fun Note(text: String) {
    val t = NammaTheme.tokens
    Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(14.dp)).background(t.surfaceRaised).padding(14.dp), verticalAlignment = Alignment.CenterVertically) {
        Icon(T.Lock, null, Modifier.size(18.dp), tint = t.fgMuted)
        Spacer(Modifier.width(10.dp))
        Text(text, style = MaterialTheme.typography.bodySmall, color = t.fgMuted)
    }
}

internal fun cleanSite(raw: String): String =
    raw.trim().lowercase(Locale.ROOT).substringAfter("://").substringBefore('/').substringBefore('?').removePrefix("www.").trim(',', ' ', '.')

internal fun brand(number: String): String = when {
    number.startsWith("4") -> "Visa"
    Regex("^(5[1-5]|2(2[2-9]|[3-6]\\d|7[01]|720))").containsMatchIn(number) -> "Mastercard"
    Regex("^(60|65|81|82|508|353|356)").containsMatchIn(number) -> "RuPay"
    Regex("^3[47]").containsMatchIn(number) -> "Amex"
    else -> ""
}

/** "1", "12" → "12/", "123" → "12/3"; deleting the slash deletes the month's last digit. */
internal fun formatExpiry(input: String, before: String): String {
    val digits = input.filter { it.isDigit() }.take(4)
    if (input.length < before.length && before.endsWith("/") && !input.contains("/")) return digits.dropLast(1).let { if (it.length >= 2) it.take(2) + "/" + it.drop(2) else it }
    val fixed = if (digits.length == 1 && digits[0] > '1') "0$digits" else digits
    return when {
        fixed.length < 2 -> fixed
        fixed.length == 2 -> "$fixed/"
        else -> fixed.take(2) + "/" + fixed.drop(2)
    }
}

/** Why an MM/YY expiry won't do, or null. */
internal fun expiryProblem(expiry: String, required: Boolean, now: YearMonth = YearMonth.now()): String? {
    if (expiry.isEmpty()) return if (required) "Needed" else null
    val m = Regex("^(\\d{2})/(\\d{2})$").find(expiry) ?: return "Use MM/YY"
    val month = m.groupValues[1].toInt()
    if (month !in 1..12) return "The month is 01 to 12"
    if (YearMonth.of(2000 + m.groupValues[2].toInt(), month).isBefore(now)) return "This card has expired"
    return null
}

/** Shows a card number in groups of four (Amex 4-6-5) while it stays plain digits. */
private val CardGrouping = VisualTransformation { text ->
    val d = text.text
    val groups = if (Regex("^3[47]").containsMatchIn(d)) listOf(4, 6, 5) else listOf(4, 4, 4, 4, 3)
    // a space goes before the digit at each of these positions
    val stops = groups.runningReduce { a, b -> a + b }.filter { it in 1 until d.length }
    val out = StringBuilder()
    d.forEachIndexed { i, c -> if (i in stops) out.append(' '); out.append(c) }
    val map = object : OffsetMapping {
        override fun originalToTransformed(offset: Int) = offset + stops.count { it < offset }
        override fun transformedToOriginal(offset: Int) = (offset - stops.withIndex().count { (k, s) -> s + k < offset }).coerceIn(0, d.length)
    }
    TransformedText(AnnotatedString(out.toString()), map)
}
