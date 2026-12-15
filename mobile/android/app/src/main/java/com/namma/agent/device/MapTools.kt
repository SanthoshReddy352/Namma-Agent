package com.namma.agent.device

import android.content.Context
import android.location.Address
import android.location.Geocoder
import android.os.Build
import com.namma.agent.data.JsonCodec
import com.namma.agent.data.a
import com.namma.agent.data.d
import com.namma.agent.data.jsonOf
import com.namma.agent.data.o
import com.namma.agent.data.obj
import com.namma.agent.data.s
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.OkHttpClient
import okhttp3.Request
import java.util.Locale
import java.util.concurrent.TimeUnit
import kotlin.coroutines.resume
import kotlin.math.roundToInt

/** A point with a name, for a route's ends or a place. */
data class GeoPoint(val lat: Double, val lng: Double, val label: String = "") {
    fun json() = jsonOf("lat" to lat, "lng" to lng, "label" to label)
    val pair get() = "%.6f,%.6f".format(Locale.US, lat, lng)
}

/** One route from the routing service: length, time, the line, and the first turns. */
data class RouteResult(val distanceM: Double, val durationS: Double, val polyline: String, val via: String, val steps: List<String>)

/**
 * Routes and places as embedded map cards (owner request 2026-12-15): "route from
 * here to X" no longer just opens the Maps app. The phone's own location is the
 * start, the destination is looked up on the phone (then OpenStreetMap's search
 * near you), the route comes from OSRM (OpenStreetMap routing, no account or key),
 * and the chat shows a map card the user taps to open the same route in Maps.
 *
 * Sent off the phone: only the two ends of the route (to the routing service) and
 * the place name (to the search, when the phone's geocoder can't find it).
 */
