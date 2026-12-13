package com.namma.agent.ui

import android.Manifest
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.slideInHorizontally
import androidx.compose.animation.slideInVertically
import androidx.compose.animation.slideOutHorizontally
import androidx.compose.animation.slideOutVertically
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.LocalContentColor
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import androidx.navigation.NavHostController
import androidx.navigation.NavType
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.compose.currentBackStackEntryAsState
import androidx.navigation.compose.rememberNavController
import androidx.navigation.navArgument
import com.namma.agent.LocalApp
import com.namma.agent.PairRequest
import com.namma.agent.R
import com.namma.agent.data.b
import com.namma.agent.ui.chat.ChatScreen
import com.namma.agent.ui.components.CapsuleNavBar
import com.namma.agent.ui.components.ChatBackdrop
import com.namma.agent.ui.components.LocalMdEnv
import com.namma.agent.ui.components.MdEnv
import com.namma.agent.ui.components.NavItem
import com.namma.agent.ui.screens.AutomationHistoryScreen
import com.namma.agent.ui.screens.AutomationRunScreen
import com.namma.agent.ui.screens.ChatsScreen
import com.namma.agent.ui.screens.TasksScreen
import com.namma.agent.ui.screens.ConnectScreen
import com.namma.agent.ui.screens.DeviceMemoryScreen
import com.namma.agent.ui.screens.DeviceModelSetup
import com.namma.agent.ui.screens.InboxScreen
import com.namma.agent.ui.screens.LearnScreen
import com.namma.agent.ui.screens.MemoryScreen
import com.namma.agent.ui.screens.OnboardingScreen
import com.namma.agent.ui.screens.ProjectScreen
import com.namma.agent.ui.screens.ProjectsScreen
import com.namma.agent.ui.screens.SettingsHub
import com.namma.agent.ui.screens.SettingsSection
import com.namma.agent.ui.screens.TopicScreen
import com.namma.agent.ui.theme.NammaTheme

/** The desktop sidebar's places, as the capsule bar: same order, same icons. */
val Tabs = listOf(
    NavItem("chats", "Chats", R.drawable.ic_t_messages),
    NavItem("projects", "Projects", R.drawable.ic_t_folder),
    NavItem("learn", "Learning", R.drawable.ic_t_school),
    NavItem("memory", "Memory", R.drawable.ic_t_brain),
    NavItem("settings", "Settings", R.drawable.ic_t_settings),
)

/** On-device mode: the server-only places (Projects, Learning) aren't on the phone. */
val DeviceTabs = listOf(
    NavItem("chats", "Chats", R.drawable.ic_t_messages),
    NavItem("memory", "Memory", R.drawable.ic_t_brain),
    NavItem("settings", "Settings", R.drawable.ic_t_settings),
)

/** Navigation helpers shared by every screen. */
class Nav(private val nav: NavHostController) {
    fun chat(sessionId: String? = null, prompt: String? = null, mode: String? = null) {
        val q = buildList {
            if (sessionId != null) add("sid=" + Uri.encode(sessionId))
            if (prompt != null) add("prompt=" + Uri.encode(prompt))
            if (mode != null) add("mode=" + Uri.encode(mode))
        }.joinToString("&")
        nav.navigate("chat" + if (q.isNotEmpty()) "?$q" else "")
    }
    /** Replace the current chat with another (e.g. "continue to the next module"). */
    fun swapChat(sessionId: String) {
        nav.popBackStack()
        chat(sessionId)
    }
    fun go(route: String) = nav.navigate(route)
    fun settings(section: String) = nav.navigate("settings/$section")
    fun back() { nav.popBackStack() }
}

@Composable
fun NammaRoot(pairRequest: PairRequest?, onPairConsumed: () -> Unit, openSession: String?,
              openRoute: String? = null, onRouteConsumed: () -> Unit = {}) {
    val app = LocalApp.current
    val ready by app.ready.collectAsState()
    val link by app.link.collectAsState()
    if (!ready) return
    if (link == null || pairRequest != null) {
        ConnectScreen(prefill = pairRequest, canCancel = link != null, onDone = onPairConsumed)
        return
    }
    HomeShell(openSession, openRoute, onRouteConsumed)
}

