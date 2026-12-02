package com.screenglass.app.capture

import android.app.Activity
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Intent
import android.content.pm.ServiceInfo
import android.hardware.display.DisplayManager
import android.hardware.display.VirtualDisplay
import android.media.AudioManager
import android.media.MediaCodec
import android.media.projection.MediaProjection
import android.media.projection.MediaProjectionManager
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.util.Log
import androidx.core.app.NotificationCompat
import com.screenglass.app.R
import com.screenglass.app.control.ScreenglassInputService
import com.screenglass.app.model.ConnectionMode
import com.screenglass.app.model.StreamConfig
import com.screenglass.app.protocol.PacketType
import com.screenglass.app.protocol.WirePacket
import com.screenglass.app.transport.BluetoothTransport
import com.screenglass.app.transport.StreamTransport
import com.screenglass.app.transport.TcpTransport
import org.json.JSONObject
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean

/**
 * ForegroundService encargado de gestionar MediaProjection, VirtualDisplay,
 * VideoEncoder y el envío continuo de fotogramas hacia el receptor en PC.
 */
class ScreenCaptureService : Service() {

    private var mediaProjection: MediaProjection? = null
    private var virtualDisplay: VirtualDisplay? = null
    private var encoder: VideoEncoder? = null
    private var transport: StreamTransport? = null

    private val ioExecutor = Executors.newSingleThreadExecutor()
    private val mainHandler = Handler(Looper.getMainLooper())
    private val isCapturing = AtomicBoolean(false)