class MapTools(
    private val context: Context,
    private val location: LocationTools,
    private val http: OkHttpClient = HTTP,
    private val routeBase: String = ROUTE_BASE,
    private val searchBase: String = SEARCH_BASE,
) {
    fun all(): List<PhoneTool> = listOf(
        PhoneTool("show_route",
            "Show a route on a map card in the chat: distance, travel time, the line on a map, and a tap that opens it in Google Maps. " +
                "Use it for 'route / directions / how do I get to / how far is X'. The start is the phone's current location unless " +
                "'from' is given. Prefer this over open_map; use open_map only when the user wants navigation to start right now.",
            schema("to" to str("Destination: an address, a place name, or 'lat,lng'"),
                "from" to str("Start, if not where the phone is now"),
                "mode" to enumOf("How they travel (default drive)", listOf("drive", "walk", "bike", "transit")),
                required = listOf("to")),
            readOnly = true, group = GROUP) { a -> showRoute(a.s("to"), a.s("from"), a.s("mode").ifBlank { "drive" }) },
        PhoneTool("show_place",
            "Show a place on a map card in the chat (a pin, its address, and a tap that opens it in Google Maps). For 'where is X' / 'show me X on a map'.",
            schema("query" to str("The place: an address, a name, or 'lat,lng'"), required = listOf("query")),
            readOnly = true, group = GROUP) { a -> showPlace(a.s("query")) },
    )

    private suspend fun showRoute(to: String, from: String, mode: String): String {
        if (to.isBlank()) throw ToolError("Say where to.")
        val start = if (from.isBlank()) here() else find(from, null) ?: throw ToolError("Couldn't find \"$from\" on the map.")
        val end = find(to, start) ?: throw ToolError("Couldn't find \"$to\" on the map. Try a fuller address or a nearby landmark.")
        val route = if (mode == "transit") null else runCatching { route(start, end, mode) }.getOrNull()
        val card = Geo.routeCard(start, end, mode, route)
        attachCard("route", card)
        val line = if (route == null) {
            val km = Geo.haversine(start.lat, start.lng, end.lat, end.lng) / 1000
            (if (mode == "transit") "Transit times come from Google Maps, so the card opens it there. "
             else "The routing service didn't answer, so the card shows the straight line (%.1f km). ".format(Locale.US, km))
        } else "Route by ${Geo.modeWord(mode)}: ${Geo.distance(route.distanceM)}, about ${Geo.duration(route.durationS)}" +
            (if (route.via.isNotBlank()) " via ${route.via}" else "") + ". "
        return line + "From ${start.label.ifBlank { start.pair }} to ${end.label.ifBlank { end.pair }}. " +
            "A map card with the route is shown at the end of your reply; tapping it opens the route in Google Maps. " +
            "Don't paste links or coordinates; just mention the card briefly if useful."
    }

    private suspend fun showPlace(query: String): String {
        if (query.isBlank()) throw ToolError("Say which place.")
        val near = runCatching { here() }.getOrNull()
        val p = find(query, near) ?: throw ToolError("Couldn't find \"$query\" on the map.")
        attachCard("place", Geo.placeCard(p, near))
        val dist = near?.let { " About ${Geo.distance(Geo.haversine(it.lat, it.lng, p.lat, p.lng))} from the phone in a straight line." }.orEmpty()
        return "${p.label.ifBlank { query }} (${p.pair}).$dist A map card with a pin is shown at the end of your reply; tapping it opens Google Maps."
    }

    private suspend fun here(): GeoPoint {
        val loc = location.here()
        val area = runCatching { location.area(loc.latitude, loc.longitude) }.getOrNull()
        return GeoPoint(loc.latitude, loc.longitude, area?.let { "Your location · $it" } ?: "Your location")
    }

    /** A place by "lat,lng", the phone's geocoder (biased near [near]), then OpenStreetMap search. */
    internal suspend fun find(query: String, near: GeoPoint?): GeoPoint? {
        Geo.parseLatLng(query)?.let { return it.copy(label = query.trim()) }
        geocoder(query, near)?.let { return it }
        return runCatching { nominatim(query, near) }.getOrNull()
    }

    private suspend fun geocoder(query: String, near: GeoPoint?): GeoPoint? {
        if (!Geocoder.isPresent()) return null
        val g = Geocoder(context, Locale.getDefault())
        suspend fun ask(box: Boolean): Address? = if (Build.VERSION.SDK_INT >= 33) suspendCancellableCoroutine { c ->
            val l = object : Geocoder.GeocodeListener {
                override fun onGeocode(list: MutableList<Address>) = c.resume(list.firstOrNull())
                override fun onError(message: String?) = c.resume(null)
            }
            if (box && near != null) g.getFromLocationName(query, 1, near.lat - 0.5, near.lng - 0.5, near.lat + 0.5, near.lng + 0.5, l)
            else g.getFromLocationName(query, 1, l)
        } else withContext(Dispatchers.IO) {
            @Suppress("DEPRECATION")
            runCatching {
                if (box && near != null) g.getFromLocationName(query, 1, near.lat - 0.5, near.lng - 0.5, near.lat + 0.5, near.lng + 0.5)
                else g.getFromLocationName(query, 1)
            }.getOrNull()?.firstOrNull()
        }
        val a = runCatching { ask(true) ?: ask(false) }.getOrNull() ?: return null
        val label = (0..a.maxAddressLineIndex).mapNotNull { a.getAddressLine(it) }.joinToString(", ").ifBlank { a.featureName ?: query }
        return GeoPoint(a.latitude, a.longitude, Geo.shortLabel(query, label))
    }

    private suspend fun nominatim(query: String, near: GeoPoint?): GeoPoint? = withContext(Dispatchers.IO) {
        val url = searchBase.toHttpUrl().newBuilder().addQueryParameter("q", query).addQueryParameter("format", "jsonv2")
            .addQueryParameter("limit", "1").apply {
                if (near != null) addQueryParameter("viewbox", "%.4f,%.4f,%.4f,%.4f".format(Locale.US, near.lng - 0.4, near.lat + 0.4, near.lng + 0.4, near.lat - 0.4))
            }.build()
        val body = http.newCall(Request.Builder().url(url).header("User-Agent", UA).build()).execute().use { r ->
            if (!r.isSuccessful) return@withContext null
            r.body?.string().orEmpty()
        }
        val first = runCatching { JsonCodec.parseToJsonElement(body) as JsonArray }.getOrNull()?.firstOrNull()?.obj() ?: return@withContext null
        val lat = first.s("lat").toDoubleOrNull() ?: return@withContext null
        val lng = first.s("lon").toDoubleOrNull() ?: return@withContext null
        GeoPoint(lat, lng, Geo.shortLabel(query, first.s("display_name")))
    }

    internal suspend fun route(a: GeoPoint, b: GeoPoint, mode: String): RouteResult? = withContext(Dispatchers.IO) {
        val url = "$routeBase/${Geo.osrmProfile(mode)}/route/v1/driving/" +
            "%.6f,%.6f;%.6f,%.6f".format(Locale.US, a.lng, a.lat, b.lng, b.lat) + "?overview=full&geometries=polyline&steps=true"
        val body = http.newCall(Request.Builder().url(url).header("User-Agent", UA).build()).execute().use { r ->
            if (!r.isSuccessful) return@withContext null
            r.body?.string().orEmpty()
        }
        Geo.parseOsrm(body)
    }

    companion object {
        const val GROUP = "location"
        const val ROUTE_BASE = "https://routing.openstreetmap.de"
        const val SEARCH_BASE = "https://nominatim.openstreetmap.org/search"
        const val UA = "Namma-Agent-Android/2.0 (maps card)"
        val HTTP: OkHttpClient = OkHttpClient.Builder().connectTimeout(10, TimeUnit.SECONDS).readTimeout(15, TimeUnit.SECONDS).build()

        private fun schema(vararg props: Pair<String, JsonObject>, required: List<String> = emptyList()): JsonObject =
            jsonOf("type" to "object", "properties" to jsonOf(*props), "required" to required)
        private fun str(desc: String) = jsonOf("type" to "string", "description" to desc)
        private fun enumOf(desc: String, values: List<String>) = jsonOf("type" to "string", "description" to desc, "enum" to values)
    }
}

