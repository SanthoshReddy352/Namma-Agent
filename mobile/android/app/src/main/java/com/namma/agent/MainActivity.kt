package com.namma.agent

import android.content.Intent
import android.content.IntentSender
import android.net.Uri
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.IntentSenderRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.core.splashscreen.SplashScreen.Companion.installSplashScreen
import androidx.lifecycle.DefaultLifecycleObserver
import androidx.lifecycle.LifecycleOwner
import androidx.lifecycle.ProcessLifecycleOwner
import com.namma.agent.data.AppState
import com.namma.agent.device.UiBridge
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.launch
import androidx.lifecycle.lifecycleScope
import com.namma.agent.data.s
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import com.namma.agent.ui.NammaRoot
import com.namma.agent.ui.theme.NammaTheme

val LocalApp = staticCompositionLocalOf<AppState> { error("AppState not provided") }

/** A `namma://pair?url=…&code=…` link (from the pairing QR) waiting to be used. */
data class PairRequest(val url: String, val code: String)

class MainActivity : ComponentActivity() {
    private val pending = mutableStateOf<PairRequest?>(null)
    /** A chat to open (a notification, or "Open in app" from the assistant sheet); state, so a running app follows it too. */
    private val openSession = mutableStateOf<String?>(null)
    /** A place to open from a nudge notification ("tasks", "inbox"); cleared once followed. */
    private val openRoute = mutableStateOf<String?>(null)

    // ── Phase 25.1: the on-device agent's prompts (UiBridge) ──
    private class PermissionAsk(val why: String, val answer: CompletableDeferred<Boolean>)
    /** The "why" dialog shown before the system permission prompt. */
    private val permissionAsk = mutableStateOf<PermissionAsk?>(null)
    private var permissionResult: CompletableDeferred<Boolean>? = null
    private var senderResult: CompletableDeferred<Intent?>? = null
    private val permissionLauncher = registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { r ->
        permissionResult?.complete(r.isNotEmpty() && r.values.all { it }); permissionResult = null
    }
    private val senderLauncher = registerForActivityResult(ActivityResultContracts.StartIntentSenderForResult()) { r ->
        senderResult?.complete(if (r.resultCode == RESULT_OK) (r.data ?: Intent()) else null); senderResult = null
    }
    private val bridgeHost = object : UiBridge.Host {
        override suspend fun requestPermissions(permissions: Array<String>, why: String): Boolean {
            val go = CompletableDeferred<Boolean>()
            withContext(Dispatchers.Main) { permissionAsk.value = PermissionAsk(why, go) }
            if (!go.await()) return false
            val result = CompletableDeferred<Boolean>()
            withContext(Dispatchers.Main) { permissionResult = result; permissionLauncher.launch(permissions) }
            return result.await()
        }

        override suspend fun launch(sender: IntentSender): Intent? {
            val result = CompletableDeferred<Intent?>()
            withContext(Dispatchers.Main) { senderResult = result; senderLauncher.launch(IntentSenderRequest.Builder(sender).build()) }
            return result.await()
        }
    }

    override fun onResume() {
        super.onResume()
        UiBridge.host = bridgeHost
    }

    override fun onPause() {
        // A system prompt or Google's sheet pauses this screen; the request already holds its answer.
        if (UiBridge.host === bridgeHost && permissionResult == null && senderResult == null) UiBridge.host = null
        super.onPause()
    }

    override fun onDestroy() {
        if (UiBridge.host === bridgeHost) UiBridge.host = null
        permissionAsk.value?.answer?.complete(false)
        permissionResult?.complete(false); senderResult?.complete(null)
        super.onDestroy()
    }

    @Volatile private var lookLoaded = false

