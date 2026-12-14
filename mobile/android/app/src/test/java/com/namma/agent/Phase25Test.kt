package com.namma.agent

import android.content.ContentValues
import android.database.sqlite.SQLiteDatabase
import androidx.test.core.app.ApplicationProvider
import com.namma.agent.data.ApiException
import com.namma.agent.data.JsonCodec
import com.namma.agent.data.jsonOf
import com.namma.agent.data.l
import com.namma.agent.data.nudgeMeta
import com.namma.agent.data.objs
import com.namma.agent.data.s
import com.namma.agent.device.DeviceAgent
import com.namma.agent.device.DeviceApi
import com.namma.agent.device.DeviceDb
import com.namma.agent.device.PhoneTools
import com.namma.agent.device.Sealer
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.io.File
import java.util.Collections
import java.util.concurrent.TimeUnit

private object OpenSealer : Sealer {
    override fun seal(plain: String) = "sealed:$plain"
    override fun open(sealed: String) = sealed.removePrefix("sealed:")
}

/**
 * Phase 25.0, the groundwork for running everything on the phone: numbered
 * database migrations, the route modules behind DeviceApi, the local inbox, and
 * the unattended (headless) turn that holds every step needing the user's OK (D-13).
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = android.app.Application::class)
class Phase25Test {
    private val ctx = ApplicationProvider.getApplicationContext<android.content.Context>()
    private val server = MockWebServer()
    private val bodies = Collections.synchronizedList(mutableListOf<String>())
    private val events = Collections.synchronizedList(mutableListOf<JsonObject>())
    private val scope = CoroutineScope(Dispatchers.Default)

    @After fun tearDown() { scope.cancel(); runCatching { server.shutdown() } }

    // ── migrations ──────────────────────────────────────────────────────────

    private fun schema(db: SQLiteDatabase): List<String> =
        db.rawQuery("SELECT type, name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' AND name != 'android_metadata' ORDER BY name", null).use { c ->
            buildList { while (c.moveToNext()) add("${c.getString(0)} ${c.getString(1)} ${c.getString(2)}") }
        }

    @Test fun anOldPhoneDatabaseUpgradesAndKeepsItsData() {
        val name = "old_device_agent.db"
        val file = ctx.getDatabasePath(name).apply { parentFile?.mkdirs(); delete() }
        // A database exactly as the app shipped it before Phase 25 (version 1).
        SQLiteDatabase.openOrCreateDatabase(file, null).use { old ->
            DeviceDb.createV1(old)
            old.insert("facts", null, ContentValues().apply { put("content", "Likes filter coffee"); put("created", 1.0) })
            old.insert("kv", null, ContentValues().apply { put("k", "assistant_name"); put("v", "Kutty") })
            old.version = 1
        }
        val db = DeviceDb(ctx, name)
        assertEquals(DeviceDb.VERSION, db.readableDatabase.version)
        assertTrue(DeviceDb.VERSION >= 2)
        assertEquals(listOf("Likes filter coffee"), db.facts().map { it.s("content") })
        assertEquals("Kutty", db.get("assistant_name"))
        // The new tables work on the upgraded file.
        db.addInbox("Reminder", "Call Ravi")
        assertEquals("Call Ravi", db.inbox().single().s("body"))
        // …and it has the same schema a fresh install creates.
        val fresh = DeviceDb(ctx, null)
        assertEquals(schema(fresh.readableDatabase), schema(db.readableDatabase))
        db.close(); fresh.close()
    }

    @Test fun migrationsAreNumberedFromVersionOne() {
        assertEquals(DeviceDb.MIGRATIONS.size + 1, DeviceDb.VERSION)
    }

    // ── inbox ───────────────────────────────────────────────────────────────

    @Test fun theInboxKeepsTheServerShapeNewestFirst() {
        val db = DeviceDb(ctx, null)
        val first = db.addInbox("Reminder", "Pay rent", kind = "reminder")
        db.addInbox("Brief", "Two meetings today", kind = "brief",
            meta = jsonOf("nudge_id" to "n1", "source" to "brief", "category" to "brief", "why" to "08:00 brief", "time_sensitive" to false))
        val items = db.inbox()
        assertEquals(listOf("Brief", "Reminder"), items.map { it.s("title") })
        assertEquals("brief", items[0].s("kind"))
        assertEquals("n1", nudgeMeta(items[0])?.nudgeId)
        assertEquals(null, items[1]["meta"])
        assertEquals(listOf("Brief"), db.inbox(after = first).map { it.s("title") })
    }

    @Test fun theInboxDropsTheOldestPastItsLimit() {
        val db = DeviceDb(ctx, null)
        repeat(DeviceDb.INBOX_KEEP + 5) { db.addInbox("n$it", "") }
        val count = db.readableDatabase.rawQuery("SELECT COUNT(*) FROM inbox", null).use { it.moveToFirst(); it.getInt(0) }
        assertEquals(DeviceDb.INBOX_KEEP, count)
        assertEquals("n${DeviceDb.INBOX_KEEP + 4}", db.inbox(limit = 1).single().s("title"))
    }

    @Test fun aNotificationIsKeptInTheInboxEvenWhenNotificationsAreOff() {
        val db = DeviceDb(ctx, null)
        val notify = PhoneTools(ctx, db).all().first { it.name == "notify" }
        // Robolectric hasn't granted POST_NOTIFICATIONS: nothing pops up, but the inbox has it.
        val out = runBlocking { notify.handler(jsonOf("title" to "Water", "body" to "Drink a glass of water")) }
        assertTrue(out, out.contains("inbox"))
        assertEquals("Drink a glass of water", db.inbox().single().s("body"))
    }

    // ── route modules ───────────────────────────────────────────────────────

    @Test fun deviceApiServesTheInboxAndRefusesServerOnlyRoutes() {
        val a = DeviceAgent(ctx, dbName = null, sealer = OpenSealer)
        val api = DeviceApi(a)
        a.db.addInbox("One", "first")
        val second = a.db.addInbox("Two", "second")
        val list = runBlocking { api.get("/api/devices/inbox?limit=100") }.objs("notifications")
        assertEquals(listOf(second, second - 1), list.map { it.l("id") })
        assertEquals(listOf("Two"), runBlocking { api.get("/api/devices/inbox?after=${second - 1}") }.objs("notifications").map { it.s("title") })
        // Routes from each module still answer.
        assertEquals(true, (runBlocking { api.get("/api/health") }["ok"] as JsonPrimitive).content.toBoolean())
        assertEquals("device", runBlocking { api.get("/api/config") }.s("runs_on"))
        assertEquals("Android Keystore", runBlocking { api.get("/api/vault") }.s("backend"))
        assertTrue(runBlocking { api.get("/api/device/settings") }.containsKey("tools"))
        // A server-only feature says so.
        try {
            runBlocking { api.get("/api/projects") }
            fail("expected a 404")
        } catch (e: ApiException) {
            assertTrue(e.message.orEmpty().contains("on this phone"))
        }
    }

    // ── unattended turns ────────────────────────────────────────────────────

    private fun sse(vararg chunks: String) = MockResponse().setHeader("Content-Type", "text/event-stream")
        .setBody(chunks.joinToString("") { "data: $it\n\n" })

    private fun text(t: String) = sse("""{"choices":[{"delta":{"content":${JsonPrimitive(t)}}}]}""", "[DONE]")

    private fun call(name: String, args: String) = sse(
        """{"choices":[{"delta":{"tool_calls":[{"index":0,"id":"c0","function":{"name":"$name","arguments":${JsonPrimitive(args)}}}]}}]}""", "[DONE]")

    private fun agent(route: (String) -> MockResponse): DeviceAgent {
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                val body = request.body.readUtf8()
                bodies += body
                return route(body)
            }
        }
        server.start()
        File(ctx.filesDir, "workspace").deleteRecursively()
        val a = DeviceAgent(ctx, dbName = null, sealer = OpenSealer)
        a.addModel("test", "openai_compat", server.url("/v1").toString().trimEnd('/'), "test-model", "Test model", "sk-test")
        scope.launch { a.events.collect { events += it } }
        Thread.sleep(150)
        return a
    }

    @Test fun anUnattendedRunHoldsADestructiveStepEvenInAutoMode() {
        val a = agent { body -> if (body.contains("\"role\":\"tool\"")) text("Cleanup is waiting for your OK.") else call("delete_file", """{"path":"notes.txt"}""") }
        a.updateSettings(jsonOf("auto_approve" to true))
        val file = File(a.tools.workspace, "notes.txt").apply { parentFile?.mkdirs(); writeText("keep me") }
        val r = runBlocking { a.runUnattended("Delete notes.txt", title = "Nightly cleanup") }
        assertTrue(r.error, r.ok)
        assertFalse(r.timedOut)
        assertEquals("Cleanup is waiting for your OK.", r.content)
        // Not run: the file is still there, and the step waits for the user.
        assertTrue(file.exists())
        val held = r.held.single()
        assertEquals("delete_file", held.s("tool"))
        assertEquals("notes.txt", (held["args"] as JsonObject).s("path"))
        assertEquals(1, a.db.heldActions().size)
        // Nobody was asked on screen, and the model was told why.
        assertFalse(synchronized(events) { events.any { it.s("type") == "approval_request" } })
        assertTrue(bodies.last().contains("HELD for the user's OK"))
        // It's an ordinary chat the user can open, under the run's title.
        assertEquals("Nightly cleanup", a.db.session(r.sessionId)?.s("title"))
        assertEquals(listOf("user", "assistant"), a.db.turns(r.sessionId).map { it.s("role") })
    }

    @Test fun anUnattendedRunStillRunsReadOnlyTools() {
        val a = agent { body -> if (body.contains("\"role\":\"tool\"")) text("Saved.") else call("remember", """{"fact":"Gym at 6"}""") }
        val r = runBlocking { a.runUnattended("Remember gym at 6") }
        assertTrue(r.ok)
        assertTrue(r.held.isEmpty())
        assertEquals(listOf("Gym at 6"), a.db.facts().map { it.s("content") })
    }

    @Test fun anUnattendedRunStopsAtItsTimeLimit() {
        val a = agent { text("late").setBodyDelay(5, TimeUnit.SECONDS) }
        val r = runBlocking { a.runUnattended("Slow one", timeoutMs = 600) }
        assertTrue(r.timedOut)
        assertFalse(r.ok)
        assertEquals("error", a.db.turns(r.sessionId).last().s("role"))
    }

    @Test fun anUnattendedRunWithNoModelSaysSo() {
        val a = DeviceAgent(ctx, dbName = null, sealer = OpenSealer)
        val r = runBlocking { a.runUnattended("Anything") }
        assertFalse(r.ok)
        assertTrue(r.error.contains("No model"))
    }

    @Test fun anInteractiveTurnStillAsksAfterAnUnattendedOne() {
        val a = agent { body -> if (body.contains("\"role\":\"tool\"")) text("Done.") else call("delete_file", """{"path":"a.txt"}""") }
        File(a.tools.workspace, "a.txt").apply { parentFile?.mkdirs(); writeText("x") }
        runBlocking { a.runUnattended("Delete a.txt") }
        a.startTurn("Delete a.txt", null, "agent", "r", "r", null)
        val until = System.currentTimeMillis() + 10_000
        while (System.currentTimeMillis() < until && synchronized(events) { events.none { it.s("type") == "approval_request" } }) Thread.sleep(25)
        val ask = synchronized(events) { events.first { it.s("type") == "approval_request" } }
        assertEquals("delete_file", ask.s("tool"))
        a.answerApproval(ask.s("id"), false, "once")
        // Make sure the test's JSON helpers parse what was saved.
        assertTrue(JsonCodec.parseToJsonElement(bodies.first()) is JsonObject)
    }
}