/** Pure geography helpers for the map cards (unit-tested). */
object Geo {
    fun parseLatLng(text: String): GeoPoint? {
        val m = Regex("^\\s*(-?\\d{1,2}(?:\\.\\d+)?)\\s*,\\s*(-?\\d{1,3}(?:\\.\\d+)?)\\s*$").find(text) ?: return null
        val lat = m.groupValues[1].toDouble(); val lng = m.groupValues[2].toDouble()
        return if (lat in -90.0..90.0 && lng in -180.0..180.0) GeoPoint(lat, lng) else null
    }

    /** The first part of a long address, unless the user's own words are shorter and clearer. */
    /** "Indiranagar, Bengaluru" from a geocoder address; null when it names no area. */
    fun areaLabel(subLocality: String?, locality: String?, subAdminArea: String?): String? =
        listOfNotNull(subLocality, locality ?: subAdminArea).map { it.trim() }.filter { it.isNotBlank() }.distinct()
            .joinToString(", ").ifBlank { null }

    fun shortLabel(query: String, address: String): String {
        val parts = address.split(",").map { it.trim() }.filter { it.isNotBlank() }
        if (parts.isEmpty()) return query.trim()
        return parts.take(2).joinToString(", ")
    }

    fun osrmProfile(mode: String) = when (mode) { "walk" -> "routed-foot"; "bike" -> "routed-bike"; else -> "routed-car" }
    fun modeWord(mode: String) = when (mode) { "walk" -> "walking"; "bike" -> "bike"; "transit" -> "transit"; else -> "car" }

    /** OSRM's JSON → the first route, or null. */
    fun parseOsrm(body: String): RouteResult? {
        val o = runCatching { JsonCodec.parseToJsonElement(body).obj() }.getOrNull() ?: return null
        if (o.s("code") != "Ok") return null
        val r = o.a("routes").firstOrNull()?.obj() ?: return null
        val leg = r.a("legs").firstOrNull()?.obj()
        val steps = leg?.a("steps").orEmpty().mapNotNull { it.obj().let(::stepText) }.filter { it.isNotBlank() }
        return RouteResult(r.d("distance") ?: 0.0, r.d("duration") ?: 0.0, r.s("geometry"), leg?.s("summary").orEmpty(), steps.take(8))
    }

    private fun stepText(st: JsonObject): String {
        val m = st.o("maneuver"); val type = m.s("type"); val mod = m.s("modifier"); val road = st.s("name")
        val onto = if (road.isNotBlank()) " onto $road" else ""
        return when (type) {
            "depart" -> if (road.isNotBlank()) "Head out on $road" else "Start"
            "arrive" -> "Arrive"
            "turn", "end of road", "fork" -> if (mod.isNotBlank()) "Turn ${mod.replace("slight ", "slightly ")}$onto" else "Turn$onto"
            "roundabout", "rotary" -> "Take the roundabout$onto"
            "merge" -> "Merge$onto"
            "on ramp" -> "Take the ramp$onto"
            "off ramp" -> "Take the exit$onto"
            "new name", "continue" -> if (road.isNotBlank()) "Continue on $road" else ""
            else -> ""
        }
    }

