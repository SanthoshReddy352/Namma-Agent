package com.namma.agent.ui.screens

import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import com.namma.agent.data.a
import com.namma.agent.data.b
import com.namma.agent.data.d
import com.namma.agent.data.jsonOf
import com.namma.agent.data.o
import com.namma.agent.data.objs
import com.namma.agent.data.s
import com.namma.agent.data.strings
import com.namma.agent.ui.Nav
import com.namma.agent.ui.components.ListRow
import com.namma.agent.ui.components.SectionLabel
import com.namma.agent.ui.components.T
import com.namma.agent.ui.components.rupees
import com.namma.agent.ui.rememberActions
import com.namma.agent.ui.rememberLoaded
import kotlinx.serialization.json.JsonObject
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter

/**
 * Phase 23.5: Settings → Spending. The payment ledger, this month's total, the caps
 * the gate enforces in code, the payments kill switch, and when approvals need a
 * fingerprint (23.1). Every change saves at once.
 */
@Composable
internal fun SpendingSettings(nav: Nav) {
    val actions = rememberActions()
    val data = rememberLoaded { it.get("/api/spending") }
    SubScreen("Spending", nav) {
        Body(data) { o ->
            val caps = o.o("caps")
            fun save(body: JsonObject) = actions.run(after = { data.reload() }) { it.post("/api/spending", body) }
            LazyColumn(contentPadding = PaddingValues(bottom = 40.dp)) {
                item {
                    Hint("Payments are prepared by the agent as a card in the chat. You confirm each one with your fingerprint and pay in your own UPI app " +
                        "with your PIN — the agent never holds money or sees your PIN. These caps are checked in code before a card is even shown.")
                }
                item {
                    val month = o.d("month_spent") ?: 0.0
                    val budget = caps.d("monthly") ?: 0.0
                    Text(rupees(month) + " this month" + if (budget > 0) " of ${rupees(budget)}" else "",
                        style = MaterialTheme.typography.headlineSmall, modifier = Modifier.padding(horizontal = 20.dp, vertical = 8.dp))
                }
                item { ToggleRow("Payments on this phone", caps.b("enabled", true), "Off: the agent can't prepare any payment (kill switch)") { save(jsonOf("caps" to jsonOf("enabled" to it))) } }
                item { AmountRow("Monthly budget", caps.d("monthly") ?: 0.0, "0 = no monthly budget") { save(jsonOf("caps" to jsonOf("monthly" to it))) } }
                item { AmountRow("Most per payment", caps.d("per_payment") ?: 0.0, "0 = no cap (UPI's own limit still applies)") { save(jsonOf("caps" to jsonOf("per_payment" to it))) } }
                // Phase 23.4: guarded card checkout — off until turned on, per card and per shop.
                item { SectionLabel("Card checkout") }
                item {
                    ToggleRow("Card checkout", caps.b("card_checkout"),
                        "Pays on a shop's card page with a saved card, where a card is the only way. You approve each payment with your fingerprint and type the security code") {
                        save(jsonOf("caps" to jsonOf("card_checkout" to it)))
                    }
                }
                val cards = o.objs("vault_cards")
                val onCards = caps.a("cards").strings()
                if (cards.isEmpty()) item { Hint("No saved cards yet. Add one in Settings → Vault: number, expiry and name, and the shops it may be used on. The security code is never saved.") }
                items(cards, key = { "card" + it.s("handle") }) { c ->
                    val h = c.s("handle")
                    ToggleRow("Card ••${c.s("last4")}", h in onCards, h) { on ->
                        save(jsonOf("caps" to jsonOf("cards" to (if (on) onCards + h else onCards - h).distinct())))
                    }
                }
                item {
                    ShopsRow(caps.a("card_merchants").strings()) { list -> save(jsonOf("caps" to jsonOf("card_merchants" to list))) }
                }
                item { SectionLabel("Approvals") }
                item {
                    ChoiceRow("Confirm with fingerprint", listOf("risky" to "Sends and payments", "all" to "Every step that asks", "off" to "Only payments"),
                        o.s("approval_biometric").ifBlank { "risky" },
                        if (o.b("approval_key")) "Signed by a key in this phone's secure hardware; a tap alone can't approve" else "This Android version can't sign approvals; you confirm in the app") {
                        save(jsonOf("approval_biometric" to it))
                    }
                }
                val rows = o.objs("ledger")
                item { SectionLabel("Ledger") }
                if (rows.isEmpty()) item { Hint("No payments yet. Ask the agent to pay someone by UPI and a payment card appears in the chat.") }
                items(rows, key = { "p" + it.s("id") }) { p ->
                    val whenText = (p.d("created") ?: 0.0).let {
                        DateTimeFormatter.ofPattern("d MMM, HH:mm").withZone(ZoneId.systemDefault()).format(Instant.ofEpochSecond(it.toLong()))
                    }
                    val status = when (p.s("status")) { "success" -> "paid"; "pending" -> "not paid yet"; else -> p.s("status") }
                    ListRow("${rupees(p.d("amount") ?: 0.0)} · ${p.s("payee")}",
                        listOfNotNull(whenText, status, p.s("note").takeIf { it.isNotBlank() }, p.s("txn_id").takeIf { it.isNotBlank() }?.let { "txn $it" }).joinToString(" · "),
                        if (p.s("status") == "success") T.Receipt else T.CurrencyRupee)
                }
            }
        }
    }
}

@Composable
private fun ShopsRow(value: List<String>, onSave: (List<String>) -> Unit) {
    var text by remember(value) { mutableStateOf(value.joinToString(", ")) }
    val parsed = text.split(Regex("[,\\s]+")).map { it.trim().lowercase() }.filter { it.isNotBlank() }.distinct()
    OutlinedTextField(text, { text = it }, label = { Text("Shops allowed (sites)") },
        supportingText = { Text("Comma-separated, e.g. amazon.in, irctc.co.in. Banking, wallet, crypto and trading sites are always refused.") },
        shape = RoundedCornerShape(14.dp),
        trailingIcon = { TextButton(onClick = { onSave(parsed) }, enabled = parsed != value) { Text("Save") } },
        modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 4.dp))
}

@Composable
private fun AmountRow(label: String, value: Double, sub: String, onSave: (Double) -> Unit) {
    var text by remember(value) { mutableStateOf(if (value > 0) value.toLong().toString() else "") }
    val parsed = text.trim().ifBlank { "0" }.toDoubleOrNull()
    OutlinedTextField(text, { s -> text = s.filter { it.isDigit() }.take(9) }, singleLine = true, label = { Text("$label (₹)") },
        prefix = { Text("₹") }, supportingText = { Text(sub) }, shape = RoundedCornerShape(14.dp),
        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
        trailingIcon = { TextButton(onClick = { parsed?.let(onSave) }, enabled = parsed != null && parsed != value) { Text("Save") } },
        modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 4.dp))
}
