package com.namma.agent.data

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.map
import kotlinx.serialization.Serializable
import kotlinx.serialization.builtins.ListSerializer
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/** One Namma Agent instance this phone is linked to (desktop, home server, OCI VM…). */
@Serializable
data class ServerProfile(
    val id: String,
    val url: String,
    /** Encrypted device key (Android Keystore AES-GCM), never stored in plain text. */
    val tokenEnc: String = "",
    val deviceId: String = "",
    val assistantName: String = "",
    val label: String = "",
    val addedAt: Long = System.currentTimeMillis(),
    /** "remote" (an agent on a computer/server) or "device" (the agent runs on this phone). */
    val kind: String = KIND_REMOTE,
    /**
     * Other addresses of the same agent (its public URL, a LAN address), learned
     * from the server. The device key works on all of them — it's one server —
     * so when [url] can't be reached (you left home Wi-Fi) the app tries these.
     */
    val altUrls: List<String> = emptyList(),
) {
    val isDevice: Boolean get() = kind == KIND_DEVICE
    val displayName: String get() = label.ifBlank { assistantName.ifBlank { if (isDevice) "This phone" else hostOf(url) } }
    val host: String get() = if (isDevice) "on this phone" else hostOf(url)

    /** Every address to try, the one it was linked with first. */
    val routes: List<String> get() = (listOf(url) + altUrls).filter { it.startsWith("http") }.distinct()

    companion object {
        const val KIND_REMOTE = "remote"
        const val KIND_DEVICE = "device"
        const val DEVICE_URL = "device://local"
    }
}

/** Addresses from the server's `gateway_urls()` ({public, lan}) a phone could use — never loopback. */
fun altUrlsFrom(urls: kotlinx.serialization.json.JsonObject, except: String = ""): List<String> {
    val out = mutableListOf<String>()
    fun add(u: String) {
        val v = u.trim().trimEnd('/')
        if (v.startsWith("http") && !isLoopback(v) && v != except && v !in out) out += v
    }
    add(urls.s("public"))
    urls.a("lan").strings().forEach { add(it) }
    return out
}

fun isLoopback(url: String): Boolean = Regex("""^https?://(127\.|localhost|\[::1])""", RegexOption.IGNORE_CASE).containsMatchIn(url)

fun hostOf(url: String): String =
    url.removePrefix("https://").removePrefix("http://").substringBefore('/').ifBlank { url }

private val Context.dataStore by preferencesDataStore(name = "namma")

/** Server profiles + app preferences, in DataStore. Device keys are sealed with a Keystore key. */
class ServerStore(private val context: Context) {
    private val kServers = stringPreferencesKey("servers")
    private val kActive = stringPreferencesKey("active")
    private val kTheme = stringPreferencesKey("theme")
    private val kDark = stringPreferencesKey("dark")
    private val kOwnerName = stringPreferencesKey("owner_name")
    private val kAutoSpeak = stringPreferencesKey("auto_speak")
    private val kSpeakNudges = stringPreferencesKey("speak_nudges")
    private val kAskListens = stringPreferencesKey("ask_listens")
    private val kPhoneBridge = stringPreferencesKey("phone_bridge")
    private val kTtsVoice = stringPreferencesKey("tts_voice")
    private val kTtsRate = stringPreferencesKey("tts_rate")
    private val kTtsPitch = stringPreferencesKey("tts_pitch")
    private val kTtsNative = stringPreferencesKey("tts_native_langs")
    private val listSer = ListSerializer(ServerProfile.serializer())

    val servers: Flow<List<ServerProfile>> = context.dataStore.data.map { p ->
        p[kServers]?.let { runCatching { JsonCodec.decodeFromString(listSer, it) }.getOrNull() } ?: emptyList()
    }
    val activeId: Flow<String?> = context.dataStore.data.map { it[kActive] }
    val theme: Flow<String> = context.dataStore.data.map { it[kTheme] ?: "dynamic" }
    val dark: Flow<String> = context.dataStore.data.map { it[kDark] ?: "system" }
    /** Your own name, only for the account badge's initials (never sent anywhere). */
    val ownerName: Flow<String> = context.dataStore.data.map { it[kOwnerName] ?: "" }
    val autoSpeak: Flow<Boolean> = context.dataStore.data.map { it[kAutoSpeak] == "1" }
    /** Phase 20: read urgent nudges aloud when earbuds or the car are connected (on unless turned off). */
    val speakNudges: Flow<Boolean> = context.dataStore.data.map { it[kSpeakNudges] != "0" }
    /** Quick Ask starts listening as it opens (long-press, tile, bubble, widget; not Share). On by default. */
    val askListens: Flow<Boolean> = context.dataStore.data.map { it[kAskListens] != "0" }
    /** Read-aloud voice, speed, pitch and per-language voices (Settings → Voice). */
    val voicePrefs: Flow<com.namma.agent.voice.VoicePrefs> = context.dataStore.data.map { p ->
        com.namma.agent.voice.VoicePrefs(
            voice = p[kTtsVoice].orEmpty(),
            rate = p[kTtsRate]?.toFloatOrNull() ?: 1.0f,
            pitch = p[kTtsPitch]?.toFloatOrNull() ?: 1.0f,
            nativeLanguages = p[kTtsNative] != "0",
        )
    }

