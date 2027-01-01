package com.obscan.app

import android.Manifest
import android.annotation.SuppressLint
import android.app.AlertDialog
import android.content.ClipData
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.provider.Settings
import android.util.Log
import android.webkit.JavascriptInterface
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.widget.FrameLayout
import androidx.activity.ComponentActivity
import androidx.activity.OnBackPressedCallback
import androidx.activity.result.contract.ActivityResultContracts
import androidx.core.content.ContextCompat
import androidx.core.content.FileProvider
import androidx.core.content.edit
import androidx.core.net.toUri
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.webkit.WebViewAssetLoader
import androidx.webkit.WebViewClientCompat
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.concurrent.Executors

/**
 * Hosts the scanner's web UI (bundled assets, never remote pages) and bridges it to the
 * Python engine. The engine itself lives in [EngineService] so it keeps running when this
 * screen is closed.
 */
class MainActivity : ComponentActivity() {
    companion object {
        /** A notification's way to open Settings at one section: [OPEN_LOGIN] or [OPEN_AUTO_RUN]. */
        const val EXTRA_OPEN = "open"
        const val OPEN_LOGIN = "feedSet"  // the data feed and, under it, the broker logins
        const val OPEN_AUTO_RUN = "autoRun"
        private const val TAG = "obscan"
        private const val ASSET_HOST = "appassets.androidplatform.net"
        private const val PREFS = "ui"
        private const val ASKED_BATTERY = "asked_battery"
        private const val EXPORT_DIR = "exports"
        private const val CSV = "text/csv"
        private const val CHAIN_DIR = "chain"  // the engine's option-chain recorder, beside settings.json
        private const val NEWS_EXPORT_DIR = "news/export"  // the engine's export of saved news (the Events tab)
        private const val MAX_EXPORT_CHARS = 8_000_000  // a year of trades is well under 1 MB
        private val EXPORT_NAME = Regex("^[A-Za-z0-9._-]{1,80}\\.csv$")
    }

    private lateinit var web: WebView
    private val main = Handler(Looper.getMainLooper())
    private val pool = Executors.newFixedThreadPool(2)
    private var pageReady = false
    private var openOnReady: String? = null  // a Settings section a notification asked for, once the UI has loaded

    private val notificationPermission =
        registerForActivityResult(ActivityResultContracts.RequestPermission()) { askBatteryExemption() }

