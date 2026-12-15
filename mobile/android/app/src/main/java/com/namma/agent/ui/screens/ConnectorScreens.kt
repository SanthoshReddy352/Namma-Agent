package com.namma.agent.ui.screens

import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Surface
import androidx.compose.ui.Alignment
import androidx.compose.ui.text.font.FontWeight
import com.namma.agent.data.JsonCodec
import com.namma.agent.data.obj
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.unit.dp
import com.namma.agent.LocalApp
import com.namma.agent.data.a
import com.namma.agent.data.b
import com.namma.agent.data.strings
import com.namma.agent.data.jsonOf
import com.namma.agent.data.o
import com.namma.agent.data.objs
import com.namma.agent.data.s
import com.namma.agent.ui.Nav
import com.namma.agent.ui.chat.DeskButton
import com.namma.agent.ui.components.ConfirmDialog
import com.namma.agent.ui.components.ListRow
import com.namma.agent.ui.components.RowGroup
import com.namma.agent.ui.components.SectionLabel
import com.namma.agent.ui.components.T
import com.namma.agent.ui.rememberActions
import com.namma.agent.ui.rememberLoaded
import com.namma.agent.ui.theme.NammaTheme
import kotlinx.coroutines.delay
import kotlinx.serialization.json.JsonObject
import java.net.URLEncoder

/** Account line under a connector: label · identity · default · health. */
internal fun connectorAccountLine(a: JsonObject): String {
    val health = a.o("health")
    val state = when {
        health.isEmpty() -> "untested"
        health.b("ok") -> "working"
        else -> "failing: ${health.s("detail")}"
    }
    return listOf(a.s("label"), a.s("identity").takeIf { it != a.s("label") } ?: "",
        if (a.b("default")) "default" else "", state).filter { it.isNotBlank() }.joinToString(" · ")
}

private fun enc(s: String) = URLEncoder.encode(s, "UTF-8")

/** The identity a connector's first account signed in as, or null while it isn't
 *  connected — read from GET /api/connectors (the chat card's live status). */
internal fun connectedIdentity(overview: JsonObject?, connector: String): String? {
    val c = overview?.objs("connectors")?.firstOrNull { it.s("id") == connector } ?: return null
    val accts = c.objs("accounts")
    if (accts.isEmpty()) return null
    val a = accts.firstOrNull { it.b("default") } ?: accts.first()
    return a.s("identity").ifBlank { a.s("label").ifBlank { a.s("id") } }
}

/** What the chat card tells the agent once (same words as the web card). */
internal fun signinReport(title: String, identity: String?, error: String?): String =
    if (error.isNullOrBlank()) "[setup] signed in to $title${if (identity.isNullOrBlank()) "" else " as $identity"}."
    else "[setup] $title sign-in failed: $error"

/** Phase 18.12: the ```signin card in the phone's chat — "Sign in to <service>", the
 *  scopes in plain words, and a live status that flips to Connected when the linked
 *  agent's callback lands (or the device code is approved). No token reaches the phone. */
