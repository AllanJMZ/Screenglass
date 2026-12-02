package com.screenglass.app.shell

import android.annotation.SuppressLint
import android.graphics.Rect
import android.hardware.display.VirtualDisplay
import android.os.Build
import android.os.IBinder
import android.view.Surface

data class DisplayMetricsInfo(
    val width: Int,
    val height: Int,
    val rotation: Int,
)

/**
 * Crea una pantalla virtual espejo en proceso `app_process` (UID shell) sin `screenrecord`
 * ni diálogo de MediaProjection:
 * - Android 14+ (API 34+): `DisplayManager.createVirtualDisplay(name, w, h, displayIdToMirror, surface)`
 * - Android 8–13 (API 26–33): `SurfaceControl.createDisplay` + transacción de superficie/proyección
 */
@SuppressLint("PrivateApi", "DiscouragedPrivateApi")
class DisplaySurfaceHelper {

    private var virtualDisplay: VirtualDisplay? = null
    private var legacyDisplayToken: IBinder? = null

    fun getPrimaryDisplayInfo(): DisplayMetricsInfo {
        val dmgClass = Class.forName("android.hardware.display.DisplayManagerGlobal")
        val dmg = dmgClass.getMethod("getInstance").invoke(null)
            ?: error("DisplayManagerGlobal.getInstance() devolvió null")
        val info = dmgClass.getMethod("getDisplayInfo", Int::class.javaPrimitiveType).invoke(dmg, 0)
            ?: error("DisplayManagerGlobal.getDisplayInfo(0) devolvió null")

        val infoClass = info.javaClass
        val width = infoClass.getField("logicalWidth").getInt(info)
        val height = infoClass.getField("logicalHeight").getInt(info)
        val rotation = runCatching { infoClass.getField("rotation").getInt(info) }.getOrDefault(0)
        return DisplayMetricsInfo(width = width, height = height, rotation = rotation)
    }

    fun attachSurface(
        surface: Surface,
        realWidth: Int,
        realHeight: Int,
        encWidth: Int,
        encHeight: Int,
    ) {
        if (Build.VERSION.SDK_INT >= 34) {
            if (tryCreateVirtualDisplayApi34(surface, encWidth, encHeight)) {
                return
            }
        }
        createLegacySurfaceControlDisplay(surface, realWidth, realHeight, encWidth, encHeight)
    }

    private fun tryCreateVirtualDisplayApi34(
        surface: Surface,
        encWidth: Int,
        encHeight: Int,
    ): Boolean {
        return runCatching {
            val dmClass = Class.forName("android.hardware.display.DisplayManager")
            val createMethod = dmClass.getMethod(
                "createVirtualDisplay",
                String::class.java,
                Int::class.javaPrimitiveType,
                Int::class.javaPrimitiveType,
                Int::class.javaPrimitiveType,
                Surface::class.java,
            )
            val created = createMethod.invoke(null, "DragonGlass", encWidth, encHeight, 0, surface) as? VirtualDisplay
                ?: return false
            virtualDisplay = created
            true
        }.getOrDefault(false)
    }

    private fun createLegacySurfaceControlDisplay(
        surface: Surface,
        realWidth: Int,
        realHeight: Int,
        encWidth: Int,
        encHeight: Int,
    ) {
        val scClass = Class.forName("android.view.SurfaceControl")
        val createDisplay = scClass.getMethod(
            "createDisplay",
            String::class.java,
            Boolean::class.javaPrimitiveType,
        )
        val token = createDisplay.invoke(null, "DragonGlass", false) as IBinder
        legacyDisplayToken = token

        scClass.getMethod("openTransaction").invoke(null)
        try {
            scClass.getMethod("setDisplaySurface", IBinder::class.java, Surface::class.java)
                .invoke(null, token, surface)
            scClass.getMethod(
                "setDisplayProjection",
                IBinder::class.java,
                Int::class.javaPrimitiveType,
                Rect::class.java,
                Rect::class.java,
            ).invoke(null, token, 0, Rect(0, 0, realWidth, realHeight), Rect(0, 0, encWidth, encHeight))
            scClass.getMethod("setDisplayLayerStack", IBinder::class.java, Int::class.javaPrimitiveType)
                .invoke(null, token, 0)
        } finally {
            scClass.getMethod("closeTransaction").invoke(null)
        }
    }

    fun release() {
        runCatching { virtualDisplay?.release() }
        virtualDisplay = null

        val token = legacyDisplayToken
        legacyDisplayToken = null
        if (token != null) {
            runCatching {
                val scClass = Class.forName("android.view.SurfaceControl")
                scClass.getMethod("destroyDisplay", IBinder::class.java).invoke(null, token)
            }
        }
    }
}
