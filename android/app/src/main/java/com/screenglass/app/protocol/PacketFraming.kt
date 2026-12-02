package com.screenglass.app.protocol

import java.io.EOFException
import java.io.InputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder

enum class PacketType(val code: Byte) {
    HELLO(0x01),
    VIDEO_CONFIG(0x02),
    VIDEO_FRAME(0x03),
    VIDEO_KEYFRAME(0x04),
    PING(0x05),
    STOP(0x06),
    CONTROL(0x07);

    companion object {
        fun fromCode(code: Byte): PacketType? = entries.firstOrNull { it.code == code }
    }
}

data class WirePacket(
    val type: PacketType,
    val payload: ByteArray,
    val timestampUs: Long,
)

/**
 * Codifica y decodifica paquetes del protocolo Screenglass v1 (encabezado de 16 bytes, big-endian).
 * Referencia: docs/protocol.md
 */
object PacketFraming {
    const val PROTOCOL_VERSION: Byte = 1
    const val HEADER_SIZE_BYTES = 16
    private const val MAGIC_0: Byte = 'S'.code.toByte()
    private const val MAGIC_1: Byte = 'G'.code.toByte()
    private const val MAX_CONTROL_PAYLOAD_BYTES = 1 * 1024 * 1024

    fun encodeHeader(
        type: PacketType,
        payloadLength: Int,
        timestampUs: Long = 0L,
    ): ByteArray {
        require(payloadLength >= 0) { "payloadLength must be non-negative" }

        val buffer = ByteBuffer.allocate(HEADER_SIZE_BYTES).order(ByteOrder.BIG_ENDIAN)
        buffer.put(MAGIC_0)
        buffer.put(MAGIC_1)
        buffer.put(PROTOCOL_VERSION)
        buffer.put(type.code)
        buffer.putInt(payloadLength)
        buffer.putLong(timestampUs)
        return buffer.array()
    }

    fun readPacket(input: InputStream): WirePacket {
        val header = readExact(input, HEADER_SIZE_BYTES)
        val buf = ByteBuffer.wrap(header).order(ByteOrder.BIG_ENDIAN)
        val m0 = buf.get()
        val m1 = buf.get()
        val version = buf.get()
        val rawType = buf.get()
        val payloadLength = buf.int
        val timestampUs = buf.long

        if (m0 != MAGIC_0 || m1 != MAGIC_1 || version != PROTOCOL_VERSION) {
            throw IllegalStateException("Encabezado de protocolo inválido")
        }
        val packetType = PacketType.fromCode(rawType)
            ?: throw IllegalStateException("Tipo de paquete desconocido: $rawType")
        if (payloadLength < 0 || payloadLength > MAX_CONTROL_PAYLOAD_BYTES) {
            throw IllegalStateException("Longitud de payload inválida: $payloadLength")
        }

        val payload = if (payloadLength > 0) readExact(input, payloadLength) else ByteArray(0)
        return WirePacket(packetType, payload, timestampUs)
    }

    private fun readExact(input: InputStream, size: Int): ByteArray {
        val out = ByteArray(size)
        var offset = 0
        while (offset < size) {
            val read = input.read(out, offset, size - offset)
            if (read < 0) throw EOFException("Stream finalizado")
            offset += read
        }
        return out
    }
}
