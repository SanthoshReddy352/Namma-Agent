package com.namma.agent.device

import android.net.Uri
import com.namma.agent.data.ApiException
import com.namma.agent.data.b
import com.namma.agent.data.i
import com.namma.agent.data.l
import com.namma.agent.data.jsonOf
import com.namma.agent.data.o
import com.namma.agent.data.s
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject

/**
 * One `/api/...` request as the on-device routes see it. Same paths and shapes as
 * the server, so the screens don't know which agent answers.
 */
class DeviceRequest(val method: String, val path: String, val body: JsonObject, private val uri: Uri) {
    /** Path segments after `/api/`, e.g. `sessions/abc` → ["sessions", "abc"]. */
    val seg: List<String> = path.removePrefix("/api/").split('/')

    fun q(key: String): String = uri.getQueryParameter(key).orEmpty()

    fun isGet(p: String) = method == "GET" && path == p
    fun isPost(p: String) = method == "POST" && path == p

    companion object {
        fun parse(method: String, raw: String, body: JsonObject?): DeviceRequest {
            val uri = Uri.parse("http://device$raw")
            return DeviceRequest(method, uri.path.orEmpty().trimEnd('/'), body ?: JsonObject(emptyMap()), uri)
        }
    }
}

/**
 * A group of on-device routes (Phase 25.0). [handle] answers the requests it knows
 * and returns null for the rest, so [DeviceApi] can ask the next module. Each
 * Phase 25 feature adds its own module instead of growing one `when` block.
 */
fun interface DeviceRoutes {
    suspend fun handle(r: DeviceRequest): JsonObject?
}

private operator fun JsonObject.plus(o: JsonObject) = JsonObject(toMap() + o.toMap())

/** Config, health, onboarding and the model picker. */
class CoreRoutes(private val agent: DeviceAgent) : DeviceRoutes {
    override suspend fun handle(r: DeviceRequest): JsonObject? = when {
        r.isGet("/api/config") -> agent.config()
        r.isGet("/api/health") -> jsonOf("ok" to true)
        r.isGet("/api/onboarding") -> jsonOf("needed" to false, "models_configured" to agent.models().size,
            "provider_ready" to agent.models().isNotEmpty(), "show_provider_onboarding" to false)
        r.isGet("/api/configured_models") -> jsonOf("models" to agent.models().map { it.toJson(it.keyEnc.isNotBlank()) })
        r.isGet("/api/active_model") -> jsonOf("model_id" to agent.activeModelId())
        r.isPost("/api/active_model") -> {
            val id = r.body.s("model_id")
            if (id.isNotBlank() && agent.models().none { it.id == id }) jsonOf("ok" to false, "error" to "no such model")
            else { agent.db.put("active_model", id); jsonOf("ok" to true, "model_id" to agent.activeModelId()) }
        }
        // harmless answers for screens shared with server mode
        r.isGet("/api/env_status") -> jsonOf("env_set" to jsonOf())
        r.isGet("/api/devices") -> jsonOf("devices" to emptyList<Any>(), "urls" to jsonOf(), "me" to "")
        else -> null
    }
}

/** Chats and sub-agent runs. */
class ChatRoutes(private val agent: DeviceAgent) : DeviceRoutes {
    override suspend fun handle(r: DeviceRequest): JsonObject? = when {
        r.isGet("/api/sessions") -> jsonOf("sessions" to agent.db.sessions())
        r.seg.size == 2 && r.seg[0] == "sessions" -> when (r.method) {
            "GET" -> agent.sessionDetail(r.seg[1]) ?: throw ApiException(404, "That chat doesn't exist.")
            "PATCH" -> { agent.db.setTitle(r.seg[1], r.body.s("title")); jsonOf("ok" to true) }
            "DELETE" -> { agent.db.deleteSession(r.seg[1]); jsonOf("ok" to true) }
            else -> null
        }
        r.isGet("/api/runs") -> jsonOf("runs" to agent.runs(r.q("session_id")))
        r.method == "POST" && r.seg.size == 3 && r.seg[0] == "runs" && r.seg[2] == "cancel" -> jsonOf("ok" to agent.cancelRun(r.seg[1]))
        else -> null
    }
}

/**
 * Memory, skills, personas and documents on the phone (Phase 25.7), in the server's
 * memory, skills and personas route shapes, plus `/api/documents`.
 */
class MemoryRoutes(private val agent: DeviceAgent) : DeviceRoutes {
    private val mem get() = agent.memory

