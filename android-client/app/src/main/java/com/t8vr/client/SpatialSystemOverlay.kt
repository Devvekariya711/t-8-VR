package com.t8vr.client

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.RectF
import android.os.SystemClock
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min

/**
 * VisionOS-inspired 1280x720 stereoscopic Glass UI renderer for disconnect recovery,
 * in-headset Control Center, Optics/Accessibility Settings, and peripheral alerts.
 */
class SpatialSystemOverlay {

    enum class OverlayMode { HIDDEN, DISCONNECT, MENU }
    enum class MenuTab { CONTROLS, DISPLAY, COMFORT, PC }

    data class RemoteItem(val id: String, val title: String, val icon: Bitmap? = null)
    data class RemoteWindowSlot(val title: String, val scale: Float = 1f, val curved: Boolean = true)

    data class HostSnapshot(
        val timeText: String = "",
        val batteryPct: Int = 100,
        val batTempC: Float = 32f,
        val linkOk: Boolean = false,
        val linkText: String = "Connecting...",
        val linkHint: String = "",
        val echoMs: Float = 0f,
        val wifiMode: Boolean = false,
        val use60Hz: Boolean = true,
        val casStrength: Float = 0.55f,
        val dimIdx: Int = 0,
        val ipdMm: Float = 71.5f,
        val zoom: Float = 0.87f,
        val cbMode: Int = 0,
        val govEnabled: Boolean = true,
        val breakEnabled: Boolean = true,
        val theaterMode: Boolean = false,
        val autoHideCursor: Boolean = true,
        val reclineMode: Boolean = false,
        val solidGlass: Boolean = false,
        val reduceMotion: Boolean = false,
        val soundsEnabled: Boolean = true,
        val dwellMs: Long = 850L,
        val pcMode: String = "desktop",
        val pcPlaying: Boolean = false,
        val pcPositionSec: Float = 0f,
        val pcDurationSec: Float = 0f,
        val pcFormat: String = "flat",
        val pcArcDeg: Float = 90f,
        val pcMbps: Float = 30f,
        val pcLimitMbps: Float = 30f,
        val pcMaxMbps: Float = 68f,
        val pcAutoBitrate: Boolean = true,
        val pcQualityReason: String = "Waiting for PC",
        val pcEnvironment: String = "studio",
        val pcSubsEnabled: Boolean = false,
        val pcGazeEnabled: Boolean = true,
        val pcTheater: Boolean = false,
        val pcBlur: Boolean = false,
        val pcWindowCaptureAvailable: Boolean = false,
        val pcWindowSlots: List<RemoteWindowSlot> = emptyList(),
        val pcCatalogKind: String = "",
        val pcItems: List<RemoteItem> = emptyList(),
        val pcCatalogLoading: Boolean = false,
        val pcCatalogOffset: Int = 0,
        val pcCatalogTotal: Int = 0,
        val selectedWindowSlot: Int = 1,
    )

    sealed class Action {
        data object Close : Action()
        data object RetryConnect : Action()
        data object ToggleLink : Action()
        data object OpenPhoneSetup : Action()
        data object DismissDisconnect : Action()
        data object RecenterYaw : Action()
        data object ToggleRecline : Action()
        data object OpenKeyboard : Action()
        data object ToggleTheater : Action()
        data object ToggleAutoHide : Action()
        data object ToggleRefresh : Action()
        data object CycleDim : Action()
        data class AdjustIpd(val delta: Float) : Action()
        data class AdjustZoom(val delta: Float) : Action()
        data object CycleCas : Action()
        data object CycleColorBlind : Action()
        data object ToggleGov : Action()
        data object ToggleBreak : Action()
        data object ToggleSolidGlass : Action()
        data object ToggleReduceMotion : Action()
        data object ToggleSounds : Action()
        data object ToggleDwellSpeed : Action()
        data object ResetCalibration : Action()
        data class HostPage(val page: String) : Action()
        data class HostCommand(val action: String, val value: String = "") : Action()
        data class HostCatalog(val kind: String, val offset: Int = 0, val refresh: Boolean = false) : Action()
        data class HostSelect(val kind: String, val id: String, val title: String) : Action()
        data class HostWindowSlot(val slot: Int) : Action()
        data object HostBack : Action()
    }

    private data class UiButton(
        val id: String,
        val rect: RectF,
        val label: String,
        val sublabel: String = "",
        val selected: Boolean = false,
        val tone: Int = 0, // 0=neutral, 1=accent, 2=green, 3=amber, 4=red
        val cornerRadius: Float = SpatialTokens.CARD_RADIUS,
        val icon: Bitmap? = null,
        val onTrigger: () -> Action,
    )

    var mode: OverlayMode = OverlayMode.HIDDEN
        private set
    private var visualMode: OverlayMode = OverlayMode.HIDDEN
    var activeTab: MenuTab = MenuTab.CONTROLS
        private set
    var snapshot: HostSnapshot = HostSnapshot()

    val bitmap: Bitmap = Bitmap.createBitmap(
        SpatialTokens.CANVAS_W,
        SpatialTokens.CANVAS_H,
        Bitmap.Config.ARGB_8888,
    )
    private val canvas = Canvas(bitmap)

    @Volatile var textureVersion: Int = 1
        private set

    // Interruptible Apple-style springs driving open/close, scale, and peripheral rim banners
    private val visibilitySpring = UiSpring(0f, dampingRatio = 1.0f, responseSec = 0.28f)
    private val scaleSpring = UiSpring(0.94f, dampingRatio = 1.0f, responseSec = 0.30f)
    private val bannerSpring = UiSpring(0f, dampingRatio = 1.0f, responseSec = 0.24f)

    private val hoverWeights = HashMap<String, Float>()
    private val buttons = ArrayList<UiButton>()

    private var hoveredId: String? = null
    private var hoverStartMs: Long = 0L
    private var dwellFiredForHover: Boolean = false
    private var gamepadFocus = false
    private var pressedId: String? = null
    private var pressStartMs: Long = 0L

