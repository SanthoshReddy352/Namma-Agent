package com.namma.agent.device

import android.Manifest
import android.annotation.SuppressLint
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.location.Address
import android.location.Geocoder
import android.os.Build
import android.os.SystemClock
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import com.google.android.gms.location.ActivityRecognition
import com.google.android.gms.location.ActivityTransition
import com.google.android.gms.location.ActivityTransitionRequest
import com.google.android.gms.location.ActivityTransitionResult
import com.google.android.gms.location.DetectedActivity
import com.google.android.gms.location.Geofence
import com.google.android.gms.location.GeofenceStatusCodes
import com.google.android.gms.location.GeofencingEvent
import com.google.android.gms.location.GeofencingRequest
import com.google.android.gms.location.LocationServices
import com.google.android.gms.location.Priority
import com.google.android.gms.tasks.CancellationTokenSource
import com.google.android.gms.tasks.Task
import com.namma.agent.MainActivity
import com.namma.agent.data.Nudges
import com.namma.agent.data.b
import com.namma.agent.data.d
import com.namma.agent.data.i
import com.namma.agent.data.jsonOf
import com.namma.agent.data.s
import com.namma.agent.work.NudgeAlerts
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.long
import kotlinx.serialization.json.jsonPrimitive
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.UUID
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException

/** One "remind me when I get to / leave a place" reminder, kept on the phone. */
data class PlaceReminder(
    val id: String, val text: String, val lat: Double, val lng: Double,
    val radius: Int, val on: String, val label: String, val created: Long,
)

/**
 * Phase 21.1: where the phone is, place reminders (geofences) and what you're doing
 * (walking, driving…). Google Play services does the sensing; this app keeps the
 * reminders and shows one when you arrive or leave, even with the app closed.
 *
 * Location goes to the model only when a tool is called. A place reminder needs
 * location "Allow all the time", which Android grants on its own settings page.
 */
class LocationTools(private val context: Context) {

    fun all(): List<PhoneTool> = listOf(
        PhoneTool("my_location", "Where the phone is now: the nearest address and coordinates.",
            schema(), readOnly = true, group = GROUP) { myLocation() },
        PhoneTool("add_place_reminder", "Remind the user when they arrive at or leave a place (\"remind me to buy milk when I leave work\"). " +
            "Give place (an address or name the phone can look up) or here=true for where the phone is now. Fires once, with the app closed too.",
            schema("text" to str("What to remind them of"), "place" to str("Address or place name, e.g. 'Koramangala, Bengaluru'"),
                "here" to bool("Use the phone's current location instead of place"),
                "on" to enumOf("When (default arrive)", listOf("arrive", "leave")),
                "radius_m" to int("How close counts as there, 100-2000 m, default 200"), required = listOf("text")),
            group = GROUP) { a -> addReminder(a.s("text"), a.s("place"), a.b("here"), a.s("on", "arrive"), a.i("radius_m", 200).coerceIn(100, 2000)) },
        PhoneTool("list_place_reminders", "The place reminders that are waiting, with their ids.",
            schema(), readOnly = true, group = GROUP) { listReminders() },
        PhoneTool("remove_place_reminder", "Cancel a place reminder by its id from list_place_reminders.",
            schema("id" to str("The reminder's id"), required = listOf("id")), group = GROUP) { a -> removeReminder(a.s("id")) },
        PhoneTool("current_activity", "What the user seems to be doing, from the phone's motion sensors: still, walking, running, cycling or in a vehicle, and since when.",
            schema(), readOnly = true, group = GROUP) { currentActivity() },
    )

    private val prefs get() = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    // ── location ─────────────────────────────────────────────────────────────

    private suspend fun needForeground() {
        val perms = arrayOf(Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION)
        if (UiBridge.ensure(context, perms, "To use where the phone is, allow location. It's only read when you ask or a place reminder is waiting.")) return
        throw ToolError(if (UiBridge.host == null) "Location isn't allowed yet. Open the app on the phone and ask again, and it will ask for it."
                        else "Location wasn't allowed. Only the owner can allow it: Settings → This phone → Location.")
    }

