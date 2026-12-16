package com.namma.agent.device

import com.namma.agent.data.JsonCodec
import com.namma.agent.data.a
import com.namma.agent.data.jsonOf
import com.namma.agent.data.obj
import com.namma.agent.data.objs
import com.namma.agent.data.s
import com.namma.agent.data.strings
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import java.nio.ByteBuffer
import java.security.MessageDigest
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec

/**
 * The phone's own vault (Phase 17.5, on-device mode): the same typed entries and
 * handles as the server's `core/vault.py` — login, card (no CVC, ever), one-time
 * code — sealed with a non-exportable Android Keystore key ([TokenVault]).
 *
 * The phone agent sees handles only (`vault_list`). What it can do with one is put
 * a username or a current one-time code on the clipboard for the user
 * (`vault_copy`): the value never enters the model's context. The phone has no
 * browser fill yet, so passwords and card numbers stay sealed.
 *
 * Storage: the values-free index under `vault_index`, each sealed entry under
 * `vault_entry_<sha256>` in the agent's key-value table.
 */
class DeviceVault(private val kv: Kv, private val sealer: Sealer) {

    interface Kv {
        fun get(key: String): String?
        fun put(key: String, value: String)
    }

    interface Sealer {
        fun seal(plain: String): String
        fun open(sealed: String): String
    }

    class VaultError(message: String) : Exception(message)

    private val lock = Any()

    fun list(): List<JsonObject> = index().values.sortedBy { it.s("handle") }

    /** What the model may see: handle, type, domains, masked username, label, last four. */
    fun handles(): List<JsonObject> = list().map { e ->
        jsonOf(*listOf("handle", "type", "username", "label", "last4").filter { e.s(it).isNotBlank() }
            .map { it to e.s(it) }.toTypedArray(), "domains" to e.a("domains"),
            "copyable" to COPYABLE[e.s("type")].orEmpty())
    }

    fun add(body: JsonObject): JsonObject = synchronized(lock) {
        val kind = body.s("type").trim().lowercase()
        val (entry, domains, public) = build(kind, body)
        val idx = index()
        val handle = freeHandle(idx.keys, base(kind, entry, domains))
        kv.put(key(handle), sealer.seal(entry.toString()))
        val meta = jsonOf("handle" to handle, "type" to kind, "domains" to domains,
            "created" to System.currentTimeMillis() / 1000.0, "fills" to emptyList<Any>()) + public
        save(idx + (handle to meta))
        meta
    }

    /** Blank secret fields keep the stored value; the handle moves only if the site does. */
    fun update(handle: String, body: JsonObject): JsonObject = synchronized(lock) {
        val idx = index()
        val meta = idx[handle] ?: throw VaultError("no vault entry $handle")
        val kind = meta.s("type")
        val old = entry(handle)
        val merged = asInput(kind, old).toMutableMap()
        for ((k, v) in body) {
            if (k == "type") continue
            val text = (v as? JsonPrimitive)?.content
            if (text != null && text.isBlank() && k in SECRET[kind].orEmpty()) continue
            merged[k] = v
        }
        val (entry, domains, public) = build(kind, JsonObject(merged))
        val newHandle = if (base(kind, entry, domains) == handle.replace(Regex("-\\d+$"), "")) handle
            else freeHandle(idx.keys - handle, base(kind, entry, domains))
        kv.put(key(newHandle), sealer.seal(entry.toString()))
        if (newHandle != handle) kv.put(key(handle), "")
        val keep = meta.filterKeys { it in setOf("created", "fills") }
        val updated = JsonObject(keep) + jsonOf("handle" to newHandle, "type" to kind, "domains" to domains,
            "updated" to System.currentTimeMillis() / 1000.0) + public
        save(idx - handle + (newHandle to updated))
        updated
    }

    fun delete(handle: String): Boolean = synchronized(lock) {
        val idx = index()
        if (handle !in idx) return false
        kv.put(key(handle), "")
        save(idx - handle)
        true
    }

    /**
     * The value to put on the clipboard: a login's username or a one-time code's
     * current code. Recorded in the entry's history. Anything else is refused.
     */
    fun copyValue(handleField: String, nowSec: Long = System.currentTimeMillis() / 1000): Pair<String, String> {
        val (handle, field0) = parse(handleField)
        val meta = index()[handle] ?: throw VaultError("no vault entry $handle — vault_list shows the handles")
        val kind = meta.s("type")
        val field = field0.ifBlank { if (kind == "totp") "code" else "username" }
        if (field !in COPYABLE[kind].orEmpty()) {
            record(handle, field, false, "only a username or a one-time code can be copied on the phone")
            throw VaultError("$handle#$field can't be copied — only ${COPYABLE[kind].orEmpty().joinToString(" or ").ifBlank { "nothing" }} " +
                "from a ${kind}. Passwords and card numbers stay sealed.")
        }
        val e = entry(handle)
        val value = when (field) {
            "code" -> totpCode(e.s("seed"), nowSec)
            else -> e.s(field)
        }
        if (value.isBlank()) throw VaultError("$handle has no $field saved")
        record(handle, field, true, "")
        return value to (meta.a("domains").strings().firstOrNull() ?: "")
    }

