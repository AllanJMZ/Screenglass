# Screenglass Wire Protocol (v1)

Protocolo binario ligero y orientado a baja latencia sobre streams ordenados (**TCP** para Wi-Fi / USB via `adb reverse`, o **RFCOMM** para Bluetooth).

Todos los enteros multi-byte usan **big-endian** (network byte order).

## Encabezado de paquete (16 bytes)

Cada mensaje en el flujo comienza con un encabezado fijo de 16 bytes seguido de `payload_length` bytes:

| Offset | Tamaño | Tipo | Campo | Descripción |
| --- | --- | --- | --- | --- |
| 0 | 2 bytes | ASCII | `magic` | Constante `"SG"` (`0x53 0x47`) |
| 2 | 1 byte | `uint8` | `version` | Versión del protocolo (`1`) |
| 3 | 1 byte | `uint8` | `packet_type` | Tipo de paquete (ver tabla abajo) |
| 4 | 4 bytes | `uint32` | `payload_length` | Longitud en bytes del payload siguiente |
| 8 | 8 bytes | `uint64` | `timestamp_us` | Marca de tiempo de presentación (PTS) en microsegundos |

## Tipos de paquete (`packet_type`)

| Valor | Nombre | Dirección | Payload |
| --- | --- | --- | --- |
| `0x01` | `HELLO` | Android -> PC | JSON UTF-8 con metadata inicial (`device`, `width`, `height`, `fps`, `codec`, `mode`) |
| `0x02` | `VIDEO_CONFIG` | Android -> PC | Datos de configuración del códec (por ejemplo, SPS/PPS para H.264 o VPS/SPS/PPS para H.265 en formato Annex-B) |
| `0x03` | `VIDEO_FRAME` | Android -> PC | Unidad NAL / fotograma codificado (Annex-B). Usar `0x04` si es keyframe (IDR) |
| `0x04` | `VIDEO_KEYFRAME` | Android -> PC | Fotograma clave (IDR) codificado (Annex-B) |
| `0x05` | `PING` | Bidireccional | Vacío o timestamp para medir latencia / keep-alive |
| `0x06` | `STOP` | Bidireccional | Vacío; indica cierre limpio de la sesión |
| `0x07` | `CONTROL` | PC -> Android | JSON UTF-8 con comandos táctiles/teclas (`tap`, `swipe`, `key`) en coordenadas normalizadas `0.0..1.0` |

## Flujo de sesión

1. El receptor en PC abre el socket de escucha (puerto por defecto `27183` en TCP, o servicio SPP en Bluetooth).
2. En modo **USB**, la PC ejecuta `adb reverse tcp:27183 tcp:27183` y el cliente Android se conecta a `127.0.0.1:27183`.
3. Al conectar, el cliente Android envía un paquete `HELLO` con JSON:
   ```json
   {
     "device": "Pixel 8",
     "width": 1080,
     "height": 1920,
     "fps": 60,
     "codec": "h264",
     "mode": "wifi"
   }
   ```
4. Cuando `MediaCodec` entrega `BUFFER_FLAG_CODEC_CONFIG`, Android envía `VIDEO_CONFIG`.
5. Por cada fotograma codificado, Android envía `VIDEO_KEYFRAME` (si `BUFFER_FLAG_KEY_FRAME`) o `VIDEO_FRAME`.
6. Al detener la transmisión, se envía `STOP` y se cierra el socket.

