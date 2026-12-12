package com.t8vr.client

import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioTrack
import android.os.Build
import android.os.Process
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.concurrent.ArrayBlockingQueue
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.concurrent.thread
import kotlin.math.abs

/**
 * Low-latency 48 kHz stereo PCM16 + IMA-ADPCM downlink sink backed by Android AudioTrack.
 */
object ImaAdpcmDecoder {
    private val INDEX_TABLE = intArrayOf(
        -1, -1, -1, -1, 2, 4, 6, 8,
        -1, -1, -1, -1, 2, 4, 6, 8,
    )
    private val STEP_TABLE = intArrayOf(
        7, 8, 9, 10, 11, 12, 13, 14, 16, 17,
        19, 21, 23, 25, 28, 31, 34, 37, 41, 45,
        50, 55, 60, 66, 73, 80, 88, 97, 107, 118,
        130, 143, 157, 173, 190, 209, 230, 253, 279, 307,
        337, 371, 408, 449, 494, 544, 598, 658, 724, 796,
        876, 963, 1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066,
        2272, 2499, 2749, 3024, 3327, 3660, 4026, 4428, 4871, 5358,
        5894, 6484, 7132, 7845, 8630, 9493, 10442, 11487, 12635, 13899,
        15289, 16818, 18500, 20350, 22385, 24623, 27086, 29794, 32767,
    )

    fun decodeStereo(payload: ByteArray): ShortArray {
        if (payload.size < 9) return ShortArray(0)
        val hdr = ByteBuffer.wrap(payload, 0, 8).order(ByteOrder.LITTLE_ENDIAN)
        var lp = hdr.short.toInt()
        var li = (hdr.get().toInt() and 0xFF).coerceIn(0, 88)
        hdr.get()
        var rp = hdr.short.toInt()
        var ri = (hdr.get().toInt() and 0xFF).coerceIn(0, 88)

        val numFrames = payload.size - 8
        val out = ShortArray(numFrames * 2)
        for (i in 0 until numFrames) {
            val b = payload[8 + i].toInt() and 0xFF
            val nl = b and 0x0F
            val nr = (b ushr 4) and 0x0F

            val stepL = STEP_TABLE[li]
            var deltaL = stepL shr 3
            if ((nl and 4) != 0) deltaL += stepL
            if ((nl and 2) != 0) deltaL += stepL shr 1
            if ((nl and 1) != 0) deltaL += stepL shr 2
            lp = if ((nl and 8) != 0) lp - deltaL else lp + deltaL
            lp = lp.coerceIn(-32768, 32767)
            li = (li + INDEX_TABLE[nl]).coerceIn(0, 88)

            val stepR = STEP_TABLE[ri]
            var deltaR = stepR shr 3
            if ((nr and 4) != 0) deltaR += stepR
            if ((nr and 2) != 0) deltaR += stepR shr 1
            if ((nr and 1) != 0) deltaR += stepR shr 2
            rp = if ((nr and 8) != 0) rp - deltaR else rp + deltaR
            rp = rp.coerceIn(-32768, 32767)
            ri = (ri + INDEX_TABLE[nr]).coerceIn(0, 88)

            out[i * 2] = lp.toShort()
            out[i * 2 + 1] = rp.toShort()
        }
        return out
    }
}

class PhoneAudioSink(
    private val sampleRate: Int = 48000,
) {
    private val running = AtomicBoolean(false)
    private val queue = ArrayBlockingQueue<ShortArray>(8)
    @Volatile private var worker: Thread? = null
    @Volatile private var track: AudioTrack? = null
    @Volatile var enabled: Boolean = true

    fun start() {
        if (!running.compareAndSet(false, true)) return
        val minBuf = AudioTrack.getMinBufferSize(
            sampleRate,
            AudioFormat.CHANNEL_OUT_STEREO,
            AudioFormat.ENCODING_PCM_16BIT,
        ).coerceAtLeast(3840)
        val bufBytes = (minBuf * 2).coerceAtMost(16384)
        val attrs = AudioAttributes.Builder()
            .setUsage(AudioAttributes.USAGE_MEDIA)
            .setContentType(AudioAttributes.CONTENT_TYPE_MOVIE)
            .build()
        val fmt = AudioFormat.Builder()
            .setSampleRate(sampleRate)
            .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
            .setChannelMask(AudioFormat.CHANNEL_OUT_STEREO)
            .build()
        val builder = AudioTrack.Builder()
            .setAudioAttributes(attrs)
            .setAudioFormat(fmt)
            .setBufferSizeInBytes(bufBytes)
            .setTransferMode(AudioTrack.MODE_STREAM)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            builder.setPerformanceMode(AudioTrack.PERFORMANCE_MODE_LOW_LATENCY)
        }
        val audioTrack = builder.build()
        track = audioTrack
        audioTrack.play()

        worker = thread(name = "PhoneAudioPlay") {
            try {
                Process.setThreadPriority(Process.THREAD_PRIORITY_AUDIO)
            } catch (_: Throwable) {
            }
            while (running.get()) {
                val samples = try {
                    queue.poll(25, TimeUnit.MILLISECONDS)
                } catch (_: InterruptedException) {
                    break
                } ?: continue
                if (!enabled || samples.isEmpty()) continue
                var peak = 0
                for (v in samples) {
                    val a = abs(v.toInt())
                    if (a > peak) peak = a
                }
                if (peak == 0 && queue.isEmpty()) continue
                audioTrack.write(samples, 0, samples.size, AudioTrack.WRITE_BLOCKING)
            }
        }
    }

    fun submitPacket(codecFlags: Int, payload: ByteArray) {
        if (!running.get() || !enabled || payload.isEmpty()) return
        val codec = codecFlags and 0xFF
        val shorts = when (codec) {
            Protocol.AUDIO_CODEC_IMA_ADPCM -> ImaAdpcmDecoder.decodeStereo(payload)
            else -> {
                val n = payload.size / 2
                val arr = ShortArray(n)
                ByteBuffer.wrap(payload, 0, n * 2).order(ByteOrder.LITTLE_ENDIAN).asShortBuffer().get(arr)
                arr
            }
        }
        if (shorts.isEmpty()) return
        while (!queue.offer(shorts)) {
            queue.poll()
        }
    }

    fun flush() {
        queue.clear()
        try {
            track?.pause()
            track?.flush()
            track?.play()
        } catch (_: Throwable) {
        }
    }

    fun release() {
        running.set(false)
        worker?.interrupt()
        worker?.join(400)
        worker = null
        queue.clear()
        try {
            track?.pause()
            track?.flush()
            track?.release()
        } catch (_: Throwable) {
        }
        track = null
    }
}
