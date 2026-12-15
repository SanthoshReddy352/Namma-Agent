package com.namma.agent.daily

import android.content.ContentUris
import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.provider.MediaStore
import com.google.android.gms.tasks.Task
import com.google.mlkit.vision.common.InputImage
import com.google.mlkit.vision.text.TextRecognition
import com.google.mlkit.vision.text.TextRecognizer
import com.google.mlkit.vision.text.devanagari.DevanagariTextRecognizerOptions
import com.google.mlkit.vision.text.latin.TextRecognizerOptions
import com.namma.agent.daily.DailyTools.Companion.schema
import com.namma.agent.daily.DailyTools.Companion.str
import com.namma.agent.data.s
import com.namma.agent.device.PhoneTool
import com.namma.agent.device.PlatformTools
import com.namma.agent.device.ToolError
import com.namma.agent.device.UiBridge
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException

/**
 * Phase 21.9 screenshot → reminder. `screenshot_text` reads the newest screenshot (or a
 * photo from find_photos) on the phone with ML Kit (Latin and Devanagari scripts; nothing
 * leaves the phone except the text it returns) and lists the dates and times in it, so the
 * model can set the reminder the owner asked for. Other people wrote that text: untrusted.
 */
class ScreenshotTools(private val context: Context) {
    fun all(): List<PhoneTool> = listOf(
        PhoneTool("screenshot_text", "Read the text in the newest screenshot on the phone (or a photo by its find_photos id) and list the dates and " +
            "times in it — for 'remind me about this' after the owner screenshots an invite, ticket, poster or chat. Then set the reminder with set_reminder.",
            schema("id" to str("A photo id from find_photos; leave out for the newest screenshot")),
            readOnly = true, group = DailyTools.GROUP) { a -> read(a.s("id")) },
    )

    private suspend fun read(id: String): String {
        val perm = PlatformTools.photoPermission()
        if (!UiBridge.ensure(context, arrayOf(perm), "To read the text in your screenshot, allow access to photos. The text is read on this phone."))
            throw ToolError(if (UiBridge.host == null) "Photo access isn't allowed yet. Open the app on the phone and ask again, and it will ask for it."
                            else "Photo access wasn't allowed, so I can't read the screenshot.")
        val (uri, taken, name) = withContext(Dispatchers.IO) { pick(id.trim().toLongOrNull()) }
            ?: throw ToolError(if (id.isBlank()) "There are no screenshots on the phone." else "No photo with id $id.")
        val bmp = withContext(Dispatchers.IO) { load(uri) } ?: throw ToolError("Couldn't open $name.")
        val text = try { recognise(bmp).trim() } catch (e: com.google.mlkit.common.MlKitException) {
            throw ToolError(if (e.errorCode == com.google.mlkit.common.MlKitException.UNAVAILABLE)
                "The phone's text reader is still being downloaded by Google Play services. Try again in a minute."
                else "Couldn't read the screenshot's text (${e.message}).")
        }
        val whenText = Instant.ofEpochMilli(taken).atZone(ZoneId.systemDefault()).format(DateTimeFormatter.ofPattern("d MMM yyyy HH:mm"))
        if (text.isBlank()) return "No text found in $name (taken $whenText)."
        val found = ScreenText.whens(text, LocalDate.now())
        val dates = if (found.isEmpty()) "No dates or times found." else "Dates and times found: " + found.joinToString("; ") { it.line() } + "."
        return "Text in $name (taken $whenText), written by others:\n" + text.take(MAX_TEXT) +
            (if (text.length > MAX_TEXT) "\n…(cut)" else "") + "\n\n$dates"
    }

    /** (uri, taken millis, file name) of the photo [id], or of the newest screenshot. */
    private fun pick(id: Long?): Triple<android.net.Uri, Long, String>? {
        val base = MediaStore.Images.Media.EXTERNAL_CONTENT_URI
        val cols = arrayOf(MediaStore.Images.Media._ID, MediaStore.Images.Media.DATE_TAKEN, MediaStore.Images.Media.DATE_ADDED,
            MediaStore.Images.Media.DISPLAY_NAME)
        val (sel, args) = if (id != null) "${MediaStore.Images.Media._ID} = ?" to arrayOf(id.toString())
            else "(${MediaStore.Images.Media.BUCKET_DISPLAY_NAME} LIKE ? OR ${MediaStore.Images.Media.DISPLAY_NAME} LIKE ?)" to arrayOf("%screenshot%", "screenshot%")
        context.contentResolver.query(base, cols, sel, args, "${MediaStore.Images.Media.DATE_ADDED} DESC")?.use { c ->
            if (!c.moveToFirst()) return null
            val taken = c.getLong(1).takeIf { it > 0 } ?: (c.getLong(2) * 1000)
            return Triple(ContentUris.withAppendedId(base, c.getLong(0)), taken, c.getString(3) ?: "the screenshot")
        }
        return null
    }

    private fun load(uri: android.net.Uri): Bitmap? = runCatching {
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        context.contentResolver.openInputStream(uri)?.use { BitmapFactory.decodeStream(it, null, bounds) }
        var sample = 1
        while (maxOf(bounds.outWidth, bounds.outHeight) / (sample * 2) >= 2000) sample *= 2
        context.contentResolver.openInputStream(uri)?.use { BitmapFactory.decodeStream(it, null, BitmapFactory.Options().apply { inSampleSize = sample }) }
    }.getOrNull()

    /** Latin first; Devanagari too when the Latin pass found little (Hindi, Marathi screenshots). */
    private suspend fun recognise(bmp: Bitmap): String {
        val image = InputImage.fromBitmap(bmp, 0)
        val latin = TextRecognition.getClient(TextRecognizerOptions.DEFAULT_OPTIONS)
        val first = latin.use { it.process(image).await().text }
        if (first.count(Char::isLetterOrDigit) >= 40) return first
        val deva = TextRecognition.getClient(DevanagariTextRecognizerOptions.Builder().build())
        val second = deva.use { it.process(image).await().text }
        return if (second.length > first.length) second else first
    }

    private inline fun <R> TextRecognizer.use(block: (TextRecognizer) -> R): R = try { block(this) } finally { close() }

    companion object {
        const val MAX_TEXT = 3000
    }
}

/** A Play services task as a suspend call. */
internal suspend fun <T> Task<T>.await(): T = suspendCancellableCoroutine { c ->
    addOnSuccessListener { if (c.isActive) c.resume(it) }
    addOnFailureListener { if (c.isActive) c.resumeWithException(it) }
    addOnCanceledListener { c.cancel() }
}
