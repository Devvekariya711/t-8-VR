package com.t8vr.client.menu.screens

import com.t8vr.client.menu.state.ConnectionPhase
import com.t8vr.client.menu.state.MenuEvent
import com.t8vr.client.menu.state.MenuSnapshot
import com.t8vr.client.menu.state.MenuStateStore
import com.t8vr.client.menu.state.ScreenId
import com.t8vr.client.menu.state.SettingsTab
import com.t8vr.client.menu.ui.ButtonVariant
import com.t8vr.client.menu.ui.ButtonWidget
import com.t8vr.client.menu.ui.ListRowWidget
import com.t8vr.client.menu.ui.SliderWidget
import com.t8vr.client.menu.ui.TabBarWidget
import com.t8vr.client.menu.ui.TileWidget
import com.t8vr.client.menu.ui.ToggleWidget
import com.t8vr.client.menu.ui.UiBuildContext
import com.t8vr.client.menu.ui.Widget
import com.t8vr.client.menu.ui.emitGlassPanelBackground
import com.t8vr.client.menu.ui.emitLabel
import com.t8vr.client.menu.ui.emitLucideIcon
import java.util.Locale
import kotlin.math.roundToInt

/**
 * Pure degree-space layout builder for all P0 screens:
 * Connect, ControlCenter, Settings (5 tabs), ModeSwitcher, and MediaControls.
 */
object P0Screens {
    data class BuiltScreen(
        val widthDeg: Float,
        val heightDeg: Float,
        val pitchDeg: Float,
        val widgets: List<Widget>,
        val defaultFocusId: String?,
        val panelRadiusDeg: Float = 3.2f,
        val drawPanelChrome: (UiBuildContext) -> Unit,
    )

    fun build(
        store: MenuStateStore,
        nowMs: Long,
        modePendingSinceMs: Long,
        connectWaitMs: Long,
        spinnerRad: Float,
        onEvent: (MenuEvent) -> Unit,
    ): BuiltScreen {
        val snap = store.snapshot
        return when (store.screen) {
            ScreenId.CONNECT -> buildConnect(snap, nowMs, connectWaitMs, spinnerRad, onEvent)
            ScreenId.CONTROL_CENTER -> buildControlCenter(snap, onEvent)
            ScreenId.SETTINGS -> buildSettings(store, snap, onEvent)
            ScreenId.MODE_SWITCHER -> buildModeSwitcher(snap, nowMs, modePendingSinceMs, onEvent)
            ScreenId.MEDIA_CONTROLS -> buildMediaControls(snap, onEvent)
            ScreenId.HOME_APPS -> P1Screens.buildApps(snap, nowMs, spinnerRad, onEvent)
            ScreenId.HOME_MEDIA -> P1Screens.buildMedia(snap, nowMs, spinnerRad, onEvent)
            ScreenId.WINDOWS_MANAGER -> P1Screens.buildWindowsManager(snap, onEvent)
        }
    }

    private fun formatTime(sec: Float): String {
        val s = sec.toInt().coerceAtLeast(0)
        val m = s / 60
        val r = s % 60
        return String.format(Locale.US, "%d:%02d", m, r)
    }

    internal fun buildStepperPair(
        idPrefix: String,
        label: String,
        valueText: String,
        cx: Float,
        cy: Float,
        w: Float,
        h: Float,
        onDec: () -> Unit,
        onInc: () -> Unit,
    ): Pair<List<Widget>, (UiBuildContext) -> Unit> {
        val dec = ButtonWidget("$idPrefix:dec", "", iconName = "minus", roundIconOnly = true) { onDec() }.apply {
            xDeg = cx - w * 0.5f + 2.6f
            yDeg = cy
            wDeg = 4.4f
            hDeg = 4.4f
        }
        val inc = ButtonWidget("$idPrefix:inc", "", iconName = "plus", roundIconOnly = true) { onInc() }.apply {
            xDeg = cx + w * 0.5f - 2.6f
            yDeg = cy
            wDeg = 4.4f
            hDeg = 4.4f
        }
        val chrome: (UiBuildContext) -> Unit = { ctx ->
            val c = ctx.tokens.color
            ctx.batch.addQuad(
                cxDeg = cx, cyDeg = cy + ctx.staggerOffsetYDeg,
                halfWDeg = w * 0.5f, halfHDeg = h * 0.5f, radiusDeg = 2.0f,
                kind = com.t8vr.client.menu.render.Batch.KIND_GLASS,
                r = c.controlTint[0] * 0.90f, g = c.controlTint[1] * 0.90f, b = c.controlTint[2] * 0.90f,
                a = c.controlTint[3] * ctx.parentOpacity,
            )
            emitLabel(
                ctx, label, cx, cy + 1.05f + ctx.staggerOffsetYDeg,
                ctx.tokens.deg.textSmall, false, w - 10.6f,
                1f, 1f, 1f, c.text2,
            )
            emitLabel(
                ctx, valueText, cx, cy - 1.10f + ctx.staggerOffsetYDeg,
                ctx.tokens.deg.textBody, true, w - 10.6f,
                1f, 1f, 1f, c.text1,
            )
        }
        return listOf(dec, inc) to chrome
    }