    override suspend fun handle(r: DeviceRequest): JsonObject? {
        val seg = r.seg
        return when {
            // ── personas ──
            r.isGet("/api/personas") -> jsonOf("active" to agent.personas.activeId(), "assistant_name" to agent.assistantName(),
                "personas" to agent.personas.list(agent.assistantName()))
            r.isPost("/api/persona") -> jsonOf("persona" to agent.personas.activate(r.body.s("id")))
            r.isPost("/api/personas/generate") -> generatePersona(r.body.s("description"))
            r.isPost("/api/personas") -> agent.personas.save(r.body).let { res ->
                if (res.b("ok")) res + jsonOf("personas" to agent.personas.list(agent.assistantName())) else res
            }
            seg.size == 2 && seg[0] == "personas" && r.method == "GET" ->
                agent.personas.spec(seg[1])?.let { jsonOf("ok" to true, "persona" to it) } ?: jsonOf("ok" to false, "error" to "persona not found")
            seg.size == 2 && seg[0] == "personas" && r.method == "DELETE" ->
                jsonOf("ok" to agent.personas.delete(seg[1]), "personas" to agent.personas.list(agent.assistantName()))
            // ── facts (the phone's Memory tab) ──
            r.isGet("/api/memory/facts") -> jsonOf("facts" to agent.db.facts(r.q("q"), kind = r.q("kind")))
            r.isPost("/api/memory/facts") || r.isPost("/api/memory/remember") -> {
                val text = r.body.s("content").ifBlank { r.body.s("text") }
                if (text.isBlank()) jsonOf("ok" to false, "error" to "Write something to remember.")
                else mem.remember(text, r.body.s("kind").ifBlank { "fact" }, "manual", r.body.s("title"))
            }
            r.method == "DELETE" && seg.size == 3 && seg[0] == "memory" && seg[1] == "facts" ->
                jsonOf("ok" to agent.db.deleteFact(seg[2].toLongOrNull() ?: -1))
            r.isPost("/api/memory/forget") -> jsonOf("ok" to agent.db.deleteFact(r.body.s("item_id").toLongOrNull() ?: -1))
            // ── the server's memory endpoints ──
            r.isGet("/api/memory/status") -> mem.status()
            r.isPost("/api/memory/recall") -> {
                val q = r.body.s("query").trim()
                if (q.isEmpty()) jsonOf("ok" to false, "error" to "Ask something first.")
                else jsonOf("ok" to true, "results" to mem.recall(q, (r.body.i("top_k").takeIf { it > 0 } ?: 8).coerceAtMost(50)))
            }
            r.isGet("/api/memory/items") -> jsonOf("ok" to true, "items" to agent.db.facts(kind = r.q("kind"), limit = 500).map {
                jsonOf("id" to it.l("id").toString(), "text" to it.s("content"), "kind" to it.s("kind"), "source" to it.s("source"), "title" to it.s("title"))
            })
            r.isGet("/api/memory/core") -> mem.core()
            r.isPost("/api/memory/core") -> mem.coreSave(r.body.s("block"), r.body.s("action"), r.body.s("text"),
                r.body.l("entry_id"), r.body.s("old_text"))
            r.isGet("/api/memory/pending") -> jsonOf("ok" to true, "enabled" to mem.writeApproval, "items" to mem.pending())
            r.isPost("/api/memory/pending/resolve") -> mem.resolvePending(r.body.s("item_id"), r.body.b("approve", true), r.body.b("all"))
            r.isGet("/api/memory/settings") -> mem.settings()
            r.isPost("/api/memory/settings") -> mem.saveSettings(r.body.o("settings"))
            r.isPost("/api/memory/consolidate") -> jsonOf("ok" to true, "content" to "Memory on the phone needs no consolidation pass: facts are indexed as they're saved.")
            r.isGet("/api/memory/graph") -> jsonOf("ok" to true, "nodes" to JsonArray(emptyList()), "edges" to JsonArray(emptyList()),
                "counts" to jsonOf("nodes" to 0, "edges" to 0), "runs_on" to "device")
            r.isGet("/api/memory/graph/search") -> jsonOf("ok" to true, "entities" to JsonArray(emptyList()),
                "facts" to mem.recall(r.q("q"), 20).map { jsonOf("id" to it.s("id"), "text" to it.s("text"), "kind" to it.s("kind")) })
            // ── skills ──
            r.isGet("/api/skills") -> jsonOf("skills" to agent.skills.list())
            r.isPost("/api/skills/toggle") -> agent.skills.toggle(r.body.s("name"), r.body.b("enabled", true))
            r.isPost("/api/skills/delete") -> jsonOf("ok" to agent.skills.delete(r.body.s("name")))
            // ── documents ──
            r.isGet("/api/documents") -> jsonOf("ok" to true, "documents" to agent.docs.list())
            r.isPost("/api/documents") -> agent.docs.add(r.body.s("name"), r.body.s("text"), r.body.s("mime"))
            seg.size == 3 && seg[0] == "documents" && seg[2] == "trust" && r.method == "POST" ->
                jsonOf("ok" to agent.docs.trust(seg[1].toLongOrNull() ?: -1))
            seg.size == 2 && seg[0] == "documents" && r.method == "DELETE" -> jsonOf("ok" to agent.docs.delete(seg[1].toLongOrNull() ?: -1))
            else -> null
        }
    }

