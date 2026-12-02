package com.screenglass.app.transport

import android.os.Build
import org.json.JSONObject
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetAddress
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Envía anuncios UDP periódicos en la red local para que Screenglass PC
 * detecte este teléfono automáticamente por Wi-Fi antes incluso de iniciar el reflejo.
 */
class DiscoveryBeacon(
    private val deviceId: String,
    private val streamPortProvider: () -> Int,
    private val isStreamingProvider: () -> Boolean,
) {
    private val running = AtomicBoolean(false)
    private var thread: Thread? = null

    fun start() {
        if (!running.compareAndSet(false, true)) return
        thread = Thread(::beaconLoop, "Screenglass-Beacon").apply {
            isDaemon = true
            start()
        }
    }

    fun stop() {
        if (!running.compareAndSet(true, false)) return
        thread?.interrupt()
        thread = null
    }

    private fun beaconLoop() {
        val broadcastAddress = runCatching { InetAddress.getByName("255.255.255.255") }.getOrNull() ?: return
        val deviceName = "${Build.MANUFACTURER} ${Build.MODEL}".trim()

        var socket: DatagramSocket? = null
        try {
            socket = DatagramSocket().apply {
                broadcast = true
            }
            while (running.get()) {
                val payload = JSONObject().apply {
                    put("app", "screenglass")
                    put("version", 1)
                    put("device_id", deviceId)
                    put("name", deviceName)
                    put("streaming", isStreamingProvider())
                    put("port", streamPortProvider())
                }.toString().toByteArray(Charsets.UTF_8)

                val packet = DatagramPacket(payload, payload.size, broadcastAddress, DISCOVERY_PORT)
                runCatching { socket.send(packet) }

                try {
                    Thread.sleep(BEACON_INTERVAL_MS)
                } catch (_: InterruptedException) {
                    break
                }
            }
        } catch (_: Throwable) {
            // Ignorar si no hay red Wi-Fi activa
        } finally {
            runCatching { socket?.close() }
        }
    }

    companion object {
        const val DISCOVERY_PORT = 27184
        private const val BEACON_INTERVAL_MS = 2_000L
    }
}

