package com.screenglass.app.shell

import android.media.MediaCodec
import android.os.Build
import android.os.Looper
import com.screenglass.app.capture.VideoEncoder
import com.screenglass.app.model.ConnectionMode
import com.screenglass.app.model.StreamConfig
import com.screenglass.app.protocol.PacketType
import com.screenglass.app.protocol.WirePacket
import com.screenglass.app.transport.TcpTransport
import org.json.JSONObject
import java.util.concurrent.CountDownLatch
import kotlin.math.min
import kotlin.math.roundToInt
import kotlin.system.exitProcess

/**
 * Servidor USB ejecutado vía `adb shell CLASSPATH=... app_process / com.screenglass.app.shell.UsbMirrorServer`.
 *
 * - No requiere abrir la app Android ni usar `screenrecord`.
 * - Codifica en tiempo real con `MediaCodec` H.264 por hardware (60 FPS + repetición de cuadros).
 * - Inyecta toques (`touch_down`/`touch_move`/`touch_up`/`tap`/`swipe`) y teclas directamente por InputManager.
 * - Habla el mismo protocolo binario DragonGlass v1 sobre el túnel `adb reverse`.
 */
object UsbMirrorServer {

    @JvmStatic
    fun main(args: Array<String>) {
        var port = StreamConfig.DEFAULT_PORT
        var maxSize = 1080
        var bitrateBps = 8_000_000
        var fps = 60
        var serial = ""

        var i = 0
        while (i < args.size) {
            when (args[i]) {
                "--port" -> port = args.getOrNull(++i)?.toIntOrNull() ?: port
                "--max-size" -> maxSize = args.getOrNull(++i)?.toIntOrNull() ?: maxSize
                "--bitrate" -> bitrateBps = args.getOrNull(++i)?.toIntOrNull() ?: bitrateBps
                "--fps" -> fps = args.getOrNull(++i)?.toIntOrNull() ?: fps
                "--serial" -> serial = args.getOrNull(++i).orEmpty()
            }
            i++
        }

        runCatching { Looper.prepareMainLooper() }

        val displayHelper = DisplaySurfaceHelper()
        val displayInfo = displayHelper.getPrimaryDisplayInfo()
        val realW = displayInfo.width.coerceAtLeast(16)
        val realH = displayInfo.height.coerceAtLeast(16)

        val shortEdge = min(realW, realH).coerceAtLeast(1)
        val scale = if (shortEdge > maxSize) maxSize.toFloat() / shortEdge else 1.0f
        val encW = VideoEncoder.alignTo16((realW * scale).roundToInt())
        val encH = VideoEncoder.alignTo16((realH * scale).roundToInt())

        val injector = InputInjector(
            displayWidthProvider = { displayHelper.getPrimaryDisplayInfo().width },
            displayHeightProvider = { displayHelper.getPrimaryDisplayInfo().height },
        )

        // Despertar pantalla suavemente al conectar (no apaga si ya está encendida)
        runCatching { injector.keyAction("wakeup") }

        val config = StreamConfig(
            host = "127.0.0.1",
            port = port,
            width = encW,
            height = encH,
            fps = fps,
            bitrateBps = bitrateBps,
            codec = "h264",
            mode = ConnectionMode.USB,
        )

        val transport = TcpTransport(config.host, config.port)
        val stopLatch = CountDownLatch(1)
        var encoder: VideoEncoder? = null

        try {
            transport.connect()
            sendHello(transport, config, serial)

            transport.startControlReader { packet ->
                handleControlPacket(packet, injector, stopLatch)
            }

            val videoEncoder = VideoEncoder(
                config = config,
                onEncodedUnit = { bytes, flags, ptsUs ->
                    val ptype = when {
                        (flags and MediaCodec.BUFFER_FLAG_CODEC_CONFIG) != 0 -> PacketType.VIDEO_CONFIG
                        (flags and MediaCodec.BUFFER_FLAG_KEY_FRAME) != 0 -> PacketType.VIDEO_KEYFRAME
                        else -> PacketType.VIDEO_FRAME
                    }
                    try {
                        transport.sendPacket(ptype, bytes, ptsUs)
                    } catch (_: Throwable) {
                        stopLatch.countDown()
                    }
                },
                onError = { err ->
                    System.err.println("[DragonGlassServer] Encoder error: ${err.message}")
                    stopLatch.countDown()
                },
            )
            encoder = videoEncoder
            val inputSurface = videoEncoder.prepare()
            displayHelper.attachSurface(inputSurface, realW, realH, encW, encH)
            videoEncoder.start()

            System.out.println("[DragonGlassServer] Streaming ${encW}x${encH}@${fps}fps (real ${realW}x${realH}) -> 127.0.0.1:$port")
            System.out.flush()

            stopLatch.await()
        } catch (t: Throwable) {
            System.err.println("[DragonGlassServer] Fatal: ${t.javaClass.simpleName}: ${t.message}")
            t.printStackTrace(System.err)
            exitProcess(1)
        } finally {
            runCatching { displayHelper.release() }
            runCatching { encoder?.stop() }
            runCatching { transport.sendPacket(PacketType.STOP, ByteArray(0)) }
            runCatching { transport.close() }
        }
        exitProcess(0)
    }

    private fun sendHello(transport: TcpTransport, config: StreamConfig, serial: String) {
        val deviceName = "${Build.MANUFACTURER} ${Build.MODEL}".trim()
        val hello = JSONObject().apply {
            put("device_id", serial.ifBlank { "usb-${Build.MODEL}" })
            put("device", deviceName)
            put("usb_serial", serial)
            put("width", config.width)
            put("height", config.height)
            put("fps", config.fps)
            put("codec", config.codec)
            put("mode", "usb")
            put("control_ready", true)
            put("live_touch", true)
        }.toString()

        transport.sendPacket(PacketType.HELLO, hello.toByteArray(Charsets.UTF_8))
    }

    private fun handleControlPacket(
        packet: WirePacket,
        injector: InputInjector,
        stopLatch: CountDownLatch,
    ) {
        if (packet.type == PacketType.STOP) {
            stopLatch.countDown()
            return
        }
        if (packet.type != PacketType.CONTROL || packet.payload.isEmpty()) return

        runCatching {
            val json = JSONObject(packet.payload.toString(Charsets.UTF_8))
            when (json.optString("cmd")) {
                "touch_down" -> injector.touchDown(
                    json.optDouble("x", 0.5).toFloat(),
                    json.optDouble("y", 0.5).toFloat(),
                )

                "touch_move" -> injector.touchMove(
                    json.optDouble("x", 0.5).toFloat(),
                    json.optDouble("y", 0.5).toFloat(),
                )

                "touch_up" -> injector.touchUp(
                    json.optDouble("x", 0.5).toFloat(),
                    json.optDouble("y", 0.5).toFloat(),
                )

                "tap" -> injector.tap(
                    json.optDouble("x", 0.5).toFloat(),
                    json.optDouble("y", 0.5).toFloat(),
                )

                "swipe" -> injector.swipe(
                    json.optDouble("x1", 0.5).toFloat(),
                    json.optDouble("y1", 0.5).toFloat(),
                    json.optDouble("x2", 0.5).toFloat(),
                    json.optDouble("y2", 0.5).toFloat(),
                    json.optLong("duration_ms", 200L),
                )

                "key" -> injector.keyAction(json.optString("action"))
            }
        }.onFailure { err ->
            System.err.println("[DragonGlassServer] Control error: ${err.message}")
        }
    }
}