    /** Drafts a persona from a description with the phone's model (the server's `generate_persona`). */
    private suspend fun generatePersona(description: String): JsonObject {
        if (description.isBlank()) return jsonOf("ok" to false, "error" to "Describe the persona first.")
        val raw = try {
            agent.quickAnswer("You draft assistant personas. Reply with JSON only: {\"name\", \"title\", \"identity\" (2-4 sentences, " +
                "second person, may use {name} for the assistant's name), \"tone\", \"dos\" (3-6 strings), \"donts\" (2-5 strings)}.", description.take(2000))
        } catch (e: Exception) { return jsonOf("ok" to false, "error" to (e.message ?: "The model didn't answer.")) }
        val obj = runCatching { com.namma.agent.data.JsonCodec.parseToJsonElement(raw.substring(raw.indexOf('{'), raw.lastIndexOf('}') + 1)) as JsonObject }.getOrNull()
            ?: return jsonOf("ok" to false, "error" to "The model's draft wasn't usable; try again.")
        return jsonOf("ok" to true, "persona" to obj)
    }
}

/** Settings → Integrations on the phone (Phase 25.8): Home Assistant and Telegram; tokens go in sealed, never come out. */
class IntegrationRoutes(private val agent: DeviceAgent) : DeviceRoutes {
    override suspend fun handle(r: DeviceRequest): JsonObject? = when {
        r.isGet("/api/device/integrations") -> agent.small.status()
        r.isPost("/api/device/integrations") -> agent.small.save(r.body)
        r.isGet("/api/goals") -> jsonOf("ok" to true, "goals" to agent.small.goals())
        else -> null
    }
}

/** Settings → Model / Phone tools, and the workspace sheet's Files tab. */
class DeviceSettingsRoutes(private val agent: DeviceAgent) : DeviceRoutes {
    override suspend fun handle(r: DeviceRequest): JsonObject? = when {
        r.isGet("/api/device/settings") -> agent.settings()
        r.isPost("/api/device/settings") -> { agent.updateSettings(r.body); agent.settings() }
        r.isPost("/api/device/models") -> when (r.body.s("action")) {
            "add" -> try {
                val b = r.body
                val m = agent.addModel(b.s("provider"), b.s("type"), b.s("base_url"), b.s("model"), b.s("label"), b.s("api_key"))
                jsonOf("ok" to true, "id" to m.id)
            } catch (e: IllegalArgumentException) { jsonOf("ok" to false, "error" to e.message) }
            "change" -> try {
                jsonOf("ok" to true, "id" to agent.changeModel(r.body.s("id"), r.body.s("model")).id)
            } catch (e: IllegalArgumentException) { jsonOf("ok" to false, "error" to e.message) }
            "remove" -> { agent.removeModel(r.body.s("id")); jsonOf("ok" to true) }
            "activate" -> { agent.db.put("active_model", r.body.s("id")); jsonOf("ok" to true) }
            else -> jsonOf("ok" to false, "error" to "unknown action")
        }
        r.isPost("/api/device/models/list") -> try {
            val models = if (r.body.s("id").isNotBlank()) agent.listModelsFor(r.body.s("id"))
                else agent.listProviderModels(r.body.s("type"), r.body.s("base_url"), r.body.s("api_key"))
            jsonOf("ok" to true, "models" to models)
        } catch (e: Exception) { jsonOf("ok" to false, "error" to (e.message ?: "Couldn't list models."), "models" to emptyList<String>()) }
        r.isPost("/api/device/models/test") -> try {
            jsonOf("ok" to true, "reply" to agent.testModel(r.body.s("id")))
        } catch (e: Exception) { jsonOf("ok" to false, "error" to (e.message ?: "The test call failed.")) }
        // the agent's private folder, newest first
        r.isGet("/api/device/files") -> {
            val root = agent.tools.workspace.canonicalFile
            val files = root.walkTopDown().filter { it.isFile }.sortedByDescending { it.lastModified() }.take(300).map { f ->
                jsonOf("path" to f.relativeTo(root).path.replace('\\', '/'), "size" to f.length(), "modified" to f.lastModified() / 1000.0)
            }.toList()
            jsonOf("files" to files)
        }
        else -> null
    }
}

