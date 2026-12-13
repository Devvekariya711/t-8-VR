package com.t8vr.client.menu.render

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.opengl.GLES30
import android.opengl.GLUtils
import com.t8vr.client.menu.audio.UiSoundPool
import com.t8vr.client.menu.input.CursorController
import com.t8vr.client.menu.input.FocusNav
import com.t8vr.client.menu.input.HitTarget
import com.t8vr.client.menu.input.HoldDetector
import com.t8vr.client.menu.motion.Spring
import com.t8vr.client.menu.motion.SpringSet
import com.t8vr.client.menu.screens.P0Screens
import com.t8vr.client.menu.state.ConnectionPhase
import com.t8vr.client.menu.state.MenuEvent
import com.t8vr.client.menu.state.MenuSnapshot
import com.t8vr.client.menu.state.MenuStateStore
import com.t8vr.client.menu.state.PendingDialog
import com.t8vr.client.menu.state.ScreenId
import com.t8vr.client.menu.state.SettingsTab
import com.t8vr.client.menu.state.ToastSeverity
import com.t8vr.client.menu.text.BitmapTextAtlas
import com.t8vr.client.menu.text.IconAtlas
import com.t8vr.client.menu.text.ThumbAtlas
import com.t8vr.client.menu.tokens.UiTokens
import com.t8vr.client.menu.ui.DialogOverlay
import com.t8vr.client.menu.ui.ToastManager
import com.t8vr.client.menu.ui.UiBuildContext
import com.t8vr.client.menu.ui.Widget
import com.t8vr.client.menu.ui.WidgetSprings
import java.nio.ByteBuffer
import kotlin.math.PI
import kotlin.math.abs

/**
 * Spatial OpenGL ES 3.0 renderer implementing all Section 4-11 rules:
 * - Zero draw calls, zero buffer uploads, and zero spring updates when closed & idle
 * - Dedicated GL texture units: 2 (blue noise), 3 (reserved font), 4 (Lucide icon atlas), 5 (panel bitmap), 7 (thumbnail atlas)
 * - 32x8 curved sphere SDF glass, OneEuro magnetic cursor, 650ms dwell ring, 1.4s hold-ring, FocusNav
 */
