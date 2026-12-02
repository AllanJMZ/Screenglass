package com.screenglass.app.shell

import android.annotation.SuppressLint
import android.os.SystemClock
import android.view.InputDevice
import android.view.InputEvent
import android.view.KeyCharacterMap
import android.view.KeyEvent
import android.view.MotionEvent
import java.lang.reflect.Method

/**
 * Inyecta eventos táctiles y teclas directamente vía InputManager / InputManagerGlobal
 * dentro del proceso `app_process` (< 5 ms, sin subprocesos `adb shell input`).
 */
@SuppressLint("PrivateApi", "DiscouragedPrivateApi")
class InputInjector(
    private val displayWidthProvider: () -> Int,
    private val displayHeightProvider: () -> Int,
) {
    private val inputManager: Any
    private val injectMethod: Method

    private var activeDownTime: Long = 0L
    private var pointerActive: Boolean = false

    init {
        val manager = runCatching {
            val globalClass = Class.forName("android.hardware.input.InputManagerGlobal")
            globalClass.getMethod("getInstance").invoke(null)
        }.getOrNull() ?: run {
            val imClass = Class.forName("android.hardware.input.InputManager")
            imClass.getMethod("getInstance").invoke(null)
        } ?: error("No se pudo obtener InputManager")

        inputManager = manager
        injectMethod = manager.javaClass.getMethod(
            "injectInputEvent",
            InputEvent::class.java,
            Int::class.javaPrimitiveType,
        )
    }

    @Synchronized
    fun touchDown(normX: Float, normY: Float) {
        val now = SystemClock.uptimeMillis()
        activeDownTime = now
        pointerActive = true
        val (px, py) = toPixels(normX, normY)
        injectMotion(MotionEvent.ACTION_DOWN, px, py, activeDownTime, now, pressure = 1.0f)
    }

    @Synchronized
    fun touchMove(normX: Float, normY: Float) {
        if (!pointerActive) return
        val now = SystemClock.uptimeMillis()
        val (px, py) = toPixels(normX, normY)
        injectMotion(MotionEvent.ACTION_MOVE, px, py, activeDownTime, now, pressure = 1.0f)
    }

    @Synchronized
    fun touchUp(normX: Float, normY: Float) {
        if (!pointerActive) return
        val now = SystemClock.uptimeMillis()
        val (px, py) = toPixels(normX, normY)
        injectMotion(MotionEvent.ACTION_UP, px, py, activeDownTime, now, pressure = 0.0f)
        pointerActive = false
    }

    @Synchronized
    fun tap(normX: Float, normY: Float) {
        val now = SystemClock.uptimeMillis()
        val (px, py) = toPixels(normX, normY)
        injectMotion(MotionEvent.ACTION_DOWN, px, py, now, now, pressure = 1.0f)
        injectMotion(MotionEvent.ACTION_UP, px, py, now, now + 35L, pressure = 0.0f)
    }

    @Synchronized
    fun swipe(x1: Float, y1: Float, x2: Float, y2: Float, durationMs: Long) {
        val (px1, py1) = toPixels(x1, y1)
        val (px2, py2) = toPixels(x2, y2)
        val clampedDur = durationMs.coerceIn(60L, 1_200L)
        val steps = (clampedDur / 16L).toInt().coerceIn(5, 30)
        val downTime = SystemClock.uptimeMillis()

        injectMotion(MotionEvent.ACTION_DOWN, px1, py1, downTime, downTime, pressure = 1.0f)
        val sleepPerStep = (clampedDur / steps).coerceAtLeast(4L)
        for (i in 1 until steps) {
            Thread.sleep(sleepPerStep)
            val t = i.toFloat() / steps.toFloat()
            val cx = px1 + (px2 - px1) * t
            val cy = py1 + (py2 - py1) * t
            injectMotion(MotionEvent.ACTION_MOVE, cx, cy, downTime, SystemClock.uptimeMillis(), pressure = 1.0f)
        }
        Thread.sleep(sleepPerStep)
        injectMotion(MotionEvent.ACTION_UP, px2, py2, downTime, SystemClock.uptimeMillis(), pressure = 0.0f)
    }

    @Synchronized
    fun keyAction(action: String) {
        val keyCode = when (action) {
            "back" -> KeyEvent.KEYCODE_BACK
            "home" -> KeyEvent.KEYCODE_HOME
            "recents" -> KeyEvent.KEYCODE_APP_SWITCH
            "power" -> KeyEvent.KEYCODE_POWER
            "vol_up" -> KeyEvent.KEYCODE_VOLUME_UP
            "vol_down" -> KeyEvent.KEYCODE_VOLUME_DOWN
            "wakeup" -> KeyEvent.KEYCODE_WAKEUP
            else -> return
        }
        val now = SystemClock.uptimeMillis()
        val down = KeyEvent(
            now,
            now,
            KeyEvent.ACTION_DOWN,
            keyCode,
            0,
            0,
            KeyCharacterMap.VIRTUAL_KEYBOARD,
            0,
            0,
            InputDevice.SOURCE_KEYBOARD,
        )
        val up = KeyEvent(
            now,
            now + 20L,
            KeyEvent.ACTION_UP,
            keyCode,
            0,
            0,
            KeyCharacterMap.VIRTUAL_KEYBOARD,
            0,
            0,
            InputDevice.SOURCE_KEYBOARD,
        )
        inject(down)
        inject(up)
    }

    private fun toPixels(normX: Float, normY: Float): Pair<Float, Float> {
        val w = displayWidthProvider().coerceAtLeast(1)
        val h = displayHeightProvider().coerceAtLeast(1)
        val px = (normX.coerceIn(0f, 1f) * w).coerceIn(0f, (w - 1).toFloat())
        val py = (normY.coerceIn(0f, 1f) * h).coerceIn(0f, (h - 1).toFloat())
        return px to py
    }

    private fun injectMotion(
        action: Int,
        x: Float,
        y: Float,
        downTime: Long,
        eventTime: Long,
        pressure: Float,
    ) {
        val props = arrayOf(
            MotionEvent.PointerProperties().apply {
                id = 0
                toolType = MotionEvent.TOOL_TYPE_FINGER
            },
        )
        val coords = arrayOf(
            MotionEvent.PointerCoords().apply {
                this.x = x
                this.y = y
                this.pressure = pressure
                this.size = 1.0f
            },
        )
        val event = MotionEvent.obtain(
            downTime,
            eventTime,
            action,
            1,
            props,
            coords,
            0,
            0,
            1.0f,
            1.0f,
            0,
            0,
            InputDevice.SOURCE_TOUCHSCREEN,
            0,
        )
        try {
            inject(event)
        } finally {
            event.recycle()
        }
    }

    private fun inject(event: InputEvent) {
        injectMethod.invoke(inputManager, event, INJECT_INPUT_EVENT_MODE_ASYNC)
    }

    companion object {
        private const val INJECT_INPUT_EVENT_MODE_ASYNC = 0
    }
}
