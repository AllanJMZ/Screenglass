package com.screenglass.app.transport

import com.screenglass.app.protocol.PacketType
import com.screenglass.app.protocol.WirePacket
import java.io.Closeable

interface StreamTransport : Closeable {
    fun connect()
    fun sendPacket(type: PacketType, payload: ByteArray, timestampUs: Long = 0L)
    fun startControlReader(onPacket: (WirePacket) -> Unit) {}
    override fun close()
}