class MenuRenderer(
    private val context: Context,
    private val soundPool: UiSoundPool,
) {
    var tokens: UiTokens = UiTokens.load(context)
        private set

    val store = MenuStateStore()
    val panelSpace = PanelSpace()
    val panelBatch = Batch(maxQuads = 384)
    val headBatch = Batch(maxQuads = 64)

    val panelSprings = SpringSet()
    val widgetSpringCache = HashMap<String, WidgetSprings>()
    val cursor = CursorController()
    val focusNav = FocusNav()
    val holdDetector = HoldDetector()
    val toasts = ToastManager(tokens)
    val textAtlas = BitmapTextAtlas(context, tokens)
    val iconAtlas = IconAtlas(context, use128 = true)
    val thumbAtlas = ThumbAtlas()
    private val thumbLock = Any()

    private val openSpring = Spring(tokens.motion.open, 0f)
    private val scaleSpring = Spring(tokens.motion.open, 0.94f)
    private val dialogSpring = Spring(tokens.motion.dialog, 0f)

    private var shader: MenuShaderProgram? = null
    private var noiseTexId = 0
    private var fontTexId = 0
    private var iconTexId = 0
    private var panelBitmapTexId = 0
    private var thumbTexId = 0

    private var panelVbo = 0
    private var panelEbo = 0
    private var headVbo = 0
    private var headEbo = 0

    private var activeScreen: P0Screens.BuiltScreen? = null
    private var activeDialog: DialogOverlay? = null
    private var hitTargets = ArrayList<HitTarget>()
    private var pressedWidgetId: String? = null
    private var pressStartMs: Long = 0L
    private var pressRepeatCount: Int = 0
    private var draggingWidget: Widget? = null

    private var spinnerAngleRad = 0f
    private var connectWaitStartMs = 0L
    private var modePendingSinceMs = 0L
    @Volatile private var anchorRequested = false
    @Volatile private var lastHeadYawDeg = 0f
    @Volatile private var lastHeadPitchDeg = 0f
    private var lastFrameMs = 0L
    private var lastCursorActiveMs = 0L
    private var menuHiddenNotified = false
    private var closingPendingFlagMs = 0L
    private var pendingFlagZeroAtMs = 0L

    @Volatile private var snapshotDirty = true
    @Volatile private var textLayoutDirty = true
    @Volatile private var geometryDirty = true
    private var pendingCatalogFocusPromote = false
    private var prevDrawnCursorX = Float.NaN
    private var prevDrawnCursorY = Float.NaN
    private var prevCursorAlpha = 1f
    @Volatile private var targetSceneLuminance = 0.15f
    private var currentSceneLuminance = 0.15f

    var onEvent: ((MenuEvent) -> Unit)? = null
    var onMenuOpenFlagChanged: ((Boolean) -> Unit)? = null
    var onScreenChanged: ((ScreenId) -> Unit)? = null
    @Volatile var suppressMenuHold: Boolean = false

    val isMenuOpen: Boolean get() = store.open || openSpring.x > 0.01f
    val isInteractive: Boolean get() = store.open
    val hasAnyVisibleOutput: Boolean
        get() = store.open || openSpring.x > 0.01f || toasts.isVisible || holdDetector.holdRingProgress > 0.01f

    @Volatile var lastDrawMs: Float = 0f
        private set

    /** Compiled & bound once at GLSurfaceView startup (even if menu is never opened). */
    fun initGl() {
        shader = MenuShaderProgram(context)
        val texIds = IntArray(5)
        GLES30.glGenTextures(5, texIds, 0)
        noiseTexId = texIds[0]
        fontTexId = texIds[1]
        iconTexId = texIds[2]
        panelBitmapTexId = texIds[3]
        thumbTexId = texIds[4]

        // Unit 2: 128x128 tiling blue noise
        val noiseBmp = context.assets.open("ui/textures/noise.png").use { BitmapFactory.decodeStream(it) }
        GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, noiseTexId)
        GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_MIN_FILTER, GLES30.GL_NEAREST)
        GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_MAG_FILTER, GLES30.GL_NEAREST)
        GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_WRAP_S, GLES30.GL_REPEAT)
        GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_WRAP_T, GLES30.GL_REPEAT)
        GLUtils.texImage2D(GLES30.GL_TEXTURE_2D, 0, noiseBmp, 0)
        noiseBmp.recycle()

        // Unit 3: 1x1 clean placeholder (reserved for P1 MTSDF font atlas)
        GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, fontTexId)
        GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_MIN_FILTER, GLES30.GL_LINEAR)
        GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_MAG_FILTER, GLES30.GL_LINEAR)
        val white1 = ByteBuffer.allocateDirect(4).apply {
            put(byteArrayOf(-1, -1, -1, -1))
            position(0)
        }
        GLES30.glTexImage2D(GLES30.GL_TEXTURE_2D, 0, GLES30.GL_RGBA, 1, 1, 0, GLES30.GL_RGBA, GLES30.GL_UNSIGNED_BYTE, white1)

        // Unit 4: Packed Lucide icon atlas with linear mipmaps
        val opts = BitmapFactory.Options().apply { inPremultiplied = false }
        val iconBmp = context.assets.open(iconAtlas.texturePath).use { BitmapFactory.decodeStream(it, null, opts) }
        GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, iconTexId)
        GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_MIN_FILTER, GLES30.GL_LINEAR_MIPMAP_LINEAR)
        GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_MAG_FILTER, GLES30.GL_LINEAR)
        GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_WRAP_S, GLES30.GL_CLAMP_TO_EDGE)
        GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_WRAP_T, GLES30.GL_CLAMP_TO_EDGE)
        if (iconBmp != null) {
            GLUtils.texImage2D(GLES30.GL_TEXTURE_2D, 0, iconBmp, 0)
            GLES30.glGenerateMipmap(GLES30.GL_TEXTURE_2D)
            iconBmp.recycle()
        }

        // Unit 5: 1.5x BitmapTextAtlas (premultiplied white alpha + mipmaps)
        GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, panelBitmapTexId)
        GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_MIN_FILTER, GLES30.GL_LINEAR_MIPMAP_LINEAR)
        GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_MAG_FILTER, GLES30.GL_LINEAR)
        GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_WRAP_S, GLES30.GL_CLAMP_TO_EDGE)
        GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_WRAP_T, GLES30.GL_CLAMP_TO_EDGE)
        GLUtils.texImage2D(GLES30.GL_TEXTURE_2D, 0, textAtlas.bitmap, 0)

        // Unit 7: 1024x512 6-slot thumbnail atlas (linear + mipmap filtering)
        GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, thumbTexId)
        GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_MIN_FILTER, GLES30.GL_LINEAR_MIPMAP_LINEAR)
        GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_MAG_FILTER, GLES30.GL_LINEAR)
        GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_WRAP_S, GLES30.GL_CLAMP_TO_EDGE)
        GLES30.glTexParameteri(GLES30.GL_TEXTURE_2D, GLES30.GL_TEXTURE_WRAP_T, GLES30.GL_CLAMP_TO_EDGE)
        synchronized(thumbLock) {
            GLUtils.texImage2D(GLES30.GL_TEXTURE_2D, 0, thumbAtlas.bitmap, 0)
            GLES30.glGenerateMipmap(GLES30.GL_TEXTURE_2D)
        }

        // Allocate reusable dynamic VBO + EBO pairs once
        val bufs = IntArray(4)
        GLES30.glGenBuffers(4, bufs, 0)
        panelVbo = bufs[0]
        panelEbo = bufs[1]
        headVbo = bufs[2]
        headEbo = bufs[3]

        GLES30.glBindBuffer(GLES30.GL_ARRAY_BUFFER, panelVbo)
        GLES30.glBufferData(GLES30.GL_ARRAY_BUFFER, panelBatch.vData.size * 4, null, GLES30.GL_DYNAMIC_DRAW)
        GLES30.glBindBuffer(GLES30.GL_ELEMENT_ARRAY_BUFFER, panelEbo)
        GLES30.glBufferData(GLES30.GL_ELEMENT_ARRAY_BUFFER, panelBatch.iData.size * 2, null, GLES30.GL_DYNAMIC_DRAW)

        GLES30.glBindBuffer(GLES30.GL_ARRAY_BUFFER, headVbo)
        GLES30.glBufferData(GLES30.GL_ARRAY_BUFFER, headBatch.vData.size * 4, null, GLES30.GL_DYNAMIC_DRAW)
        GLES30.glBindBuffer(GLES30.GL_ELEMENT_ARRAY_BUFFER, headEbo)
        GLES30.glBufferData(GLES30.GL_ELEMENT_ARRAY_BUFFER, headBatch.iData.size * 2, null, GLES30.GL_DYNAMIC_DRAW)
        GLES30.glBindBuffer(GLES30.GL_ARRAY_BUFFER, 0)
        GLES30.glBindBuffer(GLES30.GL_ELEMENT_ARRAY_BUFFER, 0)

        // Bind static sampler units once at startup (Section 4 rule!)
        val sh = shader!!
        GLES30.glUseProgram(sh.program)
        GLES30.glUniform1i(sh.uNoiseLoc, 2)
        GLES30.glUniform1i(sh.uFontLoc, 3)
        GLES30.glUniform1i(sh.uIconAtlasLoc, 4)
        GLES30.glUniform1i(sh.uPanelBitmapLoc, 5)
        GLES30.glUniform1i(sh.uThumbAtlasLoc, MenuShaderProgram.THUMB_TEXTURE_UNIT)
        GLES30.glUniform1f(sh.uSceneLuminanceLoc, currentSceneLuminance)
        bindTextures()
    }

    private fun bindTextures() {
        GLES30.glActiveTexture(GLES30.GL_TEXTURE2)
        GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, noiseTexId)
        GLES30.glActiveTexture(GLES30.GL_TEXTURE3)
        GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, fontTexId)
        GLES30.glActiveTexture(GLES30.GL_TEXTURE4)
        GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, iconTexId)
        GLES30.glActiveTexture(GLES30.GL_TEXTURE5)
        GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, panelBitmapTexId)
        GLES30.glActiveTexture(GLES30.GL_TEXTURE7)
        GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, thumbTexId)
        GLES30.glActiveTexture(GLES30.GL_TEXTURE0)
    }

    fun setTargetSceneLuminance(lum: Float) {
        targetSceneLuminance = lum.coerceIn(0f, 1f)
    }

    fun markGeometryDirty() {
        geometryDirty = true
    }

    fun activePanelRect(): FloatArray {
        val s = activeScreen
        return if (s != null) {
            floatArrayOf(s.widthDeg, s.heightDeg, s.pitchDeg, s.panelRadiusDeg)
        } else {
            floatArrayOf(tokens.deg.panelW, tokens.deg.panelH, tokens.deg.panelPitch, tokens.deg.panelRadius)
        }
    }

    fun putThumbBitmap(key: String, bitmap: Bitmap, activeKeys: Set<String> = emptySet()) {
        synchronized(thumbLock) {
            thumbAtlas.putBitmap(key, bitmap, activeKeys)
            geometryDirty = true
        }
    }

    fun hasThumbKey(key: String): Boolean = synchronized(thumbLock) { thumbAtlas.hasKey(key) }

    fun evictThumbKey(key: String): Boolean = synchronized(thumbLock) {
        val evicted = thumbAtlas.evict(key)
        if (evicted) geometryDirty = true
        evicted
    }

    fun clearThumbs() {
        synchronized(thumbLock) {
            thumbAtlas.clear()
            geometryDirty = true
        }
    }

    fun updatePxPerDeg(pxPerDeg: Float) {
        if (abs(tokens.pxPerDeg - pxPerDeg) > 0.1f) {
            tokens = tokens.withPxPerDeg(pxPerDeg)
            snapshotDirty = true
            textLayoutDirty = true
            geometryDirty = true
        }
    }

    fun updateSnapshot(newSnap: MenuSnapshot, nowMs: Long) {
        val old = store.snapshot
        if (newSnap != old) {
            if (newSnap.pendingMode != old.pendingMode) {
                modePendingSinceMs = if (newSnap.pendingMode != null) nowMs else 0L
            }
            if (newSnap.connPhase != old.connPhase) {
                connectWaitStartMs = nowMs
            }
            val oldEmpty = old.pcAppsCatalog.isEmpty() && old.pcMediaCatalog.isEmpty() && old.pcWindowsCatalog.isEmpty()
            val newPopulated = newSnap.pcAppsCatalog.isNotEmpty() || newSnap.pcMediaCatalog.isNotEmpty() || newSnap.pcWindowsCatalog.isNotEmpty()
            if ((old.catalogLoading && !newSnap.catalogLoading) ||
                (oldEmpty && newPopulated) ||
                (old.windowPickerOpen != newSnap.windowPickerOpen)
            ) {
                pendingCatalogFocusPromote = true
            }
            store.snapshot = newSnap
            soundPool.soundsEnabled = newSnap.soundsEnabled
            soundPool.hapticsEnabled = newSnap.hapticsEnabled
            snapshotDirty = true
            textLayoutDirty = true
            geometryDirty = true
        }
    }

    fun requestAnchor() {
        anchorRequested = true
    }

    private fun buildScreenForNow(nowMs: Long): P0Screens.BuiltScreen =
        P0Screens.build(store, nowMs, modePendingSinceMs, connectWaitStartMs, spinnerAngleRad) { ev ->
            handleInternalOrForwardEvent(ev, nowMs)
        }

    fun openMenu(screen: ScreenId = ScreenId.CONTROL_CENTER, nowMs: Long = android.os.SystemClock.uptimeMillis()) {
        val wasOpen = store.open
        val prevScreen = store.screen
        store.openScreen(screen)
        val built = buildScreenForNow(nowMs)
        activeScreen = built
        anchorRequested = true
        lastHeadYawDeg = 0f
        lastHeadPitchDeg = 0f
        connectWaitStartMs = nowMs
        pendingFlagZeroAtMs = 0L
        panelSprings.retarget(openSpring, 1f, tokens.motion.open)
        panelSprings.retarget(scaleSpring, 1f, tokens.motion.open)
        cursor.reset()
        val pts = ArrayList<com.t8vr.client.FocusPoint>().also { out -> built.widgets.forEach { it.collectFocusPoints(out) } }
        val keepGamepad = wasOpen && focusNav.gamepadMode
        focusNav.enterScreen(built.defaultFocusId, keepGamepad)
        focusNav.focusDefault(pts, built.defaultFocusId)
        if (keepGamepad) {
            focusNav.reanchorHead(0f, 0f)
        }
        snapshotDirty = true
        textLayoutDirty = true
        geometryDirty = true
        if (!wasOpen) {
            soundPool.play(UiSoundPool.Cue.OPEN, hapticOnClick = false)
            onMenuOpenFlagChanged?.invoke(true)
        }
        if (!wasOpen || prevScreen != store.screen) {
            onScreenChanged?.invoke(store.screen)
        }
    }

    fun showConnectPanel(nowMs: Long = android.os.SystemClock.uptimeMillis()) {
        if (!store.open) {
            openMenu(ScreenId.CONNECT, nowMs)
        } else {
            val prevScreen = store.screen
            store.showConnectionPanel()
            activeScreen = buildScreenForNow(nowMs)
            connectWaitStartMs = nowMs
            snapshotDirty = true
            textLayoutDirty = true
            geometryDirty = true
            if (prevScreen != store.screen) {
                onScreenChanged?.invoke(store.screen)
            }
        }
    }

    fun closeMenu(
        nowMs: Long = android.os.SystemClock.uptimeMillis(),
        immediate: Boolean = false,
        preserveBackStack: Boolean = false,
    ) {
        if (!store.open && openSpring.x <= 0.01f) return
        val wasOpen = store.open
        store.close(preserveBackStack = preserveBackStack)
        pressedWidgetId = null
        draggingWidget = null
        if (immediate) {
            panelSprings.snap(openSpring, 0f)
            panelSprings.snap(scaleSpring, 0.94f)
            panelSprings.snap(dialogSpring, 0f)
            pendingFlagZeroAtMs = 0L
            if (wasOpen) onMenuOpenFlagChanged?.invoke(false)
        } else {
            panelSprings.retarget(openSpring, 0f, tokens.motion.close)
            panelSprings.retarget(scaleSpring, 0.95f, tokens.motion.close)
            panelSprings.retarget(dialogSpring, 0f, tokens.motion.close)
            pendingFlagZeroAtMs = nowMs + 100L // Section 9 rule: send 0 ~100ms after panel rests
            if (wasOpen) soundPool.play(UiSoundPool.Cue.CLOSE, hapticOnClick = false)
        }
        geometryDirty = true
    }

    fun switchTab(tab: SettingsTab) {
        store.switchTab(tab)
        val built = buildScreenForNow(android.os.SystemClock.uptimeMillis())
        activeScreen = built
        snapshotDirty = true
        textLayoutDirty = true
        geometryDirty = true
    }

    fun showDialog(pending: PendingDialog) {
        store.showDialog(pending)
        panelSprings.retarget(dialogSpring, 1f, tokens.motion.dialog)
        focusNav.reset("dlg:cancel") // Always focus Cancel first on confirm dialogs!
        snapshotDirty = true
        textLayoutDirty = true
        geometryDirty = true
    }

    fun dismissDialog() {
        store.dismissDialog()
        panelSprings.retarget(dialogSpring, 0f, tokens.motion.close)
        focusNav.reset(activeScreen?.defaultFocusId)
        snapshotDirty = true
        textLayoutDirty = true
        geometryDirty = true
    }

    fun showToast(text: String, icon: String = "check", severity: ToastSeverity = ToastSeverity.INFO, key: String = text) {
        toasts.show(text, icon, severity, key)
        if (severity != ToastSeverity.INFO) soundPool.play(UiSoundPool.Cue.WARN, hapticOnClick = false)
        geometryDirty = true
    }

    fun clearToast(key: String) {
        toasts.clearKey(key)
        geometryDirty = true
    }

    // --- Input handling (JioDive button down/up + Gamepad D-pad) ---

    fun onJioDiveDown(nowMs: Long) {
        holdDetector.onDown(nowMs)
        if (!store.open) return
        val activeId = focusNav.activeTargetId(cursor.hoveredId)
        if (activeId != null) {
            pressedWidgetId = activeId
            pressStartMs = nowMs
            pressRepeatCount = 0
            val w = activeWidgets().firstOrNull { it.id == activeId }
            draggingWidget = w
            geometryDirty = true
        }
    }

    fun onJioDiveUp(nowMs: Long): HoldDetector.Event {
        val ev = holdDetector.onUp(nowMs)
        if (store.open && ev == HoldDetector.Event.TAP) {
            val activeId = pressedWidgetId ?: focusNav.activeTargetId(cursor.hoveredId)
            val w = activeId?.let { id -> activeWidgets().firstOrNull { it.id == id } }
            if (w != null && w.enabled) {
                cursor.pressHovered()
                soundPool.play(UiSoundPool.Cue.CLICK, hapticOnClick = true)
                w.onPress()
            }
        }
        pressedWidgetId = null
        draggingWidget = null
        geometryDirty = true
        return ev
    }

    fun onJioDiveCancel() {
        holdDetector.cancel()
        pressedWidgetId = null
        draggingWidget = null
        geometryDirty = true
    }

    fun onGamepadDpad(dx: Int, dy: Int) {
        if (!store.open) return
        val pts = ArrayList<com.t8vr.client.FocusPoint>()
        activeWidgets().forEach { it.collectFocusPoints(pts) }
        val ax = if (anchorRequested) 0f else lastHeadYawDeg
        val ay = if (anchorRequested) 0f else lastHeadPitchDeg
        cursor.dwell.reset()
        focusNav.move(pts, dx, dy, ax, ay)
        soundPool.play(UiSoundPool.Cue.CLICK, hapticOnClick = false)
        geometryDirty = true
    }

    fun onGamepadAccept(): Boolean {
        if (!store.open) return false
        val id = focusNav.activeTargetId(cursor.hoveredId) ?: return false
        val w = activeWidgets().firstOrNull { it.id == id } ?: return false
        if (!w.enabled) return false
        soundPool.play(UiSoundPool.Cue.CLICK, hapticOnClick = true)
        w.onPress()
        return true
    }

    fun onGamepadBack(): Boolean {
        if (!store.open) return false
        soundPool.play(UiSoundPool.Cue.CLICK, hapticOnClick = false)
        if (store.dialog != null) {
            dismissDialog()
        } else if (store.screen == ScreenId.WINDOWS_MANAGER && store.snapshot.windowPickerOpen) {
            onEvent?.invoke(MenuEvent.CloseWindowPicker)
        } else {
            val prevScreen = store.screen
            if (!store.navigateBack()) {
                closeMenu()
            } else {
                val built = buildScreenForNow(android.os.SystemClock.uptimeMillis())
                activeScreen = built
                focusNav.enterScreen(built.defaultFocusId, keepGamepad = focusNav.gamepadMode)
                snapshotDirty = true
                textLayoutDirty = true
                geometryDirty = true
                if (prevScreen != store.screen) {
                    onScreenChanged?.invoke(store.screen)
                }
            }
        }
        return true
    }

    private fun activeWidgets(): List<Widget> {
        val dlg = activeDialog
        return dlg?.widgets() ?: activeScreen?.widgets ?: emptyList()
    }

    /**
     * Updates springs, OneEuro cursor, dwell machine, hold-ring & rebuilds vertex/bitmap state ONLY if dirty.
     * MUST NOT allocate or run GL calls when menu is closed, springs resting, no toast & no hold active!
     */
    fun update(nowPose: FloatArray, nowMs: Long): HoldDetector.Event {
        val dt = if (lastFrameMs > 0L) ((nowMs - lastFrameMs).coerceIn(1L, 50L)) / 1000f else 0.016f
        lastFrameMs = nowMs

        // Step JioDive hold detector even when menu is closed (0.5s Recenter, 0.5..1.4s ring, 1.4s open!)
        val holdEv = holdDetector.step(nowMs)
        if (holdEv == HoldDetector.Event.RECENTER) {
            if (store.open) anchorRequested = true
            onEvent?.invoke(MenuEvent.Recenter)
        } else if (holdEv == HoldDetector.Event.TOGGLE_MENU && !suppressMenuHold) {
            if (store.open) {
                closeMenu(nowMs)
            } else {
                openMenu(ScreenId.CONTROL_CENTER, nowMs)
            }
        }

        val redMotion = store.snapshot.reduceMotion
        val toastWasVis = toasts.isVisible
        val toastStillActive = toasts.step(dt, redMotion)
        if (toastStillActive || toastWasVis) {
            geometryDirty = true
        }

        // Complete closing flag zero wait (~100ms after openSpring rests)
        if (!store.open && openSpring.resting && openSpring.x <= 0.01f && pendingFlagZeroAtMs > 0L) {
            if (nowMs >= pendingFlagZeroAtMs) {
                pendingFlagZeroAtMs = 0L
                onMenuOpenFlagChanged?.invoke(false)
            }
        }

        // Early-out zero work rule: closed + settled + no toasts + no hold ring!
        if (!hasAnyVisibleOutput) {
            return holdEv
        }

        // Smoothly adapt scene luminance without invalidating snapshot/text atlas
        val targetLum = targetSceneLuminance
        val lumDiff = targetLum - currentSceneLuminance
        if (abs(lumDiff) < 0.002f) {
            currentSceneLuminance = targetLum
        } else {
            currentSceneLuminance += lumDiff * (dt * 3.0f).coerceIn(0f, 1f)
        }

        if (anchorRequested) {
            panelSpace.setAnchor(nowPose[0], nowPose[1], nowPose[2], nowPose[3])
            anchorRequested = false
            lastHeadYawDeg = 0f
            lastHeadPitchDeg = 0f
            focusNav.reanchorHead(0f, 0f)
        }

        val screenChanged = snapshotDirty
        if (snapshotDirty) {
            activeScreen = if (store.open || openSpring.x > 0.01f) {
                buildScreenForNow(nowMs)
            } else null

            activeDialog = store.dialog?.let { dlg ->
                DialogOverlay(
                    pending = dlg,
                    onConfirm = {
                        val confirmAct = if (dlg.id == "reset_fit") MenuEvent.ConfirmResetFit else MenuEvent.DismissDialog
                        dismissDialog()
                        onEvent?.invoke(confirmAct)
                    },
                    onCancel = { dismissDialog() },
                )
            }
            snapshotDirty = false
            geometryDirty = true
            val pts = ArrayList<com.t8vr.client.FocusPoint>()
            activeWidgets().forEach { it.collectFocusPoints(pts) }
            val defId = if (store.dialog != null) "dlg:cancel" else activeScreen?.defaultFocusId
            val replaceIds = if (pendingCatalogFocusPromote) PLACEHOLDER_FOCUS_IDS else emptySet()
            pendingCatalogFocusPromote = false
            focusNav.focusDefault(pts, defId, replaceIds)
        }

        val screen = activeScreen
        val panelPitch = screen?.pitchDeg ?: tokens.deg.panelPitch

        // Step loading spinner angle (1 turn / 1.2s) if Connect or Pending Mode spinner is active
        val needsSpinner = store.open && (
            store.snapshot.pendingMode != null ||
                (store.screen == ScreenId.CONNECT &&
                    (store.snapshot.connPhase == ConnectionPhase.CONNECTING ||
                        store.snapshot.connPhase == ConnectionPhase.RECONNECTING))
            )
        if (needsSpinner) {
            spinnerAngleRad = (spinnerAngleRad + dt * ((2f * PI.toFloat()) / 1.2f)) % (2f * PI.toFloat())
            geometryDirty = true
        }

        // Cursor + Dwell + Gamepad focus + Hold-repeat steppers + Slider drag
        if (store.open && screen != null) {
            val (yawDeg, pitchDeg) = panelSpace.toPanelAnglesDeg(nowPose[0], nowPose[1], nowPose[2], nowPose[3], 0f)
            lastHeadYawDeg = yawDeg
            lastHeadPitchDeg = pitchDeg
            focusNav.onHeadSample(yawDeg, pitchDeg)

            val allowGazeDwell = store.snapshot.dwellEnabled && !focusNav.gamepadMode
            val prevHover = cursor.hoveredId
            hitTargets.clear()
            activeWidgets().forEach { it.collectHitTargets(hitTargets, tokens.deg.hitMin) }
            val cFrame = cursor.step(
                rawXDeg = yawDeg,
                rawYDeg = pitchDeg,
                targets = hitTargets,
                dtRaw = dt,
                dwellEnabled = allowGazeDwell,
                reduceMotion = redMotion,
                cursorIdleDeg = tokens.deg.cursorIdle,
                cursorHoverDeg = tokens.deg.cursorHover,
            )
            if (cFrame.hoveredId != prevHover ||
                abs(cFrame.dwellProgress) > 0.01f ||
                abs(cFrame.drawnXDeg - prevDrawnCursorX) > 0.005f ||
                abs(cFrame.drawnYDeg - prevDrawnCursorY) > 0.005f ||
                abs(cFrame.alpha - prevCursorAlpha) > 0.005f
            ) {
                prevDrawnCursorX = cFrame.drawnXDeg
                prevDrawnCursorY = cFrame.drawnYDeg
                prevCursorAlpha = cFrame.alpha
                geometryDirty = true
            }

            if (allowGazeDwell && cFrame.dwellFiredId != null) {
                val w = activeWidgets().firstOrNull { it.id == cFrame.dwellFiredId }
                if (w != null && w.enabled && w.allowDwell && !w.destructive) {
                    soundPool.play(UiSoundPool.Cue.CLICK, hapticOnClick = true)
                    w.onPress()
                    geometryDirty = true
                }
            }

            // Hold-drag on Slider OR 5/s hold repeat on -/+ steppers
            val pId = pressedWidgetId
            if (pId != null) {
                val w = activeWidgets().firstOrNull { it.id == pId }
                w?.onDrag(yawDeg)
                val heldMs = nowMs - pressStartMs
                if (heldMs >= 260L) {
                    val stepIdx = ((heldMs - 260L) / 200L).toInt() + 1 // 5 steps per second!
                    if (stepIdx > pressRepeatCount) {
                        pressRepeatCount = stepIdx
                        w?.onHoldStep(stepIdx)
                    }
                }
                geometryDirty = true
            }
        }

        val springsMoved = panelSprings.update(dt, redMotion)
        if (springsMoved || screenChanged || holdDetector.holdRingProgress > 0.01f) {
            geometryDirty = true
        }

        if (geometryDirty) {
            rebuildBatches(panelPitch, nowMs)
            geometryDirty = false
        }
        return holdEv
    }

    private fun handleInternalOrForwardEvent(ev: MenuEvent, nowMs: Long) {
        when (ev) {
            is MenuEvent.OpenScreen -> openMenu(ev.screen, nowMs)
            is MenuEvent.OpenSettingsTab -> {
                store.switchTab(ev.tab)
                openMenu(ScreenId.SETTINGS, nowMs)
            }
            is MenuEvent.SelectSettingsTab -> switchTab(ev.tab)
            is MenuEvent.Back -> onGamepadBack()
            is MenuEvent.Close -> closeMenu(nowMs)
            is MenuEvent.DismissDialog -> dismissDialog()
            is MenuEvent.AskResetFit -> showDialog(
                PendingDialog(
                    id = "reset_fit",
                    title = "Reset Lens Fit?",
                    body = "Restore JioDive defaults (IPD 71.5mm, Zoom 0.87)",
                    confirmLabel = "Reset",
                    cancelLabel = "Cancel",
                    destructive = true,
                ),
            )
            else -> onEvent?.invoke(ev)
        }
    }

    private fun rebuildBatches(panelPitch: Float, nowMs: Long) {
        // Also invalidate text atlas ONLY when labels actually change
        if (textLayoutDirty) {
            textAtlas.invalidate()
            textLayoutDirty = false
        }
        panelBatch.clear()
        headBatch.clear()
        textAtlas.beginRebuildIfDirty()

        val screen = activeScreen
        val openP = openSpring.x.coerceIn(0f, 1f)
        if (screen != null && openP > 0.01f) {
            val focusedId = if (focusNav.gamepadMode) focusNav.focusedId else null
            val hoveredId = if (focusNav.gamepadMode) null else cursor.hoveredId
            val dlgOpen = activeDialog != null && dialogSpring.x > 0.02f
            val parentDimFactor = if (dlgOpen) 1f - 0.60f * dialogSpring.x else 1f // 40% when dialog open!

            val ctx = UiBuildContext(
                tokens = tokens,
                batch = panelBatch,
                textAtlas = textAtlas,
                iconAtlas = iconAtlas,
                springs = panelSprings,
                springCache = widgetSpringCache,
                parentOpacity = parentDimFactor,
                thumbAtlas = thumbAtlas,
            )
            synchronized(thumbLock) {
                screen.drawPanelChrome(ctx)
                screen.widgets.forEach { w ->
                    w.emit(ctx, if (dlgOpen) null else hoveredId, if (dlgOpen) null else pressedWidgetId, if (dlgOpen) null else focusedId, spinnerAngleRad)
                }
            }

            // Draw modal Confirm Dialog in front at 28x16 deg
            val dlg = activeDialog
            if (dlg != null && dialogSpring.x > 0.02f) {
                val dCtx = UiBuildContext(tokens, panelBatch, textAtlas, iconAtlas, panelSprings, widgetSpringCache, parentOpacity = dialogSpring.x)
                dlg.emit(dCtx, panelPitch, 0.96f + 0.04f * dialogSpring.x, hoveredId, pressedWidgetId, focusedId, spinnerAngleRad)
            }

            // Cursor dot + Dwell ring (hidden when gamepad owns focus)
            if (store.open && !focusNav.gamepadMode) {
                val c = tokens.color
                val hovAlpha = if (cursor.hoveredId != null) 1f else prevCursorAlpha
                val rad = if (cursor.hoveredId != null) tokens.deg.cursorHover else tokens.deg.cursorIdle
                panelBatch.addArcDot(
                    cxDeg = cursor.drawnXDeg,
                    cyDeg = cursor.drawnYDeg,
                    outerRadiusDeg = rad,
                    innerRadiusDeg = 0f,
                    progress = 1f,
                    fullCircle = true,
                    r = 1f, g = 1f, b = 1f, a = hovAlpha * openP,
                )
                if (cursor.dwell.progress > 0.01f) {
                    panelBatch.addArcDot(
                        cxDeg = cursor.drawnXDeg,
                        cyDeg = cursor.drawnYDeg,
                        outerRadiusDeg = tokens.deg.dwellRadius,
                        innerRadiusDeg = tokens.deg.dwellRadius - tokens.deg.dwellStroke,
                        progress = cursor.dwell.progress,
                        startAngleRad = 0f,
                        fullCircle = false,
                        r = c.accent[0], g = c.accent[1], b = c.accent[2], a = 0.98f * openP,
                    )
                }
            }
        }

        // Head-locked pass: Toasts (above panel when open, -13° below horizon when closed) + Hold Ring
        if (toasts.isVisible) {
            toasts.emit(headBatch, textAtlas, iconAtlas, panelSprings, widgetSpringCache, menuOpen = (screen != null && openP > 0.05f))
        }
        val hr = holdDetector.holdRingProgress
        if (hr > 0.01f) {
            val c = tokens.color
            headBatch.addArcDot(
                cxDeg = 0f,
                cyDeg = 0f,
                outerRadiusDeg = 2.0f,
                innerRadiusDeg = 1.55f,
                progress = hr,
                startAngleRad = 0f,
                fullCircle = false,
                r = c.accent[0], g = c.accent[1], b = c.accent[2], a = 0.95f,
            )
        }

        textAtlas.finishRebuild()
    }

    fun prepareFrame(): Boolean {
        if (!hasAnyVisibleOutput) return false
        textAtlas.uploadIfNeeded(panelBitmapTexId)
        synchronized(thumbLock) {
            thumbAtlas.uploadIfNeeded(thumbTexId)
        }
        if (panelBatch.dirty && panelBatch.indexCount > 0) {
            panelBatch.syncBuffers()
            GLES30.glBindBuffer(GLES30.GL_ARRAY_BUFFER, panelVbo)
            GLES30.glBufferSubData(GLES30.GL_ARRAY_BUFFER, 0, panelBatch.vertexCount * Batch.STRIDE_BYTES, panelBatch.vertexBuf)
            GLES30.glBindBuffer(GLES30.GL_ELEMENT_ARRAY_BUFFER, panelEbo)
            GLES30.glBufferSubData(GLES30.GL_ELEMENT_ARRAY_BUFFER, 0, panelBatch.indexCount * 2, panelBatch.indexBuf)
        }
        if (headBatch.dirty && headBatch.indexCount > 0) {
            headBatch.syncBuffers()
            GLES30.glBindBuffer(GLES30.GL_ARRAY_BUFFER, headVbo)
            GLES30.glBufferSubData(GLES30.GL_ARRAY_BUFFER, 0, headBatch.vertexCount * Batch.STRIDE_BYTES, headBatch.vertexBuf)
            GLES30.glBindBuffer(GLES30.GL_ELEMENT_ARRAY_BUFFER, headEbo)
            GLES30.glBufferSubData(GLES30.GL_ELEMENT_ARRAY_BUFFER, 0, headBatch.indexCount * 2, headBatch.indexBuf)
        }
        bindTextures()
        return true
    }

    /**
     * Renders curved spherical glass menus for the given eye.
     * MUST call prepareFrame() once per stereo pair before drawEye(0) and drawEye(1).
     */
    fun drawEye(
        eyeIndex: Int,
        tanViewX: Float,
        tanViewY: Float,
        k1: Float,
        k2: Float,
        zoom: Float,
        centerShiftNdc: Float,
        eyeAspect: Float,
        lensWarpEnabled: Boolean,
        softDim: Float,
        cbMode: Int,
    ) {
        if (!hasAnyVisibleOutput) return
        val sh = shader ?: return
        val t0 = if (eyeIndex == 0) System.nanoTime() else 0L

        GLES30.glEnable(GLES30.GL_BLEND)
        GLES30.glBlendFunc(GLES30.GL_ONE, GLES30.GL_ONE_MINUS_SRC_ALPHA)

        GLES30.glUseProgram(sh.program)
        GLES30.glUniform2f(sh.uTanViewLoc, tanViewX, tanViewY)
        GLES30.glUniform2f(sh.uDistortionLoc, k1, k2)
        GLES30.glUniform1f(sh.uZoomLoc, zoom)
        GLES30.glUniform1f(sh.uCenterShiftLoc, centerShiftNdc)
        GLES30.glUniform1f(sh.uEyeAspectLoc, eyeAspect)
        GLES30.glUniform1i(sh.uEyeIndexLoc, eyeIndex)
        GLES30.glUniform1i(sh.uLensWarpEnabledLoc, if (lensWarpEnabled) 1 else 0)
        GLES30.glUniform1f(sh.uPxPerDegLoc, tokens.pxPerDeg)
        GLES30.glUniform1f(sh.uSoftDimLoc, softDim)
        GLES30.glUniform1f(sh.uSceneLuminanceLoc, currentSceneLuminance)
        GLES30.glUniform1i(sh.uCbModeLoc, cbMode)
        GLES30.glUniform1f(sh.uParentDimLoc, 1.0f)

        // Pass A: World-anchored Glass Panel + Cursor + Dwell
        val openP = openSpring.x.coerceIn(0f, 1f)
        if (panelBatch.indexCount > 0 && openP > 0.01f) {
            val pitch = activeScreen?.pitchDeg ?: tokens.deg.panelPitch
            GLES30.glUniformMatrix3fv(sh.uRelRotLoc, 1, false, panelSpace.relRotColMajor, 0)
            GLES30.glUniform1f(sh.uPanelPitchOffsetLoc, pitch)
            GLES30.glUniform1f(sh.uPanelScaleLoc, scaleSpring.x)
            GLES30.glUniform1f(sh.uPanelDepthMLoc, 2.0f)
            GLES30.glUniform1f(sh.uHeadLockedLoc, 0f)
            GLES30.glUniform1f(sh.uPanelAlphaLoc, openP)
            drawBoundBatch(panelVbo, panelEbo, panelBatch.indexCount)
        }

        // Pass B: Head-locked Toasts + 0.5..1.4s Menu Hold Ring
        if (headBatch.indexCount > 0) {
            GLES30.glUniform1f(sh.uPanelPitchOffsetLoc, 0f)
            GLES30.glUniform1f(sh.uPanelScaleLoc, 1f)
            GLES30.glUniform1f(sh.uPanelDepthMLoc, 2.0f)
            GLES30.glUniform1f(sh.uHeadLockedLoc, 1f)
            GLES30.glUniform1f(sh.uPanelAlphaLoc, 1f)
            drawBoundBatch(headVbo, headEbo, headBatch.indexCount)
        }

        GLES30.glDisableVertexAttribArray(0)
        GLES30.glDisableVertexAttribArray(1)
        GLES30.glDisableVertexAttribArray(2)
        GLES30.glDisableVertexAttribArray(3)
        GLES30.glDisableVertexAttribArray(4)
        GLES30.glDisableVertexAttribArray(5)
        GLES30.glBindBuffer(GLES30.GL_ARRAY_BUFFER, 0)
        GLES30.glBindBuffer(GLES30.GL_ELEMENT_ARRAY_BUFFER, 0)
        GLES30.glDisable(GLES30.GL_BLEND)

        if (eyeIndex == 1 && t0 > 0L) {
            lastDrawMs = (System.nanoTime() - t0) / 1_000_000f
        }
    }

    private fun drawBoundBatch(vbo: Int, ebo: Int, indexCount: Int) {
        GLES30.glBindBuffer(GLES30.GL_ARRAY_BUFFER, vbo)
        GLES30.glBindBuffer(GLES30.GL_ELEMENT_ARRAY_BUFFER, ebo)
        val stride = Batch.STRIDE_BYTES
        GLES30.glEnableVertexAttribArray(0)
        GLES30.glVertexAttribPointer(0, 2, GLES30.GL_FLOAT, false, stride, 0)
        GLES30.glEnableVertexAttribArray(1)
        GLES30.glVertexAttribPointer(1, 2, GLES30.GL_FLOAT, false, stride, 2 * 4)
        GLES30.glEnableVertexAttribArray(2)
        GLES30.glVertexAttribPointer(2, 2, GLES30.GL_FLOAT, false, stride, 4 * 4)
        GLES30.glEnableVertexAttribArray(3)
        GLES30.glVertexAttribPointer(3, 4, GLES30.GL_FLOAT, false, stride, 6 * 4)
        GLES30.glEnableVertexAttribArray(4)
        GLES30.glVertexAttribPointer(4, 4, GLES30.GL_FLOAT, false, stride, 10 * 4)
        GLES30.glEnableVertexAttribArray(5)
        GLES30.glVertexAttribPointer(5, 4, GLES30.GL_FLOAT, false, stride, 14 * 4)
        GLES30.glDrawElements(GLES30.GL_TRIANGLES, indexCount, GLES30.GL_UNSIGNED_SHORT, 0)
    }

    companion object {
        val PLACEHOLDER_FOCUS_IDS = setOf("p1:refresh", "p1:empty_refresh", "wp:back", "wp:empty_refresh")
    }
}