    private fun buildControlCenter(snap: MenuSnapshot, onEvent: (MenuEvent) -> Unit): BuiltScreen {
        val panelW = 68f
        val panelH = 47f
        val pDeg = -2f
        val widgets = ArrayList<Widget>()
        val extraChrome = ArrayList<(UiBuildContext) -> Unit>()

        // Row 1: Title + status summary + Quick Voice / Quick Peek + Close
        val headY = pDeg + 19.3f
        widgets.add(
            ButtonWidget(
                "cc:voice",
                "",
                iconName = "volume-2",
                selected = snap.voiceMode != "off",
                roundIconOnly = true,
            ) {
                onEvent(MenuEvent.ToggleQuickVoice)
            }.apply {
                xDeg = 18.4f
                yDeg = headY
                wDeg = 4.4f
                hDeg = 4.4f
            },
        )
        widgets.add(
            ButtonWidget(
                "cc:peek",
                "",
                iconName = "eye",
                selected = snap.peek,
                roundIconOnly = true,
            ) {
                onEvent(MenuEvent.SetPeek(!snap.peek))
            }.apply {
                xDeg = 23.6f
                yDeg = headY
                wDeg = 4.4f
                hDeg = 4.4f
            },
        )
        val closeBtn = ButtonWidget("cc:close", "", iconName = "x", roundIconOnly = true) {
            onEvent(MenuEvent.Close)
        }.apply {
            xDeg = 29.0f
            yDeg = headY
            wDeg = 4.4f
            hDeg = 4.4f
            allowDwell = false
        }
        widgets.add(closeBtn)

        // Row 2: 4 quick tiles (14.4 x 7.0 deg, 1.6 gap -> -31.2..+31.2)
        val tileY = pDeg + 12.4f
        val tileXs = floatArrayOf(-24f, -8f, +8f, +24f)
        val linkIcon = if (snap.wifiMode) "wifi" else "usb"
        val linkLabel = if (snap.wifiMode) "5 GHz Wi-Fi" else "USB Cable"
        val linkSub = if (snap.linkOk) String.format(Locale.US, "%.0f ms", snap.echoMs) else "Waiting"

        widgets.add(
            TileWidget("cc:recenter", "Recenter", if (snap.reclineMode) "Recline ON" else "Level Yaw", "compass", false) {
                onEvent(MenuEvent.Recenter)
            }.apply { xDeg = tileXs[0]; yDeg = tileY; wDeg = 14.4f; hDeg = 7.0f },
        )
        widgets.add(
            TileWidget(
                "cc:hz",
                if (snap.use60Hz) "60 Hz Cool" else "120 Hz Smooth",
                if (snap.use60Hz) "Tap for 120 Hz" else "Tap for 60 Hz",
                "gauge",
                !snap.use60Hz,
            ) { onEvent(MenuEvent.ToggleRefresh) }
                .apply { xDeg = tileXs[1]; yDeg = tileY; wDeg = 14.4f; hDeg = 7.0f },
        )
        widgets.add(
            TileWidget("cc:link", linkLabel, linkSub, linkIcon, snap.linkOk) {
                onEvent(MenuEvent.ToggleLink)
            }.apply { xDeg = tileXs[2]; yDeg = tileY; wDeg = 14.4f; hDeg = 7.0f },
        )
        widgets.add(
            TileWidget("cc:kb", "Keyboard", "QWERTY + Mic", "keyboard", false) {
                onEvent(MenuEvent.OpenKeyboard)
            }.apply { xDeg = tileXs[3]; yDeg = tileY; wDeg = 14.4f; hDeg = 7.0f },
        )

        // Row 3: 4 Workspace Launchers (Apps, Library, Windows, Mode)
        val wsY = pDeg + 5.2f
        widgets.add(
            ButtonWidget("cc:apps", "Apps", "layout-grid", variant = ButtonVariant.SECONDARY) {
                onEvent(MenuEvent.OpenScreen(ScreenId.HOME_APPS))
            }.apply { xDeg = tileXs[0]; yDeg = wsY; wDeg = 14.4f; hDeg = 4.8f },
        )
        widgets.add(
            ButtonWidget("cc:library", "Library", "film", variant = ButtonVariant.SECONDARY) {
                onEvent(MenuEvent.OpenScreen(ScreenId.HOME_MEDIA))
            }.apply { xDeg = tileXs[1]; yDeg = wsY; wDeg = 14.4f; hDeg = 4.8f },
        )
        widgets.add(
            ButtonWidget(
                "cc:windows",
                "Windows",
                "app-window",
                selected = snap.pcMode == "windows",
                variant = ButtonVariant.SECONDARY,
            ) {
                onEvent(MenuEvent.OpenScreen(ScreenId.WINDOWS_MANAGER))
            }.apply { xDeg = tileXs[2]; yDeg = wsY; wDeg = 14.4f; hDeg = 4.8f },
        )
        widgets.add(
            ButtonWidget("cc:ws_mode", "Mode", "layers", variant = ButtonVariant.SECONDARY) {
                onEvent(MenuEvent.OpenScreen(ScreenId.MODE_SWITCHER))
            }.apply { xDeg = tileXs[3]; yDeg = wsY; wDeg = 14.4f; hDeg = 4.8f },
        )

        // Row 4: Environment Quick-Switch (Studio / Lounge / Cinema)
        val envY = pDeg - 0.8f
        val envIds = listOf("studio", "lounge", "cinema")
        val envTitles = listOf("Studio", "Lounge", "Cinema")
        val envIdx = envIds.indexOf(snap.pcEnvironment.lowercase(Locale.US)).coerceAtLeast(0)
        val envBar = TabBarWidget("cc:env", envTitles, envIdx) { idx ->
            onEvent(MenuEvent.SetEnvironment(envIds[idx]))
        }
        envBar.layoutBar(cx = +9.2f, cy = envY, totalW = 44.0f, h = 4.4f)
        widgets.add(envBar)
        widgets.addAll(envBar.segButtons)
        extraChrome.add { ctx ->
            emitLabel(
                ctx, "Environment", -23.0f, envY, ctx.tokens.deg.textBody, false, 16.0f,
                1f, 1f, 1f, ctx.tokens.color.text2, alignLeft = true, leftEdgeDeg = -31.2f,
            )
        }

        // Row 5: Brightness & Immersion sliders side-by-side (30.4 deg each)
        val briY = pDeg - 6.7f
        val briPct = (snap.brightness * 100f).roundToInt().coerceIn(5, 100)
        val briSlider = SliderWidget(
            "cc:bright", "Brightness", "$briPct%",
            normalized = ((snap.brightness - 0.05f) / 0.95f).coerceIn(0f, 1f),
            stepNorm = 0.10f,
        ) { norm ->
            val v = (0.05f + norm * 0.95f).coerceIn(0.05f, 1.0f)
            onEvent(MenuEvent.SetBrightness(v))
        }
        val briSteppers = briSlider.createSteppers { dNorm ->
            val v = (snap.brightness + dNorm).coerceIn(0.05f, 1.0f)
            onEvent(MenuEvent.SetBrightness(v))
        }
        briSlider.layoutWithSteppers(briSteppers[0], briSteppers[1], -16.0f, briY, 30.4f, 5.0f)
        widgets.add(briSteppers[0])
        widgets.add(briSlider)
        widgets.add(briSteppers[1])

        val immPct = (snap.pcImmersion * 100f).roundToInt().coerceIn(0, 100)
        val immSlider = SliderWidget(
            "cc:immersion", "Immersion", "$immPct%",
            normalized = snap.pcImmersion.coerceIn(0f, 1f),
            stepNorm = 0.10f,
        ) { norm ->
            onEvent(MenuEvent.SetImmersion(norm.coerceIn(0f, 1f)))
        }
        val immSteppers = immSlider.createSteppers { dNorm ->
            val v = (snap.pcImmersion + dNorm).coerceIn(0f, 1f)
            onEvent(MenuEvent.SetImmersion(v))
        }
        immSlider.layoutWithSteppers(immSteppers[0], immSteppers[1], +16.0f, briY, 30.4f, 5.0f)
        widgets.add(immSteppers[0])
        widgets.add(immSlider)
        widgets.add(immSteppers[1])

        // Row 6: IPD & Zoom fine steppers side-by-side
        val row6Y = pDeg - 13.0f
        val (ipdW, ipdDraw) = buildStepperPair(
            "cc:ipd", "Screen IPD", String.format(Locale.US, "%.1f mm", snap.ipdMm),
            -16.0f, row6Y, 30.4f, 5.0f,
            { onEvent(MenuEvent.AdjustIpd(-0.5f)) },
            { onEvent(MenuEvent.AdjustIpd(+0.5f)) },
        )
        val (zoomW, zoomDraw) = buildStepperPair(
            "cc:zoom", "Optical Zoom", String.format(Locale.US, "%.2f×", snap.zoom),
            +16.0f, row6Y, 30.4f, 5.0f,
            { onEvent(MenuEvent.AdjustZoom(-0.02f)) },
            { onEvent(MenuEvent.AdjustZoom(+0.02f)) },
        )
        widgets.addAll(ipdW)
        widgets.addAll(zoomW)
        extraChrome.add(ipdDraw)
        extraChrome.add(zoomDraw)

        // Row 7 Footer: Settings, Sensors, Media, Close
        val footY = pDeg - 19.1f
        val fXs = floatArrayOf(-24f, -8f, +8f, +24f)
        widgets.add(
            ButtonWidget("cc:settings", "Settings", "settings", variant = ButtonVariant.SECONDARY) {
                onEvent(MenuEvent.OpenScreen(ScreenId.SETTINGS))
            }.apply { xDeg = fXs[0]; yDeg = footY; wDeg = 14.4f; hDeg = 4.6f },
        )
        widgets.add(
            ButtonWidget("cc:sensors", "Sensors", "hand", variant = ButtonVariant.ACCENT) {
                onEvent(MenuEvent.OpenSettingsTab(SettingsTab.SENSORS))
            }.apply { xDeg = fXs[1]; yDeg = footY; wDeg = 14.4f; hDeg = 4.6f },
        )
        widgets.add(
            ButtonWidget("cc:media", "Media", "film", variant = ButtonVariant.SECONDARY) {
                onEvent(MenuEvent.OpenScreen(ScreenId.MEDIA_CONTROLS))
            }.apply { xDeg = fXs[2]; yDeg = footY; wDeg = 14.4f; hDeg = 4.6f },
        )
        widgets.add(
            ButtonWidget("cc:closefoot", "Close", "x", variant = ButtonVariant.SECONDARY) {
                onEvent(MenuEvent.Close)
            }.apply { xDeg = fXs[3]; yDeg = footY; wDeg = 14.4f; hDeg = 4.6f; allowDwell = false },
        )

        return BuiltScreen(panelW, panelH, pDeg, widgets, "cc:recenter") { ctx ->
            emitGlassPanelBackground(ctx, 0f, pDeg, panelW, panelH, ctx.tokens.deg.panelRadius, snap.solidGlass)
            emitLabel(
                ctx, "Control Center", 0f, headY, ctx.tokens.deg.textTitle, true, 22.8f,
                1f, 1f, 1f, ctx.tokens.color.text1, alignLeft = true, leftEdgeDeg = -31.2f,
            )
            val statusStr = String.format(Locale.US, "%dfps · %.0f°C · %d%%", snap.fps.roundToInt(), snap.batTempC, snap.batteryPct)
            emitLabel(ctx, statusStr, 4.2f, headY, ctx.tokens.deg.textSmall, false, 19.6f, 1f, 1f, 1f, ctx.tokens.color.text2)
            extraChrome.forEach { it(ctx) }
        }
    }

