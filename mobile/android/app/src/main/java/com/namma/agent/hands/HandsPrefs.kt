package com.namma.agent.hands

import android.content.Context

/**
 * Phase 21.5: the owner's hands-mode choices: the consent they gave in the app (the
 * accessibility service refuses to act without it, even if it was switched on in
 * Android's settings directly) and the apps Namma may drive (none by default).
 */
class HandsPrefs(context: Context) {
    private val p = context.applicationContext.getSharedPreferences("namma_hands", Context.MODE_PRIVATE)

    var consented: Boolean
        get() = p.getBoolean("consent", false)
        set(v) { p.edit().putBoolean("consent", v).apply() }

    var allowed: Set<String>
        get() = p.getStringSet("allow", emptySet()).orEmpty().toSet()
        set(v) { p.edit().putStringSet("allow", v.toSet()).apply() }

    /**
     * The owner agreed in Namma to SMS and call-log reading (full build). Asked for even when
     * Android already granted the permissions: being the default assistant grants them on some
     * phones without a prompt (seen on the owner's Redmi, Android 16).
     */
    var smsConsented: Boolean
        get() = p.getBoolean("sms_consent", false)
        set(v) { p.edit().putBoolean("sms_consent", v).apply() }

    /** Until when the kill switch keeps hands mode stopped (epoch ms); 0 = not stopped. */
    var stoppedUntil: Long
        get() = p.getLong("stopped_until", 0)
        set(v) { p.edit().putLong("stopped_until", v).apply() }

    fun allow(pkg: String, on: Boolean) { allowed = if (on) allowed + pkg else allowed - pkg }

    companion object {
        /** The SMS and calls notice. {name} = the assistant's name. */
        const val SMS_DISCLOSURE =
            "{name} can read your SMS and call log on this phone when you ask: bills that are due, a spending summary " +
                "from bank and UPI messages, train and flight tickets (pinned on the lock screen on the day), and missed calls.\n\n" +
                "• It reads them only when you ask, except a new ticket SMS, which it pins at once.\n" +
                "• What it reads is sent to your AI model, like anything you ask about. One-time codes are never shown.\n" +
                "• Nothing is sent or deleted, and you can turn this off here at any time."

        /** What the owner reads before agreeing (the prominent disclosure). {name} = the assistant's name. */
        const val DISCLOSURE =
            "Hands mode lets {name} use this phone's screen for you: it reads what's on the screen of the apps " +
                "you choose and taps, types and scrolls there when you ask it to.\n\n" +
                "• What it reads is sent to your AI model to decide the next step.\n" +
                "• It only drives apps you tick, and every tap or keystroke asks for your OK first.\n" +
                "• It never touches banking or UPI apps, password managers, protected screens, " +
                "Settings' security pages or permission prompts.\n" +
                "• A red border shows whenever it is driving. Press volume-down twice, or shake the phone, to stop it at once.\n\n" +
                "It uses Android's Accessibility service only for this, and you can turn it off at any time in " +
                "Settings → Accessibility."
    }
}
