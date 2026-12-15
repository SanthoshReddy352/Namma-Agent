package com.namma.agent.ui.screens

import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.namma.agent.data.b
import com.namma.agent.data.d
import com.namma.agent.data.i
import com.namma.agent.data.jsonOf
import com.namma.agent.data.o
import com.namma.agent.data.objs
import com.namma.agent.data.s
import com.namma.agent.ui.Nav
import com.namma.agent.ui.components.ListRow
import com.namma.agent.ui.components.SectionLabel
import com.namma.agent.ui.components.T
import com.namma.agent.ui.rememberActions
import com.namma.agent.ui.rememberLoaded
import com.namma.agent.ui.theme.NammaTheme
import kotlinx.serialization.json.JsonObject
import java.util.Locale

/** The brief's times, quiet hours and budget offered as choices (no typing). */
internal fun hourChoices(from: Int, to: Int, off: Boolean): List<Pair<String, String>> =
    (if (off) listOf("" to "Off") else emptyList()) + (from..to).flatMap { h -> listOf(0, 30).map { m -> String.format(Locale.US, "%02d:%02d", h, m) } }
        .map { it to it }

/**
 * Settings → Proactivity on the phone (Phase 25.4): the attention budget, quiet hours,
 * the brief's times, the daily scans and the learned weights — `/api/proactivity`,
 * the server's settings and shapes. Every change saves at once.
 */
@Composable
internal fun ProactivitySettings(nav: Nav) {
    val actions = rememberActions()
    val data = rememberLoaded { api -> api.get("/api/proactivity") }
    SubScreen("Proactivity", nav) {
        Body(data) { o ->
            val st = o.o("settings")
            val brief = st.o("brief")
            val quiet = st.o("quiet_hours")
            fun save(body: JsonObject) = actions.run(after = { data.reload() }) { api ->
                val r = api.post("/api/proactivity", body)
                if (!r.b("ok", true)) throw IllegalStateException(r.toString().take(200))
            }
            LazyColumn(contentPadding = PaddingValues(bottom = 40.dp)) {
                item {
                    Hint("Every message the agent sends on its own — routines, watchers, follow-ups, bills — is scored first. " +
                        "Urgent ones arrive now, the rest wait for your next brief. Notifications shows why each one was sent, with its score.")
                }
                item {
                    val focus = if (o.b("focus")) " · focus on (${o.s("focus_source")})" else ""
                    Text("${o.i("pushes_today")} of ${o.i("budget")} sent today · ${o.i("held")} held for the brief$focus",
                        style = MaterialTheme.typography.bodyMedium, color = NammaTheme.tokens.fgMuted, modifier = Modifier.padding(horizontal = 20.dp, vertical = 4.dp))
                }
                item { ToggleRow("Budget messages", st.b("enabled", true), "Off: everything is sent at once, and no briefs or scans run") { save(jsonOf("enabled" to it)) } }
                item {
                    ChoiceRow("Messages a day", (0..12).map { "$it" to "$it" }, "${st.i("daily_budget", 6)}", "Pushes beyond this wait for the brief") {
                        save(jsonOf("daily_budget" to it.toInt()))
                    }
                }
                item {
                    ChoiceRow("Quiet hours start", hourChoices(18, 23, off = false) + hourChoices(0, 2, off = false), quiet.s("start")) {
                        save(jsonOf("quiet_hours" to jsonOf("start" to it, "end" to quiet.s("end"))))
                    }
                }
                item {
                    ChoiceRow("Quiet hours end", hourChoices(4, 10, off = false), quiet.s("end")) {
                        save(jsonOf("quiet_hours" to jsonOf("start" to quiet.s("start"), "end" to it)))
                    }
                }
                item { SectionLabel("Brief") }
                item { ToggleRow("Morning and evening brief", brief.b("enabled", true)) { save(jsonOf("brief" to jsonOf("enabled" to it))) } }
                item { ChoiceRow("Morning", hourChoices(5, 11, off = true), brief.s("morning")) { save(jsonOf("brief" to jsonOf("morning" to it))) } }
                item { ChoiceRow("Evening", hourChoices(16, 22, off = true), brief.s("evening")) { save(jsonOf("brief" to jsonOf("evening" to it))) } }
                item {
                    // Phase 25.8: the brief's weather (Open-Meteo, keyless).
                    var place by androidx.compose.runtime.remember(brief.s("location")) { androidx.compose.runtime.mutableStateOf(brief.s("location")) }
                    androidx.compose.material3.OutlinedTextField(place, { place = it }, singleLine = true, label = { Text("Weather for (city)") },
                        supportingText = { Text("Blank: the brief goes without weather") },
                        trailingIcon = { TextButton(onClick = { save(jsonOf("brief" to jsonOf("location" to place.trim()))) }, enabled = place.trim() != brief.s("location")) { Text("Save") } },
                        modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 4.dp))
                }
                item {
                    com.namma.agent.ui.components.PillButton("Send the brief now", Modifier.padding(horizontal = 16.dp, vertical = 8.dp), outlined = false) {
                        actions.run("Brief sent — it's in Notifications") { it.post("/api/proactivity/brief", jsonOf("slot" to "morning")) }
                    }
                }
                item { SectionLabel("Daily scans (after 09:00)") }
                item { ToggleRow("Follow-ups", st.b("follow_ups", true), "Threads you started with no reply get a drafted nudge in Tasks") { save(jsonOf("follow_ups" to it)) } }
                item { ToggleRow("Commitments", st.b("commitments", true), "Promises in your mail and chats become Tasks you confirm (one model call a day)") { save(jsonOf("commitments" to it)) } }
                item { ToggleRow("Bills", st.b("bills", true), "Due dates in bill mail, in the brief and a nudge two days out") { save(jsonOf("bills" to it)) } }
                val weights = o.objs("weights")
                if (weights.isNotEmpty()) {
                    item { SectionLabel("What it learned") }
                    items(weights, key = { "w" + it.s("category") }) { w ->
                        ListRow(w.s("category").replace('_', ' ').replaceFirstChar { it.uppercase() },
                            "weight ${String.format(Locale.US, "%.2f", w.d("weight") ?: 1.0)} · useful ${(w.d("acted") ?: 0.0).toInt()} · " +
                                "not useful ${(w.d("not_useful") ?: 0.0).toInt()} · dismissed ${(w.d("dismissed") ?: 0.0).toInt()}",
                            T.AdjustmentsHorizontal, trailing = {
                                TextButton(onClick = { actions.run(after = { data.reload() }) { it.post("/api/proactivity/weights/reset", jsonOf("category" to w.s("category"))) } }) { Text("Reset") }
                            })
                    }
                }
            }
        }
    }
}

