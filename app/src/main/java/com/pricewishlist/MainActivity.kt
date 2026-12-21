package com.pricewishlist

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.viewModels
import androidx.lifecycle.ViewModel
import androidx.lifecycle.ViewModelProvider
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.navigation.NavHostController
import androidx.navigation.compose.rememberNavController
import com.pricewishlist.notify.EXTRA_ITEM_ID
import androidx.lifecycle.lifecycleScope
import com.pricewishlist.ui.AppNav
import com.pricewishlist.ui.BackupActions
import kotlinx.coroutines.launch
import com.pricewishlist.ui.AppPrefs
import com.pricewishlist.ui.PriceWishlistTheme
import com.pricewishlist.ui.WishlistViewModel
import com.pricewishlist.ui.routeFor
import com.pricewishlist.work.Scheduler

private const val NO_ITEM = -1L
private const val BACKUP_FILE_NAME = "price-wishlist-backup.json"
private val BACKUP_MIME_TYPES = arrayOf("application/json", "text/*", "application/octet-stream")

class MainActivity : ComponentActivity() {
    private val viewModel: WishlistViewModel by viewModels {
        object : ViewModelProvider.Factory {
            @Suppress("UNCHECKED_CAST")
            override fun <T : ViewModel> create(modelClass: Class<T>): T {
                val repository = AppContainer.get(applicationContext).repository
                return WishlistViewModel(repository, repository.registry) as T
            }
        }
    }

    internal var navController: NavHostController? = null

    /** Target waiting to be navigated to; set by onCreate/onNewIntent, consumed once by the composition. */
    private var pendingRoute by mutableStateOf<String?>(null)

    private val notificationPermission =
        registerForActivityResult(ActivityResultContracts.RequestPermission()) { /* alerts simply stay silent if denied */ }

    private val backup by lazy {
        BackupActions(AppContainer.get(applicationContext).repository, contentResolver)
    }

    private val exportLauncher =
        registerForActivityResult(ActivityResultContracts.CreateDocument("application/json")) { uri ->
            if (uri != null) lifecycleScope.launch { viewModel.postMessage(backup.export(uri)) }
        }

    private val importLauncher =
        registerForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
            if (uri != null) lifecycleScope.launch { viewModel.postMessage(backup.import(uri)) }
        }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Scheduler.schedule(this, AppPrefs.checkHours(this))
        if (savedInstanceState == null) {
            // Only a fresh launch: after process death/rotation the old intent must not be replayed.
            pendingRoute = routeFor(intent)
            requestNotificationPermission()
        }
        setContent {
            PriceWishlistTheme {
                val navController = rememberNavController()
                this@MainActivity.navController = navController
                AppNav(
                    navController,
                    viewModel,
                    onExport = { exportLauncher.launch(BACKUP_FILE_NAME) },
                    onImport = { importLauncher.launch(BACKUP_MIME_TYPES) },
                )
                LaunchedEffect(pendingRoute) {
                    pendingRoute?.let {
                        navController.navigate(it) { launchSingleTop = true }
                        pendingRoute = null
                    }
                }
            }
        }
    }

    internal fun onNewIntentForTest(intent: Intent) = onNewIntent(intent)

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        routeFor(intent)?.let { pendingRoute = it }
    }

    private fun routeFor(intent: Intent): String? = routeFor(
        itemId = intent.getLongExtra(EXTRA_ITEM_ID, NO_ITEM),
        action = intent.action,
        mimeType = intent.type,
        sharedText = intent.getStringExtra(Intent.EXTRA_TEXT),
    )

    private fun requestNotificationPermission() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) return
        val granted = checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED
        if (!granted) notificationPermission.launch(Manifest.permission.POST_NOTIFICATIONS)
    }
}
