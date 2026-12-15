package com.namma.agent.ui

import androidx.compose.ui.layout.onPlaced
import androidx.compose.ui.layout.onGloballyPositioned
import android.Manifest
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.AnimatedContentTransitionScope
import androidx.compose.animation.EnterTransition
import androidx.compose.animation.ExitTransition
import androidx.compose.animation.ExperimentalAnimationApi
import com.namma.agent.ui.components.PushPage
import com.namma.agent.ui.components.OrbPour
import com.namma.agent.ui.components.TabPage
import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.spring
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.scaleIn
import androidx.compose.animation.scaleOut
import androidx.compose.animation.slideInHorizontally
import androidx.compose.animation.slideInVertically
import androidx.compose.animation.slideOutHorizontally
import androidx.compose.animation.slideOutVertically
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.isImeVisible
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
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.layout.layout
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.mutableFloatStateOf
import com.namma.agent.ui.components.StackPosition
import androidx.compose.animation.core.Animatable
import androidx.compose.foundation.gestures.stopScroll
import com.namma.agent.ui.components.PagerNavBar
import kotlinx.coroutines.launch
import kotlin.math.absoluteValue
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import androidx.navigation.NavBackStackEntry
import androidx.navigation.NamedNavArgument
import androidx.navigation.NavGraphBuilder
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
import com.namma.agent.data.objs
import com.namma.agent.data.s
import com.namma.agent.ui.chat.ChatScreen
import com.namma.agent.ui.components.AccountPill
import com.namma.agent.ui.components.CapsuleNavBar
import com.namma.agent.ui.components.ChatBackdrop
import com.namma.agent.ui.components.LocalMdEnv
import com.namma.agent.ui.components.LocalShellTab
import com.namma.agent.ui.components.MdEnv
import com.namma.agent.ui.components.NammaOrb
import com.namma.agent.ui.components.NavItem
import com.namma.agent.ui.components.OrbMood
import com.namma.agent.ui.components.PushDrawer
import com.namma.agent.ui.components.ShellTitle
import com.namma.agent.ui.components.ShellTopBar
import com.namma.agent.ui.components.T
import com.namma.agent.ui.components.initialsOf
import com.namma.agent.ui.components.rememberDrawerController
import com.namma.agent.ui.screens.AutomationHistoryScreen
import com.namma.agent.ui.screens.AutomationRunScreen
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

/**
 * The tabs of the bottom capsule. "chats" is the conversation itself (your
 * chats live in the drawer); Settings opens from your badge at the top.
 */
val Tabs = listOf(
    NavItem("chats", "Chat", R.drawable.ic_t_message_circle),
    NavItem("tasks", "Tasks", R.drawable.ic_t_list_check),
    NavItem("projects", "Projects", R.drawable.ic_t_folder),
    NavItem("learn", "Learning", R.drawable.ic_t_school),
    NavItem("memory", "Memory", R.drawable.ic_t_brain),
)

/** On-device mode: Projects (a coding agent needs a shell) isn't on the phone; the Learning Room is (2026-12-15). */
val DeviceTabs = listOf(
    NavItem("chats", "Chat", R.drawable.ic_t_message_circle),
    NavItem("tasks", "Tasks", R.drawable.ic_t_list_check),
    NavItem("learn", "Learning", R.drawable.ic_t_school),
    NavItem("memory", "Memory", R.drawable.ic_t_brain),
)

/**
 * Navigation helpers shared by every screen.
 *
 * Settings live in their own sheet with its own back stack: the app's [Nav]
 * hands any "settings/…" link to [onSettings] (which opens the sheet at that
 * page), and the sheet's inner Nav ([outer] set) keeps Settings pages inside
 * the sheet while sending everything else (a chat, the inbox…) to the app.
 */
