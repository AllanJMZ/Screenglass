package com.screenglass.app.capture

import android.media.MediaCodec
import android.media.MediaCodecInfo
import android.media.MediaFormat
import android.os.Build
import android.os.Bundle
import android.util.Log
import android.view.Surface
import com.screenglass.app.model.StreamConfig
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Encapsula MediaCodec (H.264/AVC) para codificar la Surface virtual de MediaProjection
 * y emitir unidades NAL Annex-B listas para enviarse por red.
 */
class VideoEncoder(
    private val config: StreamConfig,
    private val onEncodedUnit: (data: ByteArray, flags: Int, presentationTimeUs: Long) -> Unit,
    private val onError: (Throwable) -> Unit = {},
) {
    private var codec: MediaCodec? = null
    private var drainThread: Thread? = null
    private val running = AtomicBoolean(false)

    var inputSurface: Surface? = null
        private set

    fun prepare(): Surface {
        val alignedWidth = alignTo16(config.width)
        val alignedHeight = alignTo16(config.height)

        val format = MediaFormat.createVideoFormat(
            MediaFormat.MIMETYPE_VIDEO_AVC,
            alignedWidth,
            alignedHeight,
        ).apply {
            setInteger(
                MediaFormat.KEY_COLOR_FORMAT,
                MediaCodecInfo.CodecCapabilities.COLOR_FormatSurface,
            )
            setInteger(MediaFormat.KEY_BIT_RATE, config.bitrateBps)
            setInteger(MediaFormat.KEY_FRAME_RATE, config.fps)
            setInteger(MediaFormat.KEY_I_FRAME_INTERVAL, 1)
            setLong(MediaFormat.KEY_REPEAT_PREVIOUS_FRAME_AFTER, 100_000L)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                setInteger(MediaFormat.KEY_LOW_LATENCY, 1)
            }
        }

        val encoder = MediaCodec.createEncoderByType(MediaFormat.MIMETYPE_VIDEO_AVC)
        encoder.configure(format, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE)
        val surface = encoder.createInputSurface()

        codec = encoder
        inputSurface = surface
        return surface
    }

    fun start() {
        val encoder = checkNotNull(codec) { "Call prepare() before start()" }
        if (!running.compareAndSet(false, true)) return

        encoder.start()
        drainThread = Thread(::drainLoop, "Screenglass-Encoder").apply {
            priority = Thread.MAX_PRIORITY
            start()
        }
    }

    /** Solicita un keyframe (IDR) inmediato, útil al iniciar una grabación en la PC. */
    fun requestKeyFrame() {
        val encoder = codec ?: return
        val params = Bundle().apply {
            putInt(MediaCodec.PARAMETER_KEY_REQUEST_SYNC_FRAME, 0)
        }
        runCatching { encoder.setParameters(params) }
    }

    fun stop() {
        if (!running.compareAndSet(true, false) && codec == null) return

        runCatching { codec?.signalEndOfInputStream() }
        runCatching { drainThread?.join(1_500L) }
        drainThread = null

        runCatching { codec?.stop() }
        runCatching { codec?.release() }
        runCatching { inputSurface?.release() }

        codec = null
        inputSurface = null
    }

    private fun drainLoop() {
        val encoder = codec ?: return
        val bufferInfo = MediaCodec.BufferInfo()

        try {
            while (running.get()) {
                val outputIndex = encoder.dequeueOutputBuffer(bufferInfo, DEQUEUE_TIMEOUT_US)
                when {
                    outputIndex >= 0 -> {
                        try {
                            val outputBuffer = encoder.getOutputBuffer(outputIndex)
                            if (outputBuffer != null && bufferInfo.size > 0) {
                                outputBuffer.position(bufferInfo.offset)
                                outputBuffer.limit(bufferInfo.offset + bufferInfo.size)
                                val bytes = ByteArray(bufferInfo.size)
                                outputBuffer.get(bytes)
                                onEncodedUnit(bytes, bufferInfo.flags, bufferInfo.presentationTimeUs)
                            }
                        } finally {
                            encoder.releaseOutputBuffer(outputIndex, false)
                        }

                        if ((bufferInfo.flags and MediaCodec.BUFFER_FLAG_END_OF_STREAM) != 0) {
                            break
                        }
                    }

                    outputIndex == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED -> {
                        Log.d(TAG, "Encoder output format changed: ${encoder.outputFormat}")
                    }

                    outputIndex == MediaCodec.INFO_TRY_AGAIN_LATER -> {
                        // Sin frame listo todavía; continuar iterando mientras running sea true
                    }
                }
            }
        } catch (t: Throwable) {
            if (running.get()) {
                Log.e(TAG, "Error en bucle de codificación H.264", t)
                onError(t)
            }
        }
    }

    companion object {
        private const val TAG = "ScreenglassEncoder"
        private const val DEQUEUE_TIMEOUT_US = 10_000L

        fun alignTo16(value: Int): Int {
            val clamped = value.coerceAtLeast(16)
            return (clamped / 16) * 16
        }
    }
}
