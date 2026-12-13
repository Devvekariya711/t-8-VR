package com.t8vr.client

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.ImageFormat
import android.graphics.Rect
import android.graphics.YuvImage
import android.hardware.camera2.CameraAccessException
import android.hardware.camera2.CameraCaptureSession
import android.hardware.camera2.CameraCharacteristics
import android.hardware.camera2.CameraDevice
import android.hardware.camera2.CameraManager
import android.hardware.camera2.CaptureRequest
import android.hardware.camera2.params.OutputConfiguration
import android.hardware.camera2.params.SessionConfiguration
import android.media.Image
import android.media.ImageReader
import android.os.Handler
import android.os.HandlerThread
import android.os.SystemClock
import android.view.Surface
import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.concurrent.Executor
import java.util.concurrent.atomic.AtomicInteger
import kotlin.math.min

/**
 * Pure-JVM state machine for automatic dim-room warning with 2000 ms enter/clear hysteresis.
 *
 * - Enters `dimRoom = true` when `luma01 < 0.14f` continuously for `>= 2000 ms`.
 * - Clears `dimRoom = false` when `luma01 >= 0.18f` continuously for `>= 2000 ms`.
 */
class LumaDimStateMachine(
    private val enterThreshold: Float = 0.14f,
    private val clearThreshold: Float = 0.18f,
    private val dwellMs: Long = 2000L,
) {
    @Volatile var dimRoom: Boolean = false
        private set

    private var enterSinceMs: Long = -1L
    private var clearSinceMs: Long = -1L

    fun reset() {
        dimRoom = false
        enterSinceMs = -1L
        clearSinceMs = -1L
    }

    fun computeLumaDimWarning(luma01: Float, nowMs: Long): Boolean {
        if (!luma01.isFinite()) return dimRoom
        if (!dimRoom) {
            clearSinceMs = -1L
            if (luma01 < enterThreshold) {
                if (enterSinceMs < 0L) enterSinceMs = nowMs
                if (nowMs - enterSinceMs >= dwellMs) {
                    dimRoom = true
                    enterSinceMs = -1L
                }
            } else {
                enterSinceMs = -1L
            }
        } else {
            enterSinceMs = -1L
            if (luma01 >= clearThreshold) {
                if (clearSinceMs < 0L) clearSinceMs = nowMs
                if (nowMs - clearSinceMs >= dwellMs) {
                    dimRoom = false
                    clearSinceMs = -1L
                }
            } else {
                clearSinceMs = -1L
            }
        }
        return dimRoom
    }
}

data class CameraPipelineConfig(
    val peekActive: Boolean = false,
    val camBackdropWithImmersion: Boolean = false,
    val handPinchEnabled: Boolean = false,
    val cam6dofEnabled: Boolean = false,
    val maxFps: Int = 20,
    val wifiMode: Boolean = false,
) {
    val anyActive: Boolean
        get() = peekActive || camBackdropWithImmersion || handPinchEnabled || cam6dofEnabled

    val needsPreviewSurface: Boolean
        get() = peekActive || camBackdropWithImmersion

    val needsUplink: Boolean
        get() = handPinchEnabled || cam6dofEnabled
}

fun resolvePassthroughBlend(
    phonePeek: Boolean,
    camMix: Float,
    camBackdrop: Boolean,
    pcImmersion: Float,
): Pair<Float, Int> = when {
    phonePeek -> (if (camMix > 0.01f) camMix else 0.85f).coerceIn(0f, 1f) to 1
    camMix > 0.01f -> camMix.coerceIn(0f, 1f) to 1
    camBackdrop -> (1.0f - pcImmersion).coerceIn(0f, 0.90f) to 0
    else -> 0f to 0
}

