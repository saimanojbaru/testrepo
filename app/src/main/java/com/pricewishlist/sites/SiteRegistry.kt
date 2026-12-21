package com.pricewishlist.sites

/** Holds the enabled site plugins. Adding a site = one new plugin class + one line in [default]. */
class SiteRegistry(val plugins: List<SitePlugin>) {
    fun forUrl(url: String): SitePlugin? = plugins.firstOrNull { it.matches(url) }

    companion object {
        fun default(fetcher: Fetcher): SiteRegistry = SiteRegistry(listOf(
            AmazonPlugin(fetcher),
            FlipkartPlugin(fetcher),
            MyntraPlugin(fetcher),
        ))
    }
}