    // ── internals ───────────────────────────────────────────────────────────

    /**
     * Phase 23.4: a card's number, expiry and name for the sealed fill step of a card
     * checkout ([CardCheckouts.openCard], after a fingerprint-signed approval). Never
     * reaches the model, the transcript or the logs; the fill is recorded.
     */
    internal fun cardForCheckout(handle: String, site: String): JsonObject {
        val meta = index()[handle] ?: throw VaultError("no vault entry $handle")
        if (meta.s("type") != "card") throw VaultError("$handle isn't a card")
        val e = entry(handle)
        record(handle, "number", true, "card checkout at $site")
        return e
    }

    private fun record(handle: String, field: String, ok: Boolean, reason: String): Unit = synchronized(lock) {
        val idx = index()
        val meta = idx[handle] ?: return
        val fills = (listOf(jsonOf("at" to System.currentTimeMillis() / 1000.0, "domain" to "clipboard",
            "field" to field, "ok" to ok, "reason" to reason)) + meta.objs("fills")).take(20)
        save(idx + (handle to (meta + jsonOf("fills" to fills))))
    }

    private fun entry(handle: String): JsonObject {
        val sealed = kv.get(key(handle)).orEmpty()
        val plain = if (sealed.isBlank()) "" else sealer.open(sealed)
        if (plain.isBlank()) throw VaultError("$handle can't be opened on this phone (its key is gone)")
        return JsonCodec.parseToJsonElement(plain).obj()
    }

    private fun index(): Map<String, JsonObject> =
        runCatching { JsonCodec.parseToJsonElement(kv.get(INDEX).orEmpty()).obj() }.getOrNull()
            ?.mapValues { it.value.obj() } ?: emptyMap()

    private fun save(idx: Map<String, JsonObject>) = kv.put(INDEX, JsonObject(idx).toString())

    private fun key(handle: String): String =
        "vault_entry_" + MessageDigest.getInstance("SHA-256").digest(handle.toByteArray()).joinToString("") { "%02x".format(it) }.take(24)

    private fun freeHandle(taken: Set<String>, base: String): String {
        var h = base
        var n = 2
        while (h in taken) h = "$base-${n++}"
        return h
    }

    private fun base(kind: String, e: JsonObject, domains: List<String>) =
        if (kind == "card") "vault://card/${e.s("number").takeLast(4)}" else "vault://${domains.first()}/$kind"

    private fun asInput(kind: String, e: JsonObject): Map<String, kotlinx.serialization.json.JsonElement> = when (kind) {
        "login" -> mapOf("domain" to e["domain"], "username" to e["username"], "password" to e["password"])
        "card" -> mapOf("number" to e["number"], "expiry" to e["expiry"], "name" to e["name"], "domains" to e["domains"])
        else -> mapOf("domain" to e["domain"], "seed" to e["seed"], "label" to e["label"])
    }.filterValues { it != null }.mapValues { it.value!! }

    private fun build(kind: String, b: JsonObject): Triple<JsonObject, List<String>, JsonObject> {
        if (kind !in TYPES) throw VaultError("type must be one of ${TYPES.joinToString()}")
        if (b.keys.any { CVC.matches(it) }) throw VaultError("a card's security code (CVC) is never stored — you type it yourself at checkout")
        return when (kind) {
            "login" -> {
                val domain = normDomain(b.s("domain"))
                val password = b.s("password")
                if (password.isEmpty()) throw VaultError("a login needs a password")
                val user = b.s("username").trim()
                Triple(jsonOf("type" to kind, "domain" to domain, "username" to user, "password" to password),
                    listOf(domain), jsonOf("username" to mask(user)))
            }
            "card" -> {
                val num = b.s("number").filter { it.isDigit() }
                if (num.length !in 12..19 || !luhnOk(num)) throw VaultError("that card number isn't valid")
                val m = Regex("^(\\d{1,2})\\s*/\\s*(\\d{2}|\\d{4})$").find(b.s("expiry").trim())
                    ?: throw VaultError("expiry must look like MM/YY")
                val month = m.groupValues[1].toInt()
                if (month !in 1..12) throw VaultError("expiry must look like MM/YY")
                val raw = (b["domains"] as? JsonArray)?.strings() ?: b.s("domains").ifBlank { b.s("domain") }.split(Regex("[,\\s]+"))
                val domains = raw.filter { it.isNotBlank() }.map { normDomain(it) }.toSortedSet().toList()
                if (domains.isEmpty()) throw VaultError("say which sites may use this card (e.g. amazon.in)")
                val expiry = "%02d/%s".format(month, m.groupValues[2].takeLast(2))
                Triple(jsonOf("type" to kind, "number" to num, "expiry" to expiry, "name" to b.s("name").trim(), "domains" to domains),
                    domains, jsonOf("last4" to num.takeLast(4), "expiry" to expiry))
            }
            else -> {
                val domain = normDomain(b.s("domain"))
                val seed = b.s("seed").filterNot { it.isWhitespace() }.uppercase()
                if (seed.isEmpty() || runCatching { totpCode(seed, 0) }.isFailure) throw VaultError("that one-time-code seed isn't valid base32")
                Triple(jsonOf("type" to kind, "domain" to domain, "seed" to seed, "label" to b.s("label").trim()),
                    listOf(domain), jsonOf("label" to b.s("label").trim()))
            }
        }
    }

