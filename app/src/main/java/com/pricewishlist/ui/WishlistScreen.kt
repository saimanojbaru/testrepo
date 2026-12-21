package com.pricewishlist.ui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.MoreVert
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.AssistChip
import androidx.compose.material3.Card
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FloatingActionButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import coil3.compose.AsyncImage
import com.pricewishlist.data.Item
import com.pricewishlist.notify.formatRupees
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.launch

internal fun trendArrow(trend: Trend): String? = when (trend) {
    Trend.UP -> "↑"
    Trend.DOWN -> "↓"
    Trend.FLAT -> "→"
    Trend.UNKNOWN -> null
}

internal fun trendDescription(trend: Trend): String = when (trend) {
    Trend.UP -> "Price went up"
    Trend.DOWN -> "Price went down"
    Trend.FLAT -> "Price unchanged"
    Trend.UNKNOWN -> ""
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun WishlistScreen(
    rows: List<ItemRow>?,
    messages: Flow<String>,
    onAdd: () -> Unit,
    onOpen: (Long) -> Unit,
    onSettings: () -> Unit,
    onCheckNow: () -> Unit,
    onDelete: (Item) -> Unit,
) {
    val snackbar = remember { SnackbarHostState() }
    val scope = rememberCoroutineScope()
    var menuOpen by remember { mutableStateOf(false) }
    var pendingDelete by remember { mutableStateOf<Item?>(null) }

    LaunchedEffect(messages) { messages.collect { snackbar.showSnackbar(it) } }

    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text("Price Wishlist") },
                actions = {
                    IconButton(onClick = onSettings, modifier = Modifier.size(48.dp)) {
                        Icon(Icons.Filled.Settings, contentDescription = "Settings")
                    }
                    Box {
                        IconButton(onClick = { menuOpen = true }, modifier = Modifier.size(48.dp)) {
                            Icon(Icons.Filled.MoreVert, contentDescription = "More options")
                        }
                        DropdownMenu(expanded = menuOpen, onDismissRequest = { menuOpen = false }) {
                            DropdownMenuItem(
                                text = { Text("Check now") },
                                onClick = {
                                    menuOpen = false
                                    onCheckNow()
                                    scope.launch { snackbar.showSnackbar("Checking prices in the background") }
                                },
                            )
                        }
                    }
                },
            )
        },
        floatingActionButton = {
            FloatingActionButton(onClick = onAdd) { Icon(Icons.Filled.Add, contentDescription = "Add item") }
        },
        snackbarHost = { SnackbarHost(snackbar) },
    ) { padding ->
        if (rows == null) {
            Box(Modifier.fillMaxSize().padding(padding), contentAlignment = Alignment.Center) { CircularProgressIndicator() }
        } else if (rows.isEmpty()) {
            Box(Modifier.fillMaxSize().padding(padding), contentAlignment = Alignment.Center) {
                Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text("Add your first item", style = MaterialTheme.typography.titleMedium)
                    Text("Tap + or share a product link to this app.", style = MaterialTheme.typography.bodyMedium)
                }
            }
        } else {
            LazyColumn(
                Modifier.fillMaxSize().padding(padding),
                contentPadding = PaddingValues(12.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                items(rows, key = { it.item.id }) { row ->
                    ItemCard(row, onClick = { onOpen(row.item.id) }, onDelete = { pendingDelete = row.item })
                }
            }
        }
    }

    pendingDelete?.let { item ->
        AlertDialog(
            onDismissRequest = { pendingDelete = null },
            title = { Text("Remove item?") },
            text = { Text(item.title) },
            confirmButton = { TextButton(onClick = { onDelete(item); pendingDelete = null }) { Text("Remove") } },
            dismissButton = { TextButton(onClick = { pendingDelete = null }) { Text("Cancel") } },
        )
    }
}

@Composable
private fun ItemCard(row: ItemRow, onClick: () -> Unit, onDelete: () -> Unit) {
    Card(Modifier.fillMaxWidth().clickable(onClick = onClick)) {
        Row(Modifier.padding(12.dp), horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = Alignment.CenterVertically) {
            AsyncImage(
                model = row.item.imageUrl,
                contentDescription = null,
                contentScale = ContentScale.Crop,
                modifier = Modifier.size(72.dp).clip(RoundedCornerShape(8.dp)),
            )
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text(row.item.title, style = MaterialTheme.typography.titleSmall, maxLines = 2)
                AssistChip(onClick = onClick, label = { Text(row.item.site.replaceFirstChar { it.uppercase() }) })
                PriceLines(row)
            }
            IconButton(onClick = onDelete, modifier = Modifier.size(48.dp)) {
                Icon(Icons.Filled.Delete, contentDescription = "Remove ${row.item.title}")
            }
        }
    }
}

@Composable
private fun PriceLines(row: ItemRow) {
    Row(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
        Text(row.current?.let(::formatRupees) ?: "—", style = MaterialTheme.typography.titleMedium)
        trendArrow(row.trend)?.let {
            Text(it, style = MaterialTheme.typography.titleMedium, modifier = Modifier.semantics { contentDescription = trendDescription(row.trend) })
        }
    }
    row.lowest?.let { Text("Lowest ${formatRupees(it)}", style = MaterialTheme.typography.bodySmall) }
    if (row.priceUnavailable) Text("price unavailable", style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.error)
    if (row.item.needsVerification) Text("needs checking", style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.tertiary)
}