/** Phase 17.5: the phone's own vault, sealed with the Keystore. Same shapes as the server. */
class VaultRoutes(private val agent: DeviceAgent) : DeviceRoutes {
    private fun overview() = jsonOf("ok" to true, "backend" to "Android Keystore", "entries" to agent.vault.list(), "types" to DeviceVault.TYPES)

    override suspend fun handle(r: DeviceRequest): JsonObject? {
        if (r.path != "/api/vault") return null
        val handle = r.q("handle")
        return try {
            when (r.method) {
                "GET" -> overview()
                "POST" -> jsonOf("added" to agent.vault.add(r.body).s("handle")) + overview()
                "PATCH" -> jsonOf("updated" to agent.vault.update(handle, r.body).s("handle")) + overview()
                "DELETE" -> { val ok = agent.vault.delete(handle); overview() + jsonOf("ok" to ok, "deleted" to if (ok) handle else "") }
                else -> null
            }
        } catch (e: DeviceVault.VaultError) {
            overview() + jsonOf("ok" to false, "error" to (e.message ?: "refused"))
        }
    }
}

/** Phase 25.0: the phone's own inbox — everything the on-device agent notified, kept here. */
class InboxRoutes(private val agent: DeviceAgent) : DeviceRoutes {
    override suspend fun handle(r: DeviceRequest): JsonObject? = when {
        r.isGet("/api/devices/inbox") -> jsonOf("notifications" to
            agent.db.inbox(r.q("after").toLongOrNull() ?: 0, r.q("limit").toIntOrNull() ?: 50))
        else -> null
    }
}

/**
 * Phase 25.1: Settings → Connectors on the phone. Google only for now (Gmail, Drive,
 * Tasks); the shapes are the server's, so the screen is the same one. Sign-in runs
 * Google's consent sheet right here and answers `mode: done` when it's finished.
 */
class ConnectorRoutes(private val agent: DeviceAgent) : DeviceRoutes {
    private val g get() = agent.google
    private val hub get() = agent.connectors

    override suspend fun handle(r: DeviceRequest): JsonObject? {
        if (r.isGet("/api/connectors")) return jsonOf(
            "connectors" to listOf(g.status()) + hub.allSpecs().map { hub.status(it) }, "runs_on" to "device")
        if (r.seg.firstOrNull() != "connectors") return null
        val id = r.seg.getOrNull(1) ?: return null
        val action = r.seg.getOrNull(2)
        if (id != GoogleConnector.ID) return other(id, action, r)
        return when {
            action == null && r.method == "GET" -> g.status()
            action == null && r.method == "PATCH" -> {
                r.body["read"]?.let { g.setRead(r.body.b("read", true)) }
                r.body["write"]?.let { g.setWrite(r.body.b("write")) }
                jsonOf("ok" to true) + g.status()
            }
            action == null && r.method == "DELETE" -> { g.disconnect(); jsonOf("ok" to true) }
            action == "connect" && r.method == "POST" -> try {
                val who = g.connect()
                jsonOf("ok" to true, "mode" to "done", "identity" to who)
            } catch (e: Exception) {
                jsonOf("ok" to false, "error" to (e.message ?: "Google sign-in failed."))
            }
            action == "test" && r.method == "POST" -> g.test()
            else -> null
        }
    }

    /** Phase 25.5: Microsoft 365, Todoist, Spotify, … through the phone's own OAuth broker. */
    private suspend fun other(id: String, action: String?, r: DeviceRequest): JsonObject? {
        val spec = hub.spec(id) ?: throw ApiException(404, "no connector $id")
        return try {
            when {
                action == null && r.method == "GET" -> hub.status(spec)
                action == null && r.method == "PATCH" -> hub.patch(id, r.body)
                action == null && r.method == "DELETE" -> jsonOf("ok" to hub.disconnect(id, r.q("account")))
                action == "connect" && r.method == "POST" -> hub.connect(id, r.body.s("label"), r.body.b("device"))
                action == "device" && r.seg.getOrNull(3) == "poll" && r.method == "POST" -> hub.devicePoll(id, r.body.s("flow_id"))
                action == "test" && r.method == "POST" -> hub.test(id, r.body.s("account"))
                else -> null
            }
        } catch (e: OAuthError) {
            jsonOf("ok" to false, "error" to (e.message ?: "sign-in failed"))
        }
    }
}