/**
 * Shared single-session Camera2 pipeline driving:
 * - Direct local GL passthrough (`SurfaceTexture` -> `VrGlRenderer`) for Peek & F8 Immersion Backdrop
 * - `~1 Hz` strided Y-luma dim-room warning (`zero VRU1` when only Peek/Backdrop active)
 * - Thermal-paced `VRU1` camera uplink (`240x180` JPEG over Wi-Fi/Hand-Pinch, or `160x120` GRAY8 over USB 6DoF-only)
 */
class PhoneCameraPipeline(
    private val context: Context,
    private val netClient: NetClient,
    private val renderer: VrGlRenderer,
    private val onDimRoomChanged: ((Boolean) -> Unit)? = null,
    private val onError: ((String) -> Unit)? = null,
) {
    companion object {
        const val ANALYSIS_WIDTH = 240
        const val ANALYSIS_HEIGHT = 180
        const val GRAY8_WIDTH = 160
        const val GRAY8_HEIGHT = 120
        const val PREVIEW_WIDTH = 640
        const val PREVIEW_HEIGHT = 480
        const val JPEG_QUALITY = 65

        fun encodeGray8HeaderAndY(
            yPlane: ByteBuffer,
            srcW: Int,
            srcH: Int,
            rowStride: Int,
            pixelStride: Int,
            outW: Int = GRAY8_WIDTH,
            outH: Int = GRAY8_HEIGHT,
            reuseBuf: ByteArray? = null,
        ): ByteArray {
            val totalBytes = 4 + outW * outH
            val out = if (reuseBuf != null && reuseBuf.size == totalBytes) reuseBuf else ByteArray(totalBytes)
            ByteBuffer.wrap(out, 0, 4).order(ByteOrder.LITTLE_ENDIAN)
                .putShort(outW.toShort())
                .putShort(outH.toShort())

            val limit = yPlane.limit()
            var dst = 4
            for (dy in 0 until outH) {
                val sy = (dy * srcH) / outH
                val rowBase = sy * rowStride
                for (dx in 0 until outW) {
                    val sx = (dx * srcW) / outW
                    val idx = rowBase + sx * pixelStride
                    out[dst++] = if (idx in 0 until limit) yPlane.get(idx) else 0
                }
            }
            return out
        }
    }

    private val lumaStateMachine = LumaDimStateMachine()
    private val uplinkSeq = AtomicInteger(1)
    private val lock = Object()

    @Volatile var config: CameraPipelineConfig = CameraPipelineConfig()
        private set
    @Volatile private var started = false
    @Volatile private var opening = false

    private var camThread: HandlerThread? = null
    private var camHandler: Handler? = null
    private var cameraDevice: CameraDevice? = null
    private var captureSession: CameraCaptureSession? = null
    private var imageReader: ImageReader? = null
    private var previewSurface: Surface? = null
    private var activeNeedsPreview = false

    private var lastLumaSampleMs = 0L
    private var lastUplinkNs = 0L
    private var nv21Buf = ByteArray(ANALYSIS_WIDTH * ANALYSIS_HEIGHT * 3 / 2)
    private var gray8Buf = ByteArray(4 + GRAY8_WIDTH * GRAY8_HEIGHT)
    private val jpegStream = ByteArrayOutputStream(8192)

    val isDimRoom: Boolean
        get() = lumaStateMachine.dimRoom

    fun computeLumaDimWarning(luma01: Float, nowMs: Long): Boolean =
        lumaStateMachine.computeLumaDimWarning(luma01, nowMs)

    fun start(
        peekActive: Boolean = config.peekActive,
        camBackdropWithImmersion: Boolean = config.camBackdropWithImmersion,
        handPinchEnabled: Boolean = config.handPinchEnabled,
        cam6dofEnabled: Boolean = config.cam6dofEnabled,
        maxFps: Int = config.maxFps,
        wifiMode: Boolean = config.wifiMode,
    ) {
        start(
            CameraPipelineConfig(
                peekActive = peekActive,
                camBackdropWithImmersion = camBackdropWithImmersion,
                handPinchEnabled = handPinchEnabled,
                cam6dofEnabled = cam6dofEnabled,
                maxFps = maxFps,
                wifiMode = wifiMode,
            ),
        )
    }

    fun start(newConfig: CameraPipelineConfig) {
        synchronized(lock) {
            val prev = config
            config = newConfig
            started = true
            if (!newConfig.anyActive) {
                teardownLocked()
                return
            }
            if (cameraDevice == null && !opening) {
                ensureStartedLocked()
            } else if (cameraDevice != null &&
                (prev.needsPreviewSurface != newConfig.needsPreviewSurface || (newConfig.needsPreviewSurface && !activeNeedsPreview))
            ) {
                reconfigureSessionLocked()
            }
        }
    }

    fun updateConfig(
        peekActive: Boolean = config.peekActive,
        camBackdropWithImmersion: Boolean = config.camBackdropWithImmersion,
        handPinchEnabled: Boolean = config.handPinchEnabled,
        cam6dofEnabled: Boolean = config.cam6dofEnabled,
        maxFps: Int = config.maxFps,
        wifiMode: Boolean = config.wifiMode,
    ) {
        updateConfig(
            CameraPipelineConfig(
                peekActive = peekActive,
                camBackdropWithImmersion = camBackdropWithImmersion,
                handPinchEnabled = handPinchEnabled,
                cam6dofEnabled = cam6dofEnabled,
                maxFps = maxFps,
                wifiMode = wifiMode,
            ),
        )
    }

    fun updateConfig(newConfig: CameraPipelineConfig) {
        synchronized(lock) {
            val prev = config
            config = newConfig
            if (!started) return
            if (!newConfig.anyActive) {
                teardownLocked()
                return
            }
            if (cameraDevice == null && !opening) {
                ensureStartedLocked()
            } else if (cameraDevice != null &&
                (prev.needsPreviewSurface != newConfig.needsPreviewSurface || (newConfig.needsPreviewSurface && !activeNeedsPreview))
            ) {
                reconfigureSessionLocked()
            }
        }
    }

    private fun reconfigureSessionLocked() {
        val h = camHandler ?: return
        h.post {
            synchronized(lock) {
                if (started && config.anyActive && cameraDevice != null) {
                    createSessionLocked(cameraDevice!!)
                }
            }
        }
    }

    fun stop() {
        synchronized(lock) {
            started = false
            teardownLocked()
        }
    }

    private fun ensureStartedLocked() {
        if (!started || !config.anyActive || opening || cameraDevice != null) return
        val thread = camThread ?: HandlerThread("T8VrCamera2").also {
            it.start()
            camThread = it
            camHandler = Handler(it.looper)
        }
        val handler = camHandler ?: Handler(thread.looper).also { camHandler = it }

        val cm = try {
            context.getSystemService(Context.CAMERA_SERVICE) as? CameraManager
        } catch (_: Throwable) {
            null
        }
        if (cm == null) {
            onError?.invoke("Camera service unavailable")
            return
        }

        val camId = selectBackCameraId(cm)
        if (camId == null) {
            onError?.invoke("No camera available")
            return
        }

        if (imageReader == null) {
            val reader = ImageReader.newInstance(
                ANALYSIS_WIDTH,
                ANALYSIS_HEIGHT,
                ImageFormat.YUV_420_888,
                2,
            )
            reader.setOnImageAvailableListener({ r -> onImageAvailable(r) }, handler)
            imageReader = reader
        }

        opening = true
        try {
            openCameraDevice(cm, camId, handler)
        } catch (se: SecurityException) {
            opening = false
            teardownLocked()
            onError?.invoke("Camera permission required")
        } catch (cae: CameraAccessException) {
            opening = false
            teardownLocked()
            onError?.invoke("Camera access error: ${cae.reason}")
        } catch (t: Throwable) {
            opening = false
            teardownLocked()
            onError?.invoke("Camera failed: ${t.message ?: "error"}")
        }
    }

    @SuppressLint("MissingPermission")
    private fun openCameraDevice(cm: CameraManager, camId: String, handler: Handler) {
        cm.openCamera(
            camId,
            object : CameraDevice.StateCallback() {
                override fun onOpened(camera: CameraDevice) {
                    synchronized(lock) {
                        opening = false
                        if (!started || !config.anyActive) {
                            try {
                                camera.close()
                            } catch (_: Throwable) {
                            }
                            return
                        }
                        cameraDevice = camera
                        createSessionLocked(camera)
                    }
                }

                override fun onDisconnected(camera: CameraDevice) {
                    synchronized(lock) {
                        opening = false
                        if (cameraDevice === camera) {
                            teardownCameraOnlyLocked()
                        } else {
                            try {
                                camera.close()
                            } catch (_: Throwable) {
                            }
                        }
                    }
                }

                override fun onError(camera: CameraDevice, error: Int) {
                    synchronized(lock) {
                        opening = false
                        if (cameraDevice === camera) {
                            teardownCameraOnlyLocked()
                        } else {
                            try {
                                camera.close()
                            } catch (_: Throwable) {
                            }
                        }
                    }
                    onError?.invoke("Camera device error ($error)")
                }
            },
            handler,
        )
    }

    private fun createSessionLocked(camera: CameraDevice) {
        val reader = imageReader ?: return
        val handler = camHandler ?: return
        try {
            captureSession?.close()
        } catch (_: Throwable) {
        }
        captureSession = null

        val targets = ArrayList<Surface>(2)
        targets.add(reader.surface)

        val wantPreview = config.needsPreviewSurface
        if (wantPreview) {
            val st = renderer.attachCameraSurfaceTexture(PREVIEW_WIDTH, PREVIEW_HEIGHT)
            if (st != null) {
                if (previewSurface == null) {
                    previewSurface = Surface(st)
                }
                previewSurface?.let { targets.add(it) }
            }
            activeNeedsPreview = previewSurface != null
        } else {
            previewSurface?.release()
            previewSurface = null
            renderer.detachCameraSurfaceTexture()
            activeNeedsPreview = false
        }

        val outputs = targets.map { OutputConfiguration(it) }
        val executor = Executor { cmd -> handler.post(cmd) }
        val sessionCb = object : CameraCaptureSession.StateCallback() {
            override fun onConfigured(session: CameraCaptureSession) {
                synchronized(lock) {
                    if (!started || !config.anyActive || cameraDevice !== camera) {
                        try {
                            session.close()
                        } catch (_: Throwable) {
                        }
                        return
                    }
                    captureSession = session
                    try {
                        val reqBuilder = camera.createCaptureRequest(CameraDevice.TEMPLATE_PREVIEW)
                        for (s in targets) {
                            reqBuilder.addTarget(s)
                        }
                        reqBuilder.set(
                            CaptureRequest.CONTROL_AF_MODE,
                            CaptureRequest.CONTROL_AF_MODE_CONTINUOUS_VIDEO,
                        )
                        session.setRepeatingRequest(reqBuilder.build(), null, handler)
                    } catch (t: Throwable) {
                        onError?.invoke("Camera capture start failed: ${t.message ?: "error"}")
                    }
                }
            }

            override fun onConfigureFailed(session: CameraCaptureSession) {
                try {
                    session.close()
                } catch (_: Throwable) {
                }
                onError?.invoke("Camera session configure failed")
            }
        }

        try {
            camera.createCaptureSession(
                SessionConfiguration(
                    SessionConfiguration.SESSION_REGULAR,
                    outputs,
                    executor,
                    sessionCb,
                ),
            )
        } catch (t: Throwable) {
            onError?.invoke("Camera session error: ${t.message ?: "error"}")
        }
    }

    private fun teardownCameraOnlyLocked() {
        try {
            captureSession?.close()
        } catch (_: Throwable) {
        }
        captureSession = null

        try {
            cameraDevice?.close()
        } catch (_: Throwable) {
        }
        cameraDevice = null

        previewSurface?.release()
        previewSurface = null
        renderer.detachCameraSurfaceTexture()
        activeNeedsPreview = false
    }

    private fun teardownLocked() {
        opening = false
        teardownCameraOnlyLocked()

        try {
            imageReader?.close()
        } catch (_: Throwable) {
        }
        imageReader = null

        val thread = camThread
        camThread = null
        camHandler = null
        if (thread != null) {
            thread.quitSafely()
            if (thread !== Thread.currentThread()) {
                try {
                    thread.join(300)
                } catch (_: InterruptedException) {
                }
            }
        }

        val wasDim = lumaStateMachine.dimRoom
        lumaStateMachine.reset()
        if (wasDim) {
            onDimRoomChanged?.invoke(false)
        }
        lastLumaSampleMs = 0L
        lastUplinkNs = 0L
    }

    private fun selectBackCameraId(cm: CameraManager): String? {
        return try {
            val ids = cm.cameraIdList
            for (id in ids) {
                val chars = cm.getCameraCharacteristics(id)
                val facing = chars.get(CameraCharacteristics.LENS_FACING)
                if (facing == CameraCharacteristics.LENS_FACING_BACK) {
                    return id
                }
            }
            ids.firstOrNull()
        } catch (_: Throwable) {
            null
        }
    }

    private fun onImageAvailable(reader: ImageReader) {
        val image: Image = try {
            reader.acquireLatestImage()
        } catch (_: Throwable) {
            null
        } ?: return

        try {
            processImage(image)
        } finally {
            image.close()
        }
    }

    private fun processImage(image: Image) {
        val cfg = config
        if (!started || !cfg.anyActive) return

        val nowMs = SystemClock.uptimeMillis()
        val nowNs = System.nanoTime()

        if (!cfg.needsUplink) {
            // Peek / Backdrop only: sample strided Y-luma at ~1 Hz with ZERO VRU1 uplink.
            if (nowMs - lastLumaSampleMs < 1000L) return
            lastLumaSampleMs = nowMs
            val luma01 = sampleStridedLuma01(image)
            updateDimWarning(luma01, nowMs)
            return
        }

        val effFps = if (cfg.maxFps <= 0) {
            0
        } else if (cfg.wifiMode) {
            min(cfg.maxFps, 15)
        } else {
            min(cfg.maxFps, 20)
        }

        if (effFps <= 0) {
            // Thermal pause (0 fps uplink): keep ~1 Hz dim check if previewing, send 0 VRU1 bytes.
            if (nowMs - lastLumaSampleMs >= 1000L) {
                lastLumaSampleMs = nowMs
                updateDimWarning(sampleStridedLuma01(image), nowMs)
            }
            return
        }

        val minIntervalNs = 1_000_000_000L / effFps.toLong()
        if (lastUplinkNs > 0L && (nowNs - lastUplinkNs) < minIntervalNs) {
            return
        }
        lastUplinkNs = nowNs
        lastLumaSampleMs = nowMs

        val luma01 = sampleStridedLuma01(image)
        val isDim = updateDimWarning(luma01, nowMs)
        val flags = if (isDim) Protocol.UPLINK_FLAG_DIM else 0

        val useGray8 = !cfg.wifiMode && cfg.cam6dofEnabled && !cfg.handPinchEnabled
        if (useGray8) {
            val yPlane = image.planes[0]
            val payload = encodeGray8HeaderAndY(
                yPlane = yPlane.buffer,
                srcW = image.width,
                srcH = image.height,
                rowStride = yPlane.rowStride,
                pixelStride = yPlane.pixelStride,
                outW = GRAY8_WIDTH,
                outH = GRAY8_HEIGHT,
                reuseBuf = gray8Buf,
            )
            gray8Buf = payload
            netClient.submitUplink(
                streamKind = Protocol.UPLINK_KIND_CAM_GRAY8,
                flags = flags,
                seq = uplinkSeq.getAndIncrement(),
                payload = payload,
                tsNs = nowNs,
            )
        } else {
            val jpeg = encodeJpeg(image) ?: return
            if (jpeg.size <= Protocol.UPLINK_MAX_PAYLOAD_BYTES) {
                netClient.submitUplink(
                    streamKind = Protocol.UPLINK_KIND_CAM_JPEG,
                    flags = flags,
                    seq = uplinkSeq.getAndIncrement(),
                    payload = jpeg,
                    tsNs = nowNs,
                )
            }
        }
    }

    private fun updateDimWarning(luma01: Float, nowMs: Long): Boolean {
        val prev = lumaStateMachine.dimRoom
        val cur = lumaStateMachine.computeLumaDimWarning(luma01, nowMs)
        if (cur != prev) {
            onDimRoomChanged?.invoke(cur)
        }
        return cur
    }

    private fun sampleStridedLuma01(image: Image): Float {
        val planes = image.planes
        if (planes.isEmpty()) return 1f
        val yPlane = planes[0]
        val buf = yPlane.buffer
        val w = image.width
        val h = image.height
        val rowStride = yPlane.rowStride
        val pixelStride = yPlane.pixelStride
        val limit = buf.limit()
        var sum = 0L
        var count = 0
        var y = 0
        while (y < h) {
            val rowBase = y * rowStride
            var x = 0
            while (x < w) {
                val idx = rowBase + x * pixelStride
                if (idx in 0 until limit) {
                    sum += (buf.get(idx).toInt() and 0xFF)
                    count++
                }
                x += 8
            }
            y += 8
        }
        if (count == 0) return 1f
        return (sum.toFloat() / (count * 255f)).coerceIn(0f, 1f)
    }

    private fun encodeJpeg(image: Image): ByteArray? {
        val planes = image.planes
        if (planes.size < 3) return null
        val w = image.width
        val h = image.height
        val neededSize = w * h * 3 / 2
        if (nv21Buf.size != neededSize) {
            nv21Buf = ByteArray(neededSize)
        }
        val nv21 = nv21Buf

        val yPlane = planes[0]
        val uPlane = planes[1]
        val vPlane = planes[2]

        val yBuf = yPlane.buffer
        val yRowStride = yPlane.rowStride
        val yPixStride = yPlane.pixelStride
        val yLimit = yBuf.limit()

        var outIdx = 0
        for (row in 0 until h) {
            val rowBase = row * yRowStride
            for (col in 0 until w) {
                val idx = rowBase + col * yPixStride
                nv21[outIdx++] = if (idx in 0 until yLimit) yBuf.get(idx) else 0
            }
        }

        val uBuf = uPlane.buffer
        val vBuf = vPlane.buffer
        val uRowStride = uPlane.rowStride
        val vRowStride = vPlane.rowStride
        val uPixStride = uPlane.pixelStride
        val vPixStride = vPlane.pixelStride
        val uLimit = uBuf.limit()
        val vLimit = vBuf.limit()

        val uvH = h / 2
        val uvW = w / 2
        for (row in 0 until uvH) {
            val uRowBase = row * uRowStride
            val vRowBase = row * vRowStride
            for (col in 0 until uvW) {
                val vIdx = vRowBase + col * vPixStride
                val uIdx = uRowBase + col * uPixStride
                nv21[outIdx++] = if (vIdx in 0 until vLimit) vBuf.get(vIdx) else 128.toByte()
                nv21[outIdx++] = if (uIdx in 0 until uLimit) uBuf.get(uIdx) else 128.toByte()
            }
        }

        jpegStream.reset()
        val yuv = YuvImage(nv21, ImageFormat.NV21, w, h, null)
        if (!yuv.compressToJpeg(Rect(0, 0, w, h), JPEG_QUALITY, jpegStream)) {
            return null
        }
        return jpegStream.toByteArray()
    }
}