@Composable
internal fun ChatSigninCard(source: String, onReport: (String) -> Unit) {
    val app = LocalApp.current
    val t = NammaTheme.tokens
    val ctx = LocalContext.current
    val spec = remember(source) { runCatching { JsonCodec.parseToJsonElement(source).obj() }.getOrNull() }
    val cid = spec?.s("connector").orEmpty()
    if (spec == null || cid.isBlank()) { Text("(a sign-in card couldn't be shown)", color = t.fgSubtle); return }
    val title = spec.s("title").ifBlank { cid }
    val mode = spec.s("mode")
    var identity by remember(source) { mutableStateOf<String?>(null) }
    var error by remember(source) { mutableStateOf("") }
    var reported by remember(source) { mutableStateOf(false) }
    var started by remember(source) { mutableStateOf(false) }
    // Live status: the agent's overview shows the account once the sign-in lands.
    LaunchedEffect(source) {
        val api = app.link.value?.api ?: return@LaunchedEffect
        identity = connectedIdentity(runCatching { api.get("/api/connectors") }.getOrNull(), cid)
        var interval = spec.s("interval").toDoubleOrNull()?.toLong() ?: 5L
        var waited = 0L
        while (identity == null && error.isBlank() && waited < 600) {
            delay(3000); waited += 3
            if (mode == "device" && spec.s("flow_id").isNotBlank() && waited % interval == 0L) {
                val r = runCatching { api.post("/api/connectors/${enc(cid)}/device/poll", jsonOf("flow_id" to spec.s("flow_id"))) }.getOrNull()
                if (r != null && !r.b("ok")) error = r.s("error").ifBlank { "the code expired" }
                if (r?.s("status") == "slow_down") interval += 5
            }
            identity = connectedIdentity(runCatching { api.get("/api/connectors") }.getOrNull(), cid)
        }
        if (started && !reported && (identity != null || error.isNotBlank())) {
            reported = true
            onReport(signinReport(title, identity, error.ifBlank { null }))
        }
    }
    Surface(shape = RoundedCornerShape(16.dp), color = t.surfaceRaised, border = BorderStroke(1.dp, t.border), modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(T.Lock, null, Modifier.size(14.dp), tint = t.accent)
                Spacer(Modifier.width(6.dp))
                Text("SIGN IN", style = MaterialTheme.typography.labelSmall, color = t.accent, fontWeight = FontWeight.SemiBold)
            }
            Text(title, style = MaterialTheme.typography.titleSmall)
            val scopes = spec.a("scopes").strings()
            if (scopes.isNotEmpty()) Text("It will be able to: " + scopes.joinToString("; "),
                style = MaterialTheme.typography.bodySmall, color = t.fgMuted)
            when {
                identity != null -> Text("✓ Connected as $identity", style = MaterialTheme.typography.labelMedium, color = t.success)
                error.isNotBlank() -> Text("Sign-in failed: $error", style = MaterialTheme.typography.bodySmall, color = t.danger)
                mode == "device" -> {
                    Text(spec.s("user_code"), style = MaterialTheme.typography.headlineSmall)
                    DeskButton("Open ${spec.s("verification_uri")} ↗") {
                        started = true
                        val u = spec.s("verification_uri_complete").ifBlank { spec.s("verification_uri") }
                        runCatching { ctx.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(u))) }
                    }
                }
                mode == "redirect" && spec.s("authorize_url").startsWith("https://") ->
                    DeskButton("Sign in to $title ↗") {
                        started = true
                        runCatching { ctx.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(spec.s("authorize_url")))) }
                    }
                else -> Text("Add the key in Settings → Connectors.", style = MaterialTheme.typography.bodySmall, color = t.fgMuted)
            }
            Text("Reads only to start; writes are a separate switch in Settings → Connectors.",
                style = MaterialTheme.typography.labelSmall, color = t.fgSubtle)
        }
    }
}

/** Settings → Connectors (Phase 18.3): sign in, accounts, read/write, test, revoke.
 *  Talks to the linked agent's Connector Hub; tokens never reach the phone's UI. */
