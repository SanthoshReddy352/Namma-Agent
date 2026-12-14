package com.namma.agent

import android.Manifest
import android.content.ContentProvider
import android.content.ContentUris
import android.content.ContentValues
import android.content.Intent
import android.content.IntentSender
import android.database.Cursor
import android.database.MatrixCursor
import android.net.Uri
import android.provider.CalendarContract
import android.provider.ContactsContract
import android.util.Base64
import androidx.test.core.app.ApplicationProvider
import com.namma.agent.data.JsonCodec
import com.namma.agent.data.b
import com.namma.agent.data.jsonOf
import com.namma.agent.data.objs
import com.namma.agent.data.obj
import com.namma.agent.data.s
import com.namma.agent.device.DeviceAgent
import com.namma.agent.device.DeviceApi
import com.namma.agent.device.DeviceDb
import com.namma.agent.device.GoogleAuth
import com.namma.agent.device.GoogleConnector
import com.namma.agent.device.NeedsSignIn
import com.namma.agent.device.PhoneCalendar
import com.namma.agent.device.PhoneGate
import com.namma.agent.device.Sealer
import com.namma.agent.device.ToolError
import com.namma.agent.device.UiBridge
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.JsonObject
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import java.time.LocalDateTime
import java.time.ZoneId
import java.util.Collections

private object NoSeal : Sealer {
    override fun seal(plain: String) = "s:$plain"
    override fun open(sealed: String) = sealed.removePrefix("s:")
}

/** A calendar provider with two calendars and two events; records inserts. */
class FakeCalendarProvider : ContentProvider() {
    val inserted = mutableListOf<ContentValues>()
    override fun onCreate() = true
    override fun getType(uri: Uri): String? = null
    override fun delete(uri: Uri, s: String?, a: Array<out String>?) = 0
    override fun update(uri: Uri, v: ContentValues?, s: String?, a: Array<out String>?) = 0
    override fun insert(uri: Uri, values: ContentValues?): Uri {
        inserted += ContentValues(values)
        return ContentUris.withAppendedId(CalendarContract.Events.CONTENT_URI, 4242)
    }
    override fun query(uri: Uri, projection: Array<out String>?, sel: String?, args: Array<out String>?, sort: String?): Cursor {
        val path = uri.path.orEmpty()
        return if (path.startsWith("/calendars")) MatrixCursor(projection).apply {
            // id, name, account, primary, access level, visible
            addRow(arrayOf<Any?>(1L, "Holidays", "holidays@google", 0, CalendarContract.Calendars.CAL_ACCESS_READ, 1))
            addRow(arrayOf<Any?>(2L, "ravi@example.com", "ravi@example.com", 1, CalendarContract.Calendars.CAL_ACCESS_OWNER, 1))
        } else MatrixCursor(projection).apply {
            val z = ZoneId.of("Asia/Kolkata")
            val standup = LocalDateTime.of(2026, 12, 15, 10, 0).atZone(z).toInstant().toEpochMilli()
            addRow(arrayOf<Any?>("Standup", standup, standup + 30 * 60_000, 0, "Room 4", "ravi@example.com", "Daily sync"))
            // An all-day event is stored at UTC midnight.
            addRow(arrayOf<Any?>("Diwali leave", 1_797_465_600_000L, 1_797_552_000_000L, 1, "", "Holidays", ""))
        }
    }
}

class FakeContactsProvider : ContentProvider() {
    override fun onCreate() = true
    override fun getType(uri: Uri): String? = null
    override fun delete(uri: Uri, s: String?, a: Array<out String>?) = 0
    override fun update(uri: Uri, v: ContentValues?, s: String?, a: Array<out String>?) = 0
    override fun insert(uri: Uri, values: ContentValues?): Uri? = null
    override fun query(uri: Uri, projection: Array<out String>?, sel: String?, args: Array<out String>?, sort: String?): Cursor {
        return if (uri.path.orEmpty().contains("filter")) MatrixCursor(projection).apply {
            if (uri.lastPathSegment == "ravi") addRow(arrayOf<Any?>(7L, "Ravi Kumar"))
        } else MatrixCursor(projection).apply {
            addRow(arrayOf<Any?>(7L, ContactsContract.CommonDataKinds.Phone.CONTENT_ITEM_TYPE, "+91 98450 00000"))
            addRow(arrayOf<Any?>(7L, ContactsContract.CommonDataKinds.Email.CONTENT_ITEM_TYPE, "ravi@example.com"))
            addRow(arrayOf<Any?>(7L, ContactsContract.CommonDataKinds.Email.CONTENT_ITEM_TYPE, "ravi@example.com"))
        }
    }
}

