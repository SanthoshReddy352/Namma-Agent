package com.namma.agent.daily

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.provider.DocumentsContract
import com.namma.agent.daily.DailyTools.Companion.schema
import com.namma.agent.daily.DailyTools.Companion.str
import com.namma.agent.data.s
import com.namma.agent.device.PhoneTool
import com.namma.agent.device.ToolError
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.concurrent.ConcurrentHashMap

/**
 * Phase 21.9 document search. Android 11+ hides other apps' files unless an app has
 * All-files access (which Play rarely allows), so the owner picks folders once in
 * Settings → This phone → Document folders (the system folder picker; a lasting,
 * read-only grant) and `find_documents` searches those by file name, in both builds.
 */
class DocumentTools(private val context: Context) {
    private val folders = DocFolders(context)

    fun all(): List<PhoneTool> = listOf(
        PhoneTool("find_documents", "Find documents on the phone by file name (PDFs, Word, Excel, slides, text…) in the folders the owner shared in " +
            "Settings → This phone → Document folders. Returns ids; open one with open_document.",
            schema("query" to str("Words in the file name, e.g. 'rent agreement' or 'aadhaar'"),
                "kind" to str("Optional: pdf, doc, sheet, slides, text, image or any"), required = listOf("query")),
            readOnly = true, group = DailyTools.GROUP) { a -> find(a.s("query"), a.s("kind")) },
        PhoneTool("open_document", "Open a document from find_documents in the app the phone uses for it.",
            schema("id" to str("The id from find_documents"), required = listOf("id")), group = DailyTools.GROUP) { a -> open(a.s("id")) },
    )

    private suspend fun find(query: String, kind: String): String = withContext(Dispatchers.IO) {
        val trees = folders.list()
        if (trees.isEmpty()) throw ToolError("No document folders are shared yet. The owner can add some in Settings → This phone → Document folders.")
        val hits = mutableListOf<DocSearch.Hit>()
        var scanned = 0
        for (tree in trees) {
            val root = runCatching { DocumentsContract.getTreeDocumentId(tree) }.getOrNull() ?: continue
            val queue = ArrayDeque(listOf(root to 0))
            while (queue.isNotEmpty() && scanned < MAX_SCAN) {
                val (docId, depth) = queue.removeFirst()
                val children = DocumentsContract.buildChildDocumentsUriUsingTree(tree, docId)
                runCatching {
                    context.contentResolver.query(children, COLS, null, null, null)?.use { c ->
                        while (c.moveToNext() && scanned < MAX_SCAN) {
                            scanned++
                            val id = c.getString(0); val name = c.getString(1) ?: continue; val mime = c.getString(2).orEmpty()
                            if (mime == DocumentsContract.Document.MIME_TYPE_DIR) { if (depth < MAX_DEPTH) queue += id to depth + 1; continue }
                            if (DocSearch.matches(name, mime, query, kind))
                                hits += DocSearch.Hit(name, mime, c.getLong(3), c.getLong(4), DocumentsContract.buildDocumentUriUsingTree(tree, id).toString())
                        }
                    }
                }
            }
        }
        if (hits.isEmpty()) return@withContext "No documents match \"$query\" in ${trees.size} shared folder${if (trees.size == 1) "" else "s"} ($scanned files looked at)."
        val zone = ZoneId.systemDefault()
        val shown = DocSearch.rank(hits, query).take(MAX_SHOWN)
        "${hits.size} document${if (hits.size == 1) "" else "s"} match" + (if (hits.size > shown.size) " (best ${shown.size} shown)" else "") + ":\n" +
            shown.joinToString("\n") { h ->
                val key = "d" + (h.uri.hashCode().toLong() and 0xffffffL).toString(36)
                LAST[key] = h.uri
                val modified = if (h.modified > 0) Instant.ofEpochMilli(h.modified).atZone(zone).format(DateTimeFormatter.ofPattern("d MMM yyyy")) else "?"
                "id $key · ${h.name} · ${DocSearch.kindOf(h.name, h.mime)} · ${humanBytes(h.size)} · $modified"
            }
    }

