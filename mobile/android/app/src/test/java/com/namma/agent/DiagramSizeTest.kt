package com.namma.agent

import androidx.test.core.app.ApplicationProvider
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import com.namma.agent.ui.components.DiagramHeights
import com.namma.agent.ui.components.estimateDiagramHeight
import com.namma.agent.ui.components.flowRanks
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith

/** Diagram boxes get their height before drawing, so the chat never jumps while mermaid loads. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = android.app.Application::class)
class DiagramSizeTest {
    // The diagram from the owner's video (2026-11-29): four left-to-right chains of three.
    private val risks = """
        flowchart LR
          A[Write or change files] --> B[Wrong change] --> C[Tests, backups, review]
          D[Send messages or buy things] --> E[Cost or reputation damage] --> F[Approval gates & limits]
          G[Use private data] --> H[Privacy exposure] --> I[Least-privilege access]
          J[Run shell commands] --> K[Broken system] --> L[Sandbox (no network)]
    """.trimIndent()

    @Test fun flowchartRanksAndBreadth() {
        assertEquals(3 to 4, flowRanks(risks.lines().drop(1)))
        assertEquals(4 to 1, flowRanks(listOf("A --> B", "B -->|yes| C", "C -.-> D")))
        assertEquals(3 to 2, flowRanks(listOf("A & B --> C", "C --> D")))
        // A cycle stays finite.
        assertTrue(flowRanks(listOf("A --> B", "B --> A")).first <= 2)
        // Arrows inside labels aren't edges.
        assertEquals(2 to 1, flowRanks(listOf("A[go --> here] --> B")))
    }

    @Test fun estimatesScaleWithTheDiagramAndStayBounded() {
        val tall = estimateDiagramHeight("graph TD\nA-->B\nB-->C\nC-->D\nD-->E\nE-->F", 330)
        val short = estimateDiagramHeight("graph TD\nA-->B", 330)
        assertTrue("$tall > $short", tall > short)
        val lr = estimateDiagramHeight(risks, 600)
        assertTrue("LR risks diagram on a wide box ~200dp, got $lr", lr in 120..300)
        // On a phone-width box an LR chart is drawn top to bottom, so it gets a TD chart's height.
        val five = "flowchart LR\nG-->P\nP-->R\nR-->A\nA-->L"
        assertEquals(estimateDiagramHeight(five.replace("LR", "TD"), 330), estimateDiagramHeight(five, 330))
        assertTrue(estimateDiagramHeight(five, 330) > estimateDiagramHeight(five, 600))
        assertEquals(160, estimateDiagramHeight("", 330))
        val huge = estimateDiagramHeight("graph TD\n" + (1..60).joinToString("\n") { "N$it --> N${it + 1}" }, 330)
        assertEquals(560, huge)
        assertTrue(estimateDiagramHeight("sequenceDiagram\nparticipant A\nparticipant B\nA->>B: hi\nB-->>A: ok", 330) >= 120)
    }

    @Test fun theBoxKeepsOneHeightAllRunAndUsesTheSavedOneNextTime() {
        val ctx = ApplicationProvider.getApplicationContext<android.content.Context>()
        val code = "graph TD\nX1-->X2\nX2-->X3"
        val first = DiagramHeights.boxHeight(ctx, code, 330, 1f)
        assertEquals(estimateDiagramHeight(code, 330, 1f), first)
        DiagramHeights.save(ctx, code, 330, 1f, 412)          // what it really needed
        assertEquals(first, DiagramHeights.boxHeight(ctx, code, 330, 1f))   // unchanged while the app runs
        val prefs = ctx.getSharedPreferences("diagram_heights", android.content.Context.MODE_PRIVATE)
        assertEquals(412, prefs.getInt(DiagramHeights.key(code, 330, 1f), 0))   // the next run starts exact
    }
}
