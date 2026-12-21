package com.pricewishlist.ui

import android.content.ActivityNotFoundException
import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material3.Button
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import com.pricewishlist.notify.formatRupees

/** Target text -> positive price, or null when it is not a number above zero. */
fun parseTarget(text: String): Double? =
    text.trim().replace(",", "").toDoubleOrNull()?.takeIf { it > 0 && it.isFinite() }

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun DetailScreen(viewModel: WishlistViewModel, itemId: Long, onBack: () -> Unit) {
    val context = LocalContext.current
    val item by remember(itemId) { viewModel.item(itemId) }.collectAsState(initial = null)
    val history by remember(itemId) { viewModel.history(itemId) }.collectAsState(initial = emptyList())
    val row = item?.let { buildRow(it, history) }
    var targetText by remember { mutableStateOf("") }
    var targetError by remember { mutableStateOf<String?>(null) }

    LaunchedEffect(item?.targetPrice) {
        targetText = item?.targetPrice?.let { if (it % 1.0 == 0.0) it.toLong().toString() else it.toString() }.orEmpty()
    }

    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text(item?.title ?: "Item", maxLines = 1) },
                navigationIcon = {
                    IconButton(onClick = onBack, modifier = Modifier.size(48.dp)) {
                        Icon(Icons.AutoMirrored.Filled.ArrowBack, contentDescription = "Back")
                    }
                },
            )
        },
    ) { padding ->
        if (row == null) return@Scaffold
        Column(
            Modifier.fillMaxSize().padding(padding).padding(16.dp).verticalScroll(rememberScrollState()),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Text(row.item.title, style = MaterialTheme.typography.titleMedium)
            Text("Current: ${row.current?.let(::formatRupees) ?: "—"}", style = MaterialTheme.typography.headlineSmall)
            Text("Lowest: ${row.lowest?.let(::formatRupees) ?: "—"}")
            history.lastOrNull()?.let { Text("Last checked: ${formatTimestamp(it.timestamp)}", style = MaterialTheme.typography.bodySmall) }
            if (row.priceUnavailable) {
                Text(
                    "Latest check failed: ${history.last().error ?: "price unavailable"}",
                    color = MaterialTheme.colorScheme.error,
                )
            }
            if (row.item.needsVerification) Text("Needs checking: a big price drop is being verified.", color = MaterialTheme.colorScheme.tertiary)
            PriceChart(history)

            OutlinedTextField(
                value = targetText,
                onValueChange = { targetText = it; targetError = null },
                label = { Text("Target price (₹)") },
                isError = targetError != null,
                supportingText = targetError?.let { { Text(it) } },
                singleLine = true,
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
                modifier = Modifier.fillMaxWidth(),
            )
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Button(onClick = {
                    val target = parseTarget(targetText)
                    if (target == null) targetError = "Enter a number above 0" else viewModel.setTarget(itemId, target)
                }) { Text("Save") }
                OutlinedButton(onClick = { viewModel.setTarget(itemId, null); targetText = ""; targetError = null }) { Text("Clear") }
            }
            OutlinedButton(onClick = { openUrl(context, row.item.url) }, modifier = Modifier.fillMaxWidth()) {
                Text("Open in browser")
            }
        }
    }
}

private fun openUrl(context: android.content.Context, url: String) {
    val intent = Intent(Intent.ACTION_VIEW, Uri.parse(url)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
    try {
        context.startActivity(intent)
    } catch (_: ActivityNotFoundException) {
        // No browser installed; nothing sensible to do.
    }
}