    private fun open(id: String): String {
        val uri = LAST[id.trim()] ?: throw ToolError("No document with id $id; run find_documents first.")
        try {
            context.startActivity(Intent(Intent.ACTION_VIEW).setData(Uri.parse(uri))
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_GRANT_READ_URI_PERMISSION))
        } catch (e: Exception) { throw ToolError("No app on the phone can open that document (${e.javaClass.simpleName}).") }
        return "Opened the document on the phone."
    }

    companion object {
        private const val MAX_SCAN = 6000
        private const val MAX_DEPTH = 6
        private const val MAX_SHOWN = 15
        private val COLS = arrayOf(DocumentsContract.Document.COLUMN_DOCUMENT_ID, DocumentsContract.Document.COLUMN_DISPLAY_NAME,
            DocumentsContract.Document.COLUMN_MIME_TYPE, DocumentsContract.Document.COLUMN_SIZE, DocumentsContract.Document.COLUMN_LAST_MODIFIED)
        /** Ids from the last searches → document uris, for open_document. */
        private val LAST = ConcurrentHashMap<String, String>()

        private fun humanBytes(b: Long): String = when {
            b >= 1L shl 30 -> "%.1f GB".format(b / (1L shl 30).toDouble())
            b >= 1L shl 20 -> "%.1f MB".format(b / (1L shl 20).toDouble())
            b >= 1L shl 10 -> "${b shr 10} KB"
            else -> "$b B"
        }
    }
}

/** The folders the owner shared (lasting read grants from the system folder picker). */
class DocFolders(context: Context) {
    private val app = context.applicationContext
    private val p = app.getSharedPreferences("namma_docs", Context.MODE_PRIVATE)

    fun list(): List<Uri> {
        val held = app.contentResolver.persistedUriPermissions.filter { it.isReadPermission }.map { it.uri.toString() }.toSet()
        return p.getStringSet("trees", emptySet()).orEmpty().filter { it in held }.map(Uri::parse)
    }

    fun add(tree: Uri) {
        app.contentResolver.takePersistableUriPermission(tree, Intent.FLAG_GRANT_READ_URI_PERMISSION)
        p.edit().putStringSet("trees", p.getStringSet("trees", emptySet()).orEmpty() + tree.toString()).apply()
    }

    fun clear() {
        p.getStringSet("trees", emptySet()).orEmpty().forEach { u ->
            runCatching { app.contentResolver.releasePersistableUriPermission(Uri.parse(u), Intent.FLAG_GRANT_READ_URI_PERMISSION) }
        }
        p.edit().remove("trees").apply()
    }

    /** A folder's name for Settings ("Download", "Documents/Bills"). */
    fun label(tree: Uri): String = runCatching { DocumentsContract.getTreeDocumentId(tree).substringAfter(':').ifBlank { "Internal storage" } }
        .getOrDefault(tree.lastPathSegment.orEmpty())
}

/** Name matching and ranking for find_documents (plain logic, unit-tested). */
object DocSearch {
    data class Hit(val name: String, val mime: String, val size: Long, val modified: Long, val uri: String)

    private val KINDS = mapOf(
        "pdf" to setOf("pdf"),
        "doc" to setOf("doc", "docx", "odt", "rtf"),
        "sheet" to setOf("xls", "xlsx", "ods", "csv"),
        "slides" to setOf("ppt", "pptx", "odp"),
        "text" to setOf("txt", "md"),
        "image" to setOf("jpg", "jpeg", "png", "webp", "heic"),
    )

    fun kindOf(name: String, mime: String = ""): String {
        val ext = name.substringAfterLast('.', "").lowercase()
        return KINDS.entries.firstOrNull { ext in it.value }?.key ?: when {
            mime.startsWith("image/") -> "image"
            mime == "application/pdf" -> "pdf"
            else -> ext.ifBlank { "file" }
        }
    }

    private fun words(s: String): List<String> = s.lowercase().split(Regex("[^\\p{L}\\p{N}]+")).filter { it.isNotBlank() }

    /** Every query word appears in the name (as a word start), and the kind fits. */
    fun matches(name: String, mime: String, query: String, kind: String = ""): Boolean {
        val k = kind.trim().lowercase()
        if (k.isNotBlank() && k != "any" && kindOf(name, mime) != k) return false
        val nameWords = words(name.substringBeforeLast('.'))
        val q = words(query)
        return q.isNotEmpty() && q.all { w -> nameWords.any { it.startsWith(w) } }
    }

    /** Whole-word matches first, then newest. */
    fun rank(hits: List<Hit>, query: String): List<Hit> {
        val q = words(query)
        return hits.sortedWith(compareByDescending<Hit> { h -> val n = words(h.name.substringBeforeLast('.')); q.count { it in n } }
            .thenByDescending { it.modified })
    }
}
