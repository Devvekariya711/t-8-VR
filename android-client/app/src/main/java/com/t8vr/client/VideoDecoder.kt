package com.t8vr.client

import android.media.MediaCodec
import android.media.MediaFormat
import android.util.Log
import android.view.Surface
import java.util.concurrent.ArrayBlockingQueue
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

class VideoDecoder(
    private val outputSurface: Surface,
    private val metaRing: FrameMetaRing,
    private val onFormatChanged: ((width: Int, height: Int) -> Unit)? = null,
) {
    private val inputQueue = ArrayBlockingQueue<VideoFramePacket>(16)
    private val running = AtomicBoolean(false)

    private val feedLock = Any()
    private val lifecycleLock = Any()
    private var feedThread: Thread? = null
    private var drainThread: Thread? = null
    @Volatile private var codec: MediaCodec? = null
    private var activeIsHevc: Boolean? = null
    @Volatile private var gotFirstKeyframe = false

    @Volatile var decodedFrames: Long = 0L
    @Volatile var videoWidth: Int = 2340
    @Volatile var videoHeight: Int = 1080
    @Volatile var lastDecodeMs: Float = 0f
    @Volatile var videoFps: Float = 0f

    private var fpsWindowStartNs = 0L
    private var fpsCount = 0

    fun start() = synchronized(lifecycleLock) {
        if (!running.compareAndSet(false, true)) return
        feedThread = Thread({ feedLoop() }, "DecoderFeedThread").apply {
            priority = Thread.MAX_PRIORITY
            start()
        }
        drainThread = Thread({ drainLoop() }, "DecoderDrainThread").apply {
            priority = Thread.MAX_PRIORITY
            start()
        }
    }

    fun stop() = synchronized(lifecycleLock) {
        if (!running.compareAndSet(true, false)) return
        feedThread?.interrupt()
        drainThread?.interrupt()
        feedThread?.join(1500)
        drainThread?.join(1500)
        feedThread = null
        drainThread = null
        releaseCodec()
        inputQueue.clear()
        gotFirstKeyframe = false
    }

    fun submitFrame(pkt: VideoFramePacket) {
        if (!running.get()) return
        val isKey = (pkt.flags and Protocol.FLAG_KEYFRAME) != 0
        // If queue backs up over Wi-Fi, flush cleanly only at a keyframe boundary so Exynos HEVC never breaks its GOP.
        if (isKey && inputQueue.size >= 3) {
            inputQueue.clear()
        }
        if (!inputQueue.offer(pkt)) {
            inputQueue.clear()
            gotFirstKeyframe = false
            inputQueue.offer(pkt)
        }
    }

    fun resetWaitForKeyframe() {
        gotFirstKeyframe = false
        inputQueue.clear()
    }

    private fun ensureCodec(isHevc: Boolean): MediaCodec? = synchronized(feedLock) {
        if (!running.get()) return null
        val current = codec
        if (current != null && activeIsHevc == isHevc) return current

        releaseCodec()
        val mime = if (isHevc) MediaFormat.MIMETYPE_VIDEO_HEVC else MediaFormat.MIMETYPE_VIDEO_AVC
        val fmt = MediaFormat.createVideoFormat(mime, videoWidth, videoHeight).apply {
            setInteger(MediaFormat.KEY_MAX_WIDTH, 4096)
            setInteger(MediaFormat.KEY_MAX_HEIGHT, 1920)
            setInteger(MediaFormat.KEY_LOW_LATENCY, 1)
            setInteger(MediaFormat.KEY_OPERATING_RATE, 120)
            setInteger(MediaFormat.KEY_PRIORITY, 0)
        }
        val mc = MediaCodec.createDecoderByType(mime)
        try {
            mc.configure(fmt, outputSurface, null, 0)
            mc.start()
        } catch (t: Throwable) {
            try {
                mc.release()
            } catch (_: Throwable) {
            }
            throw t
        }
        if (!running.get()) {
            try {
                mc.stop()
            } catch (_: Throwable) {
            }
            try {
                mc.release()
            } catch (_: Throwable) {
            }
            return null
        }
        Log.i("T8VR", "MediaCodec started: name=${mc.name} mime=$mime ${videoWidth}x${videoHeight}")
        codec = mc
        activeIsHevc = isHevc
        return mc
    }

    private fun releaseCodec() = synchronized(feedLock) {
        val mc = codec
        codec = null
        activeIsHevc = null
        if (mc != null) {
            try {
                mc.stop()
            } catch (_: Exception) {
            }
            try {
                mc.release()
            } catch (_: Exception) {
            }
        }
    }

    private fun feedLoop() {
        while (running.get()) {
            val pkt = try {
                inputQueue.poll(50, TimeUnit.MILLISECONDS)
            } catch (_: InterruptedException) {
                break
            } ?: continue

            val isKey = (pkt.flags and Protocol.FLAG_KEYFRAME) != 0
            val isHevc = (pkt.flags and Protocol.FLAG_CODEC_HEVC) != 0

            if (!gotFirstKeyframe) {
                if (!isKey) continue
                gotFirstKeyframe = true
            }

            try {
                val mc = ensureCodec(isHevc) ?: continue
                val idx = mc.dequeueInputBuffer(20_000)
                if (idx >= 0) {
                    val buf = mc.getInputBuffer(idx)
                    if (buf != null) {
                        buf.clear()
                        buf.put(pkt.payload)
                        metaRing.put(pkt)
                        val ptsUs = pkt.frameId.toLong() * 10_000L
                        val cFlags = if (isKey) MediaCodec.BUFFER_FLAG_KEY_FRAME else 0
                        mc.queueInputBuffer(idx, 0, pkt.payload.size, ptsUs, cFlags)
                    }
                }
            } catch (e: Exception) {
                Log.e("T8VR", "MediaCodec feed error (${e.javaClass.simpleName}): ${e.message}")
                releaseCodec()
                gotFirstKeyframe = false
                try {
                    Thread.sleep(150)
                } catch (_: InterruptedException) {
                    break
                }
            }
        }
    }

    private fun drainLoop() {
        val info = MediaCodec.BufferInfo()
        while (running.get()) {
            val mc = codec
            if (mc == null) {
                try {
                    Thread.sleep(10)
                } catch (_: InterruptedException) {
                    break
                }
                continue
            }
            try {
                val outIdx = mc.dequeueOutputBuffer(info, 10_000)
                if (outIdx >= 0) {
                    val frameId = ((info.presentationTimeUs + 5_000L) / 10_000L).toInt()
                    val nowNs = System.nanoTime()
                    metaRing.find(frameId)?.let { entry ->
                        val decMs = (nowNs - entry.recvDoneNs) / 1_000_000f
                        lastDecodeMs = if (lastDecodeMs == 0f) decMs else lastDecodeMs * 0.85f + decMs * 0.15f
                    }
                    mc.releaseOutputBuffer(outIdx, true)
                    decodedFrames++

                    if (fpsWindowStartNs == 0L) fpsWindowStartNs = nowNs
                    fpsCount++
                    val dt = nowNs - fpsWindowStartNs
                    if (dt >= 1_000_000_000L) {
                        videoFps = fpsCount * 1_000_000_000f / dt
                        fpsCount = 0
                        fpsWindowStartNs = nowNs
                    }
                } else if (outIdx == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED) {
                    val fmt = mc.outputFormat
                    var w = if (fmt.containsKey(MediaFormat.KEY_WIDTH)) fmt.getInteger(MediaFormat.KEY_WIDTH) else videoWidth
                    var h = if (fmt.containsKey(MediaFormat.KEY_HEIGHT)) fmt.getInteger(MediaFormat.KEY_HEIGHT) else videoHeight
                    if (fmt.containsKey("crop-left") && fmt.containsKey("crop-right")) {
                        w = (fmt.getInteger("crop-right") - fmt.getInteger("crop-left") + 1).coerceAtLeast(320)
                    }
                    if (fmt.containsKey("crop-top") && fmt.containsKey("crop-bottom")) {
                        h = (fmt.getInteger("crop-bottom") - fmt.getInteger("crop-top") + 1).coerceAtLeast(240)
                    }
                    videoWidth = w
                    videoHeight = h
                    onFormatChanged?.invoke(videoWidth, videoHeight)
                }
            } catch (_: IllegalStateException) {
                try {
                    Thread.sleep(10)
                } catch (_: InterruptedException) {
                    break
                }
            } catch (_: Exception) {
                try {
                    Thread.sleep(10)
                } catch (_: InterruptedException) {
                    break
                }
            }
        }
    }
}
