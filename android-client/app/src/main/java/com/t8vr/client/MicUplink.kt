package com.t8vr.client

import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.os.Process
import android.os.SystemClock
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger
import kotlin.math.abs
import kotlin.math.sqrt

/**
 * Pure-JVM mono IMA-ADPCM encoder matching `pc-host/voice_whisper.py:decode_ima_adpcm_mono`.
 *
 * Output wire layout:
 * - 4-byte little-endian `<hBB` header: `[int16 pred, uint8 step_idx (0..88), uint8 reserved=0]`
 * - `ceil(count / 2)` packed nibble bytes, low nibble first (`sample 0 -> bits 0..3`, `sample 1 -> bits 4..7`).
 */
object ImaAdpcmMonoEncoder {
    val INDEX_TABLE = intArrayOf(
        -1, -1, -1, -1, 2, 4, 6, 8,
        -1, -1, -1, -1, 2, 4, 6, 8,
    )

    val STEP_TABLE = intArrayOf(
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

    fun encode(samples: ShortArray, count: Int = samples.size): ByteArray {
        val n = count.coerceIn(0, samples.size)
        if (n == 0) return ByteArray(0)

        var pred = samples[0].toInt()
        val initDiff = if (n > 1) abs(samples[1].toInt() - pred) else 0
        var stepIdx = 0
        while (stepIdx < 88 && STEP_TABLE[stepIdx] < initDiff) {
            stepIdx++
        }

        val nibbleBytes = (n + 1) / 2
        val out = ByteArray(4 + nibbleBytes)
        ByteBuffer.wrap(out, 0, 4).order(ByteOrder.LITTLE_ENDIAN)
            .putShort(pred.toShort())
            .put(stepIdx.toByte())
            .put(0.toByte())

        for (i in 0 until n) {
            val sample = samples[i].toInt()
            val step = STEP_TABLE[stepIdx]
            var diff = sample - pred
            var nib = 0
            if (diff < 0) {
                nib = 8
                diff = -diff
            }
            var delta = step shr 3
            if (diff >= step) {
                nib = nib or 4
                diff -= step
                delta += step
            }
            if (diff >= (step shr 1)) {
                nib = nib or 2
                diff -= step shr 1
                delta += step shr 1
            }
            if (diff >= (step shr 2)) {
                nib = nib or 1
                delta += step shr 2
            }
            pred = (if ((nib and 8) != 0) pred - delta else pred + delta).coerceIn(-32768, 32767)
            stepIdx = (stepIdx + INDEX_TABLE[nib]).coerceIn(0, 88)

            val byteIdx = 4 + (i ushr 1)
            if ((i and 1) == 0) {
                out[byteIdx] = (nib and 0x0F).toByte()
            } else {
                out[byteIdx] = ((out[byteIdx].toInt() and 0x0F) or ((nib and 0x0F) shl 4)).toByte()
            }
        }
        return out
    }

    /** Reference mono decoder matching `pc-host/voice_whisper.py` for round-trip verification. */
    fun decode(payload: ByteArray): ShortArray {
        if (payload.size < 5) return ShortArray(0)
        val hdr = ByteBuffer.wrap(payload, 0, 4).order(ByteOrder.LITTLE_ENDIAN)
        var pred = hdr.short.toInt()
        var stepIdx = (hdr.get().toInt() and 0xFF).coerceIn(0, 88)
        hdr.get()

        val dataBytes = payload.size - 4
        val out = ShortArray(dataBytes * 2)
        for (i in 0 until dataBytes) {
            val b = payload[4 + i].toInt() and 0xFF
            val n0 = b and 0x0F
            val n1 = (b ushr 4) and 0x0F

            for (k in 0..1) {
                val nib = if (k == 0) n0 else n1
                val step = STEP_TABLE[stepIdx]
                var delta = step shr 3
                if ((nib and 4) != 0) delta += step
                if ((nib and 2) != 0) delta += step shr 1
                if ((nib and 1) != 0) delta += step shr 2
                pred = (if ((nib and 8) != 0) pred - delta else pred + delta).coerceIn(-32768, 32767)
                stepIdx = (stepIdx + INDEX_TABLE[nib]).coerceIn(0, 88)
                out[i * 2 + k] = pred.toShort()
            }
        }
        return out
    }
}

/**
 * Pure-JVM normalized RMS voice-activity detector with configurable silence hangover.
 */
class VoiceEnergyVad(
    private val speechThreshold: Float = 0.018f,
    val hangoverMs: Long = 600L,
) {
    data class Decision(
        val active: Boolean,
        val rms: Float,
        val justEnded: Boolean,
    )

    var isActive: Boolean = false
        private set
    private var lastSpeechMs: Long = -1L

    fun reset() {
        isActive = false
        lastSpeechMs = -1L
    }

    fun process(samples: ShortArray, count: Int = samples.size, nowMs: Long): Decision {
        val n = count.coerceIn(0, samples.size)
        val rms = computeRms(samples, n)
        if (rms >= speechThreshold) {
            isActive = true
            lastSpeechMs = nowMs
            return Decision(active = true, rms = rms, justEnded = false)
        }
        if (isActive) {
            if (lastSpeechMs >= 0L && (nowMs - lastSpeechMs) >= hangoverMs) {
                isActive = false
                lastSpeechMs = -1L
                return Decision(active = false, rms = rms, justEnded = true)
            }
            return Decision(active = true, rms = rms, justEnded = false)
        }
        return Decision(active = false, rms = rms, justEnded = false)
    }

    companion object {
        fun computeRms(samples: ShortArray, count: Int = samples.size): Float {
            val n = count.coerceIn(0, samples.size)
            if (n == 0) return 0f
            var sumSq = 0.0
            for (i in 0 until n) {
                val norm = samples[i].toDouble() / 32768.0
                sumSq += norm * norm
            }
            return sqrt(sumSq / n.toDouble()).toFloat()
        }
    }
}

/**
 * 16 kHz mono mic uplink (`VOICE_RECOGNITION` + IMA-ADPCM) multiplexed over `NetClient` (`VRU1`).
 *
 * Modes:
 * - `"off"`: zero threads, zero `AudioRecord`, zero network bytes
 * - `"ptt"`: streams only while `setPttActive(true)` is held; sends `UPLINK_FLAG_END` on release
 * - `"vad"`: drops silence frames (0 bytes sent) and sends `UPLINK_FLAG_END` on 600 ms hangover expiry
 */
class MicUplink(
    private val netClient: NetClient,
    private val onError: ((String) -> Unit)? = null,
) {
    companion object {
        const val SAMPLE_RATE_HZ = 16_000
        const val CHUNK_SAMPLES = 640 // 40 ms at 16 kHz
        const val MODE_OFF = "off"
        const val MODE_PTT = "ptt"
        const val MODE_VAD = "vad"
    }

    private val running = AtomicBoolean(false)
    private val seqCounter = AtomicInteger(1)
    private val stateLock = Object()
    private val vad = VoiceEnergyVad(hangoverMs = 600L)

    @Volatile var mode: String = MODE_OFF
        private set
    @Volatile var pttActive: Boolean = false
        private set
    @Volatile private var pendingPttEnd: Boolean = false
    @Volatile private var shouldRun: Boolean = false
    @Volatile private var worker: Thread? = null
    @Volatile private var audioRecord: AudioRecord? = null

    val isRunning: Boolean
        get() = running.get()

    fun setMode(newMode: String) {
        val norm = when (newMode) {
            MODE_PTT -> MODE_PTT
            MODE_VAD -> MODE_VAD
            else -> MODE_OFF
        }
        val prev = mode
        if (prev == norm) return
        mode = norm
        if (norm == MODE_OFF) {
            if (pttActive || pendingPttEnd || (prev == MODE_VAD && vad.isActive)) {
                netClient.submitUplink(
                    streamKind = Protocol.UPLINK_KIND_MIC_ADPCM,
                    flags = Protocol.UPLINK_FLAG_END,
                    seq = seqCounter.getAndIncrement(),
                    payload = ByteArray(0),
                    tsNs = System.nanoTime(),
                )
            }
            pttActive = false
            pendingPttEnd = false
            vad.reset()
            stopCaptureThread()
        } else {
            if (prev == MODE_PTT && pttActive) {
                pttActive = false
            }
            vad.reset()
            if (shouldRun && !running.get()) {
                startCaptureThread()
            }
        }
    }

    fun setPttActive(active: Boolean) {
        val wasActive = pttActive
        pttActive = active
        if (wasActive && !active && mode == MODE_PTT) {
            pendingPttEnd = true
            // Emit end-of-utterance immediately if capture loop is not currently writing one,
            // or let the capture loop drain if active.
            if (!running.get()) {
                pendingPttEnd = false
                netClient.submitUplink(
                    streamKind = Protocol.UPLINK_KIND_MIC_ADPCM,
                    flags = Protocol.UPLINK_FLAG_END,
                    seq = seqCounter.getAndIncrement(),
                    payload = ByteArray(0),
                    tsNs = System.nanoTime(),
                )
            }
        }
    }

    fun start() {
        shouldRun = true
        if (mode == MODE_OFF) return
        startCaptureThread()
    }

    fun stop() {
        shouldRun = false
        pttActive = false
        pendingPttEnd = false
        vad.reset()
        stopCaptureThread()
    }

    private fun startCaptureThread() {
        synchronized(stateLock) {
            if (mode == MODE_OFF || !shouldRun) return
            if (!running.compareAndSet(false, true)) return
            worker = Thread({ captureLoop() }, "MicUplinkThread").apply { start() }
        }
    }

    private fun stopCaptureThread() {
        synchronized(stateLock) {
            running.set(false)
            val rec = audioRecord
            audioRecord = null
            if (rec != null) {
                try {
                    rec.stop()
                } catch (_: Throwable) {
                }
                try {
                    rec.release()
                } catch (_: Throwable) {
                }
            }
            val t = worker
            worker = null
            t?.interrupt()
            if (t != null && t !== Thread.currentThread()) {
                try {
                    t.join(400)
                } catch (_: InterruptedException) {
                }
            }
        }
    }

    private fun captureLoop() {
        try {
            Process.setThreadPriority(Process.THREAD_PRIORITY_AUDIO)
        } catch (_: Throwable) {
        }

        val minBuf = try {
            AudioRecord.getMinBufferSize(
                SAMPLE_RATE_HZ,
                AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT,
            )
        } catch (_: Throwable) {
            -1
        }
        val bufBytes = (if (minBuf > 0) minBuf * 2 else CHUNK_SAMPLES * 4).coerceAtLeast(CHUNK_SAMPLES * 4)

        val rec = try {
            AudioRecord(
                MediaRecorder.AudioSource.VOICE_RECOGNITION,
                SAMPLE_RATE_HZ,
                AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT,
                bufBytes,
            )
        } catch (se: SecurityException) {
            running.set(false)
            onError?.invoke("Mic permission required")
            return
        } catch (t: Throwable) {
            running.set(false)
            onError?.invoke("Mic unavailable: ${t.message ?: "init failed"}")
            return
        }

        if (rec.state != AudioRecord.STATE_INITIALIZED) {
            try {
                rec.release()
            } catch (_: Throwable) {
            }
            running.set(false)
            onError?.invoke("Mic initialization failed")
            return
        }

        audioRecord = rec
        try {
            rec.startRecording()
        } catch (se: SecurityException) {
            running.set(false)
            try {
                rec.release()
            } catch (_: Throwable) {
            }
            audioRecord = null
            onError?.invoke("Mic permission required")
            return
        } catch (t: Throwable) {
            running.set(false)
            try {
                rec.release()
            } catch (_: Throwable) {
            }
            audioRecord = null
            onError?.invoke("Mic start failed: ${t.message ?: "error"}")
            return
        }

        val pcm = ShortArray(CHUNK_SAMPLES)
        var wasVadActive = false
        try {
            while (running.get() && shouldRun && mode != MODE_OFF) {
                val read = rec.read(pcm, 0, CHUNK_SAMPLES)
                if (read <= 0) {
                    if (read < 0) break
                    continue
                }
                val tsNs = System.nanoTime()
                val nowMs = SystemClock.uptimeMillis()
                when (mode) {
                    MODE_PTT -> {
                        if (pttActive) {
                            val encoded = ImaAdpcmMonoEncoder.encode(pcm, read)
                            val endFlag = if (pendingPttEnd) {
                                pendingPttEnd = false
                                Protocol.UPLINK_FLAG_END
                            } else {
                                0
                            }
                            netClient.submitUplink(
                                streamKind = Protocol.UPLINK_KIND_MIC_ADPCM,
                                flags = Protocol.UPLINK_FLAG_PTT or endFlag,
                                seq = seqCounter.getAndIncrement(),
                                payload = encoded,
                                tsNs = tsNs,
                            )
                        } else if (pendingPttEnd) {
                            pendingPttEnd = false
                            val encoded = ImaAdpcmMonoEncoder.encode(pcm, read)
                            netClient.submitUplink(
                                streamKind = Protocol.UPLINK_KIND_MIC_ADPCM,
                                flags = Protocol.UPLINK_FLAG_END,
                                seq = seqCounter.getAndIncrement(),
                                payload = encoded,
                                tsNs = tsNs,
                            )
                        }
                    }
                    MODE_VAD -> {
                        val dec = vad.process(pcm, read, nowMs)
                        if (dec.active) {
                            wasVadActive = true
                            val encoded = ImaAdpcmMonoEncoder.encode(pcm, read)
                            netClient.submitUplink(
                                streamKind = Protocol.UPLINK_KIND_MIC_ADPCM,
                                flags = 0,
                                seq = seqCounter.getAndIncrement(),
                                payload = encoded,
                                tsNs = tsNs,
                            )
                        } else if (dec.justEnded && wasVadActive) {
                            wasVadActive = false
                            val encoded = ImaAdpcmMonoEncoder.encode(pcm, read)
                            netClient.submitUplink(
                                streamKind = Protocol.UPLINK_KIND_MIC_ADPCM,
                                flags = Protocol.UPLINK_FLAG_END,
                                seq = seqCounter.getAndIncrement(),
                                payload = encoded,
                                tsNs = tsNs,
                            )
                        }
                    }
                }
            }
        } catch (_: SecurityException) {
            onError?.invoke("Mic permission revoked")
        } catch (_: Throwable) {
        } finally {
            running.set(false)
            if (audioRecord === rec) {
                audioRecord = null
            }
            try {
                rec.stop()
            } catch (_: Throwable) {
            }
            try {
                rec.release()
            } catch (_: Throwable) {
            }
        }
    }
}