    @SuppressLint("MissingPermission")
    internal suspend fun here(): android.location.Location {
        needForeground()
        val fused = LocationServices.getFusedLocationProviderClient(context)
        val cts = CancellationTokenSource()
        return fused.getCurrentLocation(Priority.PRIORITY_HIGH_ACCURACY, cts.token).awaitTask()
            ?: fused.lastLocation.awaitTask()
            ?: throw ToolError("The phone couldn't get a location fix. Is location turned on in quick settings?")
    }

    private suspend fun myLocation(): String {
        val loc = here()
        val addr = reverse(loc.latitude, loc.longitude)
        return "Near ${addr ?: "an unknown address"} (${coords(loc.latitude, loc.longitude)}, accurate to about ${loc.accuracy.toInt()} m)."
    }

    internal suspend fun reverse(lat: Double, lng: Double): String? = geocode { g ->
        if (Build.VERSION.SDK_INT >= 33) suspendCancellableCoroutine { c ->
            g.getFromLocation(lat, lng, 1, object : Geocoder.GeocodeListener {
                override fun onGeocode(list: MutableList<Address>) = c.resume(list.firstOrNull()?.let(::addressLine))
                override fun onError(message: String?) = c.resume(null)
            })
        } else @Suppress("DEPRECATION") g.getFromLocation(lat, lng, 1)?.firstOrNull()?.let(::addressLine)
    }

    /** The area the phone is in ("Indiranagar, Bengaluru"), not a street address. */
    internal suspend fun area(lat: Double, lng: Double): String? = geocode { g ->
        val a: Address? = if (Build.VERSION.SDK_INT >= 33) suspendCancellableCoroutine { c ->
            g.getFromLocation(lat, lng, 1, object : Geocoder.GeocodeListener {
                override fun onGeocode(list: MutableList<Address>) = c.resume(list.firstOrNull())
                override fun onError(message: String?) = c.resume(null)
            })
        } else @Suppress("DEPRECATION") g.getFromLocation(lat, lng, 1)?.firstOrNull()
        a?.let { Geo.areaLabel(it.subLocality, it.locality, it.subAdminArea) }
    }

    internal suspend fun lookup(place: String): Address? = geocode { g ->
        if (Build.VERSION.SDK_INT >= 33) suspendCancellableCoroutine { c ->
            g.getFromLocationName(place, 1, object : Geocoder.GeocodeListener {
                override fun onGeocode(list: MutableList<Address>) = c.resume(list.firstOrNull())
                override fun onError(message: String?) = c.resume(null)
            })
        } else @Suppress("DEPRECATION") g.getFromLocationName(place, 1)?.firstOrNull()
    }

    private suspend fun <T> geocode(block: suspend (Geocoder) -> T?): T? =
        if (!Geocoder.isPresent()) null else withContext(Dispatchers.IO) { runCatching { block(Geocoder(context)) }.getOrNull() }

    // ── place reminders ──────────────────────────────────────────────────────

    private suspend fun addReminder(text: String, place: String, here: Boolean, on: String, radius: Int): String {
        if (text.isBlank()) throw ToolError("Say what to remind them of.")
        if (!here && place.isBlank()) throw ToolError("Say where: a place to look up, or here=true for where the phone is now.")
        needForeground()
        if (Build.VERSION.SDK_INT >= 29 && !UiBridge.ensure(context, arrayOf(Manifest.permission.ACCESS_BACKGROUND_LOCATION),
                "A place reminder has to notice you arriving while the app is closed, so Android needs location \"Allow all the time\". It's used only for your place reminders."))
            throw ToolError("Place reminders need location \"Allow all the time\", which only the owner can turn on: Settings → This phone → Place reminders. Nothing was saved.")
        val (lat, lng, label) = if (here) {
            val loc = here(); Triple(loc.latitude, loc.longitude, reverse(loc.latitude, loc.longitude) ?: "where you were")
        } else {
            val a = lookup(place) ?: throw ToolError("The phone couldn't find '$place' on the map. Try a fuller address, or here=true.")
            Triple(a.latitude, a.longitude, addressLine(a))
        }
        val r = PlaceReminder(UUID.randomUUID().toString().take(6), text.trim(), lat, lng, radius, if (on == "leave") "leave" else "arrive", label, System.currentTimeMillis())
        register(context, listOf(r))
        save(reminders(context) + r)
        return "Saved: when you ${if (r.on == "leave") "leave" else "get to"} $label (within $radius m), I'll remind you: ${r.text} [id ${r.id}]"
    }

