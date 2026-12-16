package com.namma.agent.ui.components

import android.annotation.SuppressLint
import android.content.Context
import android.content.Intent
import android.graphics.Color as AColor
import android.net.Uri
import android.os.Handler
import android.os.Looper
import android.view.MotionEvent
import android.webkit.JavascriptInterface
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.key
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import com.namma.agent.ui.theme.NammaTheme
import com.namma.agent.ui.theme.Tokens
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

// Maths and diagrams drawn by the web UI's own libraries (KaTeX, mermaid —
// vendored in assets/web by tools/vendor_web.py) inside small WebViews.
//
// The inline WebViews are passive: they never take a touch, so a drag that
// starts on them still scrolls the chat. Display maths and diagrams open in a
// zoomable full-screen viewer on tap.

private const val BASE = "file:///android_asset/web/"
private val heights = HashMap<String, Int>()      // content key → measured height (dp), so re-entering the list doesn't jump

private fun css(c: Color) = String.format("#%06X", 0xFFFFFF and c.toArgb())

private fun jsString(s: String): String = JsonPrimitive(s).toString().replace("</", "<\\/")

private fun page(t: Tokens, fontPx: Float, body: String, script: String, katex: Boolean, mermaid: Boolean, zoom: Boolean, fit: Boolean = false): String = """
<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1${if (zoom) ", maximum-scale=6, user-scalable=yes" else ", user-scalable=no"}">
${if (katex) "<link rel=\"stylesheet\" href=\"katex.min.css\">" else ""}
<style>
html,body{margin:0;padding:0;background:transparent;color:${css(t.fg)};-webkit-text-size-adjust:none;
  font:${fontPx}px/1.5 sans-serif;${if (zoom) "" else "overflow:hidden;"}}
#root{padding:2px 0;${if (zoom) "padding:16px;" else ""}${if (fit) "height:100vh;box-sizing:border-box;display:flex;align-items:center;justify-content:center;overflow:hidden;" else ""}}
a{color:${css(t.accent)}} b,strong{font-weight:600}
code{font-family:monospace;font-size:.88em;background:${css(t.surfaceSunken)};padding:1px 4px;border-radius:4px}
.katex{font-size:1.08em}
.katex-display{margin:2px 0;text-align:center}
.mermaid svg{max-width:100%;height:auto;display:block;margin:0 auto}
</style>
${if (katex) "<script src=\"katex.min.js\"></script>" else ""}
${if (mermaid) "<script src=\"mermaid.min.js\"></script>" else ""}
</head><body><div id="root">$body</div>
<script>
var FIT=$fit, drawn=false;
function report(){ if(!drawn) return; var r=document.getElementById('root');Bridge.height(Math.ceil(r.getBoundingClientRect().height));}
function fail(e){Bridge.error(String(e&&e.message||e));}
try{ $script }catch(e){fail(e)}
window.addEventListener('load',report); if(window.ResizeObserver){new ResizeObserver(report).observe(document.getElementById('root'));}
</script></body></html>"""

private fun katexScript(parts: List<InlinePart>, htmlOf: (String) -> String): String {
    val arr = JsonArray(parts.map {
        when (it) {
            is InlinePart.Text -> JsonObject(mapOf("h" to JsonPrimitive(htmlOf(it.text))))
            is InlinePart.Math -> JsonObject(mapOf("m" to JsonPrimitive(it.tex), "d" to JsonPrimitive(it.display)))
        }
    })
    return """
var P=${arr.toString().replace("</", "<\\/")};
var h=P.map(function(p){ if(p.m===undefined) return p.h;
  try{return katex.renderToString(p.m,{displayMode:!!p.d,throwOnError:false,strict:'ignore',output:'html'});}
  catch(e){return '<code>'+p.m.replace(/&/g,'&amp;').replace(/</g,'&lt;')+'</code>';} }).join('');
var root=document.getElementById('root'); root.innerHTML=h;
root.querySelectorAll('.katex-display').forEach(function(d){ var k=d.firstChild; if(k&&k.scrollWidth>root.clientWidth){ d.style.fontSize=(100*root.clientWidth/k.scrollWidth)+'%'; } });
drawn=true; report();"""
}

