package com.namma.agent.hands

/**
 * Phase 21.5: the parts of hands mode that don't need a phone, shared by both builds
 * (only the `full` build has the accessibility service that uses them). Pure, so
 * they're unit tested: the screen as the model sees it, which windows are never
 * touched, and the kill switch.
 */

/** One element of the screen as the model sees it. */
data class ScreenItem(
    val id: Int,
    val role: String,
    val text: String,
    val desc: String,
    val viewId: String,
    val left: Int, val top: Int, val right: Int, val bottom: Int,
    val clickable: Boolean = false,
    val editable: Boolean = false,
    val scrollable: Boolean = false,
    val checked: Boolean? = null,
    val password: Boolean = false,
    val focused: Boolean = false,
) {
    val x: Int get() = (left + right) / 2
    val y: Int get() = (top + bottom) / 2
    val label: String get() = text.ifBlank { desc }.ifBlank { viewId }
    val actionable: Boolean get() = clickable || editable || scrollable
}

object Hands {
    /** Android class name → a short role. */
    fun role(className: String?): String {
        val c = className.orEmpty().substringAfterLast('.')
        return when {
            c.contains("EditText") -> "field"
            c.contains("CheckBox") -> "checkbox"
            c.contains("Switch") || c.contains("Toggle") -> "switch"
            c.contains("RadioButton") -> "radio"
            c.contains("Button") -> "button"
            c.contains("Image") -> "image"
            c.contains("RecyclerView") || c.contains("ListView") || c.contains("ScrollView") -> "list"
            c.contains("TextView") -> "text"
            c.isBlank() -> "view"
            else -> c.lowercase()
        }
    }

    /** Elements worth showing: some text, a description or an action. Password text is never shown. */
    fun keep(item: ScreenItem): Boolean =
        item.right > item.left && item.bottom > item.top && (item.label.isNotBlank() || item.actionable)

    /** The compact view the model gets: one line per element, with an id to act on. */
    fun serialize(app: String, items: List<ScreenItem>, max: Int = 120): String {
        val shown = items.filter(::keep).take(max)
        if (shown.isEmpty()) return "Screen: $app. Nothing readable on it (a game, video or picture): ask for a screenshot instead."
        val lines = shown.map { i ->
            val label = if (i.password) "[password]" else i.label.replace(Regex("\\s+"), " ").take(100)
            val flags = buildList {
                if (i.clickable) add("tap")
                if (i.editable) add("type")
                if (i.scrollable) add("scroll")
                i.checked?.let { add(if (it) "on" else "off") }
                if (i.focused) add("focused")
            }
            "[${i.id}] ${i.role} \"$label\"" + (if (flags.isEmpty()) "" else " (${flags.joinToString(", ")})")
        }
        val more = items.count(::keep) - shown.size
        return "Screen: $app\n" + lines.joinToString("\n") + (if (more > 0) "\n…and $more more (scroll to see them)." else "")
    }

    /** By id from the last read, else exact text, else contains; tappable ones first. */
    fun find(items: List<ScreenItem>, target: String): ScreenItem? {
        val t = target.trim()
        if (t.isEmpty()) return null
        t.removePrefix("[").removeSuffix("]").toIntOrNull()?.let { id -> items.firstOrNull { it.id == id }?.let { return it } }
        val low = t.lowercase()
        val exact = items.filter { it.text.equals(t, true) || it.desc.equals(t, true) || it.viewId.equals(t, true) }
        exact.firstOrNull { it.clickable || it.editable }?.let { return it }
        exact.firstOrNull()?.let { return it }
        // A loose match must start a word: on the owner's Redmi "AC" tapped "factorial".
        // Plain substrings only for 4+ characters ("battery" in "Battery saver" is a word start anyway).
        val wordStart = Regex("(^|[^\\p{L}\\p{N}])" + Regex.escape(low))
        fun loose(s: String) = s.lowercase().let { wordStart.containsMatchIn(it) || (low.length >= 4 && low in it) }
        val starts = items.filter { wordStart.containsMatchIn(it.text.lowercase()) || wordStart.containsMatchIn(it.desc.lowercase()) }
        val near = starts.ifEmpty { items.filter { loose(it.text) || loose(it.desc) } }
        return near.firstOrNull { it.clickable || it.editable } ?: near.firstOrNull()
    }

    // ── never touch ────────────────────────────────────────────────────────

