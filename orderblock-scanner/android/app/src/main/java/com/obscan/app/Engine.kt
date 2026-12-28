package com.obscan.app

import android.content.Context
import android.util.Log
import com.chaquo.python.PyObject
import com.chaquo.python.Python

/**
 * Thin wrapper over the Python module `obscan.mobile`, which runs the scanner on its own
 * thread. All calls block on Python, so never call them on the main thread.
 */
object Engine {
    private val lock = Any()

    @Volatile
    var started = false
        private set

    private fun module(): PyObject = Python.getInstance().getModule("obscan.mobile")

    fun start(context: Context, listener: EngineListener) {
        synchronized(lock) {
            if (started) return
            module().callAttr("start", context.filesDir.absolutePath, listener)
            started = true
        }
    }

    /** Same routes as the desktop HTTP API; returns {"status": n, "body": ...} as JSON. */
    fun request(method: String, path: String, body: String?): String =
        module().callAttr("request", method, path, body).toString()

    fun setForeground(visible: Boolean) {
        if (started) module().callAttr("set_foreground", visible)
    }

    fun statusLine(): String = if (started) module().callAttr("status_line").toString() else "starting"

    /** The broker the feed needs a fresh login for ("upstox" or "kite"), or "" when none is needed. */
    fun loginNeeded(): String = if (started) module().callAttr("login_needed").toString() else ""

    /** True while Settings, Tools fetches expired option history: Auto-run's night stop waits for it. */
    fun busy(): Boolean = started && module().callAttr("busy").toBoolean()

    fun stop() {
        synchronized(lock) {
            if (!started) return
            module().callAttr("stop")
            started = false
        }
    }
}

/** Called from Python (the engine thread). Method names must match obscan/mobile.py. */
class EngineListener(private val context: Context) {
    private val vault by lazy { Vault.androidKeystore() }

    fun onMessage(text: String) {
        PushHub.deliver(text)
    }

    fun onAlert(text: String) {
        Notifications.showAlert(context, text)
    }

    @Suppress("UNUSED_PARAMETER")
    fun onStatus(text: String) = Unit

    /** Secrets in settings.json, sealed by the Keystore. If the Keystore fails, the value stays as it was. */
    fun seal(text: String): String = try {
        vault.seal(text)
    } catch (e: Exception) {
        Log.w("obscan", "keystore unavailable; secret left unsealed", e)
        text
    }

    fun open(text: String): String = try {
        vault.open(text)
    } catch (e: Exception) {
        Log.w("obscan", "keystore unavailable; sealed secret cannot be read", e)
        ""
    }

    /** A finished zip of the expired-history tool, copied to Download/upstox_expired; JSON for the engine. */
    fun saveDownload(path: String, name: String): String = Downloads.save(context, path, name)
}

/** Routes live pushes to the visible screen, if any. */
object PushHub {
    @Volatile
    var sink: ((String) -> Unit)? = null

    fun deliver(text: String) {
        sink?.invoke(text)
    }
}