/** Google's sign-in, faked: [signedIn] says whether consent exists; interactive sign-in grants it. */
class FakeGoogleAuth(var signedIn: Boolean = true, var canShowSheet: Boolean = true) : GoogleAuth {
    var tokenNo = 1
    val cleared = mutableListOf<String>()
    var interactiveCalls = 0
    override suspend fun token(interactive: Boolean): String {
        if (!signedIn) {
            if (!interactive) throw NeedsSignIn()
            interactiveCalls++
            if (!canShowSheet) throw com.namma.agent.device.GoogleAuthError("Sign-in was cancelled, or the app wasn't on screen.")
            signedIn = true
        }
        return "tok$tokenNo"
    }
    override suspend fun clear(token: String) { cleared += token; tokenNo++ }
}

/**
 * Phase 25.1: Google first. The phone's own calendar and contacts (permission at
 * first use, D-10), and Gmail/Drive/Tasks through the Authorization API (D-9),
 * reached by the same Settings → Connectors routes as a server.
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = android.app.Application::class)
class Phase25GoogleTest {
    private val ctx = ApplicationProvider.getApplicationContext<android.app.Application>()
    private val server = MockWebServer()
    private val requests = Collections.synchronizedList(mutableListOf<RecordedRequest>())
    private val zone = ZoneId.of("Asia/Kolkata")

    @After fun tearDown() { UiBridge.host = null; runCatching { server.shutdown() } }

    private fun grant(vararg p: String) = shadowOf(ctx).grantPermissions(*p)

    private fun tool(list: List<com.namma.agent.device.PhoneTool>, name: String) = list.first { it.name == name }

    // ── calendar & contacts ─────────────────────────────────────────────────

    @Test fun calendarWithoutPermissionAndNoScreenSaysWhatToDo() {
        val cal = PhoneCalendar(ctx) { zone }
        try {
            runBlocking { tool(cal.all(), "calendar_events").handler(jsonOf()) }
            fail("expected a refusal")
        } catch (e: ToolError) {
            assertTrue(e.message!!, e.message!!.contains("Calendar access is off"))
        }
        try {
            runBlocking { tool(cal.all(), "calendar_create_event").handler(jsonOf("title" to "x", "start" to "2026-12-15T10:00")) }
            fail("expected a refusal")
        } catch (e: ToolError) {
            assertTrue(e.message!!.contains("add_calendar_event"))
        }
    }

    @Test fun thePermissionIsAskedWithAReasonWhenTheAppIsOnScreen() {
        val asked = mutableListOf<Pair<List<String>, String>>()
        UiBridge.host = object : UiBridge.Host {
            override suspend fun requestPermissions(permissions: Array<String>, why: String): Boolean {
                asked += permissions.toList() to why
                grant(*permissions); return true
            }
            override suspend fun launch(sender: IntentSender): Intent? = null
        }
        Robolectric.setupContentProvider(FakeContactsProvider::class.java, ContactsContract.AUTHORITY)
        val out = runBlocking { tool(PhoneCalendar(ctx) { zone }.all(), "contacts_lookup").handler(jsonOf("query" to "ravi")) }
        assertEquals(listOf(Manifest.permission.READ_CONTACTS), asked.single().first)
        assertTrue(asked.single().second.contains("contacts"))
        // One person, the duplicate email folded.
        assertEquals("- Ravi Kumar · +91 98450 00000 · ravi@example.com", out)
    }

    @Test fun calendarEventsAreListedFromThePhonesProvider() {
        grant(Manifest.permission.READ_CALENDAR)
        Robolectric.setupContentProvider(FakeCalendarProvider::class.java, CalendarContract.AUTHORITY)
        val out = runBlocking {
            tool(PhoneCalendar(ctx) { zone }.all(), "calendar_events").handler(jsonOf("from" to "2026-12-14", "to" to "2026-12-31"))
        }
        assertTrue(out, out.contains("- Tue 15 Dec, 10:00–10:30 · Standup · Room 4 · (ravi@example.com)"))
        // All-day: the UTC date, not shifted by the phone's zone.
        assertTrue(out, out.contains("Diwali leave"))
        assertTrue(out, out.contains("(all day)"))
        val only = runBlocking {
            tool(PhoneCalendar(ctx) { zone }.all(), "calendar_events").handler(jsonOf("from" to "2026-12-14", "query" to "standup"))
        }
        assertFalse(only.contains("Diwali"))
    }

    @Test fun anEventIsAddedToThePrimaryWritableCalendar() {
        grant(Manifest.permission.READ_CALENDAR, Manifest.permission.WRITE_CALENDAR)
        val provider = Robolectric.setupContentProvider(FakeCalendarProvider::class.java, CalendarContract.AUTHORITY)
        val create = tool(PhoneCalendar(ctx) { zone }.all(), "calendar_create_event")
        assertTrue(create.destructive)
        val out = runBlocking { create.handler(jsonOf("title" to "Dentist", "start" to "2026-12-18T16:30", "location" to "MG Road")) }
        assertTrue(out, out.startsWith("Added \"Dentist\" on Fri 18 Dec, 16:30 to ravi@example.com"))
        val v = provider.inserted.single()
        assertEquals(2L, v.getAsLong(CalendarContract.Events.CALENDAR_ID))
        val start = LocalDateTime.of(2026, 12, 18, 16, 30).atZone(zone).toInstant().toEpochMilli()
        assertEquals(start, v.getAsLong(CalendarContract.Events.DTSTART))
        assertEquals(start + 3_600_000, v.getAsLong(CalendarContract.Events.DTEND))
        assertEquals("Asia/Kolkata", v.getAsString(CalendarContract.Events.EVENT_TIMEZONE))
        // All-day: UTC midnights in UTC.
        runBlocking { create.handler(jsonOf("title" to "Trip", "start" to "2026-12-20", "all_day" to true)) }
        val d = provider.inserted.last()
        assertEquals(1, d.getAsInteger(CalendarContract.Events.ALL_DAY))
        assertEquals("UTC", d.getAsString(CalendarContract.Events.EVENT_TIMEZONE))
        assertEquals(java.time.LocalDate.of(2026, 12, 20).atStartOfDay(java.time.ZoneOffset.UTC).toInstant().toEpochMilli(),
            d.getAsLong(CalendarContract.Events.DTSTART))
    }

    @Test fun calendarHelpers() {
        val cals = listOf(PhoneCalendar.Calendar(1, "Work", "me@corp.com", false), PhoneCalendar.Calendar(2, "Me", "me@gmail.com", true))
        assertEquals(2L, PhoneCalendar.pickCalendar(cals, "")?.id)
        assertEquals(1L, PhoneCalendar.pickCalendar(cals, "work")?.id)
        assertEquals(1L, PhoneCalendar.pickCalendar(cals, "corp")?.id)
        assertNull(PhoneCalendar.pickCalendar(emptyList(), ""))
        assertNull(PhoneCalendar.parseTime("", zone))
        assertEquals(PhoneCalendar.parseTime("2026-12-15T00:00", zone), PhoneCalendar.parseTime("2026-12-15", zone))
    }

    // ── Google ──────────────────────────────────────────────────────────────

    private fun b64(s: String) = Base64.encodeToString(s.toByteArray(), Base64.URL_SAFE or Base64.NO_WRAP)

    private fun google(auth: FakeGoogleAuth = FakeGoogleAuth(), route: (RecordedRequest) -> MockResponse): Pair<GoogleConnector, DeviceDb> {
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse { requests += request; return route(request) }
        }
        server.start()
        val db = DeviceDb(ctx, null)
        return GoogleConnector(db, auth, server.url("/").toString().trimEnd('/')) to db
    }

    private fun json(s: String) = MockResponse().setHeader("Content-Type", "application/json").setBody(s)

    @Test fun unreadCountAndSearchReadGmail() {
        val (g, _) = google { r ->
            val p = r.path.orEmpty()
            when {
                p.startsWith("/gmail/v1/users/me/labels/INBOX") -> json("""{"messagesUnread":12,"threadsUnread":9,"messagesTotal":400}""")
                p.startsWith("/gmail/v1/users/me/messages?") -> json("""{"messages":[{"id":"m1aaaa"},{"id":"m2bbbb"}],"resultSizeEstimate":12}""")
                p.startsWith("/gmail/v1/users/me/messages/m1aaaa") -> json("""{"id":"m1aaaa","labelIds":["UNREAD","INBOX"],"snippet":"Your bill &amp; more",
                    "payload":{"headers":[{"name":"From","value":"Airtel <bills@airtel.in>"},{"name":"Subject","value":"Bill"},{"name":"Date","value":"Mon, 14 Dec 2026"}]}}""")
                else -> json("""{"id":"m2bbbb","labelIds":["INBOX"],"snippet":"hi","payload":{"headers":[{"name":"From","value":"Asha"}]}}""")
            }
        }
        val tools = g.tools()
        assertEquals("Inbox: 12 unread message(s) in 9 conversation(s); 400 messages in total.",
            runBlocking { tool(tools, "gmail_unread_count").handler(jsonOf()) })
        val out = runBlocking { tool(tools, "gmail_search").handler(jsonOf("q" to "is:unread")) }
        assertTrue(out, out.startsWith("About 12 match \"is:unread\"; showing 2:"))
        assertTrue(out, out.contains("- [m1aaaa] Mon, 14 Dec 2026 · Airtel <bills@airtel.in> · Bill · unread\n  Your bill & more"))
        assertTrue(out, out.contains("[m2bbbb]"))
        // The token rode as a bearer token; the query was encoded.
        assertTrue(requests.all { it.getHeader("Authorization") == "Bearer tok1" })
        assertTrue(requests.any { it.path!!.contains("q=is%3Aunread") })
    }

    @Test fun readingAMessagePrefersPlainTextAndFallsBackToHtml() {
        val plain = """{"payload":{"mimeType":"multipart/alternative","headers":[{"name":"Subject","value":"Hi"},{"name":"From","value":"a@b.c"}],
            "parts":[{"mimeType":"text/html","body":{"data":"${b64("<p>html</p>")}"}},{"mimeType":"text/plain","body":{"data":"${b64("Plain body ✓")}"}},
            {"mimeType":"application/pdf","filename":"bill.pdf","body":{"attachmentId":"x"}}]}}"""
        val html = """{"payload":{"mimeType":"text/html","headers":[],"body":{"data":"${b64("<div>Hello <b>there</b></div><script>x()</script>")}"}}}"""
        val (g, _) = google { r -> json(if (r.path!!.contains("plainmsg")) plain else html) }
        val a = runBlocking { tool(g.tools(), "gmail_read").handler(jsonOf("id" to "plainmsg")) }
        assertTrue(a, a.contains("Subject: Hi"))
        assertTrue(a, a.contains("Attachments: bill.pdf"))
        assertTrue(a, a.endsWith("Plain body ✓"))
        val b = runBlocking { tool(g.tools(), "gmail_read").handler(jsonOf("id" to "htmlmsg")) }
        assertTrue(b, b.contains("Hello"))
        assertFalse(b.contains("x()"))
        // A made-up id never reaches the URL.
        try { runBlocking { tool(g.tools(), "gmail_read").handler(jsonOf("id" to "../../drive")) }; fail() } catch (_: ToolError) {}
    }

    @Test fun aStaleTokenIsRefreshedOnceAndGoogleErrorsAreExplained() {
        val auth = FakeGoogleAuth()
        val (g, _) = google(auth) { r ->
            when {
                r.getHeader("Authorization") == "Bearer tok1" -> MockResponse().setResponseCode(401)
                r.path!!.contains("/drive/") -> MockResponse().setResponseCode(403)
                    .setBody("""{"error":{"message":"Google Drive API has not been used in project 123","status":"PERMISSION_DENIED"}}""")
                else -> json("""{"messagesUnread":1,"threadsUnread":1,"messagesTotal":1}""")
            }
        }
        val out = runBlocking { tool(g.tools(), "gmail_unread_count").handler(jsonOf()) }
        assertTrue(out.startsWith("Inbox: 1 unread"))
        assertEquals(listOf("tok1"), auth.cleared)
        try {
            runBlocking { tool(g.tools(), "drive_files").handler(jsonOf()) }
            fail()
        } catch (e: ToolError) {
            assertTrue(e.message!!, e.message!!.contains("isn't turned on in the Google Cloud project"))
        }
    }

    @Test fun firstUseSignsInWithGooglesSheetAndRemembersTheAccount() {
        val auth = FakeGoogleAuth(signedIn = false)
        val (g, db) = google(auth) { r ->
            if (r.path!!.startsWith("/oauth2/v3/userinfo")) json("""{"email":"owner@gmail.com"}""")
            else json("""{"messagesUnread":3,"threadsUnread":2,"messagesTotal":9}""")
        }
        assertFalse(g.connected)
        val out = runBlocking { tool(g.tools(), "gmail_unread_count").handler(jsonOf()) }
        assertTrue(out.startsWith("Inbox: 3 unread"))
        assertEquals(1, auth.interactiveCalls)
        assertTrue(g.connected)
        assertEquals("owner@gmail.com", g.email)
        val acct = g.status().objs("accounts").single()
        assertEquals("owner@gmail.com", acct.s("identity"))
        assertTrue(db.get("google_connected") == "1")
    }

    @Test fun withNoScreenToSignInTheToolSaysHow() {
        val (g, _) = google(FakeGoogleAuth(signedIn = false, canShowSheet = false)) { json("{}") }
        try {
            runBlocking { tool(g.tools(), "gmail_search").handler(jsonOf()) }
            fail()
        } catch (e: ToolError) {
            assertTrue(e.message!!, e.message!!.contains("app wasn't on screen"))
        }
        assertFalse(g.connected)
    }

    @Test fun writeToolsAppearOnlyWithWriteOnAndSendBuildsASafeMessage() {
        val (g, _) = google { r -> json("""{"id":"sent1"}""") }
        assertEquals(setOf("gmail_unread_count", "gmail_search", "gmail_read", "drive_files", "tasks_list"), g.tools().map { it.name }.toSet())
        g.setWrite(true)
        val send = tool(g.tools(), "gmail_send")
        assertTrue(send.destructive)
        assertTrue(tool(g.tools(), "tasks_add").destructive)
        val out = runBlocking { send.handler(jsonOf("to" to "Ravi <ravi@example.com>", "subject" to "Hi\r\nBcc: evil@x.com", "body" to "See you ✓")) }
        assertEquals("Sent to ravi@example.com. Gmail id sent1.", out)
        val raw = JsonCodec.parseToJsonElement(requests.single().body.readUtf8()).obj().s("raw")
        val mime = String(Base64.decode(raw, Base64.URL_SAFE))
        assertTrue(mime, mime.startsWith("To: ravi@example.com\r\nSubject: =?UTF-8?B?"))
        assertFalse(mime, mime.contains("Bcc:"))
        val body = mime.substringAfter("\r\n\r\n")
        assertEquals("See you ✓", String(Base64.decode(body, Base64.DEFAULT)))
        try { GoogleConnector.addresses("not an address"); fail() } catch (_: ToolError) {}
        g.setRead(false)
        assertEquals(setOf("gmail_send", "tasks_add"), g.tools().map { it.name }.toSet())
    }

    @Test fun tasksAddSendsADueDate() {
        val (g, _) = google { json("""{"id":"t1"}""") }
        g.setWrite(true)
        val out = runBlocking { tool(g.tools(), "tasks_add").handler(jsonOf("title" to "Pay rent", "due" to "2026-12-20")) }
        assertEquals("Added task \"Pay rent\" due 2026-12-20 (id t1).", out)
        val sent = JsonCodec.parseToJsonElement(requests.single().body.readUtf8()).obj()
        assertEquals("2026-12-20T00:00:00.000Z", sent.s("due"))
        assertTrue(requests.single().path!!.startsWith("/tasks/v1/lists/@default/tasks"))
    }

    @Test fun connectorsScreenRoutesWorkOnThePhone() {
        val auth = FakeGoogleAuth(signedIn = false)
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                requests += request
                return if (request.path!!.startsWith("/oauth2/v3/userinfo")) json("""{"email":"owner@gmail.com"}""")
                else if (request.path!!.startsWith("/revoke")) MockResponse()
                else json("""{"messagesUnread":5,"threadsUnread":5,"messagesTotal":5}""")
            }
        }
        server.start()
        val a = DeviceAgent(ctx, dbName = null, sealer = NoSeal, googleAuth = auth, googleApi = server.url("/").toString().trimEnd('/'))
        val api = DeviceApi(a)
        val list = runBlocking { api.get("/api/connectors") }.objs("connectors")
        // Google first; Phase 25.5 adds the other presets after it.
        assertEquals("google", list.first().s("id"))
        assertFalse(list.first().b("connected"))
        val r = runBlocking { api.post("/api/connectors/google/connect", jsonOf("label" to "")) }
        assertTrue(r.b("ok")); assertEquals("done", r.s("mode")); assertEquals("owner@gmail.com", r.s("identity"))
        assertTrue(runBlocking { api.get("/api/connectors") }.objs("connectors").first { it.s("id") == "google" }.b("connected"))
        val test = runBlocking { api.post("/api/connectors/google/test", jsonOf()) }
        assertTrue(test.s("detail"), test.b("ok"))
        runBlocking { api.patch("/api/connectors/google", jsonOf("write" to true)) }
        assertTrue(a.toolCatalog().any { it.name == "gmail_send" })
        assertTrue(a.toolCatalog().any { it.name == "calendar_events" })
        runBlocking { api.delete("/api/connectors/google?account=owner%40gmail.com") }
        assertFalse(a.google.connected)
        assertTrue(requests.any { it.path!!.startsWith("/revoke") })
    }

    @Test fun mailFilesTasksAndCalendarAreUntrusted() {
        for (t in listOf("gmail_search", "gmail_read", "drive_files", "tasks_list", "calendar_events"))
            assertTrue(t, t in PhoneGate.UNTRUSTED_TOOLS)
    }
}