    private fun listReminders(): String = formatReminders(reminders(context))

    private suspend fun removeReminder(id: String): String {
        val all = reminders(context)
        val hit = all.firstOrNull { it.id == id.trim() } ?: throw ToolError("No place reminder with id '$id'. list_place_reminders shows them.")
        LocationServices.getGeofencingClient(context).removeGeofences(listOf(hit.id)).awaitOrNull()
        save(all - hit)
        return "Cancelled: ${hit.text} (${hit.label})."
    }

    private fun save(list: List<PlaceReminder>) = prefs.edit().putString(K_REMINDERS, encode(list)).apply()

    // ── activity ─────────────────────────────────────────────────────────────

    private suspend fun currentActivity(): String {
        val perm = if (Build.VERSION.SDK_INT >= 29) Manifest.permission.ACTIVITY_RECOGNITION else "com.google.android.gms.permission.ACTIVITY_RECOGNITION"
        if (!UiBridge.ensure(context, arrayOf(perm), "To tell whether you're walking, driving or still, allow physical activity. It stays on the phone until you ask."))
            throw ToolError(if (UiBridge.host == null) "Physical activity isn't allowed yet. Open the app on the phone and ask again, and it will ask for it."
                            else "Physical activity wasn't allowed. Only the owner can allow it: Settings → This phone → Movement.")
        val started = prefs.getBoolean(K_ACTIVITY_ON, false)
        if (!started) { startActivityUpdates(context); prefs.edit().putBoolean(K_ACTIVITY_ON, true).apply() }
        val last = prefs.getString(K_ACTIVITY, null)?.let { runCatching { Json.parseToJsonElement(it).jsonObject }.getOrNull() }
        return describeActivity(last?.get("type")?.jsonPrimitive?.content?.toIntOrNull(), last?.get("since")?.jsonPrimitive?.long,
            System.currentTimeMillis(), ZoneId.systemDefault(), justStarted = !started)
    }