    private val projectionCallback = object : MediaProjection.Callback() {
        override fun onStop() {
            Log.i(TAG, "MediaProjection detenido por el sistema")
            stopCaptureAndSelf()
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_START -> {
                promoteToForeground()
                startCaptureFromIntent(intent)
            }

            ACTION_STOP -> {
                stopCaptureAndSelf()
            }
        }
        return START_NOT_STICKY
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onDestroy() {
        stopCapture()
        ioExecutor.shutdownNow()
        super.onDestroy()
    }

    private fun startCaptureFromIntent(intent: Intent) {
        val resultCode = intent.getIntExtra(EXTRA_RESULT_CODE, Activity.RESULT_CANCELED)
        val resultData = getParcelableIntent(intent, EXTRA_RESULT_DATA)
        if (resultCode != Activity.RESULT_OK || resultData == null) {
            Log.e(TAG, "Resultado de MediaProjection inválido")
            stopSelf()
            return
        }

        val modeValue = intent.getStringExtra(EXTRA_MODE) ?: ConnectionMode.WIFI.wireValue
        val mode = ConnectionMode.entries.firstOrNull { it.wireValue == modeValue } ?: ConnectionMode.WIFI
        val host = intent.getStringExtra(EXTRA_HOST).orEmpty().ifBlank { "127.0.0.1" }
        val port = intent.getIntExtra(EXTRA_PORT, StreamConfig.DEFAULT_PORT)
        val width = VideoEncoder.alignTo16(intent.getIntExtra(EXTRA_WIDTH, 1080))
        val height = VideoEncoder.alignTo16(intent.getIntExtra(EXTRA_HEIGHT, 1920))
        val fps = intent.getIntExtra(EXTRA_FPS, 60)
        val dpi = intent.getIntExtra(EXTRA_DPI, resources.displayMetrics.densityDpi)
        val deviceId = intent.getStringExtra(EXTRA_DEVICE_ID).orEmpty()

        val config = StreamConfig(
            host = host,
            port = port,
            width = width,
            height = height,
            fps = fps,
            mode = mode,
        )

        stopCapture()

        val projectionManager = getSystemService(MediaProjectionManager::class.java)
        val projection = projectionManager.getMediaProjection(resultCode, resultData)
        if (projection == null) {
            Log.e(TAG, "No se pudo crear MediaProjection")
            stopSelf()
            return
        }

        // Obligatorio en Android 14+ (API 34) antes de createVirtualDisplay
        projection.registerCallback(projectionCallback, mainHandler)
        mediaProjection = projection
        isCapturing.set(true)

        ioExecutor.execute {
            try {
                val activeTransport = createTransport(config)
                activeTransport.connect()
                transport = activeTransport

                sendHello(activeTransport, config, deviceId)
                activeTransport.startControlReader { packet ->
                    handleControlPacket(packet)
                }

                val videoEncoder = VideoEncoder(
                    config = config,
                    onEncodedUnit = { bytes, codecFlags, ptsUs ->
                        handleEncodedUnit(activeTransport, bytes, codecFlags, ptsUs)
                    },
                    onError = { error ->
                        Log.e(TAG, "Fallo en codificación", error)
                        stopCaptureAndSelf()
                    },
                )
                val surface = videoEncoder.prepare()
                encoder = videoEncoder

                virtualDisplay = projection.createVirtualDisplay(
                    VIRTUAL_DISPLAY_NAME,
                    config.width,
                    config.height,
                    dpi,
                    DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR,
                    surface,
                    null,
                    mainHandler,
                )

                videoEncoder.start()
                Log.i(TAG, "Transmisión iniciada: ${config.width}x${config.height}@${config.fps}fps -> $host:$port")
                notifyState(true, "Transmitiendo ${config.width}x${config.height} (${mode.wireValue} -> $host:$port)")
            } catch (t: Throwable) {
                Log.e(TAG, "No se pudo iniciar la transmisión", t)
                notifyState(false, "Error al conectar ($host:$port): ${t.message ?: t.javaClass.simpleName}")
                stopCaptureAndSelf(notifyIdle = false)
            }
        }
    }

    private fun createTransport(config: StreamConfig): StreamTransport = when (config.mode) {
        ConnectionMode.BLUETOOTH -> BluetoothTransport(config.bluetoothAddress.orEmpty())
        ConnectionMode.WIFI, ConnectionMode.USB -> TcpTransport(config.host, config.port)
    }

    private fun sendHello(activeTransport: StreamTransport, config: StreamConfig, deviceId: String) {
        val helloJson = JSONObject().apply {
            put("device_id", deviceId)
            put("device", "${Build.MANUFACTURER} ${Build.MODEL}".trim())
            put("width", config.width)
            put("height", config.height)
            put("fps", config.fps)
            put("codec", config.codec)
            put("mode", config.mode.wireValue)
            put("control_ready", ScreenglassInputService.isEnabled())
        }.toString()

        activeTransport.sendPacket(
            type = PacketType.HELLO,
            payload = helloJson.toByteArray(Charsets.UTF_8),
        )
    }

    private fun handleControlPacket(packet: WirePacket) {
        if (packet.type != PacketType.CONTROL || packet.payload.isEmpty()) return
        runCatching {
            val json = JSONObject(packet.payload.toString(Charsets.UTF_8))
            when (json.optString("cmd")) {
                "tap" -> {
                    val x = json.optDouble("x", -1.0).toFloat()
                    val y = json.optDouble("y", -1.0).toFloat()
                    if (x in 0f..1f && y in 0f..1f) {
                        ScreenglassInputService.instance?.performTap(x, y)
                    }
                }

                "swipe" -> {
                    val x1 = json.optDouble("x1", -1.0).toFloat()
                    val y1 = json.optDouble("y1", -1.0).toFloat()
                    val x2 = json.optDouble("x2", -1.0).toFloat()
                    val y2 = json.optDouble("y2", -1.0).toFloat()
                    val durationMs = json.optLong("duration_ms", 220L)
                    if (x1 in 0f..1f && y1 in 0f..1f && x2 in 0f..1f && y2 in 0f..1f) {
                        ScreenglassInputService.instance?.performSwipe(x1, y1, x2, y2, durationMs)
                    }
                }

                "key" -> {
                    when (val action = json.optString("action")) {
                        "vol_up" -> {
                            val audio = getSystemService(AudioManager::class.java)
                            audio?.adjustVolume(AudioManager.ADJUST_RAISE, AudioManager.FLAG_SHOW_UI)
                        }

                        "vol_down" -> {
                            val audio = getSystemService(AudioManager::class.java)
                            audio?.adjustVolume(AudioManager.ADJUST_LOWER, AudioManager.FLAG_SHOW_UI)
                        }

                        else -> {
                            ScreenglassInputService.instance?.performKeyAction(action)
                        }
                    }
                }
            }
        }.onFailure { err ->
            Log.w(TAG, "No se pudo ejecutar comando de control", err)
        }
    }

    private fun handleEncodedUnit(
        activeTransport: StreamTransport,
        data: ByteArray,
        flags: Int,
        ptsUs: Long,
    ) {
        if (!isCapturing.get()) return

        val packetType = when {
            (flags and MediaCodec.BUFFER_FLAG_CODEC_CONFIG) != 0 -> PacketType.VIDEO_CONFIG
            (flags and MediaCodec.BUFFER_FLAG_KEY_FRAME) != 0 -> PacketType.VIDEO_KEYFRAME
            else -> PacketType.VIDEO_FRAME
        }

        try {
            activeTransport.sendPacket(packetType, data, ptsUs)
        } catch (t: Throwable) {
            Log.e(TAG, "Error enviando paquete de video", t)
            stopCaptureAndSelf()
        }
    }

    private fun promoteToForeground() {
        val channelId = NOTIFICATION_CHANNEL_ID
        val manager = getSystemService(NotificationManager::class.java)
        val channel = NotificationChannel(
            channelId,
            getString(R.string.notification_channel_name),
            NotificationManager.IMPORTANCE_LOW,
        )
        manager.createNotificationChannel(channel)

        val notification: Notification = NotificationCompat.Builder(this, channelId)
            .setContentTitle(getString(R.string.notification_title))
            .setContentText(getString(R.string.notification_text))
            .setSmallIcon(android.R.drawable.ic_menu_camera)
            .setOngoing(true)
            .build()

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            startForeground(
                NOTIFICATION_ID,
                notification,
                ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION,
            )
        } else {
            startForeground(NOTIFICATION_ID, notification)
        }
    }