    private var bannerText: String = ""
    private var bannerTone: Int = 0
    private var bannerExpiresMs: Long = 0L
    private var spinnerDeg: Float = 0f
    private var lastFrameMs: Long = 0L
    private var dirty: Boolean = true
    private var layoutInvalid: Boolean = true
    private val timeFmt = SimpleDateFormat("HH:mm", Locale.US)

    private val fillPaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val strokePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE }
    private val shadowPaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val textPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { typeface = SpatialTokens.typeMedium }
    private val boldPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { typeface = SpatialTokens.typeBold }

    val panelScale: Float get() = if (snapshot.reduceMotion || visualMode == OverlayMode.HIDDEN) 1.0f else scaleSpring.value
    val panelAlpha: Float get() = if (visualMode == OverlayMode.HIDDEN) 1.0f else visibilitySpring.value.coerceIn(0f, 1f)
    val isInteractive: Boolean get() = mode != OverlayMode.HIDDEN
    val isVisibleInGl: Boolean get() = mode != OverlayMode.HIDDEN || visibilitySpring.value > 0.02f || bannerSpring.value > 0.02f

    fun showMenu(tab: MenuTab = activeTab, nowMs: Long = System.currentTimeMillis()) {
        activeTab = tab
        gamepadFocus = false
        mode = OverlayMode.MENU
        visualMode = OverlayMode.MENU
        resetPointer(nowMs)
        visibilitySpring.setTarget(1f)
        scaleSpring.setTarget(1f, immediate = snapshot.reduceMotion)
        layoutInvalid = true
        dirty = true
    }

    fun showDisconnect(nowMs: Long = System.currentTimeMillis()) {
        if (mode == OverlayMode.MENU) return
        if (mode != OverlayMode.DISCONNECT) {
            mode = OverlayMode.DISCONNECT
            visualMode = OverlayMode.DISCONNECT
            resetPointer(nowMs)
            visibilitySpring.setTarget(1f)
            scaleSpring.setTarget(1f, immediate = snapshot.reduceMotion)
            layoutInvalid = true
            dirty = true
        }
    }

    fun hide(immediate: Boolean = false) {
        if (mode == OverlayMode.HIDDEN && !immediate) return
        mode = OverlayMode.HIDDEN
        gamepadFocus = false
        hoveredId = null
        pressedId = null
        if (immediate) visualMode = OverlayMode.HIDDEN
        visibilitySpring.setTarget(0f, immediate = immediate)
        scaleSpring.setTarget(0.95f, immediate = immediate || snapshot.reduceMotion)
        dirty = true
    }

    fun showBanner(text: String, tone: Int = 0, durationMs: Long = 2600L, nowMs: Long = 0L) {
        val t = if (nowMs > 0L) nowMs else android.os.SystemClock.uptimeMillis()
        bannerText = text
        bannerTone = tone
        bannerExpiresMs = t + durationMs
        bannerSpring.setTarget(1f)
        dirty = true
    }

    fun updateSnapshot(newSnap: HostSnapshot) {
        val changed = newSnap != snapshot
        snapshot = newSnap
        if (changed) {
            layoutInvalid = true
            dirty = true
        }
    }

    fun onPointerDown(nowMs: Long) {
        gamepadFocus = false
        if (hoveredId != null) {
            pressedId = hoveredId
            pressStartMs = nowMs
            dirty = true
        }
    }

    fun onPointerUp(nowMs: Long): Action? {
        val pid = pressedId
        pressedId = null
        dirty = true
        if (pid != null && pid == hoveredId) {
            return fireButton(pid, nowMs)
        }
        // If hovering a button cleanly even on a quick tap without pre-down match
        val hid = hoveredId
        if (hid != null && pid == null) {
            return fireButton(hid, nowMs)
        }
        return null
    }

    fun cancelPress() {
        if (pressedId != null) {
            pressedId = null
            dirty = true
        }
    }

    fun moveGamepadFocus(dx: Int, dy: Int): Boolean {
        if (mode == OverlayMode.HIDDEN || (dx == 0 && dy == 0)) return false
        if (layoutInvalid) {
            rebuildLayout()
            layoutInvalid = false
        }
        if (buttons.isEmpty()) return false
        val points = buttons.map { FocusPoint(it.id, it.rect.centerX(), it.rect.centerY()) }
        val next = focusNext(points, hoveredId, dx, dy) ?: return false
        if (next != hoveredId) {
            hoveredId = next
            hoverStartMs = SystemClock.uptimeMillis()
            dwellFiredForHover = true
            pressedId = null
            dirty = true
        }
        gamepadFocus = true
        return true
    }

    fun update(aimU: Float, aimV: Float, onPanel: Boolean, nowMs: Long): Pair<Float, Action?> {
        val dt = if (lastFrameMs > 0L) ((nowMs - lastFrameMs).coerceIn(1L, 50L)) / 1000f else 0.016f
        lastFrameMs = nowMs

        if (bannerText.isNotEmpty() && nowMs >= bannerExpiresMs) {
            bannerSpring.setTarget(0f)
            if (bannerSpring.value <= 0.01f) bannerText = ""
            dirty = true
        } else if (!bannerSpring.isSettled()) {
            dirty = true
        }

        val prevVis = visibilitySpring.value
        val prevScale = scaleSpring.value
        val prevBan = bannerSpring.value
        visibilitySpring.step(dt, snapshot.reduceMotion)
        scaleSpring.step(dt, snapshot.reduceMotion)
        bannerSpring.step(dt, snapshot.reduceMotion)
        if (abs(prevVis - visibilitySpring.value) > 0.001f ||
            abs(prevScale - scaleSpring.value) > 0.001f ||
            abs(prevBan - bannerSpring.value) > 0.001f
        ) {
            dirty = true
        }

        if (mode == OverlayMode.HIDDEN && visibilitySpring.value <= 0.02f && visualMode != OverlayMode.HIDDEN) {
            visualMode = OverlayMode.HIDDEN
            buttons.clear()
            dirty = true
        }

        if (visualMode == OverlayMode.DISCONNECT) {
            spinnerDeg = (spinnerDeg + dt * 260f) % 360f
            dirty = true
        }

        if (layoutInvalid) {
            rebuildLayout()
            layoutInvalid = false
            dirty = true
        }

        var dwellProgress = 0f
        var committedAction: Action? = null

        if (mode != OverlayMode.HIDDEN) {
            val px = aimU * SpatialTokens.CANVAS_W
            val py = aimV * SpatialTokens.CANVAS_H
            val gazeHitBtn = if (onPanel && visibilitySpring.value > 0.45f) {
                buttons.firstOrNull { it.rect.contains(px, py) }
            } else {
                null
            }
            if (gazeHitBtn != null) gamepadFocus = false
            val newHover = if (gamepadFocus) hoveredId else gazeHitBtn?.id
            if (newHover != hoveredId) {
                hoveredId = newHover
                hoverStartMs = nowMs
                dwellFiredForHover = false
                if (pressedId != null && pressedId != newHover) {
                    // Cancel press if gaze moved cleanly off target before release
                    pressedId = null
                }
                dirty = true
            }

            // Smooth 100 ms hover ramp per button (target stays geometrically stationary!)
            val stepHover = dt / 0.10f
            for (b in buttons) {
                val cur = hoverWeights[b.id] ?: 0f
                val tgt = if (b.id == hoveredId) 1f else 0f
                if (abs(cur - tgt) > 0.005f) {
                    val nxt = if (tgt > cur) min(1f, cur + stepHover) else max(0f, cur - stepHover)
                    hoverWeights[b.id] = nxt
                    dirty = true
                }
            }

            if (newHover != null && !dwellFiredForHover) {
                val dwellTotal = snapshot.dwellMs.coerceIn(450L, 1500L)
                val elapsed = nowMs - hoverStartMs
                dwellProgress = (elapsed.toFloat() / dwellTotal).coerceIn(0f, 1f)
                if (elapsed >= dwellTotal) {
                    dwellFiredForHover = true
                    hoverStartMs = nowMs
                    committedAction = fireButton(newHover, nowMs)
                    dwellProgress = 0f
                }
            }
        }

        if (dirty) {
            redraw(nowMs)
            dirty = false
        }
        return dwellProgress to committedAction
    }

    private fun fireButton(id: String, nowMs: Long): Action? {
        val btn = buttons.firstOrNull { it.id == id } ?: return null
        if (id == "tab:controls") {
            activeTab = MenuTab.CONTROLS
            layoutInvalid = true
            dirty = true
            return null
        }
        if (id == "tab:display") {
            activeTab = MenuTab.DISPLAY
            layoutInvalid = true
            dirty = true
            return null
        }
        if (id == "tab:comfort") {
            activeTab = MenuTab.COMFORT
            layoutInvalid = true
            dirty = true
            return null
        }
        if (id == "tab:pc") {
            activeTab = MenuTab.PC
            layoutInvalid = true
            dirty = true
            return null
        }
        resetPointer(nowMs)
        return btn.onTrigger()
    }

    private fun resetPointer(nowMs: Long) {
        hoveredId = null
        pressedId = null
        hoverStartMs = nowMs
        dwellFiredForHover = false
    }

    private fun rebuildLayout() {
        buttons.clear()
        when (mode) {
            OverlayMode.HIDDEN -> Unit
            OverlayMode.DISCONNECT -> buildDisconnectButtons()
            OverlayMode.MENU -> buildMenuButtons()
        }
    }

    private fun buildDisconnectButtons() {
        val topY = 415f
        val botY = 505f
        val gap = 18f
        val cols = 4
        val left = 210f
        val right = 1070f
        val w = (right - left - gap * (cols - 1)) / cols
        val linkLabel = if (snapshot.wifiMode) "Use USB" else "Use Wi-Fi"

        buttons.add(UiButton("dc:retry", RectF(left, topY, left + w, botY), "Retry", tone = 1) { Action.RetryConnect })
        val x1 = left + (w + gap)
        buttons.add(UiButton("dc:link", RectF(x1, topY, x1 + w, botY), linkLabel) { Action.ToggleLink })
        val x2 = left + (w + gap) * 2
        buttons.add(UiButton("dc:setup", RectF(x2, topY, x2 + w, botY), "Setup", tone = 3) { Action.OpenPhoneSetup })
        val x3 = left + (w + gap) * 3
        buttons.add(UiButton("dc:recenter", RectF(x3, topY, x3 + w, botY), "Center") { Action.RecenterYaw })

        buttons.add(
            UiButton(
                "dc:dismiss",
                RectF(520f, 528f, 760f, 600f),
                "Hide Alert",
                cornerRadius = SpatialTokens.PILL_RADIUS,
            ) { Action.DismissDisconnect },
        )
    }

    private fun buildMenuButtons() {
        // Left Sidebar (x = 42..262)
        val sx0 = 42f
        val sx1 = 262f
        val tabH = 64f
        buttons.add(
            UiButton(
                "tab:controls",
                RectF(sx0, 142f, sx1, 142f + tabH),
                "Controls",
                selected = activeTab == MenuTab.CONTROLS,
            ) { Action.RecenterYaw },
        )
        buttons.add(
            UiButton(
                "tab:display",
                RectF(sx0, 216f, sx1, 216f + tabH),
                "Display",
                selected = activeTab == MenuTab.DISPLAY,
            ) { Action.RecenterYaw },
        )
        buttons.add(
            UiButton(
                "tab:comfort",
                RectF(sx0, 290f, sx1, 290f + tabH),
                "Comfort",
                selected = activeTab == MenuTab.COMFORT,
            ) { Action.RecenterYaw },
        )
        buttons.add(
            UiButton(
                "tab:pc",
                RectF(sx0, 364f, sx1, 364f + tabH),
                "PC",
                selected = activeTab == MenuTab.PC,
            ) { Action.RecenterYaw },
        )
        buttons.add(
            UiButton(
                "menu:setup",
                RectF(sx0, 454f, sx1, 522f),
                "Phone Setup",
                tone = 1,
            ) { Action.OpenPhoneSetup },
        )
        buttons.add(
            UiButton(
                "menu:close",
                RectF(sx0, 566f, sx1, 642f),
                "Close",
                tone = 4,
                cornerRadius = SpatialTokens.PILL_RADIUS,
            ) { Action.Close },
        )

        // Main Body (x = 304..1234, y = 138..668)
        val x0 = 310f
        val x1 = 1230f
        val gap = 20f
        val colW = (x1 - x0 - gap) / 2f
        val rowH = 112f
        val r0 = 150f
        val r1 = r0 + rowH + gap
        val r2 = r1 + rowH + gap

        when (activeTab) {
            MenuTab.CONTROLS -> {
                buttons.add(
                    UiButton(
                        "c:recenter",
                        RectF(x0, r0, x0 + colW, r0 + rowH),
                        "Recenter View",
                        if (snapshot.reclineMode) "Yaw + Pitch" else "Horizon Yaw",
                        tone = 1,
                    ) { Action.RecenterYaw },
                )
                buttons.add(
                    UiButton(
                        "c:recline",
                        RectF(x0 + colW + gap, r0, x1, r0 + rowH),
                        "Recline (Bed)",
                        if (snapshot.reclineMode) "ON — Pitch Unlocked" else "OFF — Level Horizon",
                        selected = snapshot.reclineMode,
                    ) { Action.ToggleRecline },
                )
                buttons.add(
                    UiButton(
                        "c:theater",
                        RectF(x0, r1, x0 + colW, r1 + rowH),
                        "Theater Black",
                        if (snapshot.theaterMode) "Pure OLED Black Void" else "Dim Room Grid",
                        selected = snapshot.theaterMode,
                    ) { Action.ToggleTheater },
                )
                buttons.add(
                    UiButton(
                        "c:autohide",
                        RectF(x0 + colW + gap, r1, x1, r1 + rowH),
                        "Movie Cursor",
                        if (snapshot.autoHideCursor) "Auto-Hide When Still" else "Always Visible",
                        selected = snapshot.autoHideCursor,
                    ) { Action.ToggleAutoHide },
                )
                buttons.add(
                    UiButton(
                        "c:keybd",
                        RectF(x0, r2, x0 + colW, r2 + rowH),
                        "Gaze Keyboard",
                        "Open QWERTY + Win+H",
                        tone = 1,
                    ) { Action.OpenKeyboard },
                )
                buttons.add(
                    UiButton(
                        "c:hz",
                        RectF(x0 + colW + gap, r2, x1, r2 + rowH),
                        if (snapshot.use60Hz) "60Hz Cool Mode" else "120Hz Smooth",
                        if (snapshot.use60Hz) "Tap for 120Hz" else "Tap for 60Hz Cool",
                        tone = if (snapshot.use60Hz) 2 else 3,
                    ) { Action.ToggleRefresh },
                )
            }

            MenuTab.DISPLAY -> {
                val thirdW = (x1 - x0 - gap * 2f) / 3f
                buttons.add(
                    UiButton("d:ipd-", RectF(x0, r0, x0 + thirdW, r0 + rowH), "IPD -0.5 mm") {
                        Action.AdjustIpd(-0.5f)
                    },
                )
                buttons.add(
                    UiButton(
                        "d:ipd_val",
                        RectF(x0 + thirdW + gap, r0, x0 + thirdW * 2f + gap, r0 + rowH),
                        String.format(Locale.US, "IPD %.1f mm", snapshot.ipdMm),
                        "Default 71.5 mm",
                        tone = 1,
                    ) { Action.AdjustIpd(0f) },
                )
                buttons.add(
                    UiButton("d:ipd+", RectF(x0 + thirdW * 2f + gap * 2f, r0, x1, r0 + rowH), "IPD +0.5 mm") {
                        Action.AdjustIpd(+0.5f)
                    },
                )

                buttons.add(
                    UiButton("d:zoom-", RectF(x0, r1, x0 + thirdW, r1 + rowH), "Zoom -0.02") {
                        Action.AdjustZoom(-0.02f)
                    },
                )
                buttons.add(
                    UiButton(
                        "d:zoom_val",
                        RectF(x0 + thirdW + gap, r1, x0 + thirdW * 2f + gap, r1 + rowH),
                        String.format(Locale.US, "Zoom %.2f", snapshot.zoom),
                        "Default 0.87",
                        tone = 1,
                    ) { Action.AdjustZoom(0f) },
                )
                buttons.add(
                    UiButton("d:zoom+", RectF(x0 + thirdW * 2f + gap * 2f, r1, x1, r1 + rowH), "Zoom +0.02") {
                        Action.AdjustZoom(+0.02f)
                    },
                )

                val casLbl = when {
                    snapshot.casStrength >= 0.75f -> "CAS: HIGH"
                    snapshot.casStrength >= 0.25f -> "CAS: MED"
                    else -> "CAS: OFF"
                }
                val dimLbl = when (snapshot.dimIdx) {
                    1 -> "Bright: 15%"
                    2 -> "Bright: 70%"
                    else -> "Bright: 35%"
                }
                buttons.add(
                    UiButton("d:cas", RectF(x0, r2, x0 + colW, r2 + rowH), casLbl, "Phone Sharpen (0% BW)") {
                        Action.CycleCas
                    },
                )
                buttons.add(
                    UiButton("d:bright", RectF(x0 + colW + gap, r2, x1, r2 + rowH), dimLbl, "OLED Brightness") {
                        Action.CycleDim
                    },
                )
            }

            MenuTab.COMFORT -> {
                buttons.add(
                    UiButton(
                        "f:gov",
                        RectF(x0, r0, x0 + colW, r0 + rowH),
                        if (snapshot.govEnabled) "Thermal Gov: AUTO" else "Thermal Gov: OFF",
                        "Protects battery & frame rate",
                        selected = snapshot.govEnabled,
                    ) { Action.ToggleGov },
                )
                buttons.add(
                    UiButton(
                        "f:brk",
                        RectF(x0 + colW + gap, r0, x1, r0 + rowH),
                        if (snapshot.breakEnabled) "20m Break: ON" else "20m Break: OFF",
                        "Gentle eye rest reminder",
                        selected = snapshot.breakEnabled,
                    ) { Action.ToggleBreak },
                )
                buttons.add(
                    UiButton(
                        "f:solid",
                        RectF(x0, r1, x0 + colW, r1 + rowH),
                        if (snapshot.solidGlass) "Solid Glass: ON" else "Solid Glass: OFF",
                        "High-contrast opaque panels",
                        selected = snapshot.solidGlass,
                    ) { Action.ToggleSolidGlass },
                )
                buttons.add(
                    UiButton(
                        "f:motion",
                        RectF(x0 + colW + gap, r1, x1, r1 + rowH),
                        if (snapshot.reduceMotion) "Reduce Motion: ON" else "Reduce Motion: OFF",
                        "Cross-fade without springs",
                        selected = snapshot.reduceMotion,
                    ) { Action.ToggleReduceMotion },
                )
                val cbLbl = when (snapshot.cbMode) {
                    1 -> "Color-Blind: PROT"
                    2 -> "Color-Blind: DEUT"
                    3 -> "Color-Blind: TRIT"
                    else -> "Color-Blind: OFF"
                }
                buttons.add(
                    UiButton("f:cb", RectF(x0, r2, x0 + colW, r2 + rowH), cbLbl, "Daltonization filter") {
                        Action.CycleColorBlind
                    },
                )
                buttons.add(
                    UiButton("f:reset", RectF(x0 + colW + gap, r2, x1, r2 + rowH), "Reset JioDive Fit", "Restore defaults", tone = 4) {
                        Action.ResetCalibration
                    },
                )
            }
            MenuTab.PC -> buildPcButtons(x0, x1, gap, colW, rowH, r0, r1, r2)
        }
    }

    private var hostPage: String = "home"

    fun setHostPage(page: String) {
        hostPage = page
        layoutInvalid = true
        dirty = true
    }

    private fun buildPcButtons(x0: Float, x1: Float, gap: Float, colW: Float, rowH: Float,
                               r0: Float, r1: Float, r2: Float) {
        if (snapshot.pcCatalogKind.isNotEmpty()) {
            buttons.add(UiButton("pc:back", RectF(x0, 604f, x0 + 180f, 664f), "Back") { Action.HostBack })
            val mid = (x1 + x0) * .5f
            buttons.add(UiButton("pc:prev", RectF(x0 + 198f, 604f, mid - 10f, 664f), "Previous") {
                Action.HostCatalog(snapshot.pcCatalogKind, (snapshot.pcCatalogOffset - 6).coerceAtLeast(0))
            })
            buttons.add(UiButton("pc:next", RectF(mid + 10f, 604f, x1 - 198f, 664f), "Next") {
                Action.HostCatalog(snapshot.pcCatalogKind, snapshot.pcCatalogOffset + 6)
            })
            buttons.add(UiButton("pc:refresh", RectF(x1 - 180f, 604f, x1, 664f), "Refresh") {
                Action.HostCatalog(snapshot.pcCatalogKind, snapshot.pcCatalogOffset, refresh = true)
            })
            snapshot.pcItems.take(6).forEachIndexed { index, item ->
                val col = index % 2
                val row = index / 2
                val left = x0 + col * (colW + gap)
                val top = r0 + row * (rowH + gap)
                val kind = snapshot.pcCatalogKind
                val slotName = listOf("Left", "Center", "Right")[snapshot.selectedWindowSlot.coerceIn(0, 2)]
                buttons.add(UiButton("pc:item:$index", RectF(left, top, left + colW, top + rowH), item.title.take(32),
                    if (kind == "windows") "Assign to $slotName display" else "Select", icon = item.icon) {
                    Action.HostSelect(kind, item.id, item.title)
                })
            }
            if (snapshot.pcItems.isEmpty()) {
                val label = if (snapshot.pcCatalogLoading) "Searching this PC…" else "No items found"
                buttons.add(UiButton("pc:empty", RectF(x0, r1, x1, r1 + rowH), label,
                    if (snapshot.pcCatalogLoading) "The scan runs in the background" else "Refresh to scan again", tone = 3) {
                    Action.HostCatalog(snapshot.pcCatalogKind, snapshot.pcCatalogOffset, refresh = true)
                })
            }
            return
        }

        val pcColW = (x1 - x0 - gap * 2f) / 3f
        fun add(id: String, col: Int, row: Int, title: String, sub: String = "", action: () -> Action) {
            val left = x0 + col * (pcColW + gap)
            val top = r0 + row * (rowH + 10f)
            buttons.add(UiButton(id, RectF(left, top, left + pcColW, top + rowH), title, sub, onTrigger = action))
        }
        when (hostPage) {
            "settings" -> {
                add("pc:bitrate", 0, 0, "Bitrate ${snapshot.pcMbps.toInt()} Mbps",
                    if (snapshot.pcAutoBitrate) "Auto · ceiling ${snapshot.pcMaxMbps.toInt()} Mbps" else "Manual target · thermal guarded") {
                    Action.HostCommand("bitrate", "next")
                }
                add("pc:format", 1, 0, "Format: ${snapshot.pcFormat}", "Cycle layout") { Action.HostCommand("cycle_format") }
                add("pc:environment", 2, 0, "Environment", snapshot.pcEnvironment) { Action.HostCommand("environment") }
                add("pc:arc-", 0, 1, "Screen arc −15°", "${snapshot.pcArcDeg.toInt()}°") {
                    Action.HostCommand("arc", (snapshot.pcArcDeg - 15f).coerceIn(55f, 155f).toString())
                }
                add("pc:arc+", 1, 1, "Screen arc +15°", "${snapshot.pcArcDeg.toInt()}°") {
                    Action.HostCommand("arc", (snapshot.pcArcDeg + 15f).coerceIn(55f, 155f).toString())
                }
                add("pc:theater", 2, 1, if (snapshot.pcTheater) "Theater: ON" else "Theater: OFF") {
                    Action.HostCommand("theater", (!snapshot.pcTheater).toString())
                }
                add("pc:subs", 0, 2, if (snapshot.pcSubsEnabled) "Subtitles: ON" else "Subtitles: OFF") {
                    Action.HostCommand("subtitles", (!snapshot.pcSubsEnabled).toString())
                }
                add("pc:gaze", 1, 2, if (snapshot.pcGazeEnabled) "Gaze mouse: ON" else "Gaze mouse: OFF") {
                    Action.HostCommand("gaze", (!snapshot.pcGazeEnabled).toString())
                }
                add("pc:blur", 2, 2, if (snapshot.pcBlur) "Menu blur: ON" else "Menu blur: OFF") {
                    Action.HostCommand("blur", (!snapshot.pcBlur).toString())
                }
                buttons.add(UiButton("pc:back", RectF(x0, 604f, x0 + 180f, 664f), "Back") { Action.HostPage("home") })
            }
            "windows" -> {
                val slotW = (x1 - x0 - gap * 2f) / 3f
                for (slot in 0..2) {
                    val item = snapshot.pcWindowSlots.getOrNull(slot)
                    val left = x0 + slot * (slotW + gap)
                    buttons.add(UiButton("pc:slot:$slot", RectF(left, r0, left + slotW, r0 + rowH),
                        listOf("Left", "Center", "Right")[slot], item?.title?.ifEmpty { "Empty" } ?: "Empty",
                        selected = snapshot.selectedWindowSlot == slot) { Action.HostWindowSlot(slot) })
                }
                val slot = snapshot.selectedWindowSlot.coerceIn(0, 2)
                val selected = snapshot.pcWindowSlots.getOrNull(slot)
                add("pc:pick", 0, 1, "Choose window", selected?.title ?: "Select a slot") { Action.HostCatalog("windows") }
                add("pc:remove", 1, 1, "Remove from slot") { Action.HostCommand("window_remove") }
                add("pc:focus", 2, 1, "Focus window") { Action.HostCommand("window_focus") }
                add("pc:shape", 0, 2, if (selected?.curved != false) "Shape: Curved" else "Shape: Flat") {
                    Action.HostCommand("window_shape")
                }
                add("pc:size-", 1, 2, "Size −", "${((selected?.scale ?: 1f) * 100).toInt()}%") {
                    Action.HostCommand("window_scale", ((selected?.scale ?: 1f) - .05f).coerceAtLeast(.75f).toString())
                }
                add("pc:size+", 2, 2, "Size +", "${((selected?.scale ?: 1f) * 100).toInt()}%") {
                    Action.HostCommand("window_scale", ((selected?.scale ?: 1f) + .05f).coerceAtMost(1.25f).toString())
                }
                buttons.add(UiButton("pc:back", RectF(x0, 604f, x0 + 180f, 664f), "Back") { Action.HostPage("home") })
            }
            else -> {
                val modes = listOf("desktop", "scene", "media", "steamvr", "windows", "mtp")
                val labels = mapOf("desktop" to "Desktop", "scene" to "3D Room", "media" to "Media",
                    "steamvr" to "SteamVR", "windows" to "Window displays", "mtp" to "MTP test")
                val modeIndex = modes.indexOf(snapshot.pcMode).coerceAtLeast(0)
                val nextMode = modes[(modeIndex + 1) % modes.size]
                add("pc:mode", 0, 0, "Mode: ${labels[snapshot.pcMode] ?: snapshot.pcMode}", "Next: ${labels[nextMode]}") {
                    Action.HostCommand("mode", nextMode)
                }
                add("pc:play", 1, 0, if (snapshot.pcPlaying) "Pause" else "Play",
                    if (snapshot.pcDurationSec > 0f) String.format(Locale.US, "%.1f / %.1f min", snapshot.pcPositionSec / 60f, snapshot.pcDurationSec / 60f) else "Media playback") {
                    Action.HostCommand("play", (!snapshot.pcPlaying).toString())
                }
                add("pc:quality", 2, 0, "Quality ${snapshot.pcMbps.toInt()} Mbps",
                    if (snapshot.pcAutoBitrate) snapshot.pcQualityReason.take(26) else "Manual target") {
                    Action.HostCommand("bitrate", "next")
                }
                add("pc:apps", 0, 1, "App Library", "Windows Start Menu") { Action.HostCatalog("apps") }
                add("pc:videos", 1, 1, "Videos", "Windows Videos folder") { Action.HostCatalog("media") }
                add("pc:windows", 2, 1, "Window layout", if (snapshot.pcWindowCaptureAvailable) "Three PC displays" else "Helper not built") {
                    Action.HostPage("windows")
                }
                add("pc:settings", 0, 2, "PC display settings", "Arc, format, environment") { Action.HostPage("settings") }
                add("pc:environment", 1, 2, "Environment", snapshot.pcEnvironment) { Action.HostCommand("environment") }
                add("pc:subs", 2, 2, if (snapshot.pcSubsEnabled) "Subtitles: ON" else "Subtitles: OFF") {
                    Action.HostCommand("subtitles", (!snapshot.pcSubsEnabled).toString())
                }
            }
        }
    }

    private fun redraw(nowMs: Long) {
        bitmap.eraseColor(Color.TRANSPARENT)

        // Peripheral top-rim banner (also visible cleanly when HUD menu is closed)
        if (bannerText.isNotEmpty() && bannerSpring.value > 0.02f) {
            val bAlpha = bannerSpring.value.coerceIn(0f, 1f)
            val bRect = RectF(310f, 14f, 970f, 74f)
            val fill = when (bannerTone) {
                2 -> 0xE6155E3F.toInt()
                3 -> 0xE6855312.toInt()
                4 -> 0xE67D2428.toInt()
                else -> 0xE0132233.toInt()
            }
            val aFill = Color.argb((Color.alpha(fill) * bAlpha).toInt(), Color.red(fill), Color.green(fill), Color.blue(fill))
            val aRim = Color.argb((120 * bAlpha).toInt(), 255, 255, 255)
            SpatialTokens.drawGlassSurface(
                canvas, bRect, SpatialTokens.PILL_RADIUS, aFill, aRim, 2f, fillPaint, strokePaint, shadowPaint,
            )
            boldPaint.textAlign = Paint.Align.CENTER
            boldPaint.textSize = SpatialTokens.TYPE_BODY
            boldPaint.color = Color.argb((255 * bAlpha).toInt(), 255, 255, 255)
            SpatialTokens.drawCenteredText(canvas, bannerText, bRect.centerX(), bRect.centerY(), boldPaint)
        }

        if (visualMode == OverlayMode.HIDDEN && visibilitySpring.value <= 0.02f) {
            textureVersion += 1
            return
        }

        val chromeCol = if (snapshot.solidGlass) SpatialTokens.CHROME_SOLID else SpatialTokens.CHROME_GLASS
        val panelCol = if (snapshot.solidGlass) SpatialTokens.PANEL_SOLID else SpatialTokens.PANEL_GLASS

        if (visualMode == OverlayMode.DISCONNECT) {
            val win = RectF(150f, 92f, 1130f, 636f)
            SpatialTokens.drawGlassSurface(
                canvas, win, SpatialTokens.WINDOW_RADIUS, panelCol, SpatialTokens.RIM_LIGHT, 2f, fillPaint, strokePaint, shadowPaint,
            )

            // Spinner arc in header
            val cx = 240f
            val cy = 186f
            strokePaint.color = if (snapshot.linkOk) SpatialTokens.STATUS_GREEN else SpatialTokens.ACCENT_CYAN
            strokePaint.strokeWidth = 6f
            canvas.drawArc(RectF(cx - 28f, cy - 28f, cx + 28f, cy + 28f), spinnerDeg, 260f, false, strokePaint)

            boldPaint.textAlign = Paint.Align.LEFT
            boldPaint.textSize = SpatialTokens.TYPE_TITLE
            boldPaint.color = SpatialTokens.TEXT_PRIMARY
            canvas.drawText(
                if (snapshot.linkText.isNotEmpty()) snapshot.linkText else "PC Stream Waiting",
                298f,
                182f,
                boldPaint,
            )

            textPaint.textAlign = Paint.Align.LEFT
            textPaint.textSize = SpatialTokens.TYPE_BODY
            textPaint.color = SpatialTokens.TEXT_SECONDARY
            val hint = snapshot.linkHint.ifEmpty {
                if (snapshot.wifiMode) "Ensure pc-host/server.py --wifi is running" else "Connect USB or start server.py on PC"
            }
            canvas.drawText(hint, 298f, 224f, textPaint)

            // Telemetry chip strip
            val infoRect = RectF(210f, 268f, 1070f, 368f)
            SpatialTokens.drawGlassSurface(
                canvas, infoRect, SpatialTokens.CARD_RADIUS, chromeCol, 0x26FFFFFF, 1.5f, fillPaint, strokePaint,
            )
            val nowStr = snapshot.timeText.ifEmpty { timeFmt.format(Date()) }
            val linkChip = if (snapshot.wifiMode) "5 GHz Wi-Fi" else "USB Link"
            boldPaint.textAlign = Paint.Align.CENTER
            boldPaint.textSize = SpatialTokens.TYPE_BODY
            boldPaint.color = SpatialTokens.TEXT_PRIMARY
            SpatialTokens.drawCenteredText(
                canvas,
                String.format(
                    Locale.US,
                    "%s   |   Battery %d%%   |   %.1f°C   |   %s   |   %s",
                    nowStr,
                    snapshot.batteryPct,
                    snapshot.batTempC,
                    linkChip,
                    if (snapshot.use60Hz) "60Hz Cool" else "120Hz",
                ),
                infoRect.centerX(),
                infoRect.centerY(),
                boldPaint,
            )
        } else if (visualMode == OverlayMode.MENU) {
            val fullWin = RectF(18f, 22f, SpatialTokens.CANVAS_W - 18f, SpatialTokens.CANVAS_H - 22f)
            SpatialTokens.drawGlassSurface(
                canvas, fullWin, SpatialTokens.WINDOW_RADIUS, panelCol, SpatialTokens.RIM_LIGHT, 2f, fillPaint, strokePaint, shadowPaint,
            )

            // Darker Chrome Sidebar
            val sideRect = RectF(26f, 30f, 278f, SpatialTokens.CANVAS_H - 30f)
            SpatialTokens.drawGlassSurface(
                canvas, sideRect, SpatialTokens.WINDOW_RADIUS - 8f, chromeCol, 0x22FFFFFF, 1f, fillPaint, strokePaint,
            )
            boldPaint.textAlign = Paint.Align.LEFT
            boldPaint.textSize = 30f
            boldPaint.color = 0xFF5CE1FF.toInt()
            canvas.drawText("t-8-VR", 48f, 84f, boldPaint)
            textPaint.textAlign = Paint.Align.LEFT
            textPaint.textSize = SpatialTokens.TYPE_CAPTION
            textPaint.color = SpatialTokens.TEXT_TERTIARY
            canvas.drawText("JioDive Spatial", 48f, 114f, textPaint)

            // Top Header & Telemetry Bar
            boldPaint.textAlign = Paint.Align.LEFT
            boldPaint.textSize = SpatialTokens.TYPE_TITLE
            boldPaint.color = SpatialTokens.TEXT_PRIMARY
            val headerTitle = when (activeTab) {
                MenuTab.CONTROLS -> "Control Center"
                MenuTab.DISPLAY -> "Display & Optics"
                MenuTab.COMFORT -> "Comfort & Accessibility"
                MenuTab.PC -> "PC Control"
            }
            canvas.drawText(headerTitle, 314f, 86f, boldPaint)

            // Status pill on top right
            val statusPill = RectF(826f, 44f, 1230f, 102f)
            val statusBg = if (snapshot.linkOk) 0xD9164E38.toInt() else 0xD9593C12.toInt()
            SpatialTokens.drawGlassSurface(
                canvas, statusPill, SpatialTokens.PILL_RADIUS, statusBg, 0x40FFFFFF, 1.5f, fillPaint, strokePaint,
            )
            val nowStr = snapshot.timeText.ifEmpty { timeFmt.format(Date()) }
            val linkBrief = if (snapshot.linkOk) {
                String.format(Locale.US, "%s %.0fms", if (snapshot.wifiMode) "Wi-Fi" else "USB", snapshot.echoMs)
            } else {
                "Disconnected"
            }
            boldPaint.textAlign = Paint.Align.CENTER
            boldPaint.textSize = SpatialTokens.TYPE_CAPTION
            boldPaint.color = SpatialTokens.TEXT_PRIMARY
            SpatialTokens.drawCenteredText(
                canvas,
                String.format(Locale.US, "%s · %d%% · %.1f°C · %s", nowStr, snapshot.batteryPct, snapshot.batTempC, linkBrief),
                statusPill.centerX(),
                statusPill.centerY(),
                boldPaint,
            )
        }

        // Draw Interactive Buttons with Apple hover glow & 97% press feedback
        for (btn in buttons) {
            val h = hoverWeights[btn.id] ?: 0f
            val isPressed = btn.id == pressedId
            val r = if (isPressed) {
                val cx = btn.rect.centerX()
                val cy = btn.rect.centerY()
                val hw = btn.rect.width() * 0.485f
                val hh = btn.rect.height() * 0.485f
                RectF(cx - hw, cy - hh, cx + hw, cy + hh)
            } else {
                btn.rect
            }

            val baseBg = when {
                btn.selected -> SpatialTokens.BTN_SELECTED_BG
                btn.tone == 1 -> 0xD91A4F73.toInt()
                btn.tone == 2 -> 0xD9186646.toInt()
                btn.tone == 3 -> 0xD9784E14.toInt()
                btn.tone == 4 -> 0xD9732429.toInt()
                else -> SpatialTokens.BTN_IDLE
            }
            val hoverBg = when {
                btn.selected -> 0xFFFFFFFF.toInt()
                else -> SpatialTokens.BTN_HOVER
            }
            val fill = if (isPressed) SpatialTokens.BTN_PRESS else SpatialTokens.blendArgb(baseBg, hoverBg, h)
            val rim = when {
                isPressed || h > 0.6f -> SpatialTokens.RIM_HOVER
                btn.selected -> SpatialTokens.RIM_ACTIVE
                else -> SpatialTokens.RIM_LIGHT
            }
            val rimW = if (isPressed || h > 0.3f) 3f else 1.5f
            SpatialTokens.drawGlassSurface(
                canvas, r, btn.cornerRadius, fill, rim, rimW, fillPaint, strokePaint,
            )

            val textCenterX = if (btn.icon != null) {
                val iconSize = min(72f, r.height() - 24f)
                canvas.drawBitmap(btn.icon, null, RectF(r.left + 18f, r.centerY() - iconSize / 2f,
                    r.left + 18f + iconSize, r.centerY() + iconSize / 2f), fillPaint)
                r.centerX() + iconSize * .32f
            } else r.centerX()

            val fg = if (btn.selected && !isPressed) SpatialTokens.BTN_SELECTED_FG else SpatialTokens.TEXT_PRIMARY
            val subFg = if (btn.selected && !isPressed) 0xAA0C1521.toInt() else SpatialTokens.TEXT_SECONDARY
            boldPaint.textAlign = Paint.Align.CENTER
            boldPaint.color = fg
            if (btn.sublabel.isEmpty()) {
                boldPaint.textSize = if (btn.label.length >= 13) 22f else SpatialTokens.TYPE_HEADLINE
                SpatialTokens.drawCenteredText(canvas, btn.label, textCenterX, r.centerY(), boldPaint)
            } else {
                boldPaint.textSize = SpatialTokens.TYPE_HEADLINE
                SpatialTokens.drawCenteredText(canvas, btn.label, textCenterX, r.centerY() - 15f, boldPaint)
                textPaint.textAlign = Paint.Align.CENTER
                textPaint.textSize = SpatialTokens.TYPE_CAPTION
                textPaint.color = subFg
                SpatialTokens.drawCenteredText(canvas, btn.sublabel, textCenterX, r.centerY() + 20f, textPaint)
            }
        }

        textureVersion += 1
    }

    /** Compute aim UV on the floating glass panel (`relRotColMajor = R_anchor^T * R_now`). */
    fun computeAimFromRelRot(relRotColMajor: FloatArray): Triple<Float, Float, Boolean> {
        val kx = -relRotColMajor[6]
        val ky = -relRotColMajor[7]
        val kz = -relRotColMajor[8]
        if (kz >= -0.05f) return Triple(0.5f, 0.5f, false)
        val invNegZ = 1.0f / max(0.05f, -kz)
        val hitX = kx * invNegZ
        val hitY = ky * invNegZ
        val aimU = 0.5f + (hitX / SpatialTokens.PANEL_HALF_W) * 0.5f
        val aimV = 0.5f - ((hitY - SpatialTokens.PANEL_CENTER_Y) / SpatialTokens.PANEL_HALF_H) * 0.5f
        val onPanel = (aimU in 0f..1f) && (aimV in 0f..1f)
        return Triple(aimU, aimV, onPanel)
    }
}