    override fun onCreate(savedInstanceState: Bundle?) {
        val splash = installSplashScreen()
        super.onCreate(savedInstanceState)
        val app = (application as NammaApplication).state
        // Keep the splash until the agent link *and* the saved look are known, so
        // the first frame is already the right theme (no light→dark flash).
        splash.setKeepOnScreenCondition { !app.ready.value || !lookLoaded }
        enableEdgeToEdge(
            statusBarStyle = SystemBarStyle.auto(android.graphics.Color.TRANSPARENT, android.graphics.Color.TRANSPARENT),
            navigationBarStyle = SystemBarStyle.auto(android.graphics.Color.TRANSPARENT, android.graphics.Color.TRANSPARENT),
        )
        handleIntent(intent)
        ProcessLifecycleOwner.get().lifecycle.addObserver(object : DefaultLifecycleObserver {
            override fun onStart(owner: LifecycleOwner) {
                app.link.value?.socket?.nudge(); app.refreshConfig(); app.reportDnd(this@MainActivity)
            }
        })
        setContent {
            val theme by app.store.theme.collectAsState(initial = null)
            val dark by app.store.dark.collectAsState(initial = null)
            val look = theme?.let { th -> dark?.let { th to it } } ?: return@setContent
            androidx.compose.runtime.SideEffect { lookLoaded = true }
            CompositionLocalProvider(LocalApp provides app) {
                NammaTheme(look.first, look.second) {
                    NammaRoot(pairRequest = pending.value, onPairConsumed = { pending.value = null },
                        openSession = openSession.value, openRoute = openRoute.value,
                        onRouteConsumed = { openRoute.value = null })
                    permissionAsk.value?.let { ask ->
                        fun answer(ok: Boolean) { permissionAsk.value = null; ask.answer.complete(ok) }
                        AlertDialog(onDismissRequest = { answer(false) }, title = { Text("Allow access?") }, text = { Text(ask.why) },
                            confirmButton = { TextButton(onClick = { answer(true) }) { Text("Continue") } },
                            dismissButton = { TextButton(onClick = { answer(false) }) { Text("Not now") } })
                    }
                }
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        handleIntent(intent)
    }

    private fun handleIntent(intent: Intent?) {
        intent?.getStringExtra(EXTRA_SESSION)?.takeIf { it.isNotBlank() }?.let { openSession.value = it }
        intent?.getStringExtra(EXTRA_ROUTE)?.takeIf { it in setOf("tasks", "inbox") }?.let { openRoute.value = it }
        // Tapping a nudge counts as "opened" for that server's attention budget.
        val nudge = intent?.getStringExtra(EXTRA_NUDGE).orEmpty()
        if (nudge.isNotBlank()) {
            (application as NammaApplication).state.nudgeFeedback(intent?.getStringExtra(EXTRA_SERVER).orEmpty(), nudge, "opened")
            intent?.removeExtra(EXTRA_NUDGE)
        }
        val data: Uri = intent?.data ?: return
        if (data.scheme == "namma" && data.host == "oauth") { finishConnectorSignIn(data); intent.data = null; return }
        com.namma.agent.data.parsePairingLink(data.toString())?.let { pending.value = it }
    }

    /** Phase 25.5: a connector's sign-in came back as `namma://oauth/<id>?code&state` (or `error`). */
    private fun finishConnectorSignIn(data: Uri) {
        val id = data.pathSegments.firstOrNull().orEmpty()
        val agent = (application as NammaApplication).state.device
        lifecycleScope.launch {
            val msg = runCatching {
                val r = agent.connectors.complete(id, data.getQueryParameter("code").orEmpty(), data.getQueryParameter("state").orEmpty(),
                    data.getQueryParameter("error").orEmpty())
                val who = r.s("identity")
                "Connected ${agent.connectors.spec(id)?.title ?: id}" + if (who.isNotBlank()) " as $who" else ""
            }.getOrElse { it.message ?: "The sign-in didn't finish." }
            android.widget.Toast.makeText(this@MainActivity, msg, android.widget.Toast.LENGTH_LONG).show()
        }
    }

    companion object {
        const val EXTRA_SESSION = "open_session"
        const val EXTRA_ROUTE = "open_route"
        const val EXTRA_NUDGE = "nudge_id"
        const val EXTRA_SERVER = "server_id"
    }
}
