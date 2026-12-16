package com.namma.agent.device

import android.Manifest
import android.app.KeyguardManager
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.os.BatteryManager
import androidx.core.content.ContextCompat
import com.namma.agent.data.jsonOf
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

/**
 * Phase 24.2: this phone's capability advert for the linked agent's device mesh. Sent in
 * `phone_hello` and as `phone_status` every couple of minutes while linked: battery,
 * network, locked or not, the UPI apps installed (names only), and what it can do
 * (`sms`, `biometric`, `camera`, `location`, `call`). With the Lab "Situation summary"
 * on, it also carries the one-line situation and its yes/no facts (24.3).
 */
object DeviceStatus {
    fun build(ctx: Context): JsonObject {
        val pm = ctx.packageManager
        val battery = runCatching {
            (ctx.getSystemService(Context.BATTERY_SERVICE) as BatteryManager).getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY)
        }.getOrNull()?.takeIf { it in 0..100 }
        val charging = runCatching {
            val st = ctx.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))?.getIntExtra(BatteryManager.EXTRA_STATUS, -1)
            st == BatteryManager.BATTERY_STATUS_CHARGING || st == BatteryManager.BATTERY_STATUS_FULL
        }.getOrDefault(false)
        val cm = ctx.getSystemService(ConnectivityManager::class.java)
        val caps = runCatching { cm?.getNetworkCapabilities(cm.activeNetwork) }.getOrNull()
        val network = network(
            caps?.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) == true,
            caps?.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) == true,
            caps?.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET) == true,
            caps != null,
        )
        val metered = runCatching { cm?.isActiveNetworkMetered }.getOrNull() ?: false
        val unlocked = runCatching { !(ctx.getSystemService(Context.KEYGUARD_SERVICE) as KeyguardManager).isDeviceLocked }.getOrNull()
        val upi = runCatching { UpiHandoff.apps(ctx).map { it.label } }.getOrDefault(emptyList())
        val can = capabilities(
            sms = NotificationTools.hasAccess(ctx),
            // The approval key needs a secure lock screen (fingerprint, face or PIN).
            biometric = ApprovalKey.supported && runCatching {
                (ctx.getSystemService(Context.KEYGUARD_SERVICE) as KeyguardManager).isDeviceSecure
            }.getOrDefault(false),
            camera = pm.hasSystemFeature(PackageManager.FEATURE_CAMERA_ANY),
            location = ContextCompat.checkSelfPermission(ctx, Manifest.permission.ACCESS_COARSE_LOCATION) == PackageManager.PERMISSION_GRANTED ||
                ContextCompat.checkSelfPermission(ctx, Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED,
            call = pm.hasSystemFeature(PackageManager.FEATURE_TELEPHONY),
        )
        val situation = runCatching { Situation.current(ctx) }.getOrNull()
        return jsonOf(
            "battery" to battery, "charging" to charging, "network" to network, "metered" to metered,
            "unlocked" to unlocked, "upi_apps" to JsonArray(upi.map { JsonPrimitive(it) }),
            "caps" to JsonArray(can.map { JsonPrimitive(it) }),
            "situation" to (situation?.first ?: ""),
            "situation_facts" to situation?.second,
        )
    }

    /** wifi | cellular | ethernet | offline | unknown. */
    fun network(wifi: Boolean, cellular: Boolean, ethernet: Boolean, connected: Boolean): String = when {
        !connected -> "offline"
        wifi -> "wifi"
        ethernet -> "ethernet"
        cellular -> "cellular"
        else -> "unknown"
    }

    fun capabilities(sms: Boolean, biometric: Boolean, camera: Boolean, location: Boolean, call: Boolean): List<String> =
        listOfNotNull("sms".takeIf { sms }, "biometric".takeIf { biometric }, "camera".takeIf { camera },
            "location".takeIf { location }, "call".takeIf { call })
}