/** Settings → Integrations on the phone (Phase 25.8): Home Assistant and Telegram. Tokens are typed by the owner and sealed. */
@Composable
internal fun IntegrationsSettings(nav: Nav) {
    val actions = rememberActions()
    val t = NammaTheme.tokens
    val data = rememberLoaded { it.get("/api/device/integrations") }
    SubScreen("Integrations", nav) {
        Body(data) { st ->
            val ha = st.o("home_assistant")
            val tg = st.o("telegram")
            var haUrl by androidx.compose.runtime.remember(ha.s("url")) { androidx.compose.runtime.mutableStateOf(ha.s("url")) }
            var haToken by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf("") }
            var aliases by androidx.compose.runtime.remember(ha.o("aliases").toString()) {
                androidx.compose.runtime.mutableStateOf(ha.o("aliases").entries.joinToString("\n") { "${it.key} = ${(it.value as? kotlinx.serialization.json.JsonPrimitive)?.content.orEmpty()}" })
            }
            var chat by androidx.compose.runtime.remember(tg.s("chat_id")) { androidx.compose.runtime.mutableStateOf(tg.s("chat_id")) }
            var tgToken by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf("") }
            val hidden = androidx.compose.ui.text.input.PasswordVisualTransformation()
            LazyColumn(contentPadding = PaddingValues(bottom = 40.dp)) {
                item { SectionLabel("Home Assistant") }
                item {
                    androidx.compose.foundation.layout.Column(Modifier.padding(horizontal = 16.dp)) {
                        Text(if (ha.b("ready")) "Set up: turning devices on or off asks first." else "Your Home Assistant URL and a long-lived access token (Profile → Security).",
                            style = MaterialTheme.typography.bodySmall, color = t.fgMuted)
                        androidx.compose.material3.OutlinedTextField(haUrl, { haUrl = it }, singleLine = true, label = { Text("URL") },
                            placeholder = { Text("http://homeassistant.local:8123") }, modifier = Modifier.fillMaxWidth())
                        androidx.compose.material3.OutlinedTextField(haToken, { haToken = it }, singleLine = true, visualTransformation = hidden,
                            label = { Text(if (ha.b("has_token")) "Token (saved; type to replace)" else "Token") }, modifier = Modifier.fillMaxWidth())
                        androidx.compose.material3.OutlinedTextField(aliases, { aliases = it }, label = { Text("Names (one per line: bedroom lights = light.bedroom)") },
                            minLines = 2, modifier = Modifier.fillMaxWidth())
                        TextButton(onClick = {
                            val map = aliases.lines().mapNotNull { l -> l.split("=", limit = 2).takeIf { it.size == 2 }?.let { it[0].trim() to it[1].trim() } }
                                .filter { it.first.isNotEmpty() && it.second.isNotEmpty() }.toMap()
                            val body = buildMap<String, Any?> { put("url", haUrl.trim()); put("aliases", map); if (haToken.isNotBlank()) put("token", haToken.trim()) }
                            actions.run("Saved", after = { haToken = ""; data.reload() }) {
                                val r = it.post("/api/device/integrations", jsonOf("home_assistant" to body))
                                if (r["ok"] != null && !r.b("ok")) throw IllegalStateException(r.s("error"))
                            }
                        }) { Text("Save Home Assistant") }
                    }
                }
                item { SectionLabel("Telegram") }
                item {
                    androidx.compose.foundation.layout.Column(Modifier.padding(horizontal = 16.dp)) {
                        Text(if (tg.b("ready")) "Set up: the agent can message your chat; each message asks first."
                            else "Your own bot's token (from @BotFather) and your chat ID, so the agent can message you.",
                            style = MaterialTheme.typography.bodySmall, color = t.fgMuted)
                        androidx.compose.material3.OutlinedTextField(tgToken, { tgToken = it }, singleLine = true, visualTransformation = hidden,
                            label = { Text(if (tg.b("has_token")) "Bot token (saved; type to replace)" else "Bot token") }, modifier = Modifier.fillMaxWidth())
                        androidx.compose.material3.OutlinedTextField(chat, { chat = it }, singleLine = true, label = { Text("Chat ID") }, modifier = Modifier.fillMaxWidth())
                        TextButton(onClick = {
                            val body = buildMap<String, Any?> { put("chat_id", chat.trim()); if (tgToken.isNotBlank()) put("token", tgToken.trim()) }
                            actions.run("Saved", after = { tgToken = ""; data.reload() }) { it.post("/api/device/integrations", jsonOf("telegram" to body)) }
                        }) { Text("Save Telegram") }
                    }
                }
            }
        }
    }
}