    private fun buildSettings(store: MenuStateStore, snap: MenuSnapshot, onEvent: (MenuEvent) -> Unit): BuiltScreen {
        val panelW = 68f
        val panelH = 49f
        val pDeg = -3f
        val widgets = ArrayList<Widget>()
        val extraChrome = ArrayList<(UiBuildContext) -> Unit>()

        // Header: Back, Title, Close
        val headY = pDeg + 19.9f
        widgets.add(
            ButtonWidget("st:back", "", "arrow-left", roundIconOnly = true) { onEvent(MenuEvent.Back) }
                .apply { xDeg = -29.0f; yDeg = headY; wDeg = 4.4f; hDeg = 4.4f },
        )
        widgets.add(
            ButtonWidget("st:close", "", "x", roundIconOnly = true) { onEvent(MenuEvent.Close) }
                .apply { xDeg = +29.0f; yDeg = headY; wDeg = 4.4f; hDeg = 4.4f; allowDwell = false },
        )

        // Segmented 5-tab capsule bar (w = 62.4, h = 4.8 -> 12.48 deg each)
        val tabBar = TabBarWidget(
            "st:tabs",
            SettingsTab.entries.map { it.title },
            store.settingsTab.ordinal,
        ) { idx ->
            onEvent(MenuEvent.SelectSettingsTab(SettingsTab.entries[idx]))
        }
        tabBar.layoutBar(0f, pDeg + 13.6f, 62.4f, 4.8f)
        widgets.add(tabBar)
        widgets.addAll(tabBar.segButtons)

        val rowY = floatArrayOf(pDeg + 6.6f, pDeg + 0.5f, pDeg - 5.6f, pDeg - 11.7f, pDeg - 17.8f)
        var defFocus = "st:tabs:seg:${store.settingsTab.ordinal}"

        when (store.settingsTab) {
            SettingsTab.DISPLAY -> {
                val briPct = (snap.brightness * 100f).roundToInt().coerceIn(5, 100)
                val sl = SliderWidget(
                    "st:bri", "OLED Brightness", "$briPct%",
                    ((snap.brightness - 0.05f) / 0.95f).coerceIn(0f, 1f), 0.10f,
                ) { n -> onEvent(MenuEvent.SetBrightness(0.05f + n * 0.95f)) }
                val st = sl.createSteppers { d -> onEvent(MenuEvent.SetBrightness((snap.brightness + d).coerceIn(0.05f, 1.0f))) }
                sl.layoutWithSteppers(st[0], st[1], 0f, rowY[0], 62.4f, 5.0f)
                widgets.add(st[0]); widgets.add(sl); widgets.add(st[1])
                defFocus = "st:bri"

                val immPct = (snap.pcImmersion * 100f).roundToInt().coerceIn(0, 100)
                val immSl = SliderWidget(
                    "st:immersion", "Immersion Dial", "$immPct%",
                    snap.pcImmersion.coerceIn(0f, 1f), 0.10f,
                ) { n -> onEvent(MenuEvent.SetImmersion(n.coerceIn(0f, 1f))) }
                val immSt = immSl.createSteppers { d ->
                    onEvent(MenuEvent.SetImmersion((snap.pcImmersion + d).coerceIn(0f, 1f)))
                }
                immSl.layoutWithSteppers(immSt[0], immSt[1], 0f, rowY[1], 62.4f, 5.0f)
                widgets.add(immSt[0]); widgets.add(immSl); widgets.add(immSt[1])

                widgets.add(
                    ListRowWidget(
                        "st:hz", "Refresh", "gauge",
                        if (snap.use60Hz) "60 Hz Cool" else "120 Hz Smooth",
                        selected = !snap.use60Hz,
                    ) { onEvent(MenuEvent.ToggleRefresh) }
                        .apply { xDeg = -16.0f; yDeg = rowY[2]; wDeg = 30.4f; hDeg = 5.0f },
                )
                widgets.add(
                    ToggleWidget("st:ambient", "Ambient Glow", "sparkles", snap.pcAmbientLight) {
                        onEvent(MenuEvent.ToggleAmbientLight)
                    }.apply { xDeg = +16.0f; yDeg = rowY[2]; wDeg = 30.4f; hDeg = 5.0f },
                )

                val casStr = when {
                    snap.casStrength >= 0.75f -> "HIGH (0.85)"
                    snap.casStrength >= 0.25f -> "MED (0.55)"
                    else -> "OFF"
                }
                widgets.add(
                    ListRowWidget("st:cas", "Phone CAS Sharpening", "sparkles", casStr, selected = snap.casStrength > 0.1f) {
                        onEvent(MenuEvent.CycleCas)
                    }.apply { xDeg = 0f; yDeg = rowY[3]; wDeg = 62.4f; hDeg = 5.0f },
                )

                val cbStr = when (snap.colorBlindMode) {
                    1 -> "Protanopia"
                    2 -> "Deuteranopia"
                    3 -> "Tritanopia"
                    else -> "Off"
                }
                widgets.add(
                    ListRowWidget("st:cb", "Color-Blind Filter (LMS)", "eye", cbStr, selected = snap.colorBlindMode > 0) {
                        onEvent(MenuEvent.CycleColorBlind)
                    }.apply { xDeg = 0f; yDeg = rowY[4]; wDeg = 62.4f; hDeg = 5.0f },
                )
            }

            SettingsTab.LENS -> {
                val (ipdW, ipdDraw) = buildStepperPair(
                    "st:ipd", "Screen IPD", String.format(Locale.US, "%.1f mm", snap.ipdMm),
                    -16.0f, rowY[0], 30.4f, 5.2f,
                    { onEvent(MenuEvent.AdjustIpd(-0.5f)) }, { onEvent(MenuEvent.AdjustIpd(+0.5f)) },
                )
                val (zoomW, zoomDraw) = buildStepperPair(
                    "st:zoom", "Optical Zoom", String.format(Locale.US, "%.2f×", snap.zoom),
                    +16.0f, rowY[0], 30.4f, 5.2f,
                    { onEvent(MenuEvent.AdjustZoom(-0.02f)) }, { onEvent(MenuEvent.AdjustZoom(+0.02f)) },
                )
                val (k1W, k1Draw) = buildStepperPair(
                    "st:k1", "Lens Warp k1", String.format(Locale.US, "%.2f", snap.k1),
                    -16.0f, rowY[1], 30.4f, 5.2f,
                    { onEvent(MenuEvent.AdjustK1(-0.02f)) }, { onEvent(MenuEvent.AdjustK1(+0.02f)) },
                )
                val (k2W, k2Draw) = buildStepperPair(
                    "st:k2", "Lens Warp k2", String.format(Locale.US, "%.2f", snap.k2),
                    +16.0f, rowY[1], 30.4f, 5.2f,
                    { onEvent(MenuEvent.AdjustK2(-0.02f)) }, { onEvent(MenuEvent.AdjustK2(+0.02f)) },
                )
                val (caW, caDraw) = buildStepperPair(
                    "st:ca", "Chromatic Offset", String.format(Locale.US, "%.3f", snap.caOffset),
                    -16.0f, rowY[2], 30.4f, 5.2f,
                    { onEvent(MenuEvent.AdjustCa(-0.002f)) }, { onEvent(MenuEvent.AdjustCa(+0.002f)) },
                )
                widgets.addAll(ipdW); widgets.addAll(zoomW); widgets.addAll(k1W); widgets.addAll(k2W); widgets.addAll(caW)
                extraChrome.addAll(listOf(ipdDraw, zoomDraw, k1Draw, k2Draw, caDraw))
                defFocus = "st:ipd:dec"

                widgets.add(
                    ButtonWidget("st:lens_rec", "Recenter View", "compass", variant = ButtonVariant.SECONDARY) {
                        onEvent(MenuEvent.Recenter)
                    }.apply { xDeg = +16.0f; yDeg = rowY[2]; wDeg = 30.4f; hDeg = 5.0f },
                )
                widgets.add(
                    ListRowWidget(
                        "st:lens_preset",
                        "Lens Profile",
                        "eye",
                        if (snap.lensPreset == "aspheric_42mm") "42mm Aspheric" else "JioDive Stock",
                        trailingChevron = false,
                    ) {
                        onEvent(MenuEvent.CycleLensPreset)
                    }.apply { xDeg = -16.0f; yDeg = rowY[3]; wDeg = 30.4f; hDeg = 5.0f },
                )
                widgets.add(
                    ToggleWidget("st:lut", "LUT Mesh Warp", "layers", snap.lutEnabled) {
                        onEvent(MenuEvent.ToggleLut)
                    }.apply { xDeg = +16.0f; yDeg = rowY[3]; wDeg = 30.4f; hDeg = 5.0f },
                )
                widgets.add(
                    ButtonWidget("st:reset", "Reset Lens Fit", "rotate-ccw", variant = ButtonVariant.DESTRUCTIVE) {
                        onEvent(MenuEvent.AskResetFit)
                    }.apply { xDeg = 0f; yDeg = rowY[4]; wDeg = 30.4f; hDeg = 5.0f; allowDwell = false },
                )
            }

            SettingsTab.COMFORT -> {
                widgets.add(
                    ToggleWidget("st:gov", "Thermal Governor (Auto)", "flame", snap.govEnabled) {
                        onEvent(MenuEvent.ToggleGov)
                    }.apply { xDeg = 0f; yDeg = rowY[0]; wDeg = 62.4f; hDeg = 5.0f },
                )
                defFocus = "st:gov"
                val brkStr = if (snap.breakIntervalMin <= 0) "Off" else "Every ${snap.breakIntervalMin} min"
                widgets.add(
                    ListRowWidget("st:brk", "Break Reminder Interval", "coffee", brkStr, selected = snap.breakIntervalMin > 0) {
                        onEvent(MenuEvent.CycleBreakInterval)
                    }.apply { xDeg = 0f; yDeg = rowY[1]; wDeg = 62.4f; hDeg = 5.0f },
                )
                widgets.add(
                    ToggleWidget("st:rec", "Recline (Bed) Yaw + Pitch Mode", "moon", snap.reclineMode) {
                        onEvent(MenuEvent.ToggleRecline)
                    }.apply { xDeg = 0f; yDeg = rowY[2]; wDeg = 62.4f; hDeg = 5.0f },
                )
                val skyStr = when {
                    snap.pcEnvironment == "custom" -> "Custom Active"
                    snap.pcHasCustomSkybox -> "Saved · Apply"
                    else -> "Pick 360° Photo"
                }
                widgets.add(
                    ListRowWidget(
                        "st:skybox",
                        "Custom Skybox",
                        "sun",
                        skyStr,
                        trailingChevron = true,
                        selected = snap.pcEnvironment == "custom",
                    ) {
                        if (snap.pcHasCustomSkybox && snap.pcEnvironment != "custom") {
                            onEvent(MenuEvent.SetEnvironment("custom"))
                        } else {
                            onEvent(MenuEvent.OpenMediaGallery("image"))
                        }
                    }.apply { xDeg = 0f; yDeg = rowY[3]; wDeg = 62.4f; hDeg = 5.0f },
                )
                widgets.add(
                    ToggleWidget("st:th", "Theater Black", "tv", snap.theaterMode) {
                        onEvent(MenuEvent.ToggleTheater)
                    }.apply { xDeg = -16.0f; yDeg = rowY[4]; wDeg = 30.4f; hDeg = 5.0f },
                )
                widgets.add(
                    ToggleWidget("st:ah", "Auto-Hide Cursor", "hand", snap.autoHideCursor) {
                        onEvent(MenuEvent.ToggleAutoHideCursor)
                    }.apply { xDeg = +16.0f; yDeg = rowY[4]; wDeg = 30.4f; hDeg = 5.0f },
                )
            }

            SettingsTab.SYSTEM -> {
                val linkVal = if (snap.wifiMode) "5 GHz Wi-Fi" else "USB Cable"
                widgets.add(
                    ListRowWidget("st:link", "Transport", if (snap.wifiMode) "wifi" else "usb", linkVal, trailingChevron = false) {
                        onEvent(MenuEvent.ToggleLink)
                    }.apply { xDeg = -16.0f; yDeg = rowY[0]; wDeg = 30.4f; hDeg = 5.0f },
                )
                widgets.add(
                    ButtonWidget("st:clip", "Sync Clip", "layers", variant = ButtonVariant.SECONDARY) {
                        onEvent(MenuEvent.SyncClipboard(true))
                    }.apply { xDeg = +7.5f; yDeg = rowY[0]; wDeg = 13.4f; hDeg = 5.0f },
                )
                widgets.add(
                    ButtonWidget("st:setup", "Setup", "smartphone", variant = ButtonVariant.ACCENT) {
                        onEvent(MenuEvent.OpenPhoneSetup)
                    }.apply { xDeg = +23.2f; yDeg = rowY[0]; wDeg = 16.0f; hDeg = 5.0f },
                )
                defFocus = "st:dwell"

                widgets.add(
                    ToggleWidget("st:dwell", "Dwell Click", "compass", snap.dwellEnabled) {
                        onEvent(MenuEvent.ToggleDwell)
                    }.apply { xDeg = -16.0f; yDeg = rowY[1]; wDeg = 30.4f; hDeg = 5.0f },
                )
                widgets.add(
                    ToggleWidget("st:rm", "Reduce Motion", "sliders-horizontal", snap.reduceMotion) {
                        onEvent(MenuEvent.ToggleReduceMotion)
                    }.apply { xDeg = +16.0f; yDeg = rowY[1]; wDeg = 30.4f; hDeg = 5.0f },
                )
                widgets.add(
                    ToggleWidget("st:sg", "Solid Glass", "shield-alert", snap.solidGlass) {
                        onEvent(MenuEvent.ToggleSolidGlass)
                    }.apply { xDeg = -16.0f; yDeg = rowY[2]; wDeg = 30.4f; hDeg = 5.0f },
                )
                widgets.add(
                    ToggleWidget("st:snd", "UI Sounds", "volume-2", snap.soundsEnabled) {
                        onEvent(MenuEvent.ToggleSounds)
                    }.apply { xDeg = +16.0f; yDeg = rowY[2]; wDeg = 30.4f; hDeg = 5.0f },
                )
                widgets.add(
                    ToggleWidget("st:hap", "Button Haptics", "zap", snap.hapticsEnabled) {
                        onEvent(MenuEvent.ToggleHaptics)
                    }.apply { xDeg = -16.0f; yDeg = rowY[3]; wDeg = 30.4f; hDeg = 5.0f },
                )
                val recLabel = if (snap.recording) {
                    String.format(Locale.US, "Stop Rec %ds", snap.recordSec.roundToInt())
                } else {
                    "Record Clip"
                }
                widgets.add(
                    ToggleWidget("st:rec", recLabel, "film", snap.recording) {
                        onEvent(MenuEvent.ToggleRecord)
                    }.apply { xDeg = +16.0f; yDeg = rowY[3]; wDeg = 30.4f; hDeg = 5.0f },
                )
                widgets.add(
                    ToggleWidget("st:spatial_audio", "3D Spatial Audio", "volume-2", snap.spatialAudio) {
                        onEvent(MenuEvent.ToggleSpatialAudio)
                    }.apply { xDeg = -16.0f; yDeg = rowY[4]; wDeg = 30.4f; hDeg = 5.0f },
                )
                val audioOutLabel = when (snap.audioOutput) {
                    "phone" -> "Phone"
                    "both" -> "Both"
                    else -> "PC"
                }
                widgets.add(
                    ListRowWidget("st:audio_out", "Audio Out", "volume-2", audioOutLabel, trailingChevron = false) {
                        onEvent(MenuEvent.CycleAudioOutput)
                    }.apply { xDeg = +16.0f; yDeg = rowY[4]; wDeg = 30.4f; hDeg = 5.0f },
                )
                extraChrome.add { ctx ->
                    emitLabel(
                        ctx,
                        String.format(Locale.US, "t-8-VR %s · %.1fms · %.0f px/deg", snap.versionName, snap.clockRttMs, ctx.tokens.pxPerDeg),
                        0f, pDeg - 21.8f, ctx.tokens.deg.textSmall, false, 56f, 1f, 1f, 1f, ctx.tokens.color.text2, maxChars = 48,
                    )
                }
            }

            SettingsTab.SENSORS -> {
                val voiceLabel = when (snap.voiceMode) {
                    "ptt" -> "PTT (R1)"
                    "vad" -> "Auto VAD"
                    else -> "Off"
                }
                val nextVoiceMode = when (snap.voiceMode) {
                    "off" -> "ptt"
                    "ptt" -> "vad"
                    else -> "off"
                }
                widgets.add(
                    ListRowWidget(
                        "st:voice_mode",
                        "Voice",
                        "volume-2",
                        voiceLabel,
                        trailingChevron = false,
                        selected = snap.voiceMode != "off",
                    ) {
                        onEvent(MenuEvent.SetVoiceMode(nextVoiceMode))
                    }.apply { xDeg = -16.0f; yDeg = rowY[0]; wDeg = 30.4f; hDeg = 5.0f },
                )
                widgets.add(
                    ToggleWidget("st:peek", "Cam Peek", "eye", snap.peek) {
                        onEvent(MenuEvent.SetPeek(!snap.peek))
                    }.apply { xDeg = +16.0f; yDeg = rowY[0]; wDeg = 30.4f; hDeg = 5.0f },
                )
                defFocus = "st:voice_mode"

                val camMixPct = (snap.camMix * 100f).roundToInt().coerceIn(0, 100)
                val camSl = SliderWidget(
                    "st:cam_mix",
                    "Passthrough Blend",
                    "$camMixPct%",
                    snap.camMix.coerceIn(0f, 1f),
                    0.10f,
                ) { n -> onEvent(MenuEvent.SetCamMix(n.coerceIn(0f, 1f))) }
                val camSt = camSl.createSteppers { d ->
                    onEvent(MenuEvent.SetCamMix((snap.camMix + d).coerceIn(0f, 1f)))
                }
                camSl.layoutWithSteppers(camSt[0], camSt[1], 0.0f, rowY[1], 62.4f, 5.0f)
                widgets.add(camSt[0]); widgets.add(camSl); widgets.add(camSt[1])

                widgets.add(
                    ToggleWidget("st:cam_imm", "Room Backdrop", "layers", snap.camBackdrop) {
                        onEvent(MenuEvent.SetCamBackdrop(!snap.camBackdrop))
                    }.apply { xDeg = -16.0f; yDeg = rowY[2]; wDeg = 30.4f; hDeg = 5.0f },
                )
                widgets.add(
                    ToggleWidget("st:hand_pinch", "Hand Pinch Ray", "hand", snap.handPinch) {
                        onEvent(MenuEvent.SetHandPinch(!snap.handPinch))
                    }.apply { xDeg = +16.0f; yDeg = rowY[2]; wDeg = 30.4f; hDeg = 5.0f },
                )

                widgets.add(
                    ToggleWidget("st:cam_6dof", "Seated Cam 6DoF", "compass", snap.cam6dof) {
                        onEvent(MenuEvent.SetCam6Dof(!snap.cam6dof))
                    }.apply { xDeg = 0.0f; yDeg = rowY[3]; wDeg = 62.4f; hDeg = 5.0f },
                )

                widgets.add(
                    ButtonWidget("st:cam_recenter", "Recenter 6DoF", "compass", variant = ButtonVariant.SECONDARY) {
                        onEvent(MenuEvent.Recenter6Dof)
                    }.apply { xDeg = -21.2f; yDeg = rowY[4]; wDeg = 20.0f; hDeg = 5.0f },
                )
                val effSkinC = if (!snap.skinTempC.isNaN() && snap.skinTempC > 0f) {
                    snap.skinTempC
                } else {
                    snap.batTempC + 2.3f
                }
                val dofLabel = if (snap.cam6dof && snap.cam6dofTracking) "6DoF" else "3DoF"
                val camStatusStr = String.format(Locale.US, "%dfps · %.0f°C · %s", snap.camFps, effSkinC, dofLabel)
                widgets.add(
                    ListRowWidget("st:cam_status", "Cam / Skin", "gauge", camStatusStr, trailingChevron = false) {
                    }.apply { xDeg = +10.8f; yDeg = rowY[4]; wDeg = 40.8f; hDeg = 5.0f; focusable = false },
                )
            }
        }

        return BuiltScreen(panelW, panelH, pDeg, widgets, defFocus) { ctx ->
            emitGlassPanelBackground(ctx, 0f, pDeg, panelW, panelH, ctx.tokens.deg.panelRadius, snap.solidGlass)
            emitLabel(
                ctx, "Settings", 0f, headY, ctx.tokens.deg.textTitle, true, 24f,
                1f, 1f, 1f, ctx.tokens.color.text1,
            )
            extraChrome.forEach { it(ctx) }
        }
    }

