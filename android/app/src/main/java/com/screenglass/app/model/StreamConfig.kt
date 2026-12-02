package com.screenglass.app.model

enum class ConnectionMode(val wireValue: String) {
    WIFI("wifi"),
    USB("usb"),
    BLUETOOTH("bluetooth"),
}

data class StreamConfig(
    val host: String = "127.0.0.1",
    val port: Int = DEFAULT_PORT,
    val width: Int = 1080,
    val height: Int = 1920,
    val fps: Int = 60,
    val bitrateBps: Int = 8_000_000,
    val codec: String = "h264",
    val mode: ConnectionMode = ConnectionMode.WIFI,
    val bluetoothAddress: String? = null,
) {
    companion object {
        const val DEFAULT_PORT = 27183
    }
}