    private val login = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { result ->
        val data = result.data
        if (result.resultCode == RESULT_OK && data != null) {
            val broker = data.getStringExtra(LoginActivity.EXTRA_BROKER).orEmpty()
            val redirect = data.getStringExtra(LoginActivity.EXTRA_REDIRECT).orEmpty()
            js("window.__obscanLoginRedirect(${JSONObject.quote(broker)}, ${JSONObject.quote(redirect)})")
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        openOnReady = intent?.getStringExtra(EXTRA_OPEN)
        setContentView(buildWebView())
        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                // The page closes its open sheet or returns to the market first; only when it
                // has nothing left to close does Back leave (the engine keeps scanning).
                if (!::web.isInitialized) {
                    moveTaskToBack(true)
                    return
                }
                web.evaluateJavascript("Boolean(window.__obscanBack && window.__obscanBack())") { handled ->
                    if (handled != "true") moveTaskToBack(true)
                }
            }
        })
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            notificationPermission.launch(Manifest.permission.POST_NOTIFICATIONS)
        } else {
            askBatteryExemption()
        }
    }

    @SuppressLint("SetJavaScriptEnabled")
    private fun buildWebView(): FrameLayout {
        val loader = WebViewAssetLoader.Builder()
            .setDomain(ASSET_HOST)
            .addPathHandler("/static/") { path ->
                runCatching {
                    val type = when {
                        path.endsWith(".js") -> "text/javascript"
                        path.endsWith(".css") -> "text/css"
                        path.endsWith(".html") -> "text/html"
                        else -> "application/octet-stream"
                    }
                    WebResourceResponse(type, "utf-8", assets.open("web/$path"))
                }.getOrNull()
            }
            .build()
        web = WebView(this).apply {
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = true
            settings.allowFileAccess = false
            settings.allowContentAccess = false
            setBackgroundColor(0xFF0E1116.toInt())
            webViewClient = object : WebViewClientCompat() {
                override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse? =
                    loader.shouldInterceptRequest(request.url)

                override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
                    if (request.url.host == ASSET_HOST) return false
                    // Anything else opens in the browser; this WebView only ever shows our own UI.
                    runCatching { startActivity(Intent(Intent.ACTION_VIEW, request.url)) }
                    return true
                }
            }
            addJavascriptInterface(Bridge(), "ObscanBridge")
            addJavascriptInterface(UpdateBridge(), "ObscanUpdater")
            addJavascriptInterface(AutoBridge(), "ObscanAuto")
            loadUrl("https://$ASSET_HOST/static/index.html")
        }
        val frame = FrameLayout(this)
        frame.addView(web)
        ViewCompat.setOnApplyWindowInsetsListener(frame) { view, insets ->
            val bars = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.ime())
            view.setPadding(bars.left, bars.top, bars.right, bars.bottom)
            WindowInsetsCompat.CONSUMED
        }
        return frame
    }

    /** Methods the page calls as window.ObscanBridge.* (run on a WebView binder thread). */
    inner class Bridge {
        @JavascriptInterface
        fun request(id: Int, method: String, path: String, body: String) {
            pool.execute {
                val reply = try {
                    Engine.request(method, path, body.ifEmpty { null })
                } catch (e: Exception) {
                    Log.e(TAG, "bridge request failed", e)
                    JSONObject().put("status", 500)
                        .put("body", JSONObject().put("detail", e.message ?: "engine error")).toString()
                }
                main.post { js("window.__obscanReply($id, ${JSONObject.quote(reply)})") }
            }
        }

        @JavascriptInterface
        fun ready() {
            main.post {
                pageReady = true
                attachPushes(true)
                openRequested()
            }
        }

        @JavascriptInterface
        fun openLogin(broker: String, url: String) {
            main.post { login.launch(LoginActivity.intent(this@MainActivity, broker, url)) }
        }

        /** A research export (CSV) to the share sheet: Drive, mail, Files. Written to the cache, shared read-only. */
        @JavascriptInterface
        fun share(name: String, text: String) {
            if (!EXPORT_NAME.matches(name) || text.length > MAX_EXPORT_CHARS) {
                Log.w(TAG, "export refused: bad name or ${text.length} characters")
                return
            }
            pool.execute {
                val uri = try {
                    val file = File(exportDir(listOf(name)), name).apply { writeText(text) }
                    FileProvider.getUriForFile(this@MainActivity, "$packageName.exports", file)
                } catch (e: Exception) {
                    Log.e(TAG, "export failed", e)
                    return@execute
                }
                main.post { sendFiles(listOf(uri), CSV, name, name) }
            }
        }

        /**
         * A day of the NIFTY option-chain recorder to the share sheet. Too big to pass as text, so the file is read
         * here: copied to the cache, whole lines only, while the engine keeps appending to today's.
         */
        @JavascriptInterface
        fun shareChain(name: String) {
            shareEngineFiles(CHAIN_DIR, if (Exports.CHAIN_NAME.matches(name)) listOf(name) else emptyList())
        }

        /**
         * The Events tab's Share: the last 7 days of saved news and, when those days hold a price check, their price
         * record: CSVs the engine has just written, one name a line, read here and sent in one share.
         */
        @JavascriptInterface
        fun shareNews(names: String) {
            shareEngineFiles(NEWS_EXPORT_DIR, Exports.newsNames(names))
        }

        /**
         * Settings, Tools: zips of expired option history, already saved to Download/upstox_expired, to the share
         * sheet. Only the content links the save handed back are accepted (a JSON list, at most 50).
         */
        @JavascriptInterface
        fun shareFiles(urisJson: String) {
            val list = runCatching { JSONArray(urisJson) }.getOrNull() ?: return
            val uris = (0 until list.length()).map { list.optString(it) }
                .filter { Downloads.shareable(it, packageName) }.take(Downloads.MAX_SHARE).map { it.toUri() }
            if (uris.isEmpty()) {
                Log.w(TAG, "zip share refused: no saved zip among the links")
                return
            }
            val title = if (uris.size == 1) "Share expired option history" else "Share ${uris.size} zips"
            main.post { sendFiles(uris, "application/zip", title) }
        }
    }

    /** Files to the share sheet, one or several in one share, each readable by the chosen app and nothing else. */
    private fun sendFiles(uris: List<Uri>, type: String, title: String, subject: String? = null) {
        val send = if (uris.size == 1) {
            Intent(Intent.ACTION_SEND).putExtra(Intent.EXTRA_STREAM, uris[0])
        } else {
            Intent(Intent.ACTION_SEND_MULTIPLE).putParcelableArrayListExtra(Intent.EXTRA_STREAM, ArrayList(uris))
        }
        send.type = type
        if (subject != null) send.putExtra(Intent.EXTRA_SUBJECT, subject)
        // The read grant reaches the chosen app through the clip, for one file or many.
        send.clipData = ClipData.newRawUri("", uris[0]).apply { uris.drop(1).forEach { addItem(ClipData.Item(it)) } }
        send.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        runCatching { startActivity(Intent.createChooser(send, title)) }
    }

    /**
     * CSVs the engine wrote in its [dir] (a recorder day; the news export and its price record) to the share sheet,
     * in one share: [names] are already checked against the names the app shares. Each is copied to the cache, whole
     * lines only, and shared read-only. Nothing else of the app's storage.
     */
    private fun shareEngineFiles(dir: String, names: List<String>) {
        if (names.isEmpty()) {
            Log.w(TAG, "share refused: not a file the app shares")
            return
        }
        pool.execute {
            val uris = try {
                val cache = exportDir(names)
                names.map { File(File(filesDir, dir), it) }.filter { it.isFile }.map { source ->
                    val file = File(cache, source.name)
                    Exports.copyWholeLines(source, file)
                    FileProvider.getUriForFile(this@MainActivity, "$packageName.exports", file)
                }
            } catch (e: Exception) {
                Log.e(TAG, "share failed", e)
                return@execute
            }
            if (uris.isEmpty()) return@execute
            val title = if (uris.size == 1) names[0] else "Share ${uris.size} files"
            main.post { sendFiles(uris, CSV, title, names[0]) }
        }
    }

    /** The cache's exports folder, emptied of every other file first: nothing piles up. */
    private fun exportDir(keep: Collection<String>): File {
        val dir = File(cacheDir, EXPORT_DIR).apply { mkdirs() }
        dir.listFiles()?.filter { it.name !in keep }?.forEach { it.delete() }
        return dir
    }

    /** Settings, App updates (window.ObscanUpdater): [Updater] does the work and reports through __obscanUpdate. */
    inner class UpdateBridge {
        @JavascriptInterface
        fun state(): String = Updater.state(applicationContext)

        @JavascriptInterface
        fun check() = Updater.check(applicationContext)

        @JavascriptInterface
        fun install() = Updater.install(applicationContext)

        @JavascriptInterface
        fun setAuto(on: Boolean) = Updater.setAuto(applicationContext, on)

        /** Android's own switch for "install unknown apps" from this app, which an update needs once. */
        @JavascriptInterface
        fun openInstallSettings() {
            if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
            main.post {
                runCatching {
                    startActivity(Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, "package:$packageName".toUri()))
                }
            }
        }
    }

    /** Settings, Auto-run (window.ObscanAuto, autorun.js): the choices are kept on the phone, beside the alarm. */
    inner class AutoBridge {
        @JavascriptInterface
        fun state(): String = AutoRun.state(applicationContext)

        @JavascriptInterface
        fun set(on: Boolean, keep: Boolean) = AutoRun.configure(applicationContext, on, keep)

        /** Android's question to let the app run without battery restrictions, which Auto-run's start needs. */
        @JavascriptInterface
        fun openBattery() {
            main.post {
                if (AutoRun.batteryExempt(this@MainActivity)) {
                    runCatching { startActivity(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS)) }
                    return@post
                }
                @SuppressLint("BatteryLife")
                val ask = Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, "package:$packageName".toUri())
                runCatching { startActivity(ask) }
            }
        }

        /** Android 12+: the "Alarms and reminders" switch, if it was turned off. */
        @JavascriptInterface
        fun openAlarms() {
            if (Build.VERSION.SDK_INT < Build.VERSION_CODES.S) return
            main.post {
                runCatching {
                    startActivity(Intent(Settings.ACTION_REQUEST_SCHEDULE_EXACT_ALARM, "package:$packageName".toUri()))
                }
            }
        }
    }

    /** The Settings section a notification asked for, once the UI is there to open it (settings.js). */
    private fun openRequested() {
        if (!pageReady) return
        val section = openOnReady.also { openOnReady = null }
        if (section == OPEN_LOGIN || section == OPEN_AUTO_RUN) js("window.__obscanOpenSettings?.('$section')")
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        openOnReady = intent.getStringExtra(EXTRA_OPEN)
        openRequested()
    }

    private fun attachPushes(visible: Boolean) {
        PushHub.sink = if (visible) { text -> main.post { js("window.__obscanPush(${JSONObject.quote(text)})") } } else null
        Updater.sink = if (visible) {
            { text -> main.post { js("window.__obscanUpdate && window.__obscanUpdate(${JSONObject.quote(text)})") } }
        } else {
            null
        }
        pool.execute { runCatching { Engine.setForeground(visible) } }
    }

    private fun js(code: String) {
        if (::web.isInitialized) web.evaluateJavascript(code, null)
    }

    override fun onStart() {
        super.onStart()
        AutoRun.screenOpen = true
        // Opening the app starts the scanner, and starts it again if Stop or Auto-run's "Stop after 15:45" ended it
        // while the app was in the background. A running scanner just carries on.
        ContextCompat.startForegroundService(this, Intent(this, EngineService::class.java))
        if (pageReady) attachPushes(true)
        Updater.launcher = { intent -> main.post { runCatching { startActivity(intent) } } }
        Updater.takeConfirm()?.let { runCatching { startActivity(it) } }  // an update waiting for its confirm screen
        Updater.autoCheck(applicationContext)
    }

    override fun onStop() {
        AutoRun.screenOpen = false
        Updater.launcher = null
        attachPushes(false)
        super.onStop()
    }

    override fun onDestroy() {
        PushHub.sink = null
        pool.shutdown()
        if (::web.isInitialized) web.destroy()
        super.onDestroy()
    }

    /** Ask once to be exempt from battery optimisation, or Android may pause the scanner. */
    private fun askBatteryExemption() {
        val prefs = getSharedPreferences(PREFS, MODE_PRIVATE)
        val power = getSystemService(POWER_SERVICE) as PowerManager
        if (prefs.getBoolean(ASKED_BATTERY, false) || power.isIgnoringBatteryOptimizations(packageName)) return
        prefs.edit { putBoolean(ASKED_BATTERY, true) }
        AlertDialog.Builder(this)
            .setTitle(R.string.battery_title)
            .setMessage(R.string.battery_body)
            .setPositiveButton(R.string.battery_ok) { _, _ ->
                @SuppressLint("BatteryLife")
                val intent = Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, "package:$packageName".toUri())
                runCatching { startActivity(intent) }
            }
            .setNegativeButton(R.string.battery_later, null)
            .show()
    }
}