private fun mermaidScript(code: String, t: Tokens): String = """
mermaid.initialize({startOnLoad:false,securityLevel:'strict',theme:'base',fontFamily:'sans-serif',suppressErrorRendering:true,
  themeVariables:{darkMode:${t.dark},background:'transparent',primaryColor:'${css(t.surfaceRaised)}',primaryTextColor:'${css(t.fg)}',
  primaryBorderColor:'${css(t.accent)}',lineColor:'${css(t.fgMuted)}',secondaryColor:'${css(t.accentWash)}',tertiaryColor:'${css(t.surfaceSunken)}',
  textColor:'${css(t.fg)}',mainBkg:'${css(t.surfaceRaised)}',nodeBorder:'${css(t.accent)}',clusterBkg:'${css(t.surfaceSunken)}',edgeLabelBackground:'${css(t.surface)}'}});
function clean(){ document.querySelectorAll('body > [id^="dg"], body > svg[aria-roledescription="error"]').forEach(function(n){n.remove();}); }
// FIT (the chat's inline box): the box already has its height; scale the drawing to fit
// inside it and tell the app the height it really needs (saved for next time).
// The WebView can be 0 (or a few px) wide when mermaid finishes, before Compose lays it
// out: fitting then shrank the drawing to specks for good (owner's phone, 2026-12-16).
// So fit again whenever the box changes size, and only once it has a real width.
var VB=null;
function fit(){ var d=document.getElementById('root'), s=d.querySelector('svg'); if(!s||!VB) return;
  var W=d.clientWidth||window.innerWidth; if(!(W>=60)) return;
  // In the chat the page itself is laid out 0 px tall (100vh and 100% both resolve to 0 there,
  // though innerHeight is right), so html, body and #root clipped the drawing to nothing (owner's
  // phones, 2026-12-16): give them the WebView's real height in pixels.
  if(FIT && window.innerHeight>=40){ var hp=window.innerHeight+'px';
    document.documentElement.style.height=hp; document.body.style.height=hp; d.style.height=hp; }
  Bridge.natural(Math.ceil(VB.h*Math.min(1,W/VB.w))+6);
  if(FIT){ var H=window.innerHeight>40?window.innerHeight-6:VB.h, k=Math.min(W/VB.w,H/VB.h,1);
    s.removeAttribute('style'); s.setAttribute('width',Math.floor(VB.w*k)); s.setAttribute('height',Math.floor(VB.h*k)); } }
function show(r){var d=document.getElementById('root');d.className='mermaid';d.innerHTML=r.svg;
  var s=d.querySelector('svg'), vb=s&&s.viewBox&&s.viewBox.baseVal;
  if(vb&&vb.width>0&&vb.height>0) VB={w:vb.width,h:vb.height};
  fit(); drawn=true; report();}
window.addEventListener('resize',fit);
// Models often write A[Brew (5 min)] — parentheses inside [...] break mermaid. When a
// diagram fails, try once more with such labels quoted (Visuals.jsx does the same).
function quoteLabels(c){ return c.replace(/(\b[A-Za-z0-9_]+)\[(?!["(\/\\])([^\]\n"]*[()][^\]\n"]*)\]/g,
  function(m,id,l){ return id+'["'+l.replace(/"/g,'#quot;')+'"]'; }); }
var SRC=${jsString(code)};
// A left-to-right flowchart squeezed into a phone's width shrinks to unreadable specks (a 5-step
// LR chart came out at a quarter size, owner's phones 2026-12-16): in the chat's narrow box draw
// it top to bottom instead (estimateDiagramHeight makes the same choice). The full-screen viewer
// keeps the author's direction.
function narrow(c){ return (FIT && window.innerWidth < 500) ? c.replace(/^(\s*(?:flowchart|graph)\s+)(LR|RL)\b/i, function(m,h,d){ return h+(d.toUpperCase()==='LR'?'TD':'BT'); }) : c; }
// Draw only once the WebView has been laid out: drawn before that, mermaid measures every label
// as 0 px tall and bakes flat boxes into the drawing, which no later fitting can undo (owner's
// phones, 2026-12-16).
var started=false;
function draw(){ if(started||!(window.innerWidth>=60&&window.innerHeight>=40)) return; started=true; SRC=narrow(SRC);
  setTimeout(function(){ if(!drawn) fail('The diagram took too long to draw on this phone.'); },20000);
  mermaid.render('g'+Date.now(), SRC).then(show).catch(function(e){
    clean(); var fixed=quoteLabels(SRC);
    if(fixed===SRC){ fail(e); return; }
    mermaid.render('q'+Date.now(), fixed).then(show).catch(function(){ clean(); fail(e); });
  }); }
window.addEventListener('resize',draw); draw();"""

