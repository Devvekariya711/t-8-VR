package com.t8vr.client

import android.graphics.SurfaceTexture
import android.opengl.GLES11Ext
import android.opengl.GLES30
import android.opengl.GLSurfaceView
import android.opengl.GLUtils
import android.opengl.Matrix
import android.os.SystemClock
import android.util.Log
import android.view.Surface
import com.t8vr.client.menu.render.MenuRenderer
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.nio.FloatBuffer
import javax.microedition.khronos.egl.EGLConfig
import javax.microedition.khronos.opengles.GL10
import kotlin.math.tan

class VrGlRenderer(
    private val imuTracker: ImuTracker,
    private val metaRing: FrameMetaRing,
    private val onSurfaceReady: (Surface) -> Unit,
) : GLSurfaceView.Renderer {

    @Volatile var atwEnabled = true
    @Volatile var lensWarpEnabled = true
    @Volatile var predictEnabled = false
    @Volatile var predictLeadSec = 0.006f
    @Volatile var lutEnabled = false
    @Volatile var gridEnabled = false
    @Volatile var casStrength = 0.55f
    @Volatile var softDim = 1.0f
    @Volatile var colorBlindMode = 0 // 0=OFF, 1=Protan, 2=Deutan, 3=Tritan
    @Volatile var videoWidthPx = 2340
    @Volatile var videoHeightPx = 1080
    @Volatile var screenIpdMm = 71.5f
    @Volatile var zoom = 0.87f
    @Volatile var k1 = 0.55f
    @Volatile var k2 = -0.04f
    @Volatile var caOffset = 0.012f
    @Volatile var renderFovDeg = 110.0f
    @Volatile var viewFovDeg = 96.0f
    @Volatile var renderAspect = 1.0f
    @Volatile var pxPerMm = 15.294f
    @Volatile var physicalWidthPx = 0
    @Volatile var physicalHeightPx = 0
    @Volatile var renderScale = 1.0f
    @Volatile var renderFps = 0f
    @Volatile var echoLatencyMs = 0f
    @Volatile var drawSubmitMs = 0f

    val keyboardOverlay = VrKeyboardOverlay()
    val spatialOverlay = SpatialSystemOverlay()
    @Volatile var menuRenderer: MenuRenderer? = null
    var onKeyboardOutcome: ((VrKeyboardOverlay.KeyOutcome) -> Unit)? = null
    var onSpatialAction: ((SpatialSystemOverlay.Action) -> Unit)? = null
    var onCameraSurfaceReady: (() -> Unit)? = null
    private val kbAnchorPose = floatArrayOf(1f, 0f, 0f, 0f)
    private val kbRelRot = FloatArray(9)
    @Volatile private var kbAnchorPending = false
    private var kbTexId = 0
    private var kbUploadedVersion = -1

    private val uiAnchorPose = floatArrayOf(1f, 0f, 0f, 0f)
    private val uiRelRot = FloatArray(9)
    @Volatile private var uiAnchorPending = false
    private var uiTexId = 0
    private var uiUploadedVersion = -1

    private var surfaceTexture: SurfaceTexture? = null
    private var videoSurface: Surface? = null
    private var oesTexId = 0
    private val camLock = Object()
    private var camOesTexId = 0
    @Volatile private var camSurfaceTexture: SurfaceTexture? = null
    @Volatile private var camBlend = 0f
    @Volatile private var camMode = 0
    @Volatile var cameraDisplayRotation = Surface.ROTATION_90
    private val camStMatrix = FloatArray(16)
    private var camHasFrame = false
    private var loggedCamMatrix = false
    private var program = 0
    private var loggedGlError = false

    private var uStMatrixLoc = -1
    private var uCamTexLoc = -1
    private var uCamStMatrixLoc = -1
    private var uCamBlendLoc = -1
    private var uCamModeLoc = -1
    private var uCamEyeConvLoc = -1
    private var uCamRotStepsLoc = -1
    private var uEyeIndexLoc = -1
    private var uAtwEnabledLoc = -1
    private var uLensWarpEnabledLoc = -1
    private var uDeltaRotLoc = -1
    private var uTanRenderLoc = -1
    private var uTanViewLoc = -1
    private var uDistortionLoc = -1
    private var uCenterShiftLoc = -1
    private var uZoomLoc = -1
    private var uEyeAspectLoc = -1
    private var uCaOffsetLoc = -1
    private var uGridEnabledLoc = -1
    private var uCasStrengthLoc = -1
    private var uSoftDimLoc = -1
    private var uCbModeLoc = -1
    private var uTexelStepLoc = -1
    private var uTexLoc = -1
    private var uKbTexLoc = -1
    private var uKbEnabledLoc = -1
    private var uKbRelRotLoc = -1
    private var uKbAimLoc = -1
    private var uKbDwellLoc = -1
    private var uUiTexLoc = -1
    private var uUiEnabledLoc = -1
    private var uUiInteractiveLoc = -1
    private var uUiRelRotLoc = -1
    private var uUiAimLoc = -1
    private var uUiDwellLoc = -1
    private var uUiScaleLoc = -1
    private var uUiAlphaLoc = -1
    private var uUiParentDimLoc = -1
    private var uLutEnabledLoc = -1
    private var uLutGridNLoc = -1
    private var uLutLeftTexLoc = -1
    private var uLutRightTexLoc = -1

    private val lutTexIds = IntArray(2)
    @Volatile private var lutGridN = 0
    @Volatile private var pendingLutGridN = 0
    @Volatile private var pendingLutLeftBytes: ByteArray? = null
    @Volatile private var pendingLutRightBytes: ByteArray? = null

    private var viewW = 2340
    private var viewH = 1080
    private val stMatrix = FloatArray(16)
    private val nowPose = FloatArray(4)
    private val deltaRot = FloatArray(9)

    private var fpsStartNs = 0L
    private var fpsCount = 0
    private var lastMeasuredTsNs = -1L

    private val quadBuf: FloatBuffer = ByteBuffer
        .allocateDirect(4 * 4 * 4)
        .order(ByteOrder.nativeOrder())
        .asFloatBuffer()
        .apply {
            put(
                floatArrayOf(
                    -1f, -1f, 0f, 0f,
                     1f, -1f, 1f, 0f,
                    -1f,  1f, 0f, 1f,
                     1f,  1f, 1f, 1f,
                ),
            )
            position(0)
        }

    override fun onSurfaceCreated(gl: GL10?, config: EGLConfig?) {
        GLES30.glDisable(GLES30.GL_DEPTH_TEST)
        GLES30.glClearColor(0f, 0f, 0f, 1f)

        val texIds = IntArray(1)
        GLES30.glGenTextures(1, texIds, 0)
        oesTexId = texIds[0]
        GLES30.glBindTexture(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, oesTexId)
        GLES30.glTexParameteri(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, GLES30.GL_TEXTURE_MIN_FILTER, GLES30.GL_LINEAR)
        GLES30.glTexParameteri(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, GLES30.GL_TEXTURE_MAG_FILTER, GLES30.GL_LINEAR)
        GLES30.glTexParameteri(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, GLES30.GL_TEXTURE_WRAP_S, GLES30.GL_CLAMP_TO_EDGE)
        GLES30.glTexParameteri(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, GLES30.GL_TEXTURE_WRAP_T, GLES30.GL_CLAMP_TO_EDGE)

        Matrix.setIdentityM(stMatrix, 0)
        val st = SurfaceTexture(oesTexId)
        surfaceTexture = st

        val camIds = IntArray(1)
        GLES30.glGenTextures(1, camIds, 0)
        camOesTexId = camIds[0]
        GLES30.glBindTexture(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, camOesTexId)
        GLES30.glTexParameteri(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, GLES30.GL_TEXTURE_MIN_FILTER, GLES30.GL_LINEAR)
        GLES30.glTexParameteri(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, GLES30.GL_TEXTURE_MAG_FILTER, GLES30.GL_LINEAR)
        GLES30.glTexParameteri(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, GLES30.GL_TEXTURE_WRAP_S, GLES30.GL_CLAMP_TO_EDGE)
        GLES30.glTexParameteri(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, GLES30.GL_TEXTURE_WRAP_T, GLES30.GL_CLAMP_TO_EDGE)
        Matrix.setIdentityM(camStMatrix, 0)

        val kbIds = IntArray(1)
        GLES30.glGenTextures(1, kbIds, 0)
        kbTexId = kbIds[0]
        GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, kbTexId)
        GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_MIN_FILTER, GLES30.GL_LINEAR)
        GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_MAG_FILTER, GLES30.GL_LINEAR)
        GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_WRAP_S, GLES30.GL_CLAMP_TO_EDGE)
        GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_WRAP_T, GLES30.GL_CLAMP_TO_EDGE)
        GLUtils.texImage2D(GLES30.GL_TEXTURE_2D, 0, keyboardOverlay.bitmap, 0)
        kbUploadedVersion = keyboardOverlay.textureVersion

        val uiIds = IntArray(1)
        GLES30.glGenTextures(1, uiIds, 0)
        uiTexId = uiIds[0]
        GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, uiTexId)
        GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_MIN_FILTER, GLES30.GL_LINEAR)
        GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_MAG_FILTER, GLES30.GL_LINEAR)
        GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_WRAP_S, GLES30.GL_CLAMP_TO_EDGE)
        GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_WRAP_T, GLES30.GL_CLAMP_TO_EDGE)
        GLUtils.texImage2D(GLES30.GL_TEXTURE_2D, 0, spatialOverlay.bitmap, 0)
        uiUploadedVersion = spatialOverlay.textureVersion

        GLES30.glGenTextures(2, lutTexIds, 0)
        for (i in 0..1) {
            GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, lutTexIds[i])
            GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_MIN_FILTER, GLES30.GL_NEAREST)
            GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_MAG_FILTER, GLES30.GL_NEAREST)
            GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_WRAP_S, GLES30.GL_CLAMP_TO_EDGE)
            GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_WRAP_T, GLES30.GL_CLAMP_TO_EDGE)
        }

        program = buildProgram(VERT_SRC, FRAG_SRC)
        uStMatrixLoc = GLES30.glGetUniformLocation(program, "u_st_matrix")
        uEyeIndexLoc = GLES30.glGetUniformLocation(program, "u_eye_index")
        uAtwEnabledLoc = GLES30.glGetUniformLocation(program, "u_atw_enabled")
        uLensWarpEnabledLoc = GLES30.glGetUniformLocation(program, "u_lens_warp_enabled")
        uDeltaRotLoc = GLES30.glGetUniformLocation(program, "u_delta_rot")
        uTanRenderLoc = GLES30.glGetUniformLocation(program, "u_tan_render")
        uTanViewLoc = GLES30.glGetUniformLocation(program, "u_tan_view")
        uDistortionLoc = GLES30.glGetUniformLocation(program, "u_distortion")
        uCenterShiftLoc = GLES30.glGetUniformLocation(program, "u_center_shift")
        uZoomLoc = GLES30.glGetUniformLocation(program, "u_zoom")
        uEyeAspectLoc = GLES30.glGetUniformLocation(program, "u_eye_aspect")
        uCaOffsetLoc = GLES30.glGetUniformLocation(program, "u_ca_offset")
        uGridEnabledLoc = GLES30.glGetUniformLocation(program, "u_grid_enabled")
        uCasStrengthLoc = GLES30.glGetUniformLocation(program, "u_cas_strength")
        uSoftDimLoc = GLES30.glGetUniformLocation(program, "u_soft_dim")
        uCbModeLoc = GLES30.glGetUniformLocation(program, "u_cb_mode")
        uTexelStepLoc = GLES30.glGetUniformLocation(program, "u_texel_step")
        uTexLoc = GLES30.glGetUniformLocation(program, "u_tex")
        uKbTexLoc = GLES30.glGetUniformLocation(program, "u_kb_tex")
        uKbEnabledLoc = GLES30.glGetUniformLocation(program, "u_kb_enabled")
        uKbRelRotLoc = GLES30.glGetUniformLocation(program, "u_kb_rel_rot")
        uKbAimLoc = GLES30.glGetUniformLocation(program, "u_kb_aim")
        uKbDwellLoc = GLES30.glGetUniformLocation(program, "u_kb_dwell")
        uUiTexLoc = GLES30.glGetUniformLocation(program, "u_ui_tex")
        uUiEnabledLoc = GLES30.glGetUniformLocation(program, "u_ui_enabled")
        uUiInteractiveLoc = GLES30.glGetUniformLocation(program, "u_ui_interactive")
        uUiRelRotLoc = GLES30.glGetUniformLocation(program, "u_ui_rel_rot")
        uUiAimLoc = GLES30.glGetUniformLocation(program, "u_ui_aim")
        uUiDwellLoc = GLES30.glGetUniformLocation(program, "u_ui_dwell")
        uUiScaleLoc = GLES30.glGetUniformLocation(program, "u_ui_scale")
        uUiAlphaLoc = GLES30.glGetUniformLocation(program, "u_ui_alpha")
        uUiParentDimLoc = GLES30.glGetUniformLocation(program, "u_ui_parent_dim")
        uLutEnabledLoc = GLES30.glGetUniformLocation(program, "u_lut_enabled")
        uLutGridNLoc = GLES30.glGetUniformLocation(program, "u_lut_grid_n")
        uLutLeftTexLoc = GLES30.glGetUniformLocation(program, "u_lut_left")
        uLutRightTexLoc = GLES30.glGetUniformLocation(program, "u_lut_right")
        uCamTexLoc = GLES30.glGetUniformLocation(program, "u_cam_tex")
        uCamStMatrixLoc = GLES30.glGetUniformLocation(program, "u_cam_st_matrix")
        uCamBlendLoc = GLES30.glGetUniformLocation(program, "u_cam_blend")
        uCamModeLoc = GLES30.glGetUniformLocation(program, "u_cam_mode")
        uCamEyeConvLoc = GLES30.glGetUniformLocation(program, "u_cam_eye_conv")
        uCamRotStepsLoc = GLES30.glGetUniformLocation(program, "u_cam_rot_steps")

        GLES30.glUseProgram(program)
        GLES30.glActiveTexture(GLES30.GL_TEXTURE8)
        GLES30.glBindTexture(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, camOesTexId)
        GLES30.glUniform1i(uCamTexLoc, 8)
        GLES30.glActiveTexture(GLES30.GL_TEXTURE0)

        menuRenderer?.initGl()

        videoSurface?.release()
        val surf = Surface(st)
        videoSurface = surf
        onSurfaceReady(surf)
        onCameraSurfaceReady?.invoke()
    }

    fun releaseSurface() {
        detachCameraSurfaceTexture()
        videoSurface?.release()
        videoSurface = null
    }

    fun attachCameraSurfaceTexture(width: Int = 640, height: Int = 480): SurfaceTexture? {
        synchronized(camLock) {
            if (camOesTexId == 0) return null
            camSurfaceTexture?.let { existing ->
                existing.setDefaultBufferSize(width.coerceAtLeast(64), height.coerceAtLeast(64))
                return existing
            }
            val st = SurfaceTexture(camOesTexId)
            st.setDefaultBufferSize(width.coerceAtLeast(64), height.coerceAtLeast(64))
            Matrix.setIdentityM(camStMatrix, 0)
            camHasFrame = false
            loggedCamMatrix = false
            camSurfaceTexture = st
            return st
        }
    }

    fun detachCameraSurfaceTexture() {
        synchronized(camLock) {
            val st = camSurfaceTexture
            camSurfaceTexture = null
            if (st != null) {
                try {
                    st.release()
                } catch (_: Exception) {
                }
            }
            Matrix.setIdentityM(camStMatrix, 0)
            camHasFrame = false
            loggedCamMatrix = false
        }
    }

    fun setCameraPassthroughState(blend: Float, mode: Int) {
        camBlend = blend.coerceIn(0f, 1f)
        camMode = mode.coerceIn(0, 1)
    }

    /** Upload a per-eye bilinear LUT mesh (`pts = [su0, sv0, ...]` length `2 * gridN * gridN`). */
    fun uploadLutMesh(gridN: Int, leftPts: FloatArray, rightPts: FloatArray) {
        if (gridN < 3 || leftPts.size < gridN * gridN * 2 || rightPts.size < gridN * gridN * 2) return
        pendingLutLeftBytes = encodeLutRgba8(gridN, leftPts)
        pendingLutRightBytes = encodeLutRgba8(gridN, rightPts)
        pendingLutGridN = gridN
    }

    fun openKeyboard() {
        kbAnchorPending = true
        keyboardOverlay.resetHover(SystemClock.uptimeMillis())
        keyboardOverlay.visible = true
    }

    fun anchorSpatialUi() {
        uiAnchorPending = true
    }

    fun spatialAnchorQuaternion(): FloatArray =
        menuRenderer?.panelSpace?.anchorArray() ?: uiAnchorPose.copyOf()

    fun triggerSpatialHover(nowMs: Long = SystemClock.uptimeMillis()): SpatialSystemOverlay.Action? {
        return spatialOverlay.onPointerUp(nowMs)
    }

    fun closeKeyboard() {
        keyboardOverlay.visible = false
        kbAnchorPending = false
    }

    fun triggerHoveredKey() {
        if (!keyboardOverlay.visible) return
        val outcome = keyboardOverlay.triggerHovered(SystemClock.uptimeMillis())
        if (outcome != null) {
            onKeyboardOutcome?.invoke(outcome)
        }
    }

    override fun onSurfaceChanged(gl: GL10?, width: Int, height: Int) {
        viewW = width
        viewH = height
    }

    override fun onDrawFrame(gl: GL10?) {
        val nowNs = System.nanoTime()
        if (fpsStartNs == 0L) fpsStartNs = nowNs
        fpsCount++
        val dt = nowNs - fpsStartNs
        if (dt >= 1_000_000_000L) {
            renderFps = fpsCount * 1_000_000_000f / dt
            fpsCount = 0
            fpsStartNs = nowNs
        }

        val st = surfaceTexture ?: return
        try {
            st.updateTexImage()
            st.getTransformMatrix(stMatrix)
        } catch (_: Exception) {
        }

        val activeCamBlend = if (camSurfaceTexture != null) camBlend else 0f
        if (activeCamBlend > 0.01f) {
            synchronized(camLock) {
                val camSt = camSurfaceTexture
                if (camSt != null) {
                    try {
                        camSt.updateTexImage()
                        camSt.getTransformMatrix(camStMatrix)
                        if (camSt.timestamp != 0L) camHasFrame = true
                    } catch (_: Exception) {
                    }
                }
            }
        }

        val tsNs = st.timestamp
        val frameId = ((tsNs + 5_000_000L) / 10_000_000L).toInt()
        val meta = metaRing.find(frameId)
        if (tsNs != lastMeasuredTsNs && meta != null && meta.echoClientTsNs > 0L) {
            lastMeasuredTsNs = tsNs
            val rttMs = (nowNs - meta.echoClientTsNs) / 1_000_000f
            if (rttMs in 0.5f..500f) {
                echoLatencyMs = if (echoLatencyMs == 0f) rttMs else echoLatencyMs * 0.85f + rttMs * 0.15f
            }
        }

        if (atwEnabled && meta != null) {
            if (predictEnabled) {
                imuTracker.getPredictedPose(predictLeadSec.coerceIn(0.002f, 0.025f), nowPose)
            } else {
                imuTracker.getLatestPose(nowPose)
            }
            QuatMath.computeAtwDeltaMat3(
                meta.qw, meta.qx, meta.qy, meta.qz,
                nowPose[0], nowPose[1], nowPose[2], nowPose[3],
                deltaRot,
            )
        } else {
            val mr = menuRenderer
            if (keyboardOverlay.visible || (mr != null && mr.hasAnyVisibleOutput) || (mr == null && spatialOverlay.isVisibleInGl)) {
                imuTracker.getLatestPose(nowPose)
            }
            deltaRot[0] = 1f; deltaRot[1] = 0f; deltaRot[2] = 0f
            deltaRot[3] = 0f; deltaRot[4] = 1f; deltaRot[5] = 0f
            deltaRot[6] = 0f; deltaRot[7] = 0f; deltaRot[8] = 1f
        }

        val nowMs = SystemClock.uptimeMillis()
        val mr = menuRenderer
        if (mr != null) {
            // Effective screen angular pixel density at center under lens zoom
            mr.updatePxPerDeg(((viewH / viewFovDeg) * 0.80f * (zoom / 0.87f)).coerceIn(6.5f, 14.0f))
            mr.update(nowPose, nowMs)
        }
        val kbVis = keyboardOverlay.visible
        var kbAimU = 0.5f
        var kbAimV = 0.5f
        var kbDwellProg = 0f
        if (kbVis) {
            if (kbAnchorPending) {
                kbAnchorPose[0] = nowPose[0]
                kbAnchorPose[1] = nowPose[1]
                kbAnchorPose[2] = nowPose[2]
                kbAnchorPose[3] = nowPose[3]
                kbAnchorPending = false
            }
            QuatMath.computeAtwDeltaMat3(
                kbAnchorPose[0], kbAnchorPose[1], kbAnchorPose[2], kbAnchorPose[3],
                nowPose[0], nowPose[1], nowPose[2], nowPose[3],
                kbRelRot,
            )
            val (au, av, onPanel) = keyboardOverlay.computeAimFromRelRot(kbRelRot)
            kbAimU = au
            kbAimV = av
            val (prog, outcome) = keyboardOverlay.updateAim(au, av, onPanel, nowMs)
            kbDwellProg = prog
            if (outcome != null) {
                onKeyboardOutcome?.invoke(outcome)
            }
            keyboardOverlay.redrawIfNeeded(nowMs)
            if (keyboardOverlay.textureVersion != kbUploadedVersion) {
                GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, kbTexId)
                GLUtils.texSubImage2D(GLES30.GL_TEXTURE_2D, 0, 0, 0, keyboardOverlay.bitmap)
                kbUploadedVersion = keyboardOverlay.textureVersion
            }
        }

        val uiVis = if (mr != null) false else spatialOverlay.isVisibleInGl
        val uiInteractive = if (mr != null) false else spatialOverlay.isInteractive
        var uiAimU = 0.5f
        var uiAimV = 0.5f
        var uiDwellProg = 0f
        if (uiVis) {
            if (uiAnchorPending || !uiInteractive) {
                uiAnchorPose[0] = nowPose[0]
                uiAnchorPose[1] = nowPose[1]
                uiAnchorPose[2] = nowPose[2]
                uiAnchorPose[3] = nowPose[3]
                uiAnchorPending = false
            }
            QuatMath.computeAtwDeltaMat3(
                uiAnchorPose[0], uiAnchorPose[1], uiAnchorPose[2], uiAnchorPose[3],
                nowPose[0], nowPose[1], nowPose[2], nowPose[3],
                uiRelRot,
            )
            // Keep urgent disconnect recovery screen gently recoverable if user looks > 45 deg away.
            if (spatialOverlay.mode == SpatialSystemOverlay.OverlayMode.DISCONNECT && -uiRelRot[8] < 0.70f) {
                uiAnchorPose[0] = nowPose[0]
                uiAnchorPose[1] = nowPose[1]
                uiAnchorPose[2] = nowPose[2]
                uiAnchorPose[3] = nowPose[3]
                QuatMath.computeAtwDeltaMat3(
                    uiAnchorPose[0], uiAnchorPose[1], uiAnchorPose[2], uiAnchorPose[3],
                    nowPose[0], nowPose[1], nowPose[2], nowPose[3],
                    uiRelRot,
                )
            }
            val (uau, uav, onUi) = spatialOverlay.computeAimFromRelRot(uiRelRot)
            uiAimU = uau
            uiAimV = uav
            val (uProg, uiAct) = spatialOverlay.update(uau, uav, onUi, nowMs)
            uiDwellProg = uProg
            if (uiAct != null) {
                onSpatialAction?.invoke(uiAct)
            }
            if (spatialOverlay.textureVersion != uiUploadedVersion) {
                GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, uiTexId)
                GLUtils.texSubImage2D(GLES30.GL_TEXTURE_2D, 0, 0, 0, spatialOverlay.bitmap)
                uiUploadedVersion = spatialOverlay.textureVersion
            }
        }

        val drawT0 = System.nanoTime()
        GLES30.glDisable(GLES30.GL_BLEND)
        GLES30.glClear(GLES30.GL_COLOR_BUFFER_BIT)
        GLES30.glUseProgram(program)

        GLES30.glActiveTexture(GLES30.GL_TEXTURE0)
        GLES30.glBindTexture(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, oesTexId)
        GLES30.glUniform1i(uTexLoc, 0)
        // Always bind u_kb_tex (unit 1) and u_ui_tex (unit 6) so sampler2D never collides with samplerExternalOES (unit 0) or Menu units (2..5).
        GLES30.glActiveTexture(GLES30.GL_TEXTURE1)
        GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, kbTexId)
        GLES30.glUniform1i(uKbTexLoc, 1)
        GLES30.glActiveTexture(GLES30.GL_TEXTURE6)
        GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, uiTexId)
        GLES30.glUniform1i(uUiTexLoc, 6)
        // Always bind u_cam_tex on unit 8 even when u_cam_blend == 0 to prevent Mali-G68 0x502 errors.
        GLES30.glActiveTexture(GLES30.GL_TEXTURE8)
        GLES30.glBindTexture(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, camOesTexId)
        GLES30.glUniform1i(uCamTexLoc, 8)
        GLES30.glActiveTexture(GLES30.GL_TEXTURE0)
        val camRotSteps = cameraRotationSteps(cameraDisplayRotation)
        if (!loggedCamMatrix && camHasFrame && activeCamBlend > 0f && camMode > 0) {
            loggedCamMatrix = true
            Log.i(
                "T8VR_CAM",
                "camRot=$cameraDisplayRotation steps=$camRotSteps stM=${camStMatrix.joinToString(",") { String.format(java.util.Locale.US, "%.3f", it) }}",
            )
        }
        GLES30.glUniformMatrix4fv(uStMatrixLoc, 1, false, stMatrix, 0)
        GLES30.glUniformMatrix4fv(uCamStMatrixLoc, 1, false, camStMatrix, 0)
        GLES30.glUniform1f(uCamBlendLoc, activeCamBlend)
        GLES30.glUniform1i(uCamModeLoc, camMode)
        GLES30.glUniform1i(uCamRotStepsLoc, camRotSteps)
        GLES30.glUniform1i(uAtwEnabledLoc, if (atwEnabled) 1 else 0)
        GLES30.glUniform1i(uLensWarpEnabledLoc, if (lensWarpEnabled) 1 else 0)
        GLES30.glUniformMatrix3fv(uDeltaRotLoc, 1, false, deltaRot, 0)

        val eyeAspect = computeEyeAspect(physicalWidthPx, physicalHeightPx, viewW, viewH)
        val tanViewY = tan(Math.toRadians(viewFovDeg * 0.5)).toFloat()
        val tanViewX = tanViewY * eyeAspect
        val tanRenderY = tan(Math.toRadians(renderFovDeg * 0.5)).toFloat()
        val tanRenderX = tanRenderY * renderAspect

        val halfScreenMm = computeHalfScreenMm(physicalWidthPx, viewW, pxPerMm, renderScale)
        val centerShiftNdc = computeCenterShiftNdc(screenIpdMm, halfScreenMm)

        val pendingL = pendingLutLeftBytes
        val pendingR = pendingLutRightBytes
        val pendingN = pendingLutGridN
        if (pendingN >= 3 && pendingL != null && pendingR != null) {
            pendingLutGridN = 0
            pendingLutLeftBytes = null
            pendingLutRightBytes = null
            lutGridN = pendingN
            GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, lutTexIds[0])
            GLES30.glTexImage2D(
                GLES30.GL_TEXTURE_2D, 0, GLES30.GL_RGBA, pendingN, pendingN, 0,
                GLES30.GL_RGBA, GLES30.GL_UNSIGNED_BYTE, ByteBuffer.wrap(pendingL),
            )
            GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, lutTexIds[1])
            GLES30.glTexImage2D(
                GLES30.GL_TEXTURE_2D, 0, GLES30.GL_RGBA, pendingN, pendingN, 0,
                GLES30.GL_RGBA, GLES30.GL_UNSIGNED_BYTE, ByteBuffer.wrap(pendingR),
            )
        }
        val activeLut = if (lutEnabled && lutGridN >= 3) 1 else 0
        GLES30.glUniform1i(uLutEnabledLoc, activeLut)
        GLES30.glUniform1i(uLutGridNLoc, lutGridN)
        if (activeLut == 1) {
            GLES30.glActiveTexture(GLES30.GL_TEXTURE4)
            GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, lutTexIds[0])
            GLES30.glUniform1i(uLutLeftTexLoc, 4)
            GLES30.glActiveTexture(GLES30.GL_TEXTURE5)
            GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, lutTexIds[1])
            GLES30.glUniform1i(uLutRightTexLoc, 5)
        }

        GLES30.glUniform2f(uTanRenderLoc, tanRenderX, tanRenderY)
        GLES30.glUniform2f(uTanViewLoc, tanViewX, tanViewY)
        GLES30.glUniform2f(uDistortionLoc, k1, k2)
        GLES30.glUniform1f(uCenterShiftLoc, centerShiftNdc)
        GLES30.glUniform1f(uZoomLoc, zoom)
        GLES30.glUniform1f(uEyeAspectLoc, eyeAspect)
        GLES30.glUniform1f(uCaOffsetLoc, caOffset)
        GLES30.glUniform1i(uGridEnabledLoc, if (gridEnabled) 1 else 0)
        GLES30.glUniform1f(uCasStrengthLoc, casStrength)
        GLES30.glUniform1f(uSoftDimLoc, softDim)
        GLES30.glUniform1i(uCbModeLoc, colorBlindMode)
        GLES30.glUniform2f(
            uTexelStepLoc,
            1.0f / videoWidthPx.coerceAtLeast(320),
            1.0f / videoHeightPx.coerceAtLeast(240),
        )
        GLES30.glUniform1i(uKbEnabledLoc, if (kbVis) 1 else 0)
        if (kbVis) {
            GLES30.glActiveTexture(GLES30.GL_TEXTURE1)
            GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, kbTexId)
            GLES30.glUniform1i(uKbTexLoc, 1)
            GLES30.glUniformMatrix3fv(uKbRelRotLoc, 1, false, kbRelRot, 0)
            GLES30.glUniform2f(uKbAimLoc, kbAimU, kbAimV)
            GLES30.glUniform1f(uKbDwellLoc, kbDwellProg)
        }
        GLES30.glUniform1i(uUiEnabledLoc, if (uiVis) 1 else 0)
        GLES30.glUniform1i(uUiInteractiveLoc, if (uiInteractive) 1 else 0)
        if (uiVis) {
            val uiAlpha = spatialOverlay.panelAlpha
            val parentDim = if (uiInteractive) (1.0f - 0.35f * spatialOverlay.panelAlpha) else 1.0f
            GLES30.glActiveTexture(GLES30.GL_TEXTURE6)
            GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, uiTexId)
            GLES30.glUniform1i(uUiTexLoc, 6)
            GLES30.glUniformMatrix3fv(uUiRelRotLoc, 1, false, uiRelRot, 0)
            GLES30.glUniform2f(uUiAimLoc, uiAimU, uiAimV)
            GLES30.glUniform1f(uUiDwellLoc, uiDwellProg)
            GLES30.glUniform1f(uUiScaleLoc, spatialOverlay.panelScale)
            GLES30.glUniform1f(uUiAlphaLoc, uiAlpha)
            GLES30.glUniform1f(uUiParentDimLoc, parentDim)
        } else {
            val menuDim = if (mr != null && mr.isInteractive) 0.78f else 1.0f
            GLES30.glUniform1f(uUiParentDimLoc, menuDim)
        }

        quadBuf.position(0)
        GLES30.glEnableVertexAttribArray(0)
        GLES30.glVertexAttribPointer(0, 2, GLES30.GL_FLOAT, false, 16, quadBuf)
        quadBuf.position(2)
        GLES30.glEnableVertexAttribArray(1)
        GLES30.glVertexAttribPointer(1, 2, GLES30.GL_FLOAT, false, 16, quadBuf)

        val halfW = viewW / 2
        GLES30.glViewport(0, 0, halfW, viewH)
        GLES30.glUniform1i(uEyeIndexLoc, 0)
        GLES30.glUniform1f(uCamEyeConvLoc, -0.014f)
        GLES30.glDrawArrays(GLES30.GL_TRIANGLE_STRIP, 0, 4)

        GLES30.glViewport(halfW, 0, viewW - halfW, viewH)
        GLES30.glUniform1i(uEyeIndexLoc, 1)
        GLES30.glUniform1f(uCamEyeConvLoc, 0.014f)
        GLES30.glDrawArrays(GLES30.GL_TRIANGLE_STRIP, 0, 4)

        GLES30.glDisableVertexAttribArray(0)
        GLES30.glDisableVertexAttribArray(1)

        if (mr != null && mr.prepareFrame()) {
            GLES30.glViewport(0, 0, halfW, viewH)
            mr.drawEye(
                0, tanViewX, tanViewY, k1, k2, zoom, centerShiftNdc,
                eyeAspect, lensWarpEnabled, softDim, colorBlindMode,
            )
            GLES30.glViewport(halfW, 0, viewW - halfW, viewH)
            mr.drawEye(
                1, tanViewX, tanViewY, k1, k2, zoom, centerShiftNdc,
                eyeAspect, lensWarpEnabled, softDim, colorBlindMode,
            )
            GLES30.glActiveTexture(GLES30.GL_TEXTURE0)
        }

        if (!loggedGlError) {
            val err = GLES30.glGetError()
            if (err != GLES30.GL_NO_ERROR) {
                loggedGlError = true
                Log.e("T8VR", "GL draw error: 0x${err.toString(16)}")
            }
        }

        val subMs = (System.nanoTime() - drawT0) / 1_000_000f
        drawSubmitMs = if (drawSubmitMs == 0f) subMs else drawSubmitMs * 0.9f + subMs * 0.1f
    }

    private fun buildProgram(vertSrc: String, fragSrc: String): Int {
        val vs = compileShader(GLES30.GL_VERTEX_SHADER, vertSrc)
        val fs = compileShader(GLES30.GL_FRAGMENT_SHADER, fragSrc)
        val prog = GLES30.glCreateProgram()
        GLES30.glAttachShader(prog, vs)
        GLES30.glAttachShader(prog, fs)
        GLES30.glBindAttribLocation(prog, 0, "a_pos")
        GLES30.glBindAttribLocation(prog, 1, "a_uv")
        GLES30.glLinkProgram(prog)
        val status = IntArray(1)
        GLES30.glGetProgramiv(prog, GLES30.GL_LINK_STATUS, status, 0)
        if (status[0] == 0) {
            Log.e("T8VR", "GL link error: ${GLES30.glGetProgramInfoLog(prog)}")
        }
        return prog
    }

    private fun compileShader(type: Int, src: String): Int {
        val shader = GLES30.glCreateShader(type)
        GLES30.glShaderSource(shader, src)
        GLES30.glCompileShader(shader)
        val status = IntArray(1)
        GLES30.glGetShaderiv(shader, GLES30.GL_COMPILE_STATUS, status, 0)
        if (status[0] == 0) {
            Log.e("T8VR", "GL shader error ($type): ${GLES30.glGetShaderInfoLog(shader)}")
        }
        return shader
    }

    companion object {
        /** Compute physical single-eye aspect ratio invariant under thermal buffer scaling. */
        fun computeEyeAspect(
            physicalWidthPx: Int,
            physicalHeightPx: Int,
            viewW: Int,
            viewH: Int,
        ): Float {
            val usePhys = physicalWidthPx > 0 && physicalHeightPx > 0
            val w = if (usePhys) physicalWidthPx else viewW
            val h = if (usePhys) physicalHeightPx else viewH
            return (w * 0.5f) / h.coerceAtLeast(1)
        }

        /** Compute physical half-display width in mm so SurfaceHolder.setFixedSize never shifts IPD. */
        fun computeHalfScreenMm(
            physicalWidthPx: Int,
            viewW: Int,
            pxPerMm: Float,
            renderScale: Float,
        ): Float {
            val effWidthPx = if (physicalWidthPx > 0) physicalWidthPx else viewW
            val effPxPerMm = if (physicalWidthPx > 0) pxPerMm else (pxPerMm * renderScale.coerceAtLeast(0.25f))
            return (effWidthPx * 0.5f) / effPxPerMm.coerceAtLeast(1f)
        }

        /** Compute per-eye NDC optical center shift from calibrated physical screen IPD in mm. */
        fun computeCenterShiftNdc(screenIpdMm: Float, halfScreenMm: Float): Float {
            return (1.0f - (screenIpdMm / halfScreenMm.coerceAtLeast(1f))).coerceIn(-0.45f, 0.45f)
        }

        /** Encode normalized `[u, v]` mesh points (mapped from `[-0.5 .. +1.5]`) into hi/lo 16-bit RGBA8 bytes. */
        fun encodeLutRgba8(gridN: Int, pts: FloatArray): ByteArray {
            val out = ByteArray(gridN * gridN * 4)
            for (i in 0 until gridN * gridN) {
                val uNorm = ((pts[i * 2] + 0.5f) * 0.5f).coerceIn(0f, 1f)
                val vNorm = ((pts[i * 2 + 1] + 0.5f) * 0.5f).coerceIn(0f, 1f)
                val u16 = (uNorm * 65535f + 0.5f).toInt().coerceIn(0, 65535)
                val v16 = (vNorm * 65535f + 0.5f).toInt().coerceIn(0, 65535)
                out[i * 4 + 0] = ((u16 ushr 8) and 0xFF).toByte()
                out[i * 4 + 1] = (u16 and 0xFF).toByte()
                out[i * 4 + 2] = ((v16 ushr 8) and 0xFF).toByte()
                out[i * 4 + 3] = (v16 and 0xFF).toByte()
            }
            return out
        }

        /** Maps Display Surface.ROTATION_* to camera UV clockwise 90° steps (3 = left 90° / CCW). */
        fun cameraRotationSteps(displayRotation: Int): Int = when (displayRotation) {
            Surface.ROTATION_90 -> 3
            Surface.ROTATION_270 -> 1
            Surface.ROTATION_180 -> 2
            else -> 0
        }

        /** Generate and upload default radial LUT mesh points matching optical parameters. */
        fun generateRadialLutMesh(gridN: Int, k1: Float, k2: Float, zoom: Float, eyeAspect: Float, eyeSign: Float): FloatArray {
            val pts = FloatArray(gridN * gridN * 2)
            val safeZoom = zoom.coerceAtLeast(0.4f)
            val safeAspect = eyeAspect.coerceAtLeast(0.5f)
            val asymX = 0.006f * eyeSign
            var idx = 0
            for (j in 0 until gridN) {
                val v = j.toFloat() / (gridN - 1)
                for (i in 0 until gridN) {
                    val u = i.toFloat() / (gridN - 1)
                    val cu = (u - 0.5f) * 2.0f
                    val cv = (v - 0.5f) * 2.0f
                    val dx = (cu / safeZoom) * safeAspect + asymX
                    val dy = cv / safeZoom
                    val r2 = dx * dx + dy * dy
                    val warp = 1.0f + k1 * r2 + k2 * r2 * r2
                    pts[idx++] = ((cu / safeZoom) * warp * 0.5f + 0.5f).coerceIn(-0.25f, 1.25f)
                    pts[idx++] = ((cv / safeZoom) * warp * 0.5f + 0.5f).coerceIn(-0.25f, 1.25f)
                }
            }
            return pts
        }

        private const val VERT_SRC = """#version 300 es
layout(location = 0) in vec2 a_pos;
layout(location = 1) in vec2 a_uv;
out vec2 v_ndc;
void main() {
    v_ndc = a_pos;
    gl_Position = vec4(a_pos, 0.0, 1.0);
}"""

        private val FRAG_SRC = """#version 300 es
#extension GL_OES_EGL_image_external_essl3 : require
precision highp float;

uniform samplerExternalOES u_tex;
uniform mat4 u_st_matrix;
uniform int u_eye_index;
uniform int u_atw_enabled;
uniform int u_lens_warp_enabled;
uniform mat3 u_delta_rot;
uniform vec2 u_tan_render;
uniform vec2 u_tan_view;
uniform vec2 u_distortion;
uniform float u_center_shift;
uniform float u_zoom;
uniform float u_eye_aspect;
uniform float u_ca_offset;
uniform int u_grid_enabled;
uniform float u_cas_strength;
uniform float u_soft_dim;
uniform int u_cb_mode;
uniform vec2 u_texel_step;
uniform sampler2D u_kb_tex;
uniform int u_kb_enabled;
uniform mat3 u_kb_rel_rot;
uniform vec2 u_kb_aim;
uniform float u_kb_dwell;
uniform sampler2D u_ui_tex;
uniform int u_ui_enabled;
uniform int u_ui_interactive;
uniform mat3 u_ui_rel_rot;
uniform vec2 u_ui_aim;
uniform float u_ui_dwell;
uniform float u_ui_scale;
uniform float u_ui_alpha;
uniform float u_ui_parent_dim;
uniform int u_lut_enabled;
uniform int u_lut_grid_n;
uniform sampler2D u_lut_left;
uniform sampler2D u_lut_right;
uniform samplerExternalOES u_cam_tex;
uniform mat4 u_cam_st_matrix;
uniform float u_cam_blend;
uniform int u_cam_mode;
uniform float u_cam_eye_conv;
uniform int u_cam_rot_steps;

in vec2 v_ndc;
out vec4 frag_color;

vec3 applyColorBlind(vec3 rgb, int mode) {
    if (mode <= 0) {
        return rgb;
    }
    vec3 lms = mat3(
        17.8824,   3.45565, 0.0299566,
        43.5161,  27.1554,  0.184309,
         4.11935,  3.86714, 1.46709
    ) * rgb;
    vec3 sim = lms;
    if (mode == 1) {
        sim.x = 2.02344 * lms.y - 2.52581 * lms.z;
    } else if (mode == 2) {
        sim.y = 0.494207 * lms.x + 1.24827 * lms.z;
    } else {
        sim.z = -0.395913 * lms.x + 0.801109 * lms.y;
    }
    vec3 simRgb = mat3(
         0.080944, -0.0102485, -0.000365294,
        -0.130504,  0.0540193, -0.00412161,
         0.116721, -0.113615,   0.693511
    ) * sim;
    vec3 err = rgb - simRgb;
    vec3 shift = (mode <= 2)
        ? vec3(0.0, 0.7 * err.x + err.y, 0.7 * err.x + err.z)
        : vec3(err.x + 0.7 * err.z, err.y + 0.7 * err.z, 0.0);
    return clamp(rgb + shift, 0.0, 1.0);
}

vec2 decodeLutSample(sampler2D tex, ivec2 coord) {
    vec4 s = texelFetch(tex, coord, 0);
    float u = (s.r * 255.0 * 256.0 + s.g * 255.0) / 65535.0;
    float v = (s.b * 255.0 * 256.0 + s.a * 255.0) / 65535.0;
    return vec2(u, v) * 2.0 - 0.5;
}

vec2 sampleLutMesh(vec2 eye_uv_in, int eye_idx, int n) {
    vec2 clamped = clamp(eye_uv_in, vec2(0.0), vec2(1.0)) * float(n - 1);
    ivec2 i0 = ivec2(floor(clamped));
    i0 = min(i0, ivec2(n - 2));
    vec2 f = clamped - vec2(i0);
    vec2 p00 = (eye_idx == 0) ? decodeLutSample(u_lut_left, i0) : decodeLutSample(u_lut_right, i0);
    vec2 p10 = (eye_idx == 0) ? decodeLutSample(u_lut_left, i0 + ivec2(1, 0)) : decodeLutSample(u_lut_right, i0 + ivec2(1, 0));
    vec2 p01 = (eye_idx == 0) ? decodeLutSample(u_lut_left, i0 + ivec2(0, 1)) : decodeLutSample(u_lut_right, i0 + ivec2(0, 1));
    vec2 p11 = (eye_idx == 0) ? decodeLutSample(u_lut_left, i0 + ivec2(1, 1)) : decodeLutSample(u_lut_right, i0 + ivec2(1, 1));
    return mix(mix(p00, p10, f.x), mix(p01, p11, f.x), f.y);
}

vec2 mapEyeUv(vec2 p_base, float dist_scale, float ch_scale) {
    vec2 p = p_base;
    if (u_lens_warp_enabled == 1 && u_lut_enabled == 1 && u_lut_grid_n >= 3) {
        vec2 su_sv = sampleLutMesh(p_base * 0.5 + 0.5, u_eye_index, u_lut_grid_n);
        p = ((su_sv - 0.5) * 2.0) * ch_scale;
    } else {
        if (u_lens_warp_enabled == 1) {
            p *= dist_scale * ch_scale;
        }
        p /= max(u_zoom, 0.25);
    }

    if (u_atw_enabled == 1) {
        vec3 ray_now = normalize(vec3(p.x * u_tan_view.x, p.y * u_tan_view.y, -1.0));
        vec3 ray_frame = u_delta_rot * ray_now;
        if (ray_frame.z >= -0.05) {
            return vec2(-1.0, -1.0);
        }
        p = vec2(
            ray_frame.x / (-ray_frame.z * u_tan_render.x),
            ray_frame.y / (-ray_frame.z * u_tan_render.y)
        );
    } else {
        p *= (u_tan_view / u_tan_render);
    }
    return p * 0.5 + 0.5;
}

vec4 sampleEye(vec2 eye_uv) {
    if (eye_uv.x < 0.0 || eye_uv.x > 1.0 || eye_uv.y < 0.0 || eye_uv.y > 1.0) {
        return vec4(0.0, 0.0, 0.0, 1.0);
    }
    float eye_lo = float(u_eye_index) * 0.5;
    float eye_hi = eye_lo + 0.5;
    float sbs_u = eye_lo + eye_uv.x * 0.5;
    vec2 st_uv = (u_st_matrix * vec4(sbs_u, eye_uv.y, 0.0, 1.0)).xy;
    return texture(u_tex, st_uv);
}

vec3 casDetail(vec2 eye_uv, vec3 center) {
    if (u_cas_strength <= 0.01) {
        return vec3(0.0);
    }
    float eye_lo = float(u_eye_index) * 0.5 + 0.0004;
    float eye_hi = float(u_eye_index) * 0.5 + 0.5 - 0.0004;
    float sbs_u = float(u_eye_index) * 0.5 + eye_uv.x * 0.5;
    float du = u_texel_step.x;
    float dv = u_texel_step.y;
    vec3 l = texture(u_tex, (u_st_matrix * vec4(max(eye_lo, sbs_u - du), eye_uv.y, 0.0, 1.0)).xy).rgb;
    vec3 r = texture(u_tex, (u_st_matrix * vec4(min(eye_hi, sbs_u + du), eye_uv.y, 0.0, 1.0)).xy).rgb;
    vec3 u = texture(u_tex, (u_st_matrix * vec4(sbs_u, min(0.9996, eye_uv.y + dv), 0.0, 1.0)).xy).rgb;
    vec3 d = texture(u_tex, (u_st_matrix * vec4(sbs_u, max(0.0004, eye_uv.y - dv), 0.0, 1.0)).xy).rgb;

    vec3 mn = min(center, min(min(l, r), min(u, d)));
    vec3 mx = max(center, max(max(l, r), max(u, d)));
    vec3 amp = clamp(min(mn, 1.0 - mx) / max(mx, vec3(0.0001)), 0.0, 1.0);
    float w = -u_cas_strength * 0.14 * sqrt((amp.r + amp.g * 2.0 + amp.b) * 0.25);
    vec3 sharp = clamp((center + w * (l + r + u + d)) / (1.0 + 4.0 * w), 0.0, 1.0);
    return sharp - center;
}

void main() {
    float shift_x = (u_eye_index == 0) ? u_center_shift : -u_center_shift;
    vec2 p_base = vec2(v_ndc.x - shift_x, v_ndc.y);

    float dist_scale = 1.0;
    if (u_lens_warp_enabled == 1) {
        vec2 pm = vec2(p_base.x * u_eye_aspect, p_base.y);
        float r2 = dot(pm, pm);
        dist_scale = 1.0 + u_distortion.x * r2 + u_distortion.y * r2 * r2;
    }

    vec4 col;
    if (u_lens_warp_enabled == 1 && u_ca_offset > 0.0002) {
        vec2 uv_r = mapEyeUv(p_base, dist_scale, 1.0 - u_ca_offset);
        vec2 uv_g = mapEyeUv(p_base, dist_scale, 1.0);
        vec2 uv_b = mapEyeUv(p_base, dist_scale, 1.0 + u_ca_offset);
        if (uv_g.x < 0.0 || uv_g.x > 1.0 || uv_g.y < 0.0 || uv_g.y > 1.0) {
            col = vec4(0.0, 0.0, 0.0, 1.0);
        } else {
            vec3 cg = sampleEye(uv_g).rgb;
            float r = sampleEye(uv_r).r;
            float b = sampleEye(uv_b).b;
            vec3 rgb = vec3(r, cg.g, b) + casDetail(uv_g, cg);
            col = vec4(clamp(rgb, 0.0, 1.0), 1.0);
        }
    } else {
        vec2 uv_c = mapEyeUv(p_base, dist_scale, 1.0);
        col = sampleEye(uv_c);
        if (uv_c.x >= 0.0 && uv_c.x <= 1.0 && uv_c.y >= 0.0 && uv_c.y <= 1.0) {
            col.rgb = clamp(col.rgb + casDetail(uv_c, col.rgb), 0.0, 1.0);
        }
    }

    col.rgb = applyColorBlind(col.rgb, u_cb_mode);

    if (u_cam_blend > 0.01) {
        vec2 p_cam = p_base;
        if (u_lens_warp_enabled == 1) {
            p_cam *= dist_scale;
        }
        p_cam /= max(u_zoom, 0.25);
        vec2 camUv = (p_cam * (u_tan_view / u_tan_render)) * 0.5 + 0.5;
        camUv.x += u_cam_eye_conv;
        vec3 camCol = vec3(0.0);
        if (camUv.x >= 0.0 && camUv.x <= 1.0 && camUv.y >= 0.0 && camUv.y <= 1.0) {
            vec2 rotCamUv = camUv;
            if (u_cam_rot_steps == 1) {
                rotCamUv = vec2(1.0 - camUv.y, camUv.x);
            } else if (u_cam_rot_steps == 2) {
                rotCamUv = vec2(1.0 - camUv.x, 1.0 - camUv.y);
            } else if (u_cam_rot_steps == 3) {
                rotCamUv = vec2(camUv.y, 1.0 - camUv.x);
            }
            vec2 camStUv = (u_cam_st_matrix * vec4(rotCamUv, 0.0, 1.0)).xy;
            camCol = applyColorBlind(texture(u_cam_tex, camStUv).rgb, u_cb_mode);
        }
        float camAlpha = clamp(u_cam_blend, 0.0, 1.0);
        if (u_cam_mode == 0) {
            float bgMask = 1.0 - step(0.03, max(col.r, max(col.g, col.b)));
            col.rgb = mix(col.rgb, camCol, bgMask * camAlpha);
        } else {
            col.rgb = mix(col.rgb, camCol, camAlpha);
        }
    }

    col.rgb *= u_ui_parent_dim;

    // World-locked visionOS-style Glass System UI (Control Center, Optics, Disconnect Recovery, Rim Alerts)
    if (u_ui_enabled == 1) {
        vec2 p_ui = p_base;
        if (u_lens_warp_enabled == 1) {
            p_ui *= dist_scale;
        }
        p_ui /= max(u_zoom, 0.25);
        vec3 ray_now = normalize(vec3(p_ui.x * u_tan_view.x, p_ui.y * u_tan_view.y, -1.0));
        vec3 udir = u_ui_rel_rot * ray_now;
        if (udir.z < -0.05) {
            vec2 hit_xy = udir.xy / (-udir.z);
            float sc = max(u_ui_scale, 0.35);
            vec2 ui_uv = vec2(
                0.5 + (hit_xy.x / (0.5206 * sc)) * 0.5,
                0.5 - ((hit_xy.y - 0.03) / (0.2928 * sc)) * 0.5
            );
            if (ui_uv.x >= 0.0 && ui_uv.x <= 1.0 && ui_uv.y >= 0.0 && ui_uv.y <= 1.0) {
                vec4 ucol = texture(u_ui_tex, ui_uv);
                float ua = ucol.a * u_ui_alpha;
                col.rgb = mix(col.rgb, ucol.rgb, ua);

                if (u_ui_interactive == 1) {
                    vec2 ud = (ui_uv - u_ui_aim) * vec2(1.7778, 1.0);
                    float udist = length(ud);
                    float udot = smoothstep(0.010, 0.0055, udist);
                    col.rgb = mix(col.rgb, vec3(1.0), udot * 0.96 * u_ui_alpha);
                    if (u_ui_dwell > 0.01) {
                        float uring = smoothstep(0.025, 0.020, udist) * smoothstep(0.013, 0.017, udist);
                        float uang = atan(ud.y, ud.x) + 3.14159265;
                        float ufill = step(uang, u_ui_dwell * 6.2831853);
                        col.rgb = mix(col.rgb, vec3(0.36, 0.88, 1.0), uring * ufill * 0.96 * u_ui_alpha);
                    }
                }
            }
        }
    }

    // World-locked stereoscopic Gaze / Dwell Keyboard overlay
    if (u_kb_enabled == 1) {
        vec2 p_kb = p_base;
        if (u_lens_warp_enabled == 1) {
            p_kb *= dist_scale;
        }
        p_kb /= max(u_zoom, 0.25);
        vec3 ray_now = normalize(vec3(p_kb.x * u_tan_view.x, p_kb.y * u_tan_view.y, -1.0));
        vec3 kdir = u_kb_rel_rot * ray_now;
        if (kdir.z < -0.05) {
            vec2 hit_xy = kdir.xy / (-kdir.z);
            vec2 kb_uv = vec2(
                0.5 + (hit_xy.x / 0.62) * 0.5,
                0.5 - ((hit_xy.y - (-0.06)) / 0.27) * 0.5
            );
            if (kb_uv.x >= 0.0 && kb_uv.x <= 1.0 && kb_uv.y >= 0.0 && kb_uv.y <= 1.0) {
                vec4 kcol = texture(u_kb_tex, kb_uv);
                col.rgb = mix(col.rgb, kcol.rgb, kcol.a);

                vec2 d = (kb_uv - u_kb_aim) * vec2(2.327, 1.0);
                float dist = length(d);
                float dot_r = smoothstep(0.011, 0.006, dist);
                col.rgb = mix(col.rgb, vec3(1.0), dot_r * 0.95);
                if (u_kb_dwell > 0.01) {
                    float ring = smoothstep(0.026, 0.021, dist) * smoothstep(0.014, 0.018, dist);
                    float ang = atan(d.y, d.x) + 3.14159265;
                    float fill = step(ang, u_kb_dwell * 6.2831853);
                    col.rgb = mix(col.rgb, vec3(0.25, 0.95, 1.0), ring * fill * 0.95);
                }
            }
        }
    }

    // Head-locked calibration circle, crosshair & optical grid: stays dead-still even with ATW:ON.
    if (u_grid_enabled == 1) {
        vec2 p_grid = p_base;
        if (u_lens_warp_enabled == 1) {
            p_grid *= dist_scale;
        }
        p_grid /= max(u_zoom, 0.25);
        vec2 p_eye = p_grid * (u_tan_view / u_tan_render);
        vec2 m = vec2(p_grid.x * u_eye_aspect, p_grid.y) * (u_tan_view.y / u_tan_render.y);
        float inside = step(abs(p_eye.x), 1.0) * step(abs(p_eye.y), 1.0);

        float gx = abs(fract(m.x * 4.0 + 0.5) - 0.5) / max(fwidth(m.x * 4.0), 0.001);
        float gy = abs(fract(m.y * 4.0 + 0.5) - 0.5) / max(fwidth(m.y * 4.0), 0.001);
        float grid_line = (1.0 - clamp(min(gx, gy), 0.0, 1.0)) * inside;

        float r = length(m);
        float c1 = (1.0 - clamp(abs(r - 0.45) / max(fwidth(r), 0.002), 0.0, 1.0)) * inside;
        float c2 = (1.0 - clamp(abs(r - 0.78) / max(fwidth(r), 0.002), 0.0, 1.0)) * inside;

        float cross_h = step(abs(m.y), 0.006) * step(abs(m.x), 0.07);
        float cross_v = step(abs(m.x), 0.006) * step(abs(m.y), 0.07);
        float cross_mask = max(cross_h, cross_v);

        float dot_mask = 1.0 - smoothstep(0.015, 0.022, r);
        vec3 dot_col = (u_eye_index == 0) ? vec3(0.15, 0.95, 1.0) : vec3(1.0, 0.65, 0.15);

        vec3 ov_col = vec3(0.92, 0.96, 1.0) * max(grid_line * 0.75, max(c1, c2) * 0.9);
        ov_col = mix(ov_col, vec3(1.0), cross_mask);
        ov_col = mix(ov_col, dot_col, dot_mask);
        float ov_alpha = clamp(max(max(grid_line * 0.75, max(c1, c2) * 0.9), max(cross_mask, dot_mask)), 0.0, 1.0);
        col.rgb = mix(col.rgb, ov_col, ov_alpha);
    }

    col.rgb *= u_soft_dim;
    frag_color = col;
}""".trimIndent()
    }
}
