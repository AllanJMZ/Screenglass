package com.screenglass.app.control

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.graphics.Path
import android.os.Build
import android.util.DisplayMetrics
import android.view.WindowManager
import android.view.accessibility.AccessibilityEvent

/**
 * Servicio de accesibilidad opcional que permite controlar el teléfono con el mouse
 * desde Screenglass PC (tanto por Wi-Fi como por USB): toques, arrastres y teclas de navegación.
 */
class ScreenglassInputService : AccessibilityService() {

    override fun onServiceConnected() {
        super.onServiceConnected()
        instance = this
    }

    override fun onAccessibilityEvent(event: AccessibilityEvent?) {
        // No se requiere inspección de eventos; solo inyección de gestos bajo demanda
    }

    override fun onInterrupt() {
        // Sin estado pendiente
    }

    override fun onDestroy() {
        if (instance === this) {
            instance = null
        }
        super.onDestroy()
    }

    fun performTap(normX: Float, normY: Float): Boolean {
        val (w, h) = realScreenSize()
        val px = (normX.coerceIn(0f, 1f) * w).coerceIn(1f, (w - 1).toFloat())
        val py = (normY.coerceIn(0f, 1f) * h).coerceIn(1f, (h - 1).toFloat())

        val path = Path().apply { moveTo(px, py) }
        val gesture = GestureDescription.Builder()
            .addStroke(GestureDescription.StrokeDescription(path, 0L, 45L))
            .build()
        return dispatchGesture(gesture, null, null)
    }

    fun performSwipe(
        x1: Float,
        y1: Float,
        x2: Float,
        y2: Float,
        durationMs: Long = 220L,
    ): Boolean {
        val (w, h) = realScreenSize()
        val px1 = (x1.coerceIn(0f, 1f) * w).coerceIn(1f, (w - 1).toFloat())
        val py1 = (y1.coerceIn(0f, 1f) * h).coerceIn(1f, (h - 1).toFloat())
        val px2 = (x2.coerceIn(0f, 1f) * w).coerceIn(1f, (w - 1).toFloat())
        val py2 = (y2.coerceIn(0f, 1f) * h).coerceIn(1f, (h - 1).toFloat())
        val clampedDuration = durationMs.coerceIn(60L, 1_500L)

        val path = Path().apply {
            moveTo(px1, py1)
            lineTo(px2, py2)
        }
        val gesture = GestureDescription.Builder()
            .addStroke(GestureDescription.StrokeDescription(path, 0L, clampedDuration))
            .build()
        return dispatchGesture(gesture, null, null)
    }

    fun performKeyAction(action: String): Boolean = when (action) {
        "back" -> performGlobalAction(GLOBAL_ACTION_BACK)
        "home" -> performGlobalAction(GLOBAL_ACTION_HOME)
        "recents" -> performGlobalAction(GLOBAL_ACTION_RECENTS)
        "notifications" -> performGlobalAction(GLOBAL_ACTION_NOTIFICATIONS)
        "power" -> {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
                performGlobalAction(GLOBAL_ACTION_LOCK_SCREEN)
            } else {
                false
            }
        }

        else -> false
    }

    private fun realScreenSize(): Pair<Int, Int> {
        val wm = getSystemService(WindowManager::class.java)
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            val bounds = wm.maximumWindowMetrics.bounds
            bounds.width().coerceAtLeast(1) to bounds.height().coerceAtLeast(1)
        } else {
            @Suppress("DEPRECATION")
            val metrics = DisplayMetrics().also { wm.defaultDisplay.getRealMetrics(it) }
            metrics.widthPixels.coerceAtLeast(1) to metrics.heightPixels.coerceAtLeast(1)
        }
    }

    companion object {
        @Volatile
        var instance: ScreenglassInputService? = null
            private set

        fun isEnabled(): Boolean = instance != null
    }
}