    /** Google's encoded polyline (precision 5) → points. */
    fun decode(poly: String): List<Pair<Double, Double>> {
        val out = ArrayList<Pair<Double, Double>>()
        var i = 0; var lat = 0; var lng = 0
        fun next(): Int? {
            var shift = 0; var result = 0
            while (true) {
                if (i >= poly.length) return null
                val b = poly[i++].code - 63
                result = result or ((b and 0x1f) shl shift)
                shift += 5
                if (b < 0x20) break
            }
            return if (result and 1 != 0) (result shr 1).inv() else result shr 1
        }
        while (i < poly.length) {
            lat += next() ?: break
            lng += next() ?: break
            out += lat / 1e5 to lng / 1e5
        }
        return out
    }

    fun encode(points: List<Pair<Double, Double>>): String {
        val sb = StringBuilder()
        var pLat = 0; var pLng = 0
        fun put(v: Int) {
            var n = if (v < 0) (v shl 1).inv() else v shl 1
            while (n >= 0x20) { sb.append(((0x20 or (n and 0x1f)) + 63).toChar()); n = n shr 5 }
            sb.append((n + 63).toChar())
        }
        for ((la, ln) in points) {
            val a = (la * 1e5).roundToInt(); val b = (ln * 1e5).roundToInt()
            put(a - pLat); put(b - pLng); pLat = a; pLng = b
        }
        return sb.toString()
    }

    /** Thin a long line for the card (keeps the ends; a map card needs a few hundred points at most). */
    fun thin(points: List<Pair<Double, Double>>, max: Int = 400): List<Pair<Double, Double>> {
        if (points.size <= max) return points
        val step = points.size.toDouble() / (max - 1)
        return (0 until max - 1).map { points[(it * step).toInt()] } + points.last()
    }

    fun haversine(lat1: Double, lng1: Double, lat2: Double, lng2: Double): Double {
        val r = 6_371_000.0
        val dLat = Math.toRadians(lat2 - lat1); val dLng = Math.toRadians(lng2 - lng1)
        val h = Math.sin(dLat / 2).let { it * it } + Math.cos(Math.toRadians(lat1)) * Math.cos(Math.toRadians(lat2)) * Math.sin(dLng / 2).let { it * it }
        return 2 * r * Math.asin(Math.sqrt(h))
    }

    fun distance(m: Double): String = when {
        m < 950 -> "${((m / 10).roundToInt() * 10).coerceAtLeast(10)} m"
        m < 99_500 -> "%.1f km".format(Locale.US, m / 1000)
        else -> "${(m / 1000).roundToInt()} km"
    }

    fun duration(s: Double): String {
        val min = (s / 60).roundToInt().coerceAtLeast(1)
        return if (min < 60) "$min min" else "${min / 60} h" + (if (min % 60 != 0) " ${min % 60} min" else "")
    }

    /** Opens the route in the Maps app when installed (the https form), else the browser. */
    fun directionsUrl(a: GeoPoint, b: GeoPoint, mode: String): String {
        val travel = when (mode) { "walk" -> "walking"; "bike" -> "bicycling"; "transit" -> "transit"; else -> "driving" }
        return "https://www.google.com/maps/dir/?api=1&origin=${a.pair}&destination=${b.pair}&travelmode=$travel"
    }

    /** Turn-by-turn navigation straight away (Google Maps' own scheme). */
    fun navigationUri(b: GeoPoint, mode: String): String {
        val m = when (mode) { "walk" -> "w"; "bike" -> "b"; else -> "d" }
        return "google.navigation:q=${b.pair}&mode=$m"
    }

    fun routeCard(a: GeoPoint, b: GeoPoint, mode: String, r: RouteResult?): JsonObject {
        val line = r?.polyline?.takeIf { it.isNotBlank() }?.let { encode(thin(decode(it))) } ?: encode(listOf(a.lat to a.lng, b.lat to b.lng))
        return jsonOf(
            "title" to b.label.ifBlank { b.pair }, "from" to a.json(), "to" to b.json(), "mode" to mode,
            "distance_m" to (r?.distanceM ?: haversine(a.lat, a.lng, b.lat, b.lng)), "duration_s" to r?.durationS,
            "straight" to (r == null), "via" to r?.via.orEmpty(), "steps" to r?.steps.orEmpty(), "poly" to line,
            "maps_url" to directionsUrl(a, b, mode), "nav_uri" to if (mode == "transit") "" else navigationUri(b, mode),
            "source" to if (r == null) "" else "OSRM",
        )
    }

    fun placeCard(p: GeoPoint, near: GeoPoint?): JsonObject = jsonOf(
        "title" to p.label.ifBlank { p.pair }, "at" to p.json(), "near" to near?.json(),
        "maps_url" to "https://www.google.com/maps/search/?api=1&query=${p.pair}",
        "nav_uri" to navigationUri(p, "drive"),
    )
}
