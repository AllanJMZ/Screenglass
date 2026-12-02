package com.screenglass.app.transport

import com.screenglass.app.protocol.PacketType

/**
 * Esqueleto de transporte Bluetooth RFCOMM (SPP).
 * Se implementará en la fase de soporte Bluetooth con perfil de bitrate reducido.
 */
class BluetoothTransport(
    private val deviceAddress: String,
) : StreamTransport {

    override fun connect() {
        TODO("Implementar conexión RFCOMM (SPP) hacia $deviceAddress")
    }

    override fun sendPacket(type: PacketType, payload: ByteArray, timestampUs: Long) {
        TODO("Enviar paquete enmarcado por socket Bluetooth")
    }

    override fun close() {
        // Liberar BluetoothSocket cuando se implemente
    }
}

