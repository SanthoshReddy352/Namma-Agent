package com.namma.agent.device

import android.graphics.Bitmap
import java.io.ByteArrayOutputStream
import java.util.Base64

/**
 * Phase 21.5: a phone tool's picture for the model (the hands-mode screenshot fallback).
 * A [PhoneTool] returns a string, so a picture rides at its end behind [MARK]; the bridge
 * sends it as the result's `image` field and the server shows it to the model. The
 * on-device agent can't take images yet, so it gets the text and a note instead.
 */
object PhoneImage {
    const val MARK = "\n\n[[namma-image-jpeg:"
    private const val END = "]]"

    fun attach(text: String, jpeg: ByteArray): String = text + MARK + Base64.getEncoder().encodeToString(jpeg) + END

    /** (text, base64 JPEG or null). */
    fun split(out: String): Pair<String, String?> {
        val i = out.indexOf(MARK)
        if (i < 0) return out to null
        return out.substring(0, i) to out.substring(i + MARK.length).removeSuffix(END).takeIf { it.isNotBlank() }
    }

    /** For a model that gets no picture: the text and a note saying so. */
    fun withoutImage(out: String): String {
        val (text, img) = split(out)
        return if (img == null) text
        else "$text\n[A screenshot was taken, but it can't be shown here: the on-device agent doesn't take images. " +
            "Work from the text it came with (or screen_read).]"
    }

    /** A JPEG no larger than [maxSide] px on its longer side. */
    fun jpeg(bitmap: Bitmap, maxSide: Int = 1280, quality: Int = 70): ByteArray {
        val scale = maxSide.toFloat() / maxOf(bitmap.width, bitmap.height)
        val b = if (scale < 1f) Bitmap.createScaledBitmap(bitmap, (bitmap.width * scale).toInt(), (bitmap.height * scale).toInt(), true) else bitmap
        return ByteArrayOutputStream().use { b.compress(Bitmap.CompressFormat.JPEG, quality, it); it.toByteArray() }
    }
}