    /** Banking, UPI and wallet apps, password managers and authenticators (India first, then common ones). */
    val NEVER_TOUCH_PACKAGES: Set<String> = setOf(
        // UPI and wallets
        "com.phonepe.app", "com.google.android.apps.nbu.paisa.user", "net.one97.paytm", "in.org.npci.upiapp",
        "com.dreamplug.androidapp", "com.mobikwik_new", "in.amazon.mShop.android.shopping.pay", "com.freecharge.android",
        "money.jupiter", "com.whatsapp.payments",
        // banks
        "com.sbi.lotusintouch", "com.sbi.SBIFreedomPlus", "com.snapwork.hdfc", "com.hdfcbank.payzapp",
        "com.csam.icici.bank.imobile", "com.axis.mobile", "com.msf.kbank.mobile", "com.kotak811mobilebankingapp.instantsavingsupiscanandpayrecharge",
        "com.bankofbaroda.mconnect", "com.bob.bobworld", "com.pnb.pnbone", "com.canarabank.mobility", "com.unionbank.ebanking",
        "com.idfcfirstbank.optimus", "com.yesbank", "com.indusind.indie", "com.fss.idbi", "com.infrasofttech.indianBank",
        // cards, fintech, investing and crypto (SBI Card and FamApp were missed on the owner's phone)
        "com.ge.capital.konysbiapp", "com.sbicard.sprint", "com.fampay.in", "indwin.c3.shareapp", "com.epifi.paisa", "com.naviapp",
        "com.nextbillion.groww", "com.zerodha.kite3", "in.upstox.app", "com.msf.angelmobile", "com.paytmmoney", "in.indwealth",
        "org.altruist.BajajExperia", "com.onecard.android", "com.uni.cards", "com.wrx.wazirx", "com.coindcx.btc",
        "com.coinswitch.kuber", "com.binance.dev",
        // identity documents
        "com.digilocker.android", "in.gov.uidai.mAadhaarPlus", "in.gov.mAadhaar",
        // password managers and authenticators
        "com.onepassword.android", "com.agilebits.onepassword", "com.x8bit.bitwarden", "com.lastpass.lpandroid",
        "com.dashlane", "com.kunzisoft.keepass.free", "com.kunzisoft.keepass.pro", "keepass2android.keepass2android",
        "com.google.android.apps.authenticator2", "com.azure.authenticator", "com.authy.authy",
        // system screens that grant access or install things
        "com.android.permissioncontroller", "com.google.android.permissioncontroller",
        "com.android.packageinstaller", "com.google.android.packageinstaller", "com.miui.securitycenter",
    )

    private val NEVER_TOUCH_WORDS = listOf("bank", "upi", "wallet", "password", "authenticator", "keepass", "vault",
        "sbicard", "creditcard", "aadhaar", "digilocker", "crypto", "trading", "demat")

    /** Settings pages the agent must not drive, by the screen's title or class. */
    private val SETTINGS_SECURITY = Regex(
        "security|password|passkey|screen lock|lock screen|fingerprint|face unlock|biometric|device admin|" +
            "accessibility|developer options|usb debugging|users|accounts|privacy|permission|special app access|" +
            "install unknown|reset|factory|encryption|credential", RegexOption.IGNORE_CASE)

    private val SETTINGS_PACKAGES = setOf("com.android.settings", "com.google.android.settings", "com.miui.settings")

    /**
     * Why this window is off limits, or null when it may be driven. [ownPackages] are
     * Namma's own (it must never approve its own approval cards). [secure] is a window
     * that blocks screenshots (FLAG_SECURE).
     */
    fun neverTouch(pkg: String, title: String = "", secure: Boolean = false, ownPackages: Set<String> = emptySet()): String? {
        val p = pkg.lowercase()
        return when {
            pkg in ownPackages -> "this is Namma itself (its approvals are the owner's to answer)"
            pkg in NEVER_TOUCH_PACKAGES -> "banking, payments, passwords and permissions are never driven"
            NEVER_TOUCH_WORDS.any { it in p } -> "banking, payments, passwords and permissions are never driven"
            secure -> "this screen is protected (the app blocks screenshots), so it's never driven"
            pkg in SETTINGS_PACKAGES && SETTINGS_SECURITY.containsMatchIn(title) -> "Settings' security pages are never driven"
            else -> null
        }
    }

    /**
     * The app to bring back before acting, or null. Approving an action puts Namma in front
     * (found on the owner's phone: every tap after an approval hit Namma itself), so when
     * Namma is in front and the last app worked in is still allowed, go back to it.
     */
    fun returnTo(front: String, last: String?, ownPackages: Set<String>, allow: Set<String>): String? =
        last?.takeIf { front in ownPackages && it != front && it in allow && neverTouch(it) == null }

    /** Never-touch first, then the owner's allowlist (empty: nothing may be driven yet). */
    fun mayDrive(pkg: String, allow: Set<String>, title: String = "", secure: Boolean = false,
                 ownPackages: Set<String> = emptySet(), launcher: Set<String> = emptySet()): String? {
        neverTouch(pkg, title, secure, ownPackages)?.let { return "Not allowed: $it." }
        if (pkg in launcher) return null      // the home screen: only to open an allowed app
        if (pkg !in allow) return "Not allowed: the owner hasn't let Namma drive this app ($pkg). " +
            "Only they can: Settings → This phone → Hands mode → Apps it may drive."
        return null
    }
}

/**
 * The kill switch: volume-down twice within [windowMs], or a shake. Once tripped,
 * hands mode stays stopped for [pauseMs] or until the owner turns it back on.
 */
class KillSwitch(private val windowMs: Long = 600, private val pauseMs: Long = 10 * 60_000, private val clock: () -> Long = System::currentTimeMillis) {
    private var lastDown = 0L
    var stoppedUntil = 0L
        private set

    val stopped: Boolean get() = clock() < stoppedUntil

    /** A volume-down press; true when this one trips the switch. */
    fun onVolumeDown(): Boolean {
        val now = clock()
        val trip = now - lastDown in 1..windowMs
        lastDown = if (trip) 0 else now
        if (trip) stoppedUntil = now + pauseMs
        return trip
    }

    /** Acceleration magnitude (m/s², gravity included); a hard shake trips it. */
    fun onShake(magnitude: Float, threshold: Float = 27f): Boolean {
        if (magnitude < threshold) return false
        stoppedUntil = clock() + pauseMs
        return true
    }

    fun reset() { stoppedUntil = 0; lastDown = 0 }
}
