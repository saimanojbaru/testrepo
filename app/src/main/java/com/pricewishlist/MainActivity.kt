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
import androidx.navigation.compose.rememberNavController
import com.pricewishlist.notify.EXTRA_ITEM_ID
import com.pricewishlist.ui.AppNav
import com.pricewishlist.ui.AppPrefs
import com.pricewishlist.ui.PriceWishlistTheme
import com.pricewishlist.ui.WishlistViewModel
import com.pricewishlist.ui.addRoute
import com.pricewishlist.ui.detailRoute
import com.pricewishlist.ui.extractFirstUrl
import com.pricewishlist.work.Scheduler

private const val NO_ITEM = -1L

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

    private val notificationPermission =
        registerForActivityResult(ActivityResultContracts.RequestPermission()) { /* alerts simply stay silent if denied */ }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Scheduler.schedule(this, AppPrefs.checkHours(this))
        if (savedInstanceState == null) requestNotificationPermission()
        setContent {
            PriceWishlistTheme {
                val navController = rememberNavController()
                AppNav(navController, viewModel)
                androidx.compose.runtime.LaunchedEffect(intent) { route(intent)?.let { navController.navigate(it) } }
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
    }

    /** Where an incoming intent should land: a shared link opens Add prefilled, a notification opens the item. */
    private fun route(intent: Intent?): String? {
        intent ?: return null
        val itemId = intent.getLongExtra(EXTRA_ITEM_ID, NO_ITEM)
        if (itemId != NO_ITEM) {
            intent.removeExtra(EXTRA_ITEM_ID)
            return detailRoute(itemId)
        }
        if (intent.action == Intent.ACTION_SEND && intent.type == "text/plain") {
            val url = intent.getStringExtra(Intent.EXTRA_TEXT)?.let(::extractFirstUrl)
            intent.action = null
            return addRoute(url)
        }
        return null
    }

    private fun requestNotificationPermission() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) return
        val granted = checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED
        if (!granted) notificationPermission.launch(Manifest.permission.POST_NOTIFICATIONS)
    }
}