@Composable
private fun HomeShell(openSession: String?, openRoute: String?, onRouteConsumed: () -> Unit) {
    val app = LocalApp.current
    val navController = rememberNavController()
    val nav = remember(navController) { Nav(navController) }
    val snack = remember { SnackbarHostState() }
    val entry by navController.currentBackStackEntryAsState()
    val route = entry?.destination?.route ?: "chats"
    val link by app.link.collectAsState()
    val onDevice = link?.isDevice == true
    val tabs = if (onDevice) DeviceTabs else Tabs
    val onTab = tabs.any { it.route == route }
    val models by app.models.collectAsState()
    val config by app.config.collectAsState()
    val onboarding by app.onboarding.collectAsState()
    var skippedOnboarding by remember { mutableStateOf(false) }
    val md = remember(link?.profile?.id) {
        MdEnv(resolve = { u -> if (u.startsWith("/")) (link?.api?.url(u) ?: u) else u }, imageLoader = null)
    }

    LaunchedEffect(link?.profile?.id) { link?.socket?.start() }
    LaunchedEffect(openSession) { if (!openSession.isNullOrBlank()) nav.chat(openSession) }
    // A nudge notification's place (Phase 20): Tasks or the inbox.
    LaunchedEffect(openRoute) {
        if (!openRoute.isNullOrBlank() && !onDevice) { nav.go(openRoute); onRouteConsumed() }
    }
    // Android 13+: proactive messages (routines, watchers) need notification permission.
    val notifPermission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { }
    val ctx = LocalContext.current
    LaunchedEffect(Unit) {
        if (Build.VERSION.SDK_INT >= 33 && ContextCompat.checkSelfPermission(ctx, Manifest.permission.POST_NOTIFICATIONS)
            != PackageManager.PERMISSION_GRANTED) notifPermission.launch(Manifest.permission.POST_NOTIFICATIONS)
    }

    CompositionLocalProvider(LocalSnackbar provides snack, LocalMdEnv provides md,
        LocalContentColor provides NammaTheme.tokens.fg) {
        // First run on a fresh agent: connect a model before anything else (like the desktop).
        if (onboarding?.b("show_provider_onboarding") == true && !skippedOnboarding) {
            OnboardingScreen(onDone = { app.refreshConfig() }, onSkip = { skippedOnboarding = true })
            return@CompositionLocalProvider
        }
        // The agent on this phone needs a model (an API key) before its first chat.
        if (onDevice && config != null && models.isEmpty() && !skippedOnboarding) {
            DeviceModelSetup(onDone = { skippedOnboarding = true; app.refreshConfig() }, onCancel = null, firstRun = true)
            return@CompositionLocalProvider
        }
        Box(Modifier.fillMaxSize()) {
            // The desktop's painted paper behind every page (chats draw their own, mode-tinted).
            ChatBackdrop(mode = "agent", page = true)
            NavHost(
                navController, startDestination = "chats",
                enterTransition = { fadeIn(tween(180)) + slideInHorizontally(tween(220)) { it / 12 } },
                exitTransition = { fadeOut(tween(140)) },
                popEnterTransition = { fadeIn(tween(180)) },
                popExitTransition = { fadeOut(tween(140)) + slideOutHorizontally(tween(200)) { it / 12 } },
            ) {
                composable("chats") { ChatsScreen(nav) }
                composable("projects") { ProjectsScreen(nav) }
                composable("learn") { LearnScreen(nav) }
                composable("memory") { if (onDevice) DeviceMemoryScreen(nav) else MemoryScreen(nav, asTab = true) }
                composable("settings") { SettingsHub(nav) }
                composable("settings/{section}") { e -> SettingsSection(e.arguments?.getString("section").orEmpty(), nav) }
                composable(
                    "chat?sid={sid}&prompt={prompt}&mode={mode}",
                    arguments = listOf(
                        navArgument("sid") { type = NavType.StringType; nullable = true; defaultValue = null },
                        navArgument("prompt") { type = NavType.StringType; nullable = true; defaultValue = null },
                        navArgument("mode") { type = NavType.StringType; nullable = true; defaultValue = null },
                    ),
                ) { e ->
                    ChatScreen(
                        sessionId = e.arguments?.getString("sid"),
                        initialPrompt = e.arguments?.getString("prompt"),
                        initialMode = e.arguments?.getString("mode"),
                        onBack = { navController.popBackStack() },
                        onOpenSession = { nav.swapChat(it) },
                    )
                }
                composable("project/{id}") { e -> ProjectScreen(e.arguments?.getString("id").orEmpty(), nav) }
                composable("topic/{id}") { e -> TopicScreen(e.arguments?.getString("id").orEmpty(), nav) }
                composable("inbox") { InboxScreen(nav) }
                composable("tasks") { TasksScreen(nav) }
                composable("automations/{kind}/{id}") { e ->
                    AutomationHistoryScreen(e.arguments?.getString("kind").orEmpty(), e.arguments?.getString("id").orEmpty(), nav)
                }
                composable("automation-run/{id}") { e -> AutomationRunScreen(e.arguments?.getString("id").orEmpty(), nav) }
            }
            SnackbarHost(snack, Modifier.align(Alignment.BottomCenter).navigationBarsPadding().padding(bottom = if (onTab) 92.dp else 80.dp))
            AnimatedVisibility(
                visible = onTab,
                enter = slideInVertically { it } + fadeIn(),
                exit = slideOutVertically { it } + fadeOut(),
                modifier = Modifier.align(Alignment.BottomCenter).navigationBarsPadding().padding(bottom = 14.dp),
            ) {
                CapsuleNavBar(tabs, route, onSelect = { item ->
                    navController.navigate(item.route) {
                        popUpTo(navController.graph.startDestinationId) { saveState = true }
                        launchSingleTop = true
                        restoreState = true
                    }
                })
            }
        }
    }
}