    private fun buildModeSwitcher(
        snap: MenuSnapshot,
        nowMs: Long,
        pendingSinceMs: Long,
        onEvent: (MenuEvent) -> Unit,
    ): BuiltScreen {
        val panelW = 68f
        val panelH = 40f
        val pDeg = -4f
        val widgets = ArrayList<Widget>()
        val headY = pDeg + 15.4f

        widgets.add(
            ButtonWidget("md:back", "", "arrow-left", roundIconOnly = true) { onEvent(MenuEvent.Back) }
                .apply { xDeg = -29.0f; yDeg = headY; wDeg = 4.4f; hDeg = 4.4f },
        )
        widgets.add(
            ButtonWidget("md:close", "", "x", roundIconOnly = true) { onEvent(MenuEvent.Close) }
                .apply { xDeg = +29.0f; yDeg = headY; wDeg = 4.4f; hDeg = 4.4f; allowDwell = false },
        )

        val defs = listOf(
            Triple("desktop", "Desktop", "monitor"),
            Triple("media", "Media Player", "film"),
            Triple("scene", "3D Room", "sparkles"),
            Triple("steamvr", "SteamVR", "gamepad-2"),
            Triple("windows", "Window Displays", "app-window"),
            Triple("mtp", "MTP Test", "gauge"),
        )
        val xs = floatArrayOf(-21.4f, 0f, +21.4f)
        val ys = floatArrayOf(pDeg + 5.8f, pDeg - 4.8f)
        defs.forEachIndexed { idx, (key, title, icon) ->
            val col = idx % 3
            val row = idx / 3
            val tile = TileWidget(
                id = "md:$key",
                title = title,
                sublabel = when {
                    snap.pendingMode == key -> "Switching..."
                    snap.pcMode == key -> "Active"
                    key == "windows" && !snap.windowCaptureAvailable -> "Helper not built"
                    else -> ""
                },
                iconName = icon,
                selected = snap.pcMode == key,
                pendingSinceMs = if (snap.pendingMode == key) pendingSinceMs else 0L,
                nowMs = nowMs,
            ) { onEvent(MenuEvent.SetMode(key)) }.apply {
                xDeg = xs[col]
                yDeg = ys[row]
                wDeg = 19.6f
                hDeg = 8.4f
                enabled = key != "windows" || snap.windowCaptureAvailable
            }
            widgets.add(tile)
        }

        val footY = pDeg - 14.0f
        val fXs = floatArrayOf(-24f, -8f, +8f, +24f)
        widgets.add(
            ButtonWidget("md:mediactrl", "Media", "play", variant = ButtonVariant.ACCENT) {
                onEvent(MenuEvent.OpenScreen(ScreenId.MEDIA_CONTROLS))
            }.apply { xDeg = fXs[0]; yDeg = footY; wDeg = 14.4f; hDeg = 4.8f },
        )
        widgets.add(
            ButtonWidget("md:winmgr", "Windows", "app-window", variant = ButtonVariant.SECONDARY) {
                onEvent(MenuEvent.OpenScreen(ScreenId.WINDOWS_MANAGER))
            }.apply { xDeg = fXs[1]; yDeg = footY; wDeg = 14.4f; hDeg = 4.8f },
        )
        widgets.add(
            ButtonWidget(
                "md:ultrawide",
                "Ultrawide",
                "monitor",
                selected = snap.pcFormat == "ultrawide",
                variant = ButtonVariant.SECONDARY,
            ) {
                onEvent(MenuEvent.ToggleUltrawide)
            }.apply { xDeg = fXs[2]; yDeg = footY; wDeg = 14.4f; hDeg = 4.8f },
        )
        widgets.add(
            ButtonWidget("md:gaze", if (snap.pcGazeEnabled) "Gaze: ON" else "Gaze: OFF", "hand", selected = snap.pcGazeEnabled, variant = ButtonVariant.SECONDARY) {
                onEvent(MenuEvent.ToggleGazeMouse)
            }.apply { xDeg = fXs[3]; yDeg = footY; wDeg = 14.4f; hDeg = 4.8f },
        )

        return BuiltScreen(panelW, panelH, pDeg, widgets, "md:${snap.pcMode}") { ctx ->
            emitGlassPanelBackground(ctx, 0f, pDeg, panelW, panelH, ctx.tokens.deg.panelRadius, snap.solidGlass)
            emitLabel(
                ctx, "PC Viewing Mode", 0f, headY, ctx.tokens.deg.textTitle, true, 34f,
                1f, 1f, 1f, ctx.tokens.color.text1,
            )
        }
    }