    private fun stopCaptureAndSelf(notifyIdle: Boolean = true) {
        mainHandler.post {
            stopCapture(notifyIdle = notifyIdle)
            stopForeground(STOP_FOREGROUND_REMOVE)
            stopSelf()
        }
    }

    private fun notifyState(streaming: Boolean, message: String) {
        isRunning = streaming
        mainHandler.post {
            stateListener?.invoke(streaming, message)
        }
    }

    private fun stopCapture(notifyIdle: Boolean = true) {
        val wasCapturing = isCapturing.getAndSet(false)
        isRunning = false

        runCatching { virtualDisplay?.release() }
        virtualDisplay = null

        runCatching { encoder?.stop() }
        encoder = null

        val activeTransport = transport
        transport = null
        if (activeTransport != null) {
            runCatching { activeTransport.sendPacket(PacketType.STOP, ByteArray(0)) }
            runCatching { activeTransport.close() }
        }

        val projection = mediaProjection
        mediaProjection = null
        if (projection != null) {
            runCatching { projection.unregisterCallback(projectionCallback) }
            runCatching { projection.stop() }
        }
        if (wasCapturing && notifyIdle) {
            mainHandler.post {
                stateListener?.invoke(false, "Estado: inactivo")
            }
        }
    }

    @Suppress("DEPRECATION")
    private fun getParcelableIntent(source: Intent, key: String): Intent? =
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            source.getParcelableExtra(key, Intent::class.java)
        } else {
            source.getParcelableExtra(key)
        }

    companion object {
        private const val TAG = "ScreenglassService"
        private const val VIRTUAL_DISPLAY_NAME = "ScreenglassDisplay"

        @Volatile
        var isRunning: Boolean = false
            private set

        @Volatile
        var stateListener: ((streaming: Boolean, message: String) -> Unit)? = null

        const val ACTION_START = "com.screenglass.app.action.START"
        const val ACTION_STOP = "com.screenglass.app.action.STOP"

        const val EXTRA_RESULT_CODE = "extra_result_code"
        const val EXTRA_RESULT_DATA = "extra_result_data"
        const val EXTRA_HOST = "extra_host"
        const val EXTRA_PORT = "extra_port"
        const val EXTRA_MODE = "extra_mode"
        const val EXTRA_WIDTH = "extra_width"
        const val EXTRA_HEIGHT = "extra_height"
        const val EXTRA_FPS = "extra_fps"
        const val EXTRA_DPI = "extra_dpi"
        const val EXTRA_DEVICE_ID = "extra_device_id"

        private const val NOTIFICATION_CHANNEL_ID = "screenglass_capture"
        private const val NOTIFICATION_ID = 1001
    }
}
