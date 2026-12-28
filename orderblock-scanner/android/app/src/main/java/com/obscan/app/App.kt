package com.obscan.app

import android.app.Application
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform

class App : Application() {
    override fun onCreate() {
        super.onCreate()
        if (!Python.isStarted()) {
            Python.start(AndroidPlatform(this))
        }
        Notifications.ensureChannels(this)
        AutoRun.schedule(this)  // Settings, Auto-run: the next 08:30 start, whichever way this process began
    }
}