    private fun buildMediaControls(snap: MenuSnapshot, onEvent: (MenuEvent) -> Unit): BuiltScreen {
        val panelW = 68f
        val panelH = 39f
        val pDeg = -4f
        val widgets = ArrayList<Widget>()
        val headY = pDeg + 14.9f

        widgets.add(
            ButtonWidget("mc:back", "", "arrow-left", roundIconOnly = true) { onEvent(MenuEvent.Back) }
                .apply { xDeg = -29.0f; yDeg = headY; wDeg = 4.4f; hDeg = 4.4f },
        )
        widgets.add(
            ButtonWidget("mc:close", "", "x", roundIconOnly = true) { onEvent(MenuEvent.Close) }
                .apply { xDeg = +29.0f; yDeg = headY; wDeg = 4.4f; hDeg = 4.4f; allowDwell = false },
        )

        val isImage = snap.pcMediaKind == "image"

        // Transport row: Seek -10s / Prev Photo, Play/Pause or 2.5D Depth/Set Skybox, Seek +10s / Next Photo
        val trY = pDeg + 7.2f
        if (isImage) {
            widgets.add(
                ButtonWidget("mc:seekback", "Prev Photo", "skip-back", variant = ButtonVariant.SECONDARY) {
                    onEvent(MenuEvent.StepMedia(-1))
                }.apply { xDeg = -21.0f; yDeg = trY; wDeg = 18.6f; hDeg = 6.2f },
            )
            if (snap.pcFormat == "flat") {
                widgets.add(
                    ButtonWidget(
                        "mc:play",
                        "2.5D Depth",
                        "sparkles",
                        selected = snap.pcDepthCard,
                        variant = ButtonVariant.SECONDARY,
                    ) { onEvent(MenuEvent.ToggleDepthCard) }.apply {
                        xDeg = 0f; yDeg = trY; wDeg = 18.6f; hDeg = 6.2f
                    },
                )
            } else {
                widgets.add(
                    ButtonWidget(
                        "mc:play",
                        "Set Skybox",
                        "layers",
                        selected = snap.pcEnvironment == "custom",
                        variant = ButtonVariant.SECONDARY,
                    ) { onEvent(MenuEvent.SetActiveAsSkybox) }.apply {
                        xDeg = 0f; yDeg = trY; wDeg = 18.6f; hDeg = 6.2f
                    },
                )
            }
            widgets.add(
                ButtonWidget("mc:seekfwd", "Next Photo", "skip-forward", variant = ButtonVariant.SECONDARY) {
                    onEvent(MenuEvent.StepMedia(+1))
                }.apply { xDeg = +21.0f; yDeg = trY; wDeg = 18.6f; hDeg = 6.2f },
            )
        } else {
            widgets.add(
                ButtonWidget("mc:seekback", "-10 s", "skip-back", variant = ButtonVariant.SECONDARY) {
                    onEvent(MenuEvent.SeekMedia(-10f))
                }.apply { xDeg = -21.0f; yDeg = trY; wDeg = 18.6f; hDeg = 6.2f },
            )
            widgets.add(
                ButtonWidget(
                    "mc:play",
                    if (snap.pcPlaying) "Pause" else "Play",
                    if (snap.pcPlaying) "pause" else "play",
                    selected = snap.pcPlaying,
                    variant = ButtonVariant.PRIMARY,
                ) { onEvent(MenuEvent.TogglePlayPause) }.apply {
                    xDeg = 0f; yDeg = trY; wDeg = 18.6f; hDeg = 6.2f
                },
            )
            widgets.add(
                ButtonWidget("mc:seekfwd", "+10 s", "skip-forward", variant = ButtonVariant.SECONDARY) {
                    onEvent(MenuEvent.SeekMedia(+10f))
                }.apply { xDeg = +21.0f; yDeg = trY; wDeg = 18.6f; hDeg = 6.2f },
            )
        }

        // Format + Subtitles / Set Skybox row
        val optY = pDeg - 6.2f
        widgets.add(
            ListRowWidget("mc:fmt", "Format", "layers", snap.pcFormat.uppercase(Locale.US)) {
                onEvent(MenuEvent.CycleFormat)
            }.apply { xDeg = -16.0f; yDeg = optY; wDeg = 30.4f; hDeg = 5.0f },
        )
        if (isImage) {
            widgets.add(
                ButtonWidget(
                    "mc:subs",
                    "Set Skybox",
                    "layers",
                    selected = snap.pcEnvironment == "custom",
                    variant = ButtonVariant.SECONDARY,
                ) {
                    onEvent(MenuEvent.SetActiveAsSkybox)
                }.apply { xDeg = +16.0f; yDeg = optY; wDeg = 30.4f; hDeg = 5.0f },
            )
        } else {
            widgets.add(
                ToggleWidget("mc:subs", "Subtitles", "captions", snap.pcSubsEnabled) {
                    onEvent(MenuEvent.ToggleSubtitles)
                }.apply { xDeg = +16.0f; yDeg = optY; wDeg = 30.4f; hDeg = 5.0f },
            )
        }

        // Screen arc stepper row
        val (arcW, arcDraw) = buildStepperPair(
            "mc:arc", "Cinema Screen Arc", "${snap.pcArcDeg.roundToInt()}°",
            0f, pDeg - 13.0f, 62.4f, 5.2f,
            { onEvent(MenuEvent.AdjustArc(-10f)) }, { onEvent(MenuEvent.AdjustArc(+10f)) },
        )
        widgets.addAll(arcW)

        return BuiltScreen(panelW, panelH, pDeg, widgets, "mc:play") { ctx ->
            emitGlassPanelBackground(ctx, 0f, pDeg, panelW, panelH, ctx.tokens.deg.panelRadius, snap.solidGlass)
            emitLabel(
                ctx, "Media Controls", 0f, headY, ctx.tokens.deg.textTitle, true, 30f,
                1f, 1f, 1f, ctx.tokens.color.text1,
            )

            // Position bar (read-only in P0 per Section 11)
            val barY = pDeg + 1.0f
            val barW = 62.4f
            val leftEdge = -barW * 0.5f
            val frac = if (snap.pcDurSec > 0.5f) (snap.pcPosSec / snap.pcDurSec).coerceIn(0f, 1f) else 0f
            ctx.batch.addQuad(
                cxDeg = 0f, cyDeg = barY, halfWDeg = barW * 0.5f, halfHDeg = 0.65f,
                radiusDeg = 0.65f, kind = com.t8vr.client.menu.render.Batch.KIND_GLASS,
                r = 0.12f, g = 0.14f, b = 0.18f, a = 0.90f * ctx.parentOpacity,
            )
            if (frac > 0.01f) {
                val fw = (barW * frac).coerceAtLeast(1.3f)
                ctx.batch.addQuad(
                    cxDeg = leftEdge + fw * 0.5f, cyDeg = barY, halfWDeg = fw * 0.5f, halfHDeg = 0.65f,
                    radiusDeg = 0.65f, kind = com.t8vr.client.menu.render.Batch.KIND_FLAT,
                    r = ctx.tokens.color.accent[0], g = ctx.tokens.color.accent[1], b = ctx.tokens.color.accent[2],
                    a = 0.95f * ctx.parentOpacity, subdivide = false,
                )
            }
            val timeStr = when {
                isImage -> "Image Viewer · ${snap.pcFormat.uppercase(Locale.US)}"
                snap.pcDurSec > 0.5f -> "${formatTime(snap.pcPosSec)} / ${formatTime(snap.pcDurSec)}"
                else -> "Waiting for media playback"
            }
            emitLabel(ctx, timeStr, 0f, barY - 1.85f, ctx.tokens.deg.textSmall, false, 48f, 1f, 1f, 1f, ctx.tokens.color.text2, maxChars = 48)
            arcDraw(ctx)
        }
    }

