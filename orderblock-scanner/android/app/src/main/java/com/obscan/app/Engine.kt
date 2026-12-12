package com.obscan.app

import android.content.Context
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
    fun onMessage(text: String) {
        PushHub.deliver(text)
    }

    fun onAlert(text: String) {
        Notifications.showAlert(context, text)
    }

    @Suppress("UNUSED_PARAMETER")
    fun onStatus(text: String) = Unit
}

/** Routes live pushes to the visible screen, if any. */
object PushHub {
    @Volatile
    var sink: ((String) -> Unit)? = null

    fun deliver(text: String) {
        sink?.invoke(text)
    }
}