/** A WebView that never takes a touch, so the chat scrolls through it. */
private class PassiveWebView(context: Context) : WebView(context) {
    @SuppressLint("ClickableViewAccessibility")
    override fun onTouchEvent(event: MotionEvent?): Boolean = false
    override fun dispatchTouchEvent(event: MotionEvent?): Boolean = false
}

private class Bridge(val onHeight: (Int) -> Unit, val onError: (String) -> Unit, val onNatural: (Int) -> Unit = {}) {
    private val main = Handler(Looper.getMainLooper())
    @JavascriptInterface fun height(v: Float) { main.post { onHeight(v.toInt()) } }
    @JavascriptInterface fun natural(v: Float) { main.post { onNatural(v.toInt()) } }
    @JavascriptInterface fun error(msg: String) { main.post { onError(msg) } }
}

@SuppressLint("SetJavaScriptEnabled")
private fun configure(w: WebView, zoom: Boolean, bridge: Bridge) {
    w.setBackgroundColor(AColor.TRANSPARENT)
    // Debug builds only: lets chrome://inspect over USB look inside these WebViews.
    if (w.context.applicationInfo.flags and android.content.pm.ApplicationInfo.FLAG_DEBUGGABLE != 0) WebView.setWebContentsDebuggingEnabled(true)
    w.isVerticalScrollBarEnabled = zoom
    w.isHorizontalScrollBarEnabled = zoom
    w.settings.javaScriptEnabled = true
    w.settings.allowFileAccess = false
    w.settings.allowContentAccess = false
    w.settings.setSupportZoom(zoom)
    w.settings.builtInZoomControls = zoom
    w.settings.displayZoomControls = false
    w.addJavascriptInterface(bridge, "Bridge")
    w.webViewClient = object : WebViewClient() {
        override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
            val u = request.url
            if (u.scheme == "http" || u.scheme == "https") {
                runCatching { view.context.startActivity(Intent(Intent.ACTION_VIEW, u).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
            }
            return true
        }
    }
}

/** How long content must stay the same before it's (re)drawn — a streaming reply changes per token. */
private const val SETTLE_MS = 350L

/**
 * One self-sizing snippet. [key] identifies the content (for the height cache).
 *
 * It redraws when the content changes. It used to build its WebView once and keep
 * it, so a diagram first drawn from a half-written reply kept mermaid's error
 * picture until the chat was reopened (owner report, 2026-11-29). Changes wait
 * until the content settles, so streaming doesn't rebuild a WebView per token.
 */
@Composable
private fun WebSnippet(
    key: String, minHeight: Dp, html: (Tokens, Float) -> String, modifier: Modifier = Modifier,
    zoom: Boolean = false, onError: (String) -> Unit = {}, onReady: () -> Unit = {},
    fixedHeight: Int? = null, onNatural: (Int) -> Unit = {},
) {
    val t = NammaTheme.tokens
    val fontScale = LocalDensity.current.fontScale
    val cacheKey = "$key|${t.dark}|$fontScale"
    var settled by remember { mutableStateOf(cacheKey) }
    LaunchedEffect(cacheKey) { if (cacheKey != settled) { kotlinx.coroutines.delay(SETTLE_MS); settled = cacheKey } }
    val htmlNow by rememberUpdatedState(html)
    val onErrorNow by rememberUpdatedState(onError)
    val onReadyNow by rememberUpdatedState(onReady)
    val onNaturalNow by rememberUpdatedState(onNatural)
    // One height for the slot (kept across redraws so the list doesn't jump), seeded from the cache.
    var h by remember { mutableStateOf(heights[cacheKey] ?: minHeight.value.toInt()) }
    val doc = remember(settled) { htmlNow(t, 16f * fontScale) }
    key(settled) {
        AndroidView(
            factory = { ctx ->
                val w = if (zoom) WebView(ctx) else PassiveWebView(ctx)
                configure(w, zoom, Bridge(
                    // A fixed box (diagrams) never resizes: the drawing scales to fit it instead.
                    onHeight = { v -> if (v > 0) { onReadyNow(); if (!zoom && fixedHeight == null) { h = v; heights[settled] = v } } },
                    onError = { onErrorNow(it) },
                    onNatural = { onNaturalNow(it) },
                ))
                w.loadDataWithBaseURL(BASE, doc, "text/html", "utf-8", null)
                w
            },
            onRelease = { it.destroy() },
            modifier = if (zoom) modifier else modifier.fillMaxWidth().height((fixedHeight ?: h).dp),
        )
    }
}

/** A paragraph / list item / heading whose text holds maths KaTeX must draw. */
@Composable
fun MathParagraph(text: String, htmlOf: (String) -> String, modifier: Modifier = Modifier) {
    val parts = remember(text) { splitInlineMath(text) }
    WebSnippet("p:$text", 26.dp, { t, px -> page(t, px, "", katexScript(parts, htmlOf), katex = true, mermaid = false, zoom = false) },
        modifier.semantics { contentDescription = text })
}

/** A $$…$$ block: centred, shrunk to fit, tap to zoom. */
@Composable
fun MathBlock(tex: String) {
    var open by rememberSaveable { mutableStateOf(false) }
    val parts = remember(tex) { listOf<InlinePart>(InlinePart.Math(tex, display = true)) }
    Box(Modifier.fillMaxWidth().clickable(onClickLabel = "Zoom the formula") { open = true }.semantics { contentDescription = "Formula: $tex" }) {
        WebSnippet("m:$tex", 44.dp, { t, px -> page(t, px, "", katexScript(parts) { it }, katex = true, mermaid = false, zoom = false) })
    }
    if (open) ZoomViewer("Formula", onClose = { open = false }) { t, px -> page(t, px * 1.4f, "", katexScript(parts) { it }, katex = true, mermaid = false, zoom = true) }
}

/**
 * Where a diagram that fails to render is reported (like the desktop's reportRenderError):
 * the chat passes it on so the model hears about it next turn and can send a fixed one.
 */
val LocalRenderErrors = androidx.compose.runtime.staticCompositionLocalOf<(kind: String, error: String, snippet: String) -> Unit> { { _, _, _ -> } }

/** A ```mermaid diagram, drawn like the desktop; falls back to the source if it doesn't parse. */
@Composable
fun MermaidBlock(code: String) {
    val t = NammaTheme.tokens
    var failed by remember(code) { mutableStateOf(false) }
    val reportError = LocalRenderErrors.current
    var ready by remember(code) { mutableStateOf(false) }
    var open by rememberSaveable { mutableStateOf(false) }
    if (failed) { CodeBlock("mermaid", code); return }
    Column(
        Modifier.fillMaxWidth().clip(RoundedCornerShape(14.dp)).background(t.surface.copy(alpha = 0.92f))
            .border(1.dp, t.border, RoundedCornerShape(14.dp)),
    ) {
        Row(Modifier.fillMaxWidth().padding(start = 14.dp), verticalAlignment = Alignment.CenterVertically) {
            Text("Diagram", style = MaterialTheme.typography.labelMedium, color = t.fgMuted, modifier = Modifier.weight(1f))
            IconButton(onClick = { open = true }) { Icon(T.Maximize, "Open the diagram full screen", Modifier.size(18.dp), tint = t.fgMuted) }
        }
        BoxWithConstraints(Modifier.fillMaxWidth().padding(start = 10.dp, end = 10.dp, bottom = 12.dp).clickable(onClickLabel = "Open the diagram") { open = true }
            .semantics { contentDescription = "Diagram" }) {
            // The box's height is settled before drawing and never changes on screen (no jumping chat).
            val ctx = LocalContext.current
            val fontScale = LocalDensity.current.fontScale
            val widthDp = maxWidth.value.toInt()
            val boxH = remember(code, widthDp, fontScale) { DiagramHeights.boxHeight(ctx, code, widthDp, fontScale) }
            WebSnippet("d:$code", boxH.dp, { tk, px -> page(tk, px * 0.9f, "", mermaidScript(code, tk), katex = false, mermaid = true, zoom = false, fit = true) },
                onError = { err -> failed = true; reportError("mermaid", err, code.take(300)) }, onReady = { ready = true },
                fixedHeight = boxH, onNatural = { DiagramHeights.save(ctx, code, widthDp, fontScale, it) })
            // The diagram library takes a moment to load the first time.
            if (!ready) Row(Modifier.align(Alignment.Center), verticalAlignment = Alignment.CenterVertically) {
                androidx.compose.material3.CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 2.dp, color = t.fgSubtle)
                Text("  Drawing the diagram…", style = MaterialTheme.typography.labelMedium, color = t.fgSubtle)
            }
        }
    }
    if (open) ZoomViewer("Diagram", onClose = { open = false }) { tk, px -> page(tk, px, "", mermaidScript(code, tk), katex = false, mermaid = true, zoom = true) }
}

