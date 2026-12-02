package com.screenglass.app.transport

import com.screenglass.app.protocol.PacketFraming
import com.screenglass.app.protocol.PacketType
import com.screenglass.app.protocol.WirePacket
import java.io.BufferedInputStream
import java.io.BufferedOutputStream
import java.net.InetSocketAddress
import java.net.Socket
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Transporte TCP bidireccional usado tanto para red local (Wi-Fi/IP) como para cable USB (vía adb reverse).
 */
class TcpTransport(
    private val host: String,
    private val port: Int,
    private val connectTimeoutMs: Int = 5_000,
) : StreamTransport {

    private var socket: Socket? = null
    private var output: BufferedOutputStream? = null
    private var readerThread: Thread? = null
    private val reading = AtomicBoolean(false)

    override fun connect() {
        val targetHost = this.host
        val targetPort = this.port
        val timeout = this.connectTimeoutMs

        val client = Socket()
        client.tcpNoDelay = true
        client.connect(InetSocketAddress(targetHost, targetPort), timeout)

        socket = client
        output = BufferedOutputStream(client.getOutputStream())
    }

    override fun startControlReader(onPacket: (WirePacket) -> Unit) {
        val activeSocket = socket ?: return
        if (!reading.compareAndSet(false, true)) return

        readerThread = Thread(
            {
                try {
                    val input = BufferedInputStream(activeSocket.getInputStream())
                    while (reading.get() && !activeSocket.isClosed) {
                        val packet = PacketFraming.readPacket(input)
                        onPacket(packet)
                    }
                } catch (_: Throwable) {
                    // El socket se cerró o terminó la sesión
                } finally {
                    reading.set(false)
                }
            },
            "Screenglass-ControlReader",
        ).apply {
            isDaemon = true
            start()
        }
    }

    @Synchronized
    override fun sendPacket(type: PacketType, payload: ByteArray, timestampUs: Long) {
        val stream = checkNotNull(output) { "TcpTransport is not connected" }
        val header = PacketFraming.encodeHeader(type, payload.size, timestampUs)
        stream.write(header)
        if (payload.isNotEmpty()) {
            stream.write(payload)
        }
        stream.flush()
    }

    override fun close() {
        reading.set(false)
        runCatching { output?.close() }
        runCatching { socket?.close() }
        readerThread = null
        output = null
        socket = null
    }
}