@Composable
internal fun ConnectorsSettings(nav: Nav, focus: String? = null) {
    val actions = rememberActions()
    val t = NammaTheme.tokens
    val ctx = LocalContext.current
    val clipboard = LocalClipboardManager.current
    val app = LocalApp.current
    val data = rememberLoaded { it.get("/api/connectors") }
    var open by remember { mutableStateOf<JsonObject?>(null) }
    var device by remember { mutableStateOf<Pair<String, JsonObject>?>(null) }
    var disconnecting by remember { mutableStateOf<Pair<String, String>?>(null) }
    var label by remember { mutableStateOf("") }
    var clientId by remember { mutableStateOf("") }
    var clientSecret by remember { mutableStateOf("") }
    // Opened for one connector (Connect on the orb's page): its sign-in opens straight away, once.
    var focused by androidx.compose.runtime.saveable.rememberSaveable { mutableStateOf(focus.isNullOrBlank()) }
    LaunchedEffect(data.value) {
        if (focused) return@LaunchedEffect
        val c = data.value?.objs("connectors")?.firstOrNull { it.s("id") == focus } ?: return@LaunchedEffect
        focused = true
        open = c; label = ""; clientId = ""
    }
    // Back from a browser sign-in: show the new account.
    androidx.lifecycle.compose.LifecycleEventEffect(androidx.lifecycle.Lifecycle.Event.ON_RESUME) { data.reload() }

    fun startSignIn(c: JsonObject, useDevice: Boolean) {
        actions.run(after = { data.reload() }) { api ->
            val r = api.post("/api/connectors/${enc(c.s("id"))}/connect", jsonOf("label" to label, "device" to useDevice))
            if (!r.b("ok")) throw IllegalStateException(r.s("error").ifBlank { "Couldn't start the sign-in" })
            when (r.s("mode")) {
                // Phase 25.5 (D-11): a Custom Tab, so the sign-in returns to the app (namma://oauth/…); a plain browser otherwise.
                "redirect" -> runCatching { androidx.browser.customtabs.CustomTabsIntent.Builder().build().launchUrl(ctx, Uri.parse(r.s("authorize_url"))) }
                    .recoverCatching { ctx.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(r.s("authorize_url")))) }
                "device" -> device = c.s("id") to r
            }
        }
    }

    SubScreen("Connectors", nav) {
        Body(data) { v ->
            val list = v.objs("connectors")
            LazyColumn(contentPadding = PaddingValues(bottom = 40.dp)) {
                item {
                    Text("Sign in once; the assistant uses the service without seeing a token. Each account keeps its own sign-in. Writes stay off until you turn them on, and each one still asks.",
                        style = MaterialTheme.typography.bodySmall, color = t.fgMuted, modifier = Modifier.padding(16.dp))
                }
                listOf("Connected" to list.filter { it.b("connected") }, "Available" to list.filter { !it.b("connected") })
                    .forEach { (title, rows) ->
                        if (rows.isNotEmpty()) {
                            item { SectionLabel(title) }
                            item {
                                RowGroup {
                                    rows.forEach { c ->
                                        val badge = if (c.b("mcp")) " · MCP" else if (c.b("custom")) " · custom" else ""
                                        val accts = c.objs("accounts")
                                        ListRow(c.s("title") + badge,
                                            if (accts.isEmpty()) (if (c.b("needs_client")) "Needs an OAuth app first" else c.s("description"))
                                            else accts.joinToString("\n") { connectorAccountLine(it) },
                                            T.Plug, onClick = { open = c; label = ""; clientId = "" }, maxSubtitleLines = 4)
                                    }
                                }
                            }
                        }
                    }
            }
        }
    }

    open?.let { c ->
        val id = c.s("id")
        AlertDialog(onDismissRequest = { open = null }, title = { Text(c.s("title")) },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    ToggleRow("Read", c.b("read", true), "Tools that only read") { on ->
                        actions.run(after = { data.reload(); open = null }) { it.patch("/api/connectors/${enc(id)}", jsonOf("read" to on)) }
                    }
                    ToggleRow("Write", c.b("write"), "Tools that change things — each asks") { on ->
                        actions.run(after = { data.reload(); open = null }) { it.patch("/api/connectors/${enc(id)}", jsonOf("write" to on)) }
                    }
                    c.objs("accounts").forEach { a ->
                        ListRow(connectorAccountLine(a), null, null, trailing = {
                            IconButton(onClick = { disconnecting = id to a.s("id") }) { Icon(T.Trash, "Disconnect ${a.s("label")}", tint = t.fgSubtle) }
                        }, onClick = {
                            actions.run(after = { data.reload() }) { api ->
                                val r = api.post("/api/connectors/${enc(id)}/test", jsonOf("account" to a.s("id")))
                                if (!r.b("ok")) throw IllegalStateException("Test failed: ${r.s("detail")}")
                            }
                        }, onClickLabel = "Test")
                    }
                    if (c.b("needs_client")) {
                        Text("${c.s("title")} needs an OAuth app of your own. Create one in its developer console and paste this redirect URI:",
                            style = MaterialTheme.typography.bodySmall)
                        TextButton(onClick = { clipboard.setText(AnnotatedString(c.s("redirect_uri"))); actions.say("Redirect URI copied") }) {
                            Text(c.s("redirect_uri"), style = MaterialTheme.typography.bodySmall)
                        }
                        if (c.s("docs_url").isNotBlank()) TextButton(onClick = {
                            runCatching { ctx.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(c.s("docs_url")))) }
                        }) { Text("Open the developer console ↗") }
                        OutlinedTextField(clientId, { clientId = it }, label = { Text("Client ID") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                        DeskButton("Save client ID", enabled = clientId.isNotBlank()) {
                            actions.run("Saved", after = { data.reload(); open = null }) { it.patch("/api/connectors/${enc(id)}", jsonOf("client_id" to clientId.trim())) }
                        }
                        if (c.s("runs_on") == "device" && c.s("client_auth") != "none") {
                            // On the phone the secret is sealed by the Keystore (Phase 25.5); the owner types it.
                            OutlinedTextField(clientSecret, { clientSecret = it }, label = { Text(if (c.b("has_secret")) "Client secret (saved)" else "Client secret") },
                                singleLine = true, visualTransformation = androidx.compose.ui.text.input.PasswordVisualTransformation(), modifier = Modifier.fillMaxWidth())
                            DeskButton("Save client secret", enabled = clientSecret.isNotBlank()) {
                                actions.run("Saved", after = { data.reload(); open = null; clientSecret = "" }) { it.patch("/api/connectors/${enc(id)}", jsonOf("client_secret" to clientSecret.trim())) }
                            }
                        } else if (c.s("client_secret_env").isNotBlank() && c.s("client_auth") != "none")
                            Text("Then save the client secret (${c.s("client_secret_env")}) in Settings → Security → Keys.",
                                style = MaterialTheme.typography.bodySmall, color = t.fgMuted)
                    } else {
                        OutlinedTextField(label, { label = it }, label = { Text("Account name (optional)") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                        DeskButton(if (c.b("connected")) "Add another account" else "Sign in to ${c.s("title")}") { startSignIn(c, false) }
                        if (c.b("has_device_flow")) DeskButton("Sign in with a code", ghost = true) { startSignIn(c, true) }
                    }
                }
            },
            confirmButton = { TextButton(onClick = { open = null }) { Text("Close") } })
    }

    device?.let { (id, flow) ->
        var status by remember(flow) { mutableStateOf("Waiting for you to approve…") }
        LaunchedEffect(flow) {
            var interval = flow.s("interval").toDoubleOrNull()?.toLong() ?: 5L
            while (true) {
                delay(interval * 1000)
                val r = runCatching { app.link.value?.api?.post("/api/connectors/${enc(id)}/device/poll", jsonOf("flow_id" to flow.s("flow_id"))) }.getOrNull() ?: continue
                if (r.s("status") == "ok") { status = "Connected."; data.reload(); break }
                if (!r.b("ok")) { status = "Sign-in failed: ${r.s("error")}"; break }
                if (r.s("status") == "slow_down") interval += 5
            }
        }
        AlertDialog(onDismissRequest = { device = null }, title = { Text("Enter this code") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(flow.s("user_code"), style = MaterialTheme.typography.headlineMedium)
                    TextButton(onClick = {
                        val u = flow.s("verification_uri_complete").ifBlank { flow.s("verification_uri") }
                        runCatching { ctx.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(u))) }
                    }) { Text("Open ${flow.s("verification_uri")} ↗") }
                    Text(status, style = MaterialTheme.typography.bodySmall, color = t.fgMuted)
                }
            },
            confirmButton = { TextButton(onClick = { device = null }) { Text("Close") } })
    }

    disconnecting?.let { (id, acct) ->
        ConfirmDialog("Disconnect $acct?", "The saved sign-in is deleted and revoked where the service allows.", "Disconnect", destructive = true,
            onConfirm = {
                actions.run("Disconnected", after = { data.reload(); open = null }) { it.delete("/api/connectors/${enc(id)}?account=${enc(acct)}") }
                disconnecting = null
            },
            onDismiss = { disconnecting = null })
    }
}
