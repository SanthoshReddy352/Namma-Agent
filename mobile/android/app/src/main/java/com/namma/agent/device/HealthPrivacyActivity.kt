package com.namma.agent.device

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.namma.agent.NammaApplication
import com.namma.agent.ui.theme.NammaTheme

/**
 * Phase 21.1: what Health Connect shows when the owner asks why this app wants steps
 * and sleep. Health Connect won't offer its permission screen without it.
 */
class HealthPrivacyActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val name = runCatching { (application as NammaApplication).state.assistantName }.getOrNull() ?: "This app"
        setContent {
            NammaTheme {
                Surface(Modifier.fillMaxSize()) {
                    Column(Modifier.safeDrawingPadding().padding(24.dp).verticalScroll(rememberScrollState())) {
                        Text("$name and your health data", style = MaterialTheme.typography.headlineSmall)
                        Spacer(Modifier.height(16.dp))
                        Text(
                            "$name reads your steps and sleep from Health Connect only when you ask " +
                                "(\"how did I sleep?\", \"how many steps this week?\"). It never writes to Health Connect.\n\n" +
                                "What it reads goes to the AI model you chose in the app, like anything else you ask about, " +
                                "so it can answer. It isn't stored by the app, sold or used for ads.\n\n" +
                                "You can take the access back any time in Health Connect, or in the app: Settings → This phone.",
                            style = MaterialTheme.typography.bodyLarge,
                        )
                        Spacer(Modifier.height(24.dp))
                        TextButton(onClick = { finish() }) { Text("Close") }
                    }
                }
            }
        }
    }
}
