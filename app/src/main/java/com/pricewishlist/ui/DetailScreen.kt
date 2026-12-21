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
import androidx.compose.foundation.layout.Box
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.ui.Alignment
import com.pricewishlist.data.Item
import kotlinx.coroutines.launch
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
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import com.pricewishlist.notify.formatRupees

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun DetailScreen(viewModel: WishlistViewModel, itemId: Long, onBack: () -> Unit) {
    val context = LocalContext.current
    var loaded by remember(itemId) { mutableStateOf(false) }
    var item by remember(itemId) { mutableStateOf<Item?>(null) }
    LaunchedEffect(itemId) { viewModel.item(itemId).collect { item = it; loaded = true } }
    val snackbar = remember { SnackbarHostState() }
    val scope = rememberCoroutineScope()
    val history by remember(itemId) { viewModel.history(itemId) }.collectAsState(initial = emptyList())
    val row = item?.let { buildRow(it, history) }
    var targetText by rememberSaveable(itemId) { mutableStateOf("") }
    var targetError by remember { mutableStateOf<String?>(null) }

    // Fill the field from the stored target once per item; later edits (and rotation) keep what was typed.
    var filled by rememberSaveable(itemId) { mutableStateOf(false) }
    LaunchedEffect(item?.targetPrice, loaded) {
        if (loaded && !filled) {
            targetText = item?.targetPrice?.let { if (it % 1.0 == 0.0) it.toLong().toString() else it.toString() }.orEmpty()
            filled = true
        }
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
        snackbarHost = { SnackbarHost(snackbar) },
    ) { padding ->
        if (!loaded) {
            Box(Modifier.fillMaxSize().padding(padding), contentAlignment = Alignment.Center) { CircularProgressIndicator() }
            return@Scaffold
        }
        if (row == null) {
            Column(
                Modifier.fillMaxSize().padding(padding).padding(16.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.Center,
            ) {
                Text("This item is no longer in your wishlist", style = MaterialTheme.typography.titleMedium)
                Button(onClick = onBack, modifier = Modifier.padding(top = 16.dp)) { Text("Go to wishlist") }
            }
            return@Scaffold
        }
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
                    if (target == null) targetError = "Enter a valid price" else viewModel.setTarget(itemId, target)
                }) { Text("Save") }
                OutlinedButton(onClick = { viewModel.setTarget(itemId, null); targetText = ""; targetError = null }) { Text("Clear") }
            }
            OutlinedButton(
                onClick = {
                    if (!openUrl(context, row.item.url)) scope.launch { snackbar.showSnackbar("Can't open this link") }
                },
                modifier = Modifier.fillMaxWidth(),
            ) {
                Text("Open in browser")
            }
        }
    }
}

/** Launches [url] in a browser/app if it is a web link; false when it is not http(s) or nothing can open it. */
private fun openUrl(context: android.content.Context, url: String): Boolean {
    val safe = safeBrowseUrl(url) ?: return false
    val intent = Intent(Intent.ACTION_VIEW, Uri.parse(safe)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
    return try {
        context.startActivity(intent)
        true
    } catch (_: ActivityNotFoundException) {
        false
    }
}