class Nav(
    private val nav: NavHostController,
    private val onHome: ((String?) -> Unit)? = null,
    private val onSettings: ((String) -> Unit)? = null,
    private val outer: Nav? = null,
    private val onExit: (() -> Unit)? = null,
    private val onTabRoute: ((String) -> Unit)? = null,
    /** Routes this (inner) stack has itself, opened here rather than on [outer]. */
    private val local: (String) -> Boolean = { false },
) {
    fun chat(sessionId: String? = null, prompt: String? = null, mode: String? = null) {
        if (outer != null) { outer.chat(sessionId, prompt, mode); return }
        val q = buildList {
            if (sessionId != null) add("sid=" + Uri.encode(sessionId))
            if (prompt != null) add("prompt=" + Uri.encode(prompt))
            if (mode != null) add("mode=" + Uri.encode(mode))
        }.joinToString("&")
        nav.navigate("chat" + if (q.isNotEmpty()) "?$q" else "")
    }
    /** Replace the current chat with another (e.g. "continue to the next module"). */
    fun swapChat(sessionId: String) {
        if (outer != null) { outer.swapChat(sessionId); return }
        nav.popBackStack()
        chat(sessionId)
    }
    /** Show a chat as the home conversation (null = a fresh one). */
    fun home(sessionId: String?) { if (outer != null) outer.home(sessionId) else onHome?.invoke(sessionId) ?: chat(sessionId) }
    fun go(route: String) {
        when {
            route.startsWith("settings/") -> settings(route.removePrefix("settings/"))
            route == "settings" && outer == null && onSettings != null -> onSettings.invoke("")
            outer != null && local(route) -> nav.navigate(route)
            outer != null -> outer.go(route)
            route in TAB_ROUTES && onTabRoute != null -> onTabRoute.invoke(route)
            else -> nav.navigate(route)
        }
    }
    fun settings(section: String) {
        if (outer == null && onSettings != null) onSettings.invoke(section) else nav.navigate("settings/$section")
    }
    fun back() { if (nav.previousBackStackEntry != null) nav.popBackStack() else onExit?.invoke() ?: Unit }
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

private val PUSH_EASE = FastOutSlowInEasing

/** A pushed screen: slides in over the one before (see PushPage). */
internal fun NavGraphBuilder.push(
    nav: NavHostController, route: String, arguments: List<NamedNavArgument> = emptyList(),
    content: @Composable (NavBackStackEntry) -> Unit,
) = composable(route, arguments) { e ->
    PushPage(
        isCovered = { nav.previousBackStackEntry?.id == e.id },
        // The first page of a stack (Settings opened at a page) arrives with its sheet, not sideways.
        isRoot = { nav.previousBackStackEntry == null && nav.currentBackStackEntry?.id == e.id },
    ) { content(e) }
}

private val TAB_ROUTES = setOf("chats", "tasks", "projects", "learn", "memory")
/** The one destination that holds every tab, as pages of a pager. */
private const val SHELL = "shell"
private const val MEMORY_PAGE = "memory-page"

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun HomeShell(openSession: String?, openRoute: String?, onRouteConsumed: () -> Unit) {
    val app = LocalApp.current
    val t = NammaTheme.tokens
    val navController = rememberNavController()
    val snack = remember { SnackbarHostState() }
    val entry by navController.currentBackStackEntryAsState()
    val navRoute = entry?.destination?.route ?: SHELL
    val link by app.link.collectAsState()
    val onDevice = link?.isDevice == true
    val tabs = if (onDevice) DeviceTabs else Tabs
    val tabsNow by rememberUpdatedState(tabs)
    // The tabs are pages of one pager: the bar glides or scrubs them under your finger.
    val pager = rememberPagerState { tabs.size }
    val scope = rememberCoroutineScope()
    val onTab = navRoute == SHELL
    val route = if (onTab) tabs[pager.currentPage.coerceIn(0, tabs.lastIndex)].route else navRoute
    val models by app.models.collectAsState()
    val modelsKnown by app.modelsKnown.collectAsState()
    val config by app.config.collectAsState()
    val onboarding by app.onboarding.collectAsState()
    val owner by app.store.ownerName.collectAsState(initial = "")
    var skippedOnboarding by remember { mutableStateOf(false) }
    val md = remember(link?.profile?.id) {
        MdEnv(resolve = { u -> if (u.startsWith("/")) (link?.api?.url(u) ?: u) else u }, imageLoader = null)
    }

    // The home conversation: which chat it shows, and a generation that forces a fresh one.
    val drawer = rememberDrawerController()
    val pid = link?.profile?.id
    var homeFor by rememberSaveable { mutableStateOf(pid) }
    var homeSid by rememberSaveable { mutableStateOf<String?>(null) }
    var liveSid by rememberSaveable { mutableStateOf<String?>(null) }
    var homeGen by rememberSaveable { mutableIntStateOf(0) }
    var abilities by rememberSaveable { mutableStateOf(false) }
    var settingsOpen by rememberSaveable { mutableStateOf(false) }
    var drawerReload by remember { mutableIntStateOf(0) }
    val signal = remember { OrbSignal() }
    if (homeFor != pid) { homeFor = pid; homeSid = null; liveSid = null; homeGen++ }

    fun goTab(r: String) {
        val i = tabsNow.indexOfFirst { it.route == r }.takeIf { it >= 0 } ?: return
        if (navController.currentDestination?.route != SHELL) navController.popBackStack(SHELL, false)
        scope.launch { pager.animateScrollToPage(i, animationSpec = spring(dampingRatio = 0.9f, stiffness = 340f)) }
    }
    fun openHome(sid: String?) {
        homeSid = sid; liveSid = sid; homeGen++
        drawer.close()
        goTab("chats")
    }
    // Settings pages pushed on the main stack (Connectors from the chat) keep their links there.
    val pageNav = remember(navController) { Nav(navController, onHome = { sid -> openHome(sid) }, onTabRoute = { r -> goTab(r) }) }
    // The orb in the bar and the layer its page is drawn in: the page spreads from the orb's
    // spot measured inside the shell, so it stays put however the shell itself moves.
    val orbCoords = remember { arrayOfNulls<androidx.compose.ui.layout.LayoutCoordinates>(2) }
    val orbRect = {
        val o = orbCoords[0]; val l = orbCoords[1]
        if (o != null && l != null && o.isAttached && l.isAttached) l.localBoundingBoxOf(o, clipBounds = false)
        else androidx.compose.ui.geometry.Rect.Zero
    }
    // Settings links open the sheet (at that page): Back from it always lands on Settings.
    var settingsTarget by remember { mutableStateOf<Pair<Int, String>?>(null) }
    val nav = remember(navController) {
        Nav(navController, onHome = { sid -> openHome(sid) }, onTabRoute = { r -> goTab(r) },
            onSettings = { section ->
                settingsOpen = true
                settingsTarget = (settingsTarget?.first ?: 0) + 1 to section
                // From a pushed page (the inbox, a chat), come back to the shell so the sheet shows.
                if (navController.currentDestination?.route != SHELL) navController.popBackStack(SHELL, false)
            })
    }

    LaunchedEffect(link?.profile?.id) { link?.socket?.start(); if (pager.currentPage != 0) pager.scrollToPage(0) }
    LaunchedEffect(openSession) { if (!openSession.isNullOrBlank()) openHome(openSession) }
    // A nudge notification's place (Phase 20): Tasks or the inbox.
    LaunchedEffect(openRoute) {
        if (!openRoute.isNullOrBlank() && !onDevice) {
            if (openRoute in TAB_ROUTES) goTab(openRoute) else nav.go(openRoute)
            onRouteConsumed()
        }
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
        if (onDevice && modelsKnown && models.isEmpty() && !skippedOnboarding) {
            DeviceModelSetup(onDone = { skippedOnboarding = true; app.refreshConfig() }, onCancel = null, firstRun = true)
            return@CompositionLocalProvider
        }
        val ime = com.namma.agent.ui.components.rememberImeOpen()
        val sheetShown = settingsOpen && onTab
        // Where the Settings sheet and the orb page are (0 = away, 1 = in place). The
        // shell reads them only in layer/draw lambdas, so it follows them frame for
        // frame (back swipes included) without ever recomposing.
        val sheetPos = remember { Animatable(0f) }
        val orbPos = remember { Animatable(0f) }
        // A page opened from Settings (outside the sheet) lifts the sink away quietly.
        // Where the shell sits as pages slide over it (0 in place, -1 off to the left).
        val shellX = remember { mutableFloatStateOf(0f) }
        val shellAwake by remember { derivedStateOf { shellX.floatValue > -0.999f } }
        // A new agent's shell eases in (from its very first frame), so the
        // swap never shows a jump between two agents' layouts.
        val firstPid = remember { pid }
        val swapIn = remember(pid) { Animatable(if (pid == firstPid) 1f else 0f) }
        LaunchedEffect(swapIn) { swapIn.animateTo(1f, tween(320, easing = androidx.compose.animation.core.FastOutSlowInEasing)) }
        val awaySink = animateFloatAsState(if (onTab) 1f else 0f, tween(220), label = "awaySink")
        val places = buildList {
            add(Triple("inbox", "Notifications", T.Bell))
            add(Triple("settings", "Settings", T.Settings))
        }
        androidx.activity.compose.BackHandler(enabled = onTab && pager.currentPage != 0) { goTab("chats") }
        Box(Modifier.fillMaxSize().background(if (t.dark) Color.Black else Color(0xFFE6E6E2))) {
            PushDrawer(
                drawer, edgeEnabled = onTab && !abilities && !sheetShown,
                modifier = Modifier.graphicsLayer {
                    val sink = sheetPos.value * awaySink.value
                    val s = 1f - 0.06f * sink
                    scaleX = s; scaleY = s
                    translationY = 14.dp.toPx() * sink
                    clip = sink > 0.001f
                    shape = androidx.compose.foundation.shape.RoundedCornerShape((24 * sink).coerceAtLeast(0f).dp)
                },
                drawer = {
                    ChatDrawer(
                        current = liveSid, reloadKey = drawerReload,
                        onOpen = { openHome(it) }, onNew = { openHome(null) },
                        onPlace = { r -> drawer.close(); if (r == "settings") settingsOpen = true else nav.go(r) },
                        places = places,
                    )
                },
            ) {
                Box(Modifier.fillMaxSize()) {
                    if (t.ember) Box(Modifier.fillMaxSize().background(t.bg))
                    // The desktop's painted paper behind every page (chats draw their own, mode-tinted).
                    else ChatBackdrop(mode = "agent", page = true)
                    // The shell (tabs + bars) is always built: pages slide over it like
                    // tabs, and going back never waits on rebuilding the chat.
                    CompositionLocalProvider(com.namma.agent.ui.components.LocalOrbsAwake provides shellAwake) {
                        Box(Modifier.fillMaxSize()
                            .layout { m, c ->
                                val pl = m.measure(c)
                                layout(pl.width, pl.height) {
                                    // Fully covered by a page: kept built, not drawn.
                                    val x = shellX.floatValue
                                    if (x > -0.999f) pl.placeWithLayer(0, 0) {
                                        val off = kotlin.math.abs(x).coerceAtMost(1f)
                                        translationX = x * pl.width
                                        compositingStrategy = androidx.compose.ui.graphics.CompositingStrategy.ModulateAlpha
                                        val sw = swapIn.value
                                        val sc = (1f - 0.05f * off) * (0.97f + 0.03f * sw)
                                        scaleX = sc; scaleY = sc
                                        alpha = (1f - 0.35f * off) * sw
                                    }
                                }
                            }) {
                            HorizontalPager(
                                pager, userScrollEnabled = false, beyondViewportPageCount = 0,
                                key = { tabsNow.getOrNull(it)?.route ?: it.toString() },
                                modifier = Modifier.fillMaxSize(),
                            ) { i ->
                                val r = tabsNow.getOrNull(i)?.route ?: return@HorizontalPager
                                CompositionLocalProvider(LocalShellTab provides (r != "chats")) {
                                    // Pages ease back a touch as they slide away: a fluid hand-off, not a hard cut.
                                    Box(Modifier.fillMaxSize().graphicsLayer {
                                        val off = ((pager.currentPage - i) + pager.currentPageOffsetFraction).absoluteValue.coerceAtMost(1f)
                                        val sc = 1f - 0.05f * off
                                        scaleX = sc; scaleY = sc
                                        compositingStrategy = androidx.compose.ui.graphics.CompositingStrategy.ModulateAlpha
                                        alpha = 1f - 0.35f * off
                                    }) {
                                        when (r) {
                                            "chats" -> key(homeGen) {
                                                ChatScreen(
                                                    sessionId = homeSid, instance = "home-$homeGen",
                                                    onBack = {}, onOpenSession = { openHome(it) },
                                                    embedded = true,
                                                    onSessionId = { id -> if (id != liveSid) { liveSid = id; drawerReload++ } },
                                                    onSignal = { busy, listening, level ->
                                                        signal.mood = when { listening -> OrbMood.Listening; busy -> OrbMood.Thinking; else -> OrbMood.Idle }
                                                        signal.level = level
                                                    },
                                                )
                                            }
                                            "tasks" -> TasksScreen(nav)
                                            "projects" -> ProjectsScreen(nav)
                                            "learn" -> LearnScreen(nav)
                                            "memory" -> if (onDevice) DeviceMemoryScreen(nav) else MemoryScreen(nav, asTab = true)
                                        }
                                    }
                                }
                            }
                        // The floating top bar: menu · orb (or the page's name) · your badge.
                        Box(Modifier.align(Alignment.TopCenter)) {
                            ShellTopBar(
                                onMenu = { drawerReload++; drawer.open() },
                                onNew = if (route == "chats" && liveSid != null) ({ openHome(null) }) else null,
                                center = {
                                    AnimatedContent(
                                        targetState = route,
                                        transitionSpec = {
                                            (fadeIn(tween(220, delayMillis = 60)) + scaleIn(tween(260), initialScale = 0.8f)) togetherWith
                                                (fadeOut(tween(140)) + scaleOut(tween(200), targetScale = 0.8f))
                                        },
                                        label = "center",
                                    ) { r ->
                                        if (r == "chats") NammaOrb(
                                            60.dp, Modifier.onGloballyPositioned { orbCoords[0] = it },
                                            mood = signal.mood, level = signal.level,
                                            contentDescription = "${app.assistantName}: what it can use",
                                            onClick = { abilities = true },
                                        ) else ShellTitle(tabs.firstOrNull { it.route == r }?.label.orEmpty())
                                    }
                                },
                                right = {
                                    AccountPill(
                                        initials = initialsOf(owner),
                                        onConnectors = { navController.navigate("settings/connectors") },
                                        onAccount = { settingsOpen = true },
                                        onNotifications = { nav.go("inbox") },
                                    )
                                },
                            )
                        }
                        AnimatedVisibility(
                            visible = !ime,
                            enter = slideInVertically(spring(dampingRatio = 0.85f, stiffness = 420f)) { it * 2 } + fadeIn(),
                            exit = slideOutVertically(tween(180)) { it * 2 } + fadeOut(tween(140)),
                            modifier = Modifier.align(Alignment.BottomCenter).navigationBarsPadding().padding(bottom = 10.dp),
                        ) {
                            if (t.ember) PagerNavBar(
                                tabs,
                                position = { pager.currentPage + pager.currentPageOffsetFraction },
                                onSelect = { item -> goTab(item.route) },
                                onScrubStart = { scope.launch { pager.stopScroll() } },
                                onScrub = { items ->
                                    val w = (pager.layoutInfo.pageSize + pager.layoutInfo.pageSpacing).toFloat()
                                    pager.dispatchRawDelta(items * w)
                                },
                                onScrubEnd = { v ->
                                    val pos = pager.currentPage + pager.currentPageOffsetFraction
                                    val to = when { v > 1.2f -> kotlin.math.ceil(pos); v < -1.2f -> kotlin.math.floor(pos); else -> kotlin.math.round(pos) }
                                        .toInt().coerceIn(0, tabs.lastIndex)
                                    scope.launch { pager.animateScrollToPage(to, animationSpec = spring(dampingRatio = 0.9f, stiffness = 380f)) }
                                },
                            ) else CapsuleNavBar(tabs, route, onSelect = { item -> goTab(item.route) })
                        }
                        // The orb's page lives in the shell: a page opened from it slides over
                        // it like any other, and Back lands on it again.
                        Box(Modifier.fillMaxSize().drawBehind {
                            val a = (if (t.dark) 0.45f else 0.14f) * orbPos.value
                            if (a > 0.001f) drawRect(Color.Black.copy(alpha = a))
                        })
                        Box(Modifier.fillMaxSize().onPlaced { orbCoords[1] = it }) { OrbPour(
                            visible = abilities, pos = orbPos, orbBounds = orbRect, onDismiss = { abilities = false },
                            backEnabled = onTab && !settingsOpen,
                            orb = { NammaOrb(60.dp, mood = signal.mood, level = signal.level) },
                        ) {
                            AbilitiesPage(signal, onClose = { abilities = false }, onGo = { r ->
                                when {
                                    r.startsWith("settings/") -> navController.navigate(r)
                                    r == "memory" -> navController.navigate(MEMORY_PAGE)
                                    r in TAB_ROUTES -> { abilities = false; goTab(r) }
                                    else -> nav.go(r)
                                }
                            })
                        } }
                        }
                    }
                    NavHost(
                        navController, startDestination = SHELL,
                        // Pushed screens animate themselves (PushPage); the host just keeps both on screen.
                        enterTransition = { EnterTransition.None },
                        exitTransition = { ExitTransition.KeepUntilTransitionsFinished },
                        popEnterTransition = { EnterTransition.None },
                        popExitTransition = { ExitTransition.KeepUntilTransitionsFinished },
                    ) {
                        composable(SHELL) { StackPosition { shellX.floatValue = it } }
                        push(navController, "settings") { SettingsHub(nav) }
                        // Opened from the chat (Connectors on the badge): a page on the main stack,
                        // so Back returns to the chat. Its own links stay on this stack.
                        push(navController, "settings/{section}") { e -> SettingsSection(e.arguments?.getString("section").orEmpty(), pageNav) }
                        push(
                            navController, "chat?sid={sid}&prompt={prompt}&mode={mode}",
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
                        push(navController, "project/{id}") { e -> ProjectScreen(e.arguments?.getString("id").orEmpty(), nav) }
                        push(navController, "topic/{id}") { e -> TopicScreen(e.arguments?.getString("id").orEmpty(), nav) }
                        push(navController, "inbox") { InboxScreen(nav) }
                        // Memory opened from the orb's page: a page, so Back returns to the orb.
                        push(navController, MEMORY_PAGE) { if (onDevice) DeviceMemoryScreen(pageNav) else MemoryScreen(pageNav) }
                        push(navController, "automations/{kind}/{id}") { e ->
                            AutomationHistoryScreen(e.arguments?.getString("kind").orEmpty(), e.arguments?.getString("id").orEmpty(), nav)
                        }
                        push(navController, "automation-run/{id}") { e -> AutomationRunScreen(e.arguments?.getString("id").orEmpty(), nav) }
                    }
                    SnackbarHost(snack, Modifier.align(Alignment.BottomCenter).navigationBarsPadding().padding(bottom = if (onTab) 150.dp else 80.dp))
                }
            }
            Box(Modifier.fillMaxSize().drawBehind {
                val sink = sheetPos.value * awaySink.value
                val a = (if (t.dark) 0.5f else 0.25f) * sink
                if (a > 0.001f) drawRect(Color.Black.copy(alpha = a))
            })
            SettingsSheet(visible = settingsOpen, pos = sheetPos, away = !onTab, nav = nav, target = settingsTarget, onDismiss = { settingsOpen = false })
        }
    }
}