    suspend fun upsert(profile: ServerProfile, makeActive: Boolean = true) {
        context.dataStore.edit { p ->
            val list = p[kServers]?.let { runCatching { JsonCodec.decodeFromString(listSer, it) }.getOrNull() } ?: emptyList()
            val next = list.filterNot { it.id == profile.id } + profile
            p[kServers] = JsonCodec.encodeToString(listSer, next)
            if (makeActive) p[kActive] = profile.id
        }
    }

    suspend fun remove(id: String) {
        context.dataStore.edit { p ->
            val list = p[kServers]?.let { runCatching { JsonCodec.decodeFromString(listSer, it) }.getOrNull() } ?: emptyList()
            val next = list.filterNot { it.id == id }
            p[kServers] = JsonCodec.encodeToString(listSer, next)
            if (p[kActive] == id) {
                if (next.isEmpty()) p.remove(kActive) else p[kActive] = next.first().id
            }
        }
    }

    suspend fun setActive(id: String) = context.dataStore.edit { it[kActive] = id }
    suspend fun setTheme(theme: String) = context.dataStore.edit { it[kTheme] = theme }
    suspend fun setDark(mode: String) = context.dataStore.edit { it[kDark] = mode }
    suspend fun setOwnerName(name: String) = context.dataStore.edit { it[kOwnerName] = name.trim().take(60) }
    suspend fun setAutoSpeak(on: Boolean) = context.dataStore.edit { it[kAutoSpeak] = if (on) "1" else "0" }
    suspend fun setSpeakNudges(on: Boolean) = context.dataStore.edit { it[kSpeakNudges] = if (on) "1" else "0" }
    suspend fun setAskListens(on: Boolean) = context.dataStore.edit { it[kAskListens] = if (on) "1" else "0" }
    /** Phase 21.0: the linked agent may use this phone's tools (Settings → Phone). On by default. */
    val phoneBridge: Flow<Boolean> = context.dataStore.data.map { it[kPhoneBridge] != "0" }
    suspend fun phoneBridgeNow(): Boolean = context.dataStore.data.first()[kPhoneBridge] != "0"
    suspend fun setPhoneBridge(on: Boolean) = context.dataStore.edit { it[kPhoneBridge] = if (on) "1" else "0" }
    suspend fun setTtsVoice(name: String) = context.dataStore.edit { it[kTtsVoice] = name }
    suspend fun setTtsRate(rate: Float) = context.dataStore.edit { it[kTtsRate] = rate.toString() }
    suspend fun setTtsPitch(pitch: Float) = context.dataStore.edit { it[kTtsPitch] = pitch.toString() }
    suspend fun setTtsNativeLanguages(on: Boolean) = context.dataStore.edit { it[kTtsNative] = if (on) "1" else "0" }

    suspend fun inboxSeen(serverId: String): Long =
        context.dataStore.data.first()[stringPreferencesKey("seen_$serverId")]?.toLongOrNull() ?: 0

    suspend fun setInboxSeen(serverId: String, id: Long) =
        context.dataStore.edit { it[stringPreferencesKey("seen_$serverId")] = id.toString() }

    suspend fun snapshot(): Pair<List<ServerProfile>, String?> {
        val p = context.dataStore.data.first()
        val list = p[kServers]?.let { runCatching { JsonCodec.decodeFromString(listSer, it) }.getOrNull() } ?: emptyList()
        return list to p[kActive]
    }
}

/** AES-256-GCM with a non-exportable Android Keystore key. */
object TokenVault {
    private const val ALIAS = "namma_device_keys"
    private const val TRANSFORM = "AES/GCM/NoPadding"

    private fun key(): SecretKey {
        val ks = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        (ks.getEntry(ALIAS, null) as? KeyStore.SecretKeyEntry)?.let { return it.secretKey }
        val gen = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
        gen.init(
            KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .build()
        )
        return gen.generateKey()
    }

    fun seal(plain: String): String {
        if (plain.isEmpty()) return ""
        val c = Cipher.getInstance(TRANSFORM)
        c.init(Cipher.ENCRYPT_MODE, key())
        val out = c.iv + c.doFinal(plain.toByteArray(Charsets.UTF_8))
        return Base64.encodeToString(out, Base64.NO_WRAP)
    }

    fun open(sealed: String): String {
        if (sealed.isEmpty()) return ""
        return try {
            val raw = Base64.decode(sealed, Base64.NO_WRAP)
            val c = Cipher.getInstance(TRANSFORM)
            c.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, raw.copyOfRange(0, 12)))
            String(c.doFinal(raw.copyOfRange(12, raw.size)), Charsets.UTF_8)
        } catch (_: Exception) {
            ""
        }
    }
}