    companion object {
        const val GROUP = "location"
        const val PREFS = "namma_places"
        const val K_REMINDERS = "reminders"
        const val K_ACTIVITY = "activity"
        const val K_ACTIVITY_ON = "activity_on"
        private const val ACTION_GEOFENCE = "com.namma.agent.PLACE_REMINDER"
        private const val ACTION_ACTIVITY = "com.namma.agent.ACTIVITY_TRANSITION"

        val ACTIVITIES = linkedMapOf(
            DetectedActivity.STILL to "still", DetectedActivity.WALKING to "walking", DetectedActivity.RUNNING to "running",
            DetectedActivity.ON_BICYCLE to "cycling", DetectedActivity.IN_VEHICLE to "in a vehicle",
        )

        fun reminders(context: Context): List<PlaceReminder> =
            decode(context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getString(K_REMINDERS, null))

        fun encode(list: List<PlaceReminder>): String = JsonArray(list.map {
            jsonOf("id" to it.id, "text" to it.text, "lat" to it.lat, "lng" to it.lng, "radius" to it.radius,
                "on" to it.on, "label" to it.label, "created" to it.created)
        }).toString()

        fun decode(raw: String?): List<PlaceReminder> = runCatching {
            Json.parseToJsonElement(raw ?: return emptyList()) as JsonArray
        }.getOrNull()?.mapNotNull { e ->
            val o = e as? JsonObject ?: return@mapNotNull null
            PlaceReminder(o.s("id"), o.s("text"), o.d("lat") ?: return@mapNotNull null, o.d("lng") ?: return@mapNotNull null,
                o.i("radius", 200), o.s("on", "arrive"), o.s("label"), (o["created"] as? JsonPrimitive)?.content?.toLongOrNull() ?: 0L)
        } ?: emptyList()

        fun formatReminders(list: List<PlaceReminder>): String =
            if (list.isEmpty()) "No place reminders are waiting."
            else list.joinToString("\n") { "[id ${it.id}] ${if (it.on == "leave") "Leaving" else "Arriving at"} ${it.label} (${it.radius} m): ${it.text}" }

        fun describeActivity(type: Int?, since: Long?, now: Long, zone: ZoneId, justStarted: Boolean): String {
            val name = type?.let { ACTIVITIES[it] }
            if (name == null || since == null) return if (justStarted)
                "I've just started watching for movement (still, walking, driving…). Android reports the current state within a few minutes: " +
                "don't call this again now; tell the user to ask again in a few minutes."
                else "No movement has been reported yet. Android reports when you start walking, driving or stop: " +
                "don't call this again now; tell the user to ask again in a few minutes."
            val mins = ((now - since) / 60_000).coerceAtLeast(0)
            val at = Instant.ofEpochMilli(since).atZone(zone).format(DateTimeFormatter.ofPattern("HH:mm"))
            return "You seem to be $name, since $at (${if (mins < 60) "$mins min" else "${mins / 60} h ${mins % 60} min"})."
        }

        fun transitionOf(on: String): Int = if (on == "leave") Geofence.GEOFENCE_TRANSITION_EXIT else Geofence.GEOFENCE_TRANSITION_ENTER

        private fun addressLine(a: Address): String =
            (0..a.maxAddressLineIndex).mapNotNull { a.getAddressLine(it) }.joinToString(", ").ifBlank {
                listOfNotNull(a.featureName, a.locality).joinToString(", ")
            }

        fun coords(lat: Double, lng: Double) = "%.5f, %.5f".format(lat, lng)

        private fun geofenceIntent(context: Context): PendingIntent = PendingIntent.getBroadcast(context, 21,
            Intent(context, PlaceReminderReceiver::class.java).setAction(ACTION_GEOFENCE),
            PendingIntent.FLAG_UPDATE_CURRENT or (if (Build.VERSION.SDK_INT >= 31) PendingIntent.FLAG_MUTABLE else 0))

        private fun activityIntent(context: Context): PendingIntent = PendingIntent.getBroadcast(context, 22,
            Intent(context, ActivityTransitionReceiver::class.java).setAction(ACTION_ACTIVITY),
            PendingIntent.FLAG_UPDATE_CURRENT or (if (Build.VERSION.SDK_INT >= 31) PendingIntent.FLAG_MUTABLE else 0))

        /** Hand [list] to Play services. Geofences vanish on reboot, so [Rearm] calls this again. */
        @SuppressLint("MissingPermission")
        suspend fun register(context: Context, list: List<PlaceReminder>) {
            if (list.isEmpty()) return
            val req = GeofencingRequest.Builder().setInitialTrigger(0).addGeofences(list.map {
                Geofence.Builder().setRequestId(it.id).setCircularRegion(it.lat, it.lng, it.radius.toFloat())
                    .setExpirationDuration(Geofence.NEVER_EXPIRE).setTransitionTypes(transitionOf(it.on)).build()
            }).build()
            runCatching { LocationServices.getGeofencingClient(context).addGeofences(req, geofenceIntent(context)).awaitTask() }.onFailure {
                throw ToolError(when ((it as? com.google.android.gms.common.api.ApiException)?.statusCode) {
                    GeofenceStatusCodes.GEOFENCE_NOT_AVAILABLE -> "The phone's location is off or set to device-only. Turn on location (and Google Location Accuracy), then ask again."
                    GeofenceStatusCodes.GEOFENCE_TOO_MANY_GEOFENCES -> "Too many place reminders are waiting (100 max). Cancel some first."
                    else -> "The phone couldn't set the place reminder (${it.message})."
                })
            }
        }

        @SuppressLint("MissingPermission")
        suspend fun startActivityUpdates(context: Context) {
            val transitions = ACTIVITIES.keys.map {
                ActivityTransition.Builder().setActivityType(it).setActivityTransition(ActivityTransition.ACTIVITY_TRANSITION_ENTER).build()
            }
            runCatching { ActivityRecognition.getClient(context).requestActivityTransitionUpdates(ActivityTransitionRequest(transitions), activityIntent(context)).awaitTask() }
                .onFailure { throw ToolError("The phone couldn't start watching for movement (${it.message}).") }
        }

        /** After a reboot or an app update: set the geofences and movement watch up again. */
        suspend fun rearm(context: Context) {
            runCatching { register(context, reminders(context)) }
            if (context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getBoolean(K_ACTIVITY_ON, false)) runCatching { startActivityUpdates(context) }
        }

        private fun schema(vararg props: Pair<String, JsonObject>, required: List<String> = emptyList()): JsonObject =
            jsonOf("type" to "object", "properties" to JsonObject(props.toMap()), "required" to required)
        private fun str(desc: String) = jsonOf("type" to "string", "description" to desc)
        private fun int(desc: String) = jsonOf("type" to "integer", "description" to desc)
        private fun bool(desc: String) = jsonOf("type" to "boolean", "description" to desc)
        private fun enumOf(desc: String, values: List<String>) = jsonOf("type" to "string", "description" to desc, "enum" to values)
    }
}