/** A diagram still being written (the reply is streaming): a calm placeholder, never a half-drawn error. */
@Composable
fun MermaidPending() {
    val t = NammaTheme.tokens
    Row(
        Modifier.fillMaxWidth().clip(RoundedCornerShape(14.dp)).background(t.surface.copy(alpha = 0.92f))
            .border(1.dp, t.border, RoundedCornerShape(14.dp)).padding(horizontal = 14.dp, vertical = 18.dp)
            .semantics { contentDescription = "Diagram, still being written" },
        verticalAlignment = Alignment.CenterVertically,
    ) {
        androidx.compose.material3.CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 2.dp, color = t.fgSubtle)
        Text("  Drawing the diagram…", style = MaterialTheme.typography.labelMedium, color = t.fgSubtle)
    }
}

@Composable
private fun ZoomViewer(title: String, onClose: () -> Unit, html: (Tokens, Float) -> String) {
    val t = NammaTheme.tokens
    Dialog(onDismissRequest = onClose, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Surface(color = t.bg, contentColor = t.fg, modifier = Modifier.fillMaxSize()) {
            Column(Modifier.fillMaxSize().statusBarsPadding()) {
                Row(Modifier.fillMaxWidth().padding(horizontal = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                    IconButton(onClick = onClose) { Icon(T.X, "Close") }
                    Text(title, style = MaterialTheme.typography.titleMedium, modifier = Modifier.weight(1f))
                    Text("Pinch to zoom", style = MaterialTheme.typography.labelMedium, color = t.fgSubtle, modifier = Modifier.padding(end = 16.dp))
                }
                WebSnippet("z:$title:${html.hashCode()}", 200.dp, html, Modifier.fillMaxSize(), zoom = true)
            }
        }
    }
}

/** Escape text and turn the common inline Markdown into HTML (for maths paragraphs). */
fun inlineHtml(text: String, resolve: (String) -> String): String {
    fun esc(s: String) = s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    var s = esc(text)
    s = s.replace(Regex("`([^`\n]+)`")) { "<code>${it.groupValues[1]}</code>" }
    s = s.replace(Regex("""\*\*(?=\S)(.+?)(?<=\S)\*\*""")) { "<b>${it.groupValues[1]}</b>" }
    s = s.replace(Regex("""__(?=\S)(.+?)(?<=\S)__""")) { "<b>${it.groupValues[1]}</b>" }
    s = s.replace(Regex("""(?<![*\w])\*(?=[^\s*])([^*\n]+?)(?<=\S)\*(?!\*)""")) { "<i>${it.groupValues[1]}</i>" }
    s = s.replace(Regex("""\[([^\]]+)]\(([^)\s]+)\)""")) { "<a href=\"${resolve(it.groupValues[2]).replace("\"", "%22")}\">${it.groupValues[1]}</a>" }
    s = s.replace("\\$", "$").replace("\n", "<br>")
    return s
}

@Suppress("unused")
private fun Uri.isWeb() = scheme == "http" || scheme == "https"