    companion object {
        const val INDEX = "vault_index"
        val TYPES = listOf("login", "card", "totp")
        private val SECRET = mapOf("login" to setOf("password"), "card" to setOf("number"), "totp" to setOf("seed"))
        val COPYABLE = mapOf("login" to listOf("username"), "totp" to listOf("code"), "card" to emptyList())
        private val CVC = Regex("^(cvc|cvv|cvv2|csc|cid|security_?code|card_?code)$", RegexOption.IGNORE_CASE)

        fun parse(value: String): Pair<String, String> {
            val m = Regex("^(vault://[^/#\\s]+/[a-z0-9]+(?:-\\d+)?)(?:#([a-z_]+))?$").find(value.trim())
                ?: throw VaultError("not a vault handle: '$value'")
            return m.groupValues[1] to m.groupValues[2]
        }

        fun normDomain(raw: String): String {
            var d = raw.trim().lowercase().substringAfter("://").substringBefore('/').substringBefore(':').trimEnd('.')
            if (d.startsWith("www.")) d = d.removePrefix("www.")
            // A shop on this phone itself (a test shop) or an IP address stays as it is: "127.0.0.1" was cut to "0.1".
            if (d == "localhost" || Regex("^\\d{1,3}(\\.\\d{1,3}){3}$").matches(d)) return d
            if (d.isBlank() || '.' !in d) throw VaultError("give the site, like amazon.in")
            val parts = d.split('.')
            val twoLevel = parts.size >= 3 && parts[parts.size - 2] in setOf("co", "com", "net", "org", "gov", "ac", "edu")
            return parts.takeLast(if (twoLevel) 3 else 2).joinToString(".")
        }

        fun mask(s: String): String {
            if (s.isBlank()) return ""
            val at = s.indexOf('@')
            return if (at > 0) s.take(1) + "•••" + s.substring(at) else s.take(1) + "•••"
        }

        fun luhnOk(num: String): Boolean {
            var sum = 0
            num.reversed().forEachIndexed { i, c ->
                var d = c - '0'
                if (i % 2 == 1) { d *= 2; if (d > 9) d -= 9 }
                sum += d
            }
            return sum % 10 == 0
        }

        /** RFC 6238 TOTP (SHA-1, 30 s). */
        fun totpCode(seed: String, nowSec: Long, digits: Int = 6): String {
            val key = base32(seed)
            val msg = ByteBuffer.allocate(8).putLong(nowSec / 30).array()
            val mac = Mac.getInstance("HmacSHA1").apply { init(SecretKeySpec(key, "HmacSHA1")) }.doFinal(msg)
            val off = mac.last().toInt() and 0x0f
            val bin = ((mac[off].toInt() and 0x7f) shl 24) or ((mac[off + 1].toInt() and 0xff) shl 16) or
                ((mac[off + 2].toInt() and 0xff) shl 8) or (mac[off + 3].toInt() and 0xff)
            var mod = 1
            repeat(digits) { mod *= 10 }
            return (bin % mod).toString().padStart(digits, '0')
        }

        private fun base32(s: String): ByteArray {
            val alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"
            val clean = s.trimEnd('=').uppercase()
            require(clean.isNotEmpty())
            var buffer = 0
            var bits = 0
            val out = java.io.ByteArrayOutputStream()
            for (c in clean) {
                val v = alphabet.indexOf(c)
                require(v >= 0) { "not base32" }
                buffer = (buffer shl 5) or v
                bits += 5
                if (bits >= 8) { out.write((buffer shr (bits - 8)) and 0xff); bits -= 8 }
            }
            return out.toByteArray()
        }
    }
}

private operator fun JsonObject.plus(other: JsonObject): JsonObject = JsonObject(this.toMap() + other.toMap())
