package com.pricewishlist.ui

import android.net.Uri
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.runtime.collectAsState
import androidx.compose.ui.platform.LocalContext
import androidx.navigation.NavHostController
import androidx.navigation.NavType
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.navArgument
import com.pricewishlist.work.Scheduler

const val ROUTE_WISHLIST = "wishlist"
const val ROUTE_ADD = "add?prefill={url}"
const val ROUTE_DETAIL = "detail/{id}"
const val ROUTE_SETTINGS = "settings"

fun addRoute(prefill: String? = null): String =
    if (prefill.isNullOrBlank()) "add" else "add?prefill=${Uri.encode(prefill)}"

fun detailRoute(id: Long): String = "detail/$id"

private const val NO_ITEM = -1L

/**
 * Where an incoming intent should land: a notification's item id opens the detail screen, shared
 * text opens Add prefilled with the first URL in it. Null when the intent asks for neither.
 */
fun routeFor(itemId: Long, action: String?, mimeType: String?, sharedText: String?): String? = when {
    itemId != NO_ITEM -> detailRoute(itemId)
    action == "android.intent.action.SEND" && mimeType == "text/plain" -> addRoute(sharedText?.let(::extractFirstUrl))
    else -> null
}

@Composable
fun AppNav(
    navController: NavHostController,
    viewModel: WishlistViewModel,
    onExport: (() -> Unit)? = null,
    onImport: (() -> Unit)? = null,
) {
    val context = LocalContext.current
    NavHost(navController, startDestination = ROUTE_WISHLIST) {
        composable(ROUTE_WISHLIST) {
            val rows by viewModel.items.collectAsState()
            WishlistScreen(
                rows = rows,
                messages = viewModel.messages,
                onAdd = { navController.navigate(addRoute()) },
                onOpen = { navController.navigate(detailRoute(it)) },
                onSettings = { navController.navigate(ROUTE_SETTINGS) },
                onCheckNow = { Scheduler.checkNow(context) },
                onDelete = viewModel::delete,
            )
        }
        composable(
            ROUTE_ADD,
            arguments = listOf(navArgument("url") { type = NavType.StringType; nullable = true; defaultValue = null }),
        ) { entry ->
            AddScreen(viewModel, entry.arguments?.getString("url"), onBack = { navController.popBackStack() })
        }
        composable(ROUTE_DETAIL, arguments = listOf(navArgument("id") { type = NavType.LongType })) { entry ->
            DetailScreen(viewModel, entry.arguments?.getLong("id") ?: return@composable, onBack = { navController.popBackStack() })
        }
        composable(ROUTE_SETTINGS) {
            var hours by remember { mutableIntStateOf(AppPrefs.checkHours(context)) }
            SettingsScreen(
                hours = hours,
                onHoursChange = {
                    AppPrefs.setCheckHours(context, it)
                    Scheduler.schedule(context, it)
                    hours = it
                },
                onCheckNow = { Scheduler.checkNow(context) },
                onBack = { navController.popBackStack() },
                onExport = onExport,
                onImport = onImport,
                messages = viewModel.messages,
                busy = viewModel.busy.collectAsState().value,
            )
        }
    }
}