private suspend fun <T> Task<T>.awaitTask(): T? = suspendCancellableCoroutine { c ->
    addOnSuccessListener { c.resume(it) }
    addOnFailureListener { c.resumeWithException(it) }
    addOnCanceledListener { c.cancel() }
}

private suspend fun <T> Task<T>.awaitOrNull(): T? = runCatching { awaitTask() }.getOrNull()

/** A place reminder fired: show it, then forget it (they fire once). */
class PlaceReminderReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val event = GeofencingEvent.fromIntent(intent) ?: return
        if (event.hasError()) return
        val ids = event.triggeringGeofences?.map { it.requestId }?.toSet() ?: return
        val prefs = context.getSharedPreferences(LocationTools.PREFS, Context.MODE_PRIVATE)
        val all = LocationTools.reminders(context)
        val fired = all.filter { it.id in ids }
        if (fired.isEmpty()) return
        NudgeAlerts.createChannels(context)
        val open = PendingIntent.getActivity(context, 0, Intent(context, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE)
        fired.forEach { r ->
            val n = NotificationCompat.Builder(context, Nudges.CHANNEL_TIME_SENSITIVE)
                .setSmallIcon(android.R.drawable.ic_dialog_map)
                .setContentTitle(if (r.on == "leave") "Leaving ${r.label.substringBefore(",")}" else "At ${r.label.substringBefore(",")}")
                .setContentText(r.text).setStyle(NotificationCompat.BigTextStyle().bigText(r.text))
                .setContentIntent(open).setAutoCancel(true).build()
            runCatching { NotificationManagerCompat.from(context).notify(r.id.hashCode(), n) }
        }
        prefs.edit().putString(LocationTools.K_REMINDERS, LocationTools.encode(all - fired.toSet())).apply()
        LocationServices.getGeofencingClient(context).removeGeofences(fired.map { it.id })
    }
}

/** Keep the latest movement change ("walking since 9:10"), read by current_activity. */
class ActivityTransitionReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (!ActivityTransitionResult.hasResult(intent)) return
        val last = ActivityTransitionResult.extractResult(intent)?.transitionEvents?.lastOrNull {
            it.transitionType == ActivityTransition.ACTIVITY_TRANSITION_ENTER
        } ?: return
        val since = System.currentTimeMillis() - (SystemClock.elapsedRealtimeNanos() - last.elapsedRealTimeNanos) / 1_000_000
        context.getSharedPreferences(LocationTools.PREFS, Context.MODE_PRIVATE).edit()
            .putString(LocationTools.K_ACTIVITY, jsonOf("type" to last.activityType, "since" to since).toString()).apply()
    }
}

/** Geofences and the movement watch don't survive a reboot or an app update: set them again. */
class Rearm : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != Intent.ACTION_BOOT_COMPLETED && intent.action != Intent.ACTION_MY_PACKAGE_REPLACED) return
        val done = goAsync()
        CoroutineScope(Dispatchers.Default).launch { try { LocationTools.rearm(context) } finally { done.finish() } }
    }
}
