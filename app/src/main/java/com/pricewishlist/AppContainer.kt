package com.pricewishlist

import android.content.Context
import com.pricewishlist.data.AppDatabase
import com.pricewishlist.data.WishlistRepository
import com.pricewishlist.notify.AndroidNotifier
import com.pricewishlist.notify.Notifier
import com.pricewishlist.sites.OkHttpFetcher
import com.pricewishlist.sites.SiteRegistry

class AppDependencies(val repository: WishlistRepository, val notifier: Notifier)

/** Lazy singleton wiring. Tests set [testOverride] to inject fakes. */
object AppContainer {
    @Volatile var testOverride: AppDependencies? = null
    @Volatile private var instance: AppDependencies? = null

    fun get(context: Context): AppDependencies = testOverride ?: instance ?: synchronized(this) {
        instance ?: build(context.applicationContext).also { instance = it }
    }

    private fun build(context: Context): AppDependencies {
        val notifier = AndroidNotifier(context)
        val registry = SiteRegistry.default(OkHttpFetcher())
        return AppDependencies(WishlistRepository(AppDatabase.get(context), registry, notifier), notifier)
    }
}
