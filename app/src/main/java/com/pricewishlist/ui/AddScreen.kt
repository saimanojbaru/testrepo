package com.pricewishlist.ui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import coil3.compose.AsyncImage
import com.pricewishlist.data.AddResult
import com.pricewishlist.notify.formatRupees
import com.pricewishlist.sites.SearchResult
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch

fun addResultMessage(result: AddResult): String = when (result) {
    is AddResult.Added -> "Added"
    AddResult.Duplicate -> "Already in your wishlist"
    AddResult.UnsupportedSite -> "That site isn't supported yet"
    is AddResult.Failed -> "Couldn't add: ${result.message}"
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun AddScreen(viewModel: WishlistViewModel, prefillUrl: String?, onBack: () -> Unit) {
    val snackbar = remember { SnackbarHostState() }
    val scope = rememberCoroutineScope()
    var query by rememberSaveable { mutableStateOf("") }
    var link by rememberSaveable { mutableStateOf(prefillUrl.orEmpty()) }
    var state by remember { mutableStateOf(SearchState(emptyList(), loading = false)) }
    var searchJob by remember { mutableStateOf<Job?>(null) }
    var adding by remember { mutableStateOf(false) }

    fun report(result: AddResult) {
        if (result is AddResult.Added) {
            // The wishlist shows this once we pop; our own snackbar would vanish with the screen.
            viewModel.postMessage(addResultMessage(result))
            onBack()
        } else {
            scope.launch { snackbar.showSnackbar(addResultMessage(result)) }
        }
    }

    fun runSearch() {
        searchJob?.cancel()
        searchJob = scope.launch { viewModel.search(query).collect { state = it } }
    }

    fun addLink() {
        if (adding) return
        adding = true
        scope.launch {
            try {
                report(viewModel.addFromUrl(link))
            } finally {
                adding = false
            }
        }
    }

    LaunchedEffect(prefillUrl) { if (!prefillUrl.isNullOrBlank()) link = prefillUrl }

    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text("Add item") },
                navigationIcon = {
                    IconButton(onClick = onBack, modifier = Modifier.size(48.dp)) {
                        Icon(Icons.AutoMirrored.Filled.ArrowBack, contentDescription = "Back")
                    }
                },
            )
        },
        snackbarHost = { SnackbarHost(snackbar) },
    ) { padding ->
        LazyColumn(
            Modifier.fillMaxSize().padding(padding).imePadding(),
            contentPadding = PaddingValues(16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            item {
                Text("Paste a product link", style = MaterialTheme.typography.titleSmall)
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                    OutlinedTextField(
                        value = link,
                        onValueChange = { link = it },
                        label = { Text("Product link") },
                        singleLine = true,
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri, imeAction = ImeAction.Done),
                        keyboardActions = KeyboardActions(onDone = { addLink() }),
                        modifier = Modifier.weight(1f),
                    )
                    Button(onClick = ::addLink, enabled = link.isNotBlank() && !adding) { Text("Add") }
                }
            }
            item {
                Text("Or search every site", style = MaterialTheme.typography.titleSmall)
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                    OutlinedTextField(
                        value = query,
                        onValueChange = { query = it },
                        label = { Text("Search products") },
                        singleLine = true,
                        keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
                        keyboardActions = KeyboardActions(onSearch = { runSearch() }),
                        modifier = Modifier.weight(1f),
                    )
                    Button(onClick = ::runSearch, enabled = query.isNotBlank()) { Text("Search") }
                }
            }
            if (state.loading) {
                item { Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                    CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp)
                    Text("Searching…")
                } }
            }
            for (site in state.results) {
                item(key = "header-${site.site}") { Text(site.displayName, style = MaterialTheme.typography.titleMedium) }
                if (site.error != null) {
                    item(key = "error-${site.site}") {
                        Text("${site.displayName} failed: ${site.error}", color = MaterialTheme.colorScheme.error)
                    }
                } else if (site.results.isEmpty()) {
                    item(key = "empty-${site.site}") { Text("No results", style = MaterialTheme.typography.bodySmall) }
                }
                items(site.results, key = { "${site.site}-${it.url}" }) { result ->
                    ResultRow(result) {
                        scope.launch { report(viewModel.addFromSearch(result, site.site)) }
                    }
                }
            }
        }
    }
}

@Composable
private fun ResultRow(result: SearchResult, onClick: () -> Unit) {
    Row(
        Modifier.fillMaxWidth().clickable(onClick = onClick).padding(vertical = 4.dp),
        horizontalArrangement = Arrangement.spacedBy(12.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        AsyncImage(
            model = result.imageUrl,
            contentDescription = null,
            contentScale = ContentScale.Crop,
            modifier = Modifier.size(56.dp).clip(MaterialTheme.shapes.small),
        )
        Column(Modifier.weight(1f)) {
            Text(result.title, maxLines = 2, style = MaterialTheme.typography.bodyMedium)
            result.price?.let { Text(formatRupees(it), style = MaterialTheme.typography.titleSmall) }
        }
    }
}
