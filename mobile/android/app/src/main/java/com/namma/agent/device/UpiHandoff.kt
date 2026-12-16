package com.namma.agent.device

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.Color
import android.graphics.drawable.Drawable
import android.net.Uri
import androidx.core.content.FileProvider
import com.google.zxing.BarcodeFormat
import com.google.zxing.EncodeHintType
import com.google.zxing.qrcode.QRCodeWriter
import java.io.File

/**
 * Phase 23.3: handing a payment to the user's UPI app.
 *
 * UPI apps decline a payment to a person that another app starts with a `upi://pay`
 * link ("declined for security reasons … try using a mobile number, UPI ID, or QR
 * code", the owner's phone, 2026-12-15). A QR is allowed, so for a person the phone
 * shares the payment as a QR image straight to the app the user picks: it opens with
 * the payee and amount filled, and the user only enters the PIN. A shop is still paid
 * with the link. The chosen app is remembered, so the next payment skips the picker.
 */
object UpiHandoff {
    data class App(val label: String, val pkg: String, val icon: Drawable?, val takesQr: Boolean)

    private const val PREFS = "namma_payments"
    private const val KEY_APP = "upi_app"

    /** The UPI apps on this phone; `takesQr` when the app accepts a shared image. */
    fun apps(ctx: Context): List<App> {
        val pm = ctx.packageManager
        val qr = pm.queryIntentActivities(Intent(Intent.ACTION_SEND).setType("image/png"), 0)
            .map { it.activityInfo.packageName }.toSet()
        return pm.queryIntentActivities(Intent(Intent.ACTION_VIEW, Uri.parse("upi://pay")), 0)
            .distinctBy { it.activityInfo.packageName }
            .map { ri ->
                val pkg = ri.activityInfo.packageName
                val ai = runCatching { pm.getApplicationInfo(pkg, 0) }.getOrNull()
                App(ai?.let { pm.getApplicationLabel(it).toString() } ?: ri.loadLabel(pm).toString(), pkg,
                    runCatching { pm.getApplicationIcon(pkg) }.getOrNull(), pkg in qr)
            }
            .sortedBy { it.label.lowercase() }
    }

    fun remembered(ctx: Context): String? =
        ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getString(KEY_APP, null)

    fun remember(ctx: Context, pkg: String?) {
        ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().apply {
            if (pkg == null) remove(KEY_APP) else putString(KEY_APP, pkg)
        }.apply()
    }

    /** A QR of the `upi://pay` link as a PNG bitmap (black on white, quiet zone). */
    fun qr(link: String, size: Int = 720): Bitmap {
        val m = QRCodeWriter().encode(link, BarcodeFormat.QR_CODE, size, size, mapOf(EncodeHintType.MARGIN to 2))
        val px = IntArray(size * size) { i -> if (m[i % size, i / size]) Color.BLACK else Color.WHITE }
        return Bitmap.createBitmap(px, size, size, Bitmap.Config.ARGB_8888)
    }

    /**
     * Opens [app] with this payment: the QR image when the app takes one, else the app
     * itself with the UPI ID on the clipboard. The UPI ID is copied either way.
     */
    fun handOff(ctx: Context, app: App, link: String, vpa: String): Boolean {
        (ctx.getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager)
            ?.setPrimaryClip(ClipData.newPlainText("UPI ID", vpa))
        if (app.takesQr) {
            val dir = File(ctx.cacheDir, "upi_qr").apply { mkdirs() }
            dir.listFiles()?.forEach { it.delete() }                 // one QR at a time
            val file = File(dir, "pay-${System.currentTimeMillis()}.png")
            file.outputStream().use { qr(link).compress(Bitmap.CompressFormat.PNG, 100, it) }
            val uri = FileProvider.getUriForFile(ctx, "${ctx.packageName}.files", file)
            val send = Intent(Intent.ACTION_SEND).setType("image/png").setPackage(app.pkg)
                .putExtra(Intent.EXTRA_STREAM, uri)
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
            send.clipData = ClipData.newRawUri("payment QR", uri)
            if (runCatching { ctx.startActivity(send) }.isSuccess) return true
        }
        val open = ctx.packageManager.getLaunchIntentForPackage(app.pkg) ?: return false
        return runCatching { ctx.startActivity(open.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }.isSuccess
    }
}
