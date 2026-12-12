package com.obscan.app

import android.annotation.SuppressLint
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.net.Uri
import android.os.Bundle
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.activity.ComponentActivity

/**
 * Shows the broker's own login page and hands back the redirect address (which carries the
 * one-time code) as soon as the broker sends the browser to it. The code is exchanged for a
 * token by the engine, never by this screen.
 */
class LoginActivity : ComponentActivity() {
    companion object {
        const val EXTRA_BROKER = "broker"
        const val EXTRA_URL = "url"
        const val EXTRA_REDIRECT = "redirect"
        private val LOGIN_HOSTS = setOf("kite.zerodha.com", "api.upstox.com", "login.upstox.com")

        fun intent(context: Context, broker: String, url: String): Intent =
            Intent(context, LoginActivity::class.java).putExtra(EXTRA_BROKER, broker).putExtra(EXTRA_URL, url)
    }

    private lateinit var broker: String
    private var upstoxRedirect: String? = null
    private var done = false

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        broker = intent.getStringExtra(EXTRA_BROKER).orEmpty()
        val url = Uri.parse(intent.getStringExtra(EXTRA_URL).orEmpty())
        if (url.scheme != "https" || url.host !in LOGIN_HOSTS) {
            finish() // only ever open a real broker login page
            return
        }
        upstoxRedirect = url.getQueryParameter("redirect_uri")
        title = "Log in · $broker"
        val web = WebView(this)
        web.settings.javaScriptEnabled = true // broker login pages need it
        web.settings.domStorageEnabled = true
        web.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean =
                capture(request.url)

            override fun onPageStarted(view: WebView, url: String, favicon: Bitmap?) {
                if (capture(Uri.parse(url))) view.stopLoading()
            }
        }
        setContentView(web)
        web.loadUrl(url.toString())
    }

    private fun isRedirect(uri: Uri): Boolean {
        if (!uri.isHierarchical) return false
        return when (broker) {
            "kite" -> uri.getQueryParameter("request_token") != null && uri.host?.endsWith("zerodha.com") != true
            else -> {
                val target = upstoxRedirect
                target != null && uri.toString().startsWith(target) && uri.getQueryParameter("code") != null
            }
        }
    }

    private fun capture(uri: Uri): Boolean {
        if (!isRedirect(uri)) return false
        if (!done) {
            done = true
            setResult(RESULT_OK, Intent().putExtra(EXTRA_BROKER, broker).putExtra(EXTRA_REDIRECT, uri.toString()))
            finish()
        }
        return true
    }
}