    private fun buildConnect(
        snap: MenuSnapshot,
        nowMs: Long,
        connectWaitMs: Long,
        spinnerRad: Float,
        onEvent: (MenuEvent) -> Unit,
    ): BuiltScreen {
        val panelW = 68f
        val panelH = 31f
        val pDeg = -3f
        val widgets = ArrayList<Widget>()

        val switchLabel = if (snap.wifiMode) "Use USB" else "Use Wi-Fi"
        val switchIcon = if (snap.wifiMode) "usb" else "wifi"
        val btnY = pDeg - 10.0f

        widgets.add(
            ButtonWidget("cn:retry", "Retry", "refresh-cw", variant = ButtonVariant.ACCENT) {
                onEvent(MenuEvent.RetryConnect)
            }.apply { xDeg = -24.0f; yDeg = btnY; wDeg = 14.6f; hDeg = 4.8f },
        )
        widgets.add(
            ButtonWidget("cn:link", switchLabel, switchIcon, variant = ButtonVariant.SECONDARY) {
                onEvent(MenuEvent.ToggleLink)
            }.apply { xDeg = -8.0f; yDeg = btnY; wDeg = 14.6f; hDeg = 4.8f },
        )
        widgets.add(
            ButtonWidget("cn:setup", "Setup", "smartphone", variant = ButtonVariant.SECONDARY) {
                onEvent(MenuEvent.OpenPhoneSetup)
            }.apply { xDeg = +8.0f; yDeg = btnY; wDeg = 14.6f; hDeg = 4.8f },
        )
        widgets.add(
            ButtonWidget("cn:center", "Recenter", "compass", variant = ButtonVariant.SECONDARY) {
                onEvent(MenuEvent.Recenter)
            }.apply { xDeg = +24.0f; yDeg = btnY; wDeg = 14.6f; hDeg = 4.8f },
        )

        val title = when (snap.connPhase) {
            ConnectionPhase.LOST -> "Connection lost"
            ConnectionPhase.RECONNECTING -> "Reconnecting..."
            ConnectionPhase.RECOVERED, ConnectionPhase.CONNECTED -> "Connected"
            ConnectionPhase.CONNECTING -> if (snap.wifiMode) "Connecting over Wi-Fi" else "Connecting over USB"
        }
        val subtitle = when {
            snap.linkReason.isNotEmpty() -> snap.linkReason
            snap.wifiMode -> "Start pc-host/server.py --wifi on your PC"
            else -> "Plug USB cable or start pc-host/server.py"
        }

        val showArc = (snap.connPhase == ConnectionPhase.CONNECTING || snap.connPhase == ConnectionPhase.RECONNECTING) &&
            (nowMs - connectWaitMs) >= 300L

        return BuiltScreen(panelW, panelH, pDeg, widgets, "cn:retry") { ctx ->
            emitGlassPanelBackground(ctx, 0f, pDeg, panelW, panelH, ctx.tokens.deg.panelRadius, snap.solidGlass)
            val topY = pDeg + 8.0f
            if (showArc) {
                ctx.batch.addArcDot(
                    cxDeg = -24.5f, cyDeg = topY - 1.1f,
                    outerRadiusDeg = 1.95f, innerRadiusDeg = 1.30f,
                    progress = 0.72f, startAngleRad = spinnerRad, fullCircle = false,
                    r = ctx.tokens.color.accent[0], g = ctx.tokens.color.accent[1], b = ctx.tokens.color.accent[2],
                    a = 0.95f * ctx.parentOpacity,
                )
            } else {
                val ic = when (snap.connPhase) {
                    ConnectionPhase.LOST -> "triangle-alert"
                    ConnectionPhase.RECOVERED, ConnectionPhase.CONNECTED -> "check"
                    else -> if (snap.wifiMode) "wifi" else "usb"
                }
                val col = when (snap.connPhase) {
                    ConnectionPhase.LOST -> ctx.tokens.color.err
                    ConnectionPhase.RECOVERED, ConnectionPhase.CONNECTED -> ctx.tokens.color.ok
                    else -> ctx.tokens.color.accent
                }
                emitLucideIcon(ctx, ic, -24.5f, topY - 1.1f, 4.0f, col[0], col[1], col[2], 1f)
            }
            emitLabel(
                ctx, title, 0f, topY + 0.5f, ctx.tokens.deg.textLarge, true, 48f,
                1f, 1f, 1f, ctx.tokens.color.text1, alignLeft = true, leftEdgeDeg = -20.0f, maxChars = 48,
            )
            emitLabel(
                ctx, subtitle, 0f, topY - 3.2f, ctx.tokens.deg.textBody, false, 48f,
                1f, 1f, 1f, ctx.tokens.color.text2, alignLeft = true, leftEdgeDeg = -20.0f, maxChars = 56,
            )
            val statusStrip = String.format(
                Locale.US,
                "Battery %d%%  ·  %.1f°C  ·  %s  ·  %s",
                snap.batteryPct, snap.batTempC,
                if (snap.wifiMode) "5 GHz Wi-Fi" else "USB",
                if (snap.use60Hz) "60 Hz Cool" else "120 Hz",
            )
            emitLabel(ctx, statusStrip, 0f, pDeg - 2.0f, ctx.tokens.deg.textSmall, false, 60f, 1f, 1f, 1f, ctx.tokens.color.text2, maxChars = 56)
        }
    }
}