/**
 * Phase 25.2: Settings → Rules on the phone, in the server's `/api/policy` shape
 * (`service.policy_overview` / `save_policy`), plus the recent audit rows with each
 * call's decision ("Why?"). The quote check isn't on the phone (it needs a second
 * model call), so it's reported as unavailable.
 */
class PolicyRoutes(private val agent: DeviceAgent) : DeviceRoutes {
    fun overview(): JsonObject {
        val p = agent.policy()
        val tools = agent.toolCatalog()
        return jsonOf(
            "ok" to true, "runs_on" to "device",
            "rules" to p.rules.map { it.toJson() },
            "builtin" to PhonePolicy.DEFAULT_RULES.map { it.toJson() },
            "hard_blocks" to PhonePolicy.CATEGORIES.map { (k, v) -> jsonOf("id" to k, "label" to v) },
            "levels" to PhonePolicy.LEVELS,
            "quote_check" to false, "quote_check_available" to false, "taint" to p.taint,
            "auto_mode" to agent.autoApprove(),
            "tools" to tools.map { it.name }.sorted(),
            "connectors" to tools.map { it.group }.filter { it.isNotBlank() }.distinct().sorted(),
            "destructive" to tools.filter { it.destructive }.map { it.name }.sorted(),
            "recent" to agent.db.recentAudit(50),
        )
    }

    override suspend fun handle(r: DeviceRequest): JsonObject? {
        if (r.isGet("/api/policy")) return overview()
        if (r.path != "/api/policy" || r.method !in setOf("POST", "PUT")) return null
        r.body["rules"]?.let { raw ->
            val (rules, errors) = PhonePolicy.cleanRules(raw)
            if (errors.isNotEmpty()) return jsonOf("ok" to false, "errors" to errors)
            agent.db.put("policy_rules", kotlinx.serialization.json.JsonArray(rules.map { it.toJson() }).toString())
        }
        r.body["taint"]?.let { agent.db.put("policy_taint", if (r.body.b("taint", true)) "1" else "0") }
        return overview()
    }
}

/**
 * Phase 25.3: Settings → Routines & watchers and the run history on the phone, in the
 * server's shapes (`/api/routines`, `/api/watchers`, `/api/automations/runs*`). Run and
 * Retry start the run in the background; its result lands in Notifications and History.
 */
class AutomationRoutes(private val agent: DeviceAgent) : DeviceRoutes {
    override suspend fun handle(r: DeviceRequest): JsonObject? {
        val a = agent.automations
        val s = r.seg
        if (s.firstOrNull() in setOf("routines", "watchers")) {
            val kind = s[0].dropLast(1)
            return when {
                s.size == 1 && r.method == "GET" -> jsonOf(s[0] to a.list(kind))
                s.size == 2 && s[1] == "toggle" && r.method == "POST" ->
                    jsonOf("ok" to a.setEnabled(kind, r.body.l("id"), r.body.b("enabled", true)))
                s.size == 2 && r.method == "DELETE" -> jsonOf("ok" to (s[1].toLongOrNull()?.let { a.delete(kind, it) } ?: false))
                s.size == 3 && s[2] == "run" && r.method == "POST" -> {
                    val ok = s[1].toLongOrNull()?.let { a.startRun(kind, it) } ?: false
                    if (kind == "routine") jsonOf("ok" to ok, "content" to "") else jsonOf("ok" to ok, "outcome" to if (ok) "started" else "")
                }
                else -> null
            }
        }
        if (s.size < 2 || s[0] != "automations" || s[1] != "runs") return null
        return when {
            s.size == 2 && r.method == "GET" -> {
                val limit = r.q("limit").toIntOrNull()?.coerceIn(1, 500) ?: 50
                val offset = r.q("offset").toIntOrNull()?.coerceAtLeast(0) ?: 0
                jsonOf("runs" to agent.db.automationRuns(r.q("kind"), r.q("id"), r.q("status"), r.q("since").toDoubleOrNull(), limit, offset),
                    "limit" to limit, "offset" to offset)
            }
            s.size == 3 && r.method == "GET" -> a.runDetail(s[2]) ?: throw ApiException(404, "no such run")
            s.size == 4 && s[3] == "retry" && r.method == "POST" -> {
                val res = a.retry(s[2])
                if (!res.b("ok")) throw ApiException(res.i("status_code", 400), res.s("error").ifBlank { "retry failed" })
                res
            }
            else -> null
        }
    }
}
