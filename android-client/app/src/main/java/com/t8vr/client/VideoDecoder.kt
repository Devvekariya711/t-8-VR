package com.t8vr.client

import android.media.MediaCodec
import android.media.MediaFormat
import android.util.Log
import android.view.Surface
import java.util.concurrent.atomic.AtomicBoolean

class VideoDecoder(
    private val outputSurface: Surface,
    private val metaRing: FrameMetaRing,
    private val onFormatChanged: ((width: Int, height: Int) -> Unit)? = null,
) {
    private val queueLock = Object()
    private val frameDeque = ArrayDeque<VideoFramePacket>(16)
    private var needKeyframe = true

    private val running = AtomicBoolean(false)
    private val feedLock = Any()
    private val lifecycleLock = Any()
    private var feedThread: Thread? = null
    private var drainThread: Thread? = null
    @Volatile private var codec: MediaCodec? = null
    private var activeIsHevc: Boolean? = null

    @Volatile var decodedFrames: Long = 0L
    @Volatile var videoWidth: Int = 2340
    @Volatile var videoHeight: Int = 1080
    @Volatile var lastDecodeMs: Float = 0f
    @Volatile var videoFps: Float = 0f
    @Volatile var droppedFrames: Long = 0L
    val queuedFrameCount: Int
        get() = synchronized(queueLock) { frameDeque.size }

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
        synchronized(queueLock) {
            frameDeque.clear()
            needKeyframe = true
            queueLock.notifyAll()
        }
        feedThread?.interrupt()
        drainThread?.interrupt()
        feedThread?.join(1500)
        drainThread?.join(1500)
        feedThread = null
        drainThread = null
        releaseCodec()
    }

    fun submitFrame(pkt: VideoFramePacket) {
        if (!running.get()) return
        val isKey = (pkt.flags and Protocol.FLAG_KEYFRAME) != 0
        synchronized(queueLock) {
            if (isKey && frameDeque.size >= 3) {
                droppedFrames += frameDeque.size
                frameDeque.clear()
                needKeyframe = false
            }
            if (frameDeque.size >= 16) {
                droppedFrames += frameDeque.size
                frameDeque.clear()
                if (isKey) {
                    needKeyframe = false
                    frameDeque.addLast(pkt)
                } else {
                    needKeyframe = true
                }
            } else {
                frameDeque.addLast(pkt)
            }
            queueLock.notifyAll()
        }
    }

    fun resetWaitForKeyframe() {
        synchronized(queueLock) {
            droppedFrames += frameDeque.size
            frameDeque.clear()
            needKeyframe = true
            queueLock.notifyAll()
        }
    }

    private fun configureCodecFormat(mime: String, w: Int, h: Int, highPerf: Boolean): MediaFormat =
        MediaFormat.createVideoFormat(mime, w, h).apply {
            if (highPerf) {
                setInteger(MediaFormat.KEY_MAX_WIDTH, 4096)
                setInteger(MediaFormat.KEY_MAX_HEIGHT, 1920)
                setInteger(MediaFormat.KEY_OPERATING_RATE, if (w > 2560) 60 else 120)
                setInteger(MediaFormat.KEY_PRIORITY, 0)
            }
            setInteger(MediaFormat.KEY_LOW_LATENCY, 1)
        }

    private fun startCodecInstance(mime: String, w: Int, h: Int, highPerf: Boolean): MediaCodec {
        val fmt = configureCodecFormat(mime, w, h, highPerf)
        val mc = MediaCodec.createDecoderByType(mime)
        try {
            mc.configure(fmt, outputSurface, null, 0)
            mc.start()
            return mc
        } catch (t: Throwable) {
            try {
                mc.release()
            } catch (_: Throwable) {
            }
            throw t
        }
    }

    private fun ensureCodec(isHevc: Boolean): MediaCodec? = synchronized(feedLock) {
        if (!running.get()) return null
        val current = codec
        if (current != null && activeIsHevc == isHevc) return current

        releaseCodec()
        val mime = if (isHevc) MediaFormat.MIMETYPE_VIDEO_HEVC else MediaFormat.MIMETYPE_VIDEO_AVC
        // Configure at <= 2340x1080 baseline first (Exynos C2 scales dynamically on SPS/VPS)
        // and fall back cleanly to safe conservative flags if device rejects highPerf configure.
        val initW = videoWidth.coerceIn(320, 2340)
        val initH = videoHeight.coerceIn(240, 1080)
        var usedW = initW
        var usedH = initH
        val mc = try {
            startCodecInstance(mime, initW, initH, highPerf = true)
        } catch (firstErr: Throwable) {
            Log.w("T8VR", "MediaCodec highPerf init failed (${firstErr.message}); retrying safe 1080p init")
            usedW = 2340
            usedH = 1080
            try {
                Thread.sleep(40)
            } catch (_: InterruptedException) {
            }
            startCodecInstance(mime, usedW, usedH, highPerf = false)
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
        Log.i("T8VR", "MediaCodec started: name=${mc.name} mime=$mime ${usedW}x${usedH}")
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
            var pkt: VideoFramePacket? = null
            synchronized(queueLock) {
                while (running.get() && frameDeque.isEmpty()) {
                    try {
                        queueLock.wait(50)
                    } catch (_: InterruptedException) {
                        return
                    }
                }
                if (!running.get()) return
                while (frameDeque.isNotEmpty()) {
                    val cand = frameDeque.removeFirst()
                    val candKey = (cand.flags and Protocol.FLAG_KEYFRAME) != 0
                    if (needKeyframe && !candKey) {
                        continue
                    }
                    needKeyframe = false
                    pkt = cand
                    break
                }
            }
            val framePkt = pkt ?: continue
            val isKey = (framePkt.flags and Protocol.FLAG_KEYFRAME) != 0
            val isHevc = (framePkt.flags and Protocol.FLAG_CODEC_HEVC) != 0

            try {
                val mc = ensureCodec(isHevc) ?: continue
                var idx = -1
                var retries = 0
                while (running.get() && retries < 15) {
                    val disrupted = synchronized(queueLock) { needKeyframe }
                    if (disrupted && !isKey) break
                    idx = mc.dequeueInputBuffer(20_000)
                    if (idx >= 0) break
                    retries += 1
                }
                if (idx >= 0) {
                    val buf = mc.getInputBuffer(idx)
                    if (buf != null) {
                        buf.clear()
                        buf.put(framePkt.payload)
                        metaRing.put(framePkt)
                        val ptsUs = framePkt.frameId.toLong() * 10_000L
                        val cFlags = if (isKey) MediaCodec.BUFFER_FLAG_KEY_FRAME else 0
                        mc.queueInputBuffer(idx, 0, framePkt.payload.size, ptsUs, cFlags)
                    }
                } else {
                    Log.w("T8VR", "MediaCodec overloaded — resyncing at next keyframe")
                    resetWaitForKeyframe()
                    synchronized(feedLock) {
                        if (codec === mc) {
                            try {
                                mc.flush()
                            } catch (_: Exception) {
                            }
                        }
                    }
                }
            } catch (e: Exception) {
                Log.e("T8VR", "MediaCodec feed error (${e.javaClass.simpleName}): ${e.message}")
                releaseCodec()
                if (isKey) {
                    synchronized(queueLock) {
                        if (frameDeque.isEmpty()) {
                            frameDeque.addFirst(framePkt)
                            needKeyframe = false
                        } else {
                            needKeyframe = true
                        }
                    }
                } else {
                    resetWaitForKeyframe()
                }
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
                    decodedFrames++
                    if (decodedFrames > 3) {
                        metaRing.find(frameId)?.let { entry ->
                            val decMs = (nowNs - entry.recvDoneNs) / 1_000_000f
                            lastDecodeMs = if (lastDecodeMs == 0f) decMs else lastDecodeMs * 0.85f + decMs * 0.15f
                        }
                    }
                    mc.releaseOutputBuffer(outIdx, true)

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
