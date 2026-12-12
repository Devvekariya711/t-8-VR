package com.t8vr.client.menu.screens

import com.t8vr.client.menu.state.MenuEvent
import com.t8vr.client.menu.state.MenuSnapshot
import com.t8vr.client.menu.state.WindowSlotState
import com.t8vr.client.menu.text.ThumbSlotAllocator
import com.t8vr.client.menu.ui.ButtonVariant
import com.t8vr.client.menu.ui.ButtonWidget
import com.t8vr.client.menu.ui.ListRowWidget
import com.t8vr.client.menu.ui.MediaCardWidget
import com.t8vr.client.menu.ui.TileWidget
import com.t8vr.client.menu.ui.ToggleWidget
import com.t8vr.client.menu.ui.UiBuildContext
import com.t8vr.client.menu.ui.Widget
import com.t8vr.client.menu.ui.emitGlassPanelBackground
import com.t8vr.client.menu.ui.emitLabel
import java.util.Locale
import kotlin.math.max
import kotlin.math.roundToInt

/**
 * Pure degree-space layout builders for P1 screens:
 * - HOME_APPS (PC Apps 3x2 paged glass catalog)
 * - HOME_MEDIA (Media Library 3x2 paged glass catalog with format badges)
 * - WINDOWS_MANAGER (3-slot Left/Center/Right WGC control + paged Window Picker)
 */
object P1Screens {
    const val CATALOG_PANEL_W = 68.0f
    const val CATALOG_PANEL_H = 45.0f
    const val CATALOG_PITCH_DEG = -4.0f
    const val PANEL_RADIUS_DEG = 3.2f
    const val CATALOG_PAGE_SIZE = 6

    const val WINDOWS_PANEL_W = 68.0f
    const val WINDOWS_PANEL_H = 49.0f
    const val WINDOWS_PITCH_DEG = -4.0f

    private val CARD_XS = floatArrayOf(-21.4f, 0.0f, +21.4f)
    private const val CARD_W = 19.6f
    private const val CARD_H = 11.4f

    fun pageCount(total: Int, pageSize: Int = CATALOG_PAGE_SIZE): Int =
        max(1, (total.coerceAtLeast(0) + pageSize - 1) / pageSize)

    fun currentPage(offset: Int, total: Int, pageSize: Int = CATALOG_PAGE_SIZE): Int =
        (offset.coerceAtLeast(0) / pageSize + 1).coerceIn(1, pageCount(total, pageSize))

    /** Returns [cxDeg, cyDeg, wDeg, hDeg] for a 3x2 catalog card at index 0..5. */
    fun catalogCardRect(index: Int, pitchDeg: Float = CATALOG_PITCH_DEG): FloatArray {
        val safe = index.coerceIn(0, CATALOG_PAGE_SIZE - 1)
        val col = safe % 3
        val row = safe / 3
        val cy = if (row == 0) pitchDeg + 6.8f else pitchDeg - 6.6f
        return floatArrayOf(CARD_XS[col], cy, CARD_W, CARD_H)
    }

    /** Returns [cxDeg, cyDeg, wDeg, hDeg] for one of the 3 WGC window slots (0=Left, 1=Center, 2=Right). */
    fun windowSlotRect(slot: Int, pitchDeg: Float = WINDOWS_PITCH_DEG): FloatArray {
        val safe = slot.coerceIn(0, 2)
        return floatArrayOf(CARD_XS[safe], pitchDeg + 9.4f, CARD_W, 8.4f)
    }

    fun slotShortName(slot: Int): String = when (slot.coerceIn(0, 2)) {
        0 -> "Left"
        1 -> "Center"
        else -> "Right"
    }

    fun slotYawLabel(slot: Int): String = when (slot.coerceIn(0, 2)) {
        0 -> "Left -60°"
        1 -> "Center 0°"
        else -> "Right +60°"
    }

    fun clampWindowScale(scale: Float): Float = scale.coerceIn(0.75f, 1.25f)

    fun stepWindowScale(scale: Float, delta: Float): Float {
        val stepped = ((scale + delta) * 20f).roundToInt() / 20f
        return clampWindowScale(stepped)
    }

    fun buildApps(
        snap: MenuSnapshot,
        nowMs: Long,
        spinnerRad: Float,
        onEvent: (MenuEvent) -> Unit,
    ): P0Screens.BuiltScreen = buildCatalogScreen(
        kind = "apps",
        title = "PC Apps",
        fallbackIcon = "app-window",
        emptyLabel = "No PC apps found",
        snap = snap,
        nowMs = nowMs,
        spinnerRad = spinnerRad,
        onEvent = onEvent,
    )

    private fun formatMediaSublabel(format: String, kind: String): String {
        val fmt = when (format.lowercase(Locale.US)) {
            "flat", "" -> "2D"
            "vr360_tb" -> "VR360 TB"
            else -> format.uppercase(Locale.US)
        }
        return when (kind.lowercase(Locale.US)) {
            "image" -> "$fmt · IMG"
            "video" -> "$fmt · VID"
            else -> fmt
        }
    }

    fun buildMedia(
        snap: MenuSnapshot,
        nowMs: Long,
        spinnerRad: Float,
        onEvent: (MenuEvent) -> Unit,
    ): P0Screens.BuiltScreen = buildCatalogScreen(
        kind = "media",
        title = if (snap.mediaFilter == "image") "Photo Gallery" else "Media Library",
        fallbackIcon = "film",
        emptyLabel = if (snap.mediaFilter == "image") "No photos found" else "No media files found",
        snap = snap,
        nowMs = nowMs,
        spinnerRad = spinnerRad,
        onEvent = onEvent,
    )

    private fun buildCatalogScreen(
        kind: String,
        title: String,
        fallbackIcon: String,
        emptyLabel: String,
        snap: MenuSnapshot,
        @Suppress("UNUSED_PARAMETER") nowMs: Long,
        spinnerRad: Float,
        onEvent: (MenuEvent) -> Unit,
    ): P0Screens.BuiltScreen {
        val panelW = CATALOG_PANEL_W
        val panelH = CATALOG_PANEL_H
        val pDeg = CATALOG_PITCH_DEG
        val widgets = ArrayList<Widget>()
        val isApps = (kind == "apps")

        // Header bar: Back, Title, Search pill, [Clear], Refresh, Close
        val headY = pDeg + 18.2f
        widgets.add(
            ButtonWidget("p1:back", "", "arrow-left", roundIconOnly = true) {
                onEvent(MenuEvent.Back)
            }.apply { xDeg = -29.0f; yDeg = headY; wDeg = 4.4f; hDeg = 4.4f },
        )

        val hasQuery = snap.catalogQuery.isNotEmpty()
        val searchText = if (hasQuery) snap.catalogQuery else "Search..."
        widgets.add(
            ButtonWidget(
                id = "p1:search",
                label = searchText,
                iconName = "search",
                variant = if (hasQuery) ButtonVariant.ACCENT else ButtonVariant.SECONDARY,
            ) {
                onEvent(MenuEvent.OpenSearchKeyboard(kind))
            }.apply {
                xDeg = if (hasQuery) +5.2f else +7.4f
                yDeg = headY
                wDeg = if (hasQuery) 22.8f else 26.8f
                hDeg = 4.2f
            },
        )
        if (hasQuery) {
            widgets.add(
                ButtonWidget("p1:clear", "", "x", roundIconOnly = true) {
                    onEvent(MenuEvent.ClearSearch(kind))
                }.apply { xDeg = +19.2f; yDeg = headY; wDeg = 4.2f; hDeg = 4.2f },
            )
        }
        widgets.add(
            ButtonWidget("p1:refresh", "", "refresh-cw", roundIconOnly = true) {
                onEvent(MenuEvent.RefreshCatalog(kind))
            }.apply { xDeg = +23.8f; yDeg = headY; wDeg = 4.2f; hDeg = 4.2f },
        )
        widgets.add(
            ButtonWidget("p1:close", "", "x", roundIconOnly = true) {
                onEvent(MenuEvent.Close)
            }.apply { xDeg = +29.0f; yDeg = headY; wDeg = 4.4f; hDeg = 4.4f; allowDwell = false },
        )

        // 3x2 paged glass cards
        val rawItems = if (isApps) snap.pcAppsCatalog else snap.pcMediaCatalog
        val pageItems = rawItems.take(CATALOG_PAGE_SIZE)
        pageItems.forEachIndexed { idx, item ->
            val rect = catalogCardRect(idx, pDeg)
            val thumbKey = ThumbSlotAllocator.keyFor(kind, item.id)
            val badge = if (isApps) "" else formatMediaSublabel(item.format, item.kind)
            val cardIcon = if (!isApps && item.kind == "image") "sparkles" else fallbackIcon
            widgets.add(
                MediaCardWidget(
                    id = "p1:card:$idx",
                    title = item.title,
                    sublabel = badge,
                    thumbKey = thumbKey,
                    fallbackIconName = cardIcon,
                ) {
                    if (isApps) {
                        onEvent(MenuEvent.LaunchApp(item.id, item.title))
                    } else {
                        onEvent(MenuEvent.PlayMedia(item.id, item.title))
                    }
                }.apply {
                    xDeg = rect[0]
                    yDeg = rect[1]
                    wDeg = rect[2]
                    hDeg = rect[3]
                },
            )
        }

        // Empty / error / loading fallback button
        if (pageItems.isEmpty() && !snap.catalogLoading) {
            widgets.add(
                ButtonWidget("p1:empty_refresh", "Refresh", "refresh-cw", variant = ButtonVariant.ACCENT) {
                    onEvent(MenuEvent.RefreshCatalog(kind))
                }.apply { xDeg = 0f; yDeg = pDeg - 4.5f; wDeg = 18.0f; hDeg = 4.8f },
            )
        }

        // Footer pagination bar
        val footY = pDeg - 18.2f
        val totalPages = pageCount(snap.catalogTotal)
        val curPage = currentPage(snap.catalogOffset, snap.catalogTotal)
        widgets.add(
            ButtonWidget("p1:prev", "Prev", "chevron-left", variant = ButtonVariant.SECONDARY) {
                onEvent(MenuEvent.CatalogPage(kind, -CATALOG_PAGE_SIZE))
            }.apply {
                xDeg = -23.0f
                yDeg = footY
                wDeg = 14.0f
                hDeg = 4.6f
                enabled = snap.catalogOffset > 0
            },
        )
        widgets.add(
            ButtonWidget("p1:next", "Next", "chevron-right", variant = ButtonVariant.SECONDARY) {
                onEvent(MenuEvent.CatalogPage(kind, +CATALOG_PAGE_SIZE))
            }.apply {
                xDeg = +23.0f
                yDeg = footY
                wDeg = 14.0f
                hDeg = 4.6f
                enabled = (snap.catalogOffset + CATALOG_PAGE_SIZE) < snap.catalogTotal
            },
        )

        val defaultFocus = when {
            pageItems.isNotEmpty() -> "p1:card:0"
            !snap.catalogLoading -> "p1:empty_refresh"
            else -> "p1:refresh"
        }

        return P0Screens.BuiltScreen(panelW, panelH, pDeg, widgets, defaultFocus, PANEL_RADIUS_DEG) { ctx ->
            emitGlassPanelBackground(ctx, 0f, pDeg, panelW, panelH, PANEL_RADIUS_DEG, snap.solidGlass)
            val titleDeg = if (title.length > 9) ctx.tokens.deg.textTitle * 0.80f else ctx.tokens.deg.textTitle
            emitLabel(
                ctx, title, -16.2f, headY, titleDeg, true, 18.8f,
                1f, 1f, 1f, ctx.tokens.color.text1, alignLeft = true, leftEdgeDeg = -25.6f,
            )

            if (pageItems.isEmpty()) {
                val msg = when {
                    snap.catalogLoading -> "Loading $title..."
                    snap.catalogError.isNotEmpty() -> snap.catalogError
                    snap.catalogQuery.isNotEmpty() -> "No matches for \"${snap.catalogQuery}\""
                    else -> emptyLabel
                }
                if (snap.catalogLoading) {
                    ctx.batch.addArcDot(
                        cxDeg = 0f,
                        cyDeg = pDeg + 3.8f,
                        outerRadiusDeg = 2.0f,
                        innerRadiusDeg = 1.35f,
                        progress = 0.72f,
                        startAngleRad = spinnerRad,
                        fullCircle = false,
                        r = ctx.tokens.color.accent[0],
                        g = ctx.tokens.color.accent[1],
                        b = ctx.tokens.color.accent[2],
                        a = 0.95f * ctx.parentOpacity,
                    )
                }
                emitLabel(
                    ctx, msg, 0f, pDeg - 0.2f, ctx.tokens.deg.textBody, false, 54.0f,
                    1f, 1f, 1f, ctx.tokens.color.text2, maxChars = 52,
                )
            }

            val statusText = if (snap.catalogLoading) {
                "Page $curPage / $totalPages · Loading..."
            } else {
                "Page $curPage / $totalPages · ${snap.catalogTotal} items"
            }
            if (snap.catalogLoading) {
                ctx.batch.addArcDot(
                    cxDeg = -13.2f,
                    cyDeg = footY,
                    outerRadiusDeg = 1.25f,
                    innerRadiusDeg = 0.80f,
                    progress = 0.72f,
                    startAngleRad = spinnerRad,
                    fullCircle = false,
                    r = ctx.tokens.color.accent[0],
                    g = ctx.tokens.color.accent[1],
                    b = ctx.tokens.color.accent[2],
                    a = 0.95f * ctx.parentOpacity,
                )
            }
            emitLabel(
                ctx, statusText, 0f, footY, ctx.tokens.deg.textSmall, false, 28.0f,
                1f, 1f, 1f, ctx.tokens.color.text2, maxChars = 34,
            )
        }
    }

    fun buildWindowsManager(
        snap: MenuSnapshot,
        onEvent: (MenuEvent) -> Unit,
    ): P0Screens.BuiltScreen {
        return if (snap.windowPickerOpen) {
            buildWindowPicker(snap, onEvent)
        } else {
            buildWindowSlotControls(snap, onEvent)
        }
    }

    private fun buildWindowSlotControls(
        snap: MenuSnapshot,
        onEvent: (MenuEvent) -> Unit,
    ): P0Screens.BuiltScreen {
        val panelW = WINDOWS_PANEL_W
        val panelH = WINDOWS_PANEL_H
        val pDeg = WINDOWS_PITCH_DEG
        val widgets = ArrayList<Widget>()
        val extraChrome = ArrayList<(UiBuildContext) -> Unit>()
        val selectedIdx = snap.selectedWindowSlot.coerceIn(0, 2)
        val canControl = snap.windowCaptureAvailable

        // Header
        val headY = pDeg + 17.2f
        widgets.add(
            ButtonWidget("wm:back", "", "arrow-left", roundIconOnly = true) {
                onEvent(MenuEvent.Back)
            }.apply { xDeg = -29.0f; yDeg = headY; wDeg = 4.4f; hDeg = 4.4f },
        )
        widgets.add(
            ButtonWidget("wm:close", "", "x", roundIconOnly = true) {
                onEvent(MenuEvent.Close)
            }.apply { xDeg = +29.0f; yDeg = headY; wDeg = 4.4f; hDeg = 4.4f; allowDwell = false },
        )

        // Top row: 3 slot cards (Left -60°, Center 0°, Right +60°)
        for (i in 0 until 3) {
            val slotState = snap.windowSlots.getOrNull(i) ?: WindowSlotState(i)
            val rect = windowSlotRect(i, pDeg)
            val hasWin = slotState.id.isNotEmpty() || slotState.title.isNotEmpty()
            val scalePct = (slotState.scale * 100f).roundToInt().coerceIn(75, 125)
            val yawDegInt = slotState.yaw.roundToInt()
            val shapeStr = if (slotState.curved) "Curved" else "Flat"
            val title = if (slotState.title.isNotEmpty()) slotState.title else "Empty"
            val sub = if (hasWin) {
                "${slotShortName(i)} ${yawDegInt}° · $scalePct% · $shapeStr"
            } else {
                "${slotYawLabel(i)} · Empty"
            }
            widgets.add(
                TileWidget(
                    id = "wm:slot:$i",
                    title = title,
                    sublabel = sub,
                    iconName = "app-window",
                    selected = (selectedIdx == i),
                ) {
                    onEvent(MenuEvent.SelectWindowSlot(i))
                }.apply {
                    xDeg = rect[0]
                    yDeg = rect[1]
                    wDeg = rect[2]
                    hDeg = rect[3]
                },
            )
        }

        val selSlot = snap.windowSlots.getOrNull(selectedIdx) ?: WindowSlotState(selectedIdx)
        val selAssigned = selSlot.id.isNotEmpty() || selSlot.title.isNotEmpty()

        // Action Row A: Full-width Choose Window when slot is empty; compact [Choose | Focus | Remove] when assigned
        val rowAY = pDeg + 1.2f
        widgets.add(
            ButtonWidget(
                "wm:choose",
                if (selAssigned) "Choose Window" else "Choose Window · ${slotShortName(selectedIdx)}",
                "search",
                variant = ButtonVariant.ACCENT,
            ) {
                onEvent(MenuEvent.OpenWindowPicker)
            }.apply {
                xDeg = if (selAssigned) -16.0f else 0.0f
                yDeg = rowAY
                wDeg = if (selAssigned) 30.4f else 62.4f
                hDeg = 4.8f
                enabled = canControl
            },
        )
        if (selAssigned) {
            widgets.add(
                ButtonWidget("wm:focus", "Focus", "maximize-2", variant = ButtonVariant.SECONDARY) {
                    onEvent(MenuEvent.WindowOp(selectedIdx, "focus"))
                }.apply {
                    xDeg = +7.8f
                    yDeg = rowAY
                    wDeg = 14.4f
                    hDeg = 4.8f
                    enabled = canControl
                },
            )
            widgets.add(
                ButtonWidget("wm:remove", "Remove", "x", variant = ButtonVariant.DESTRUCTIVE) {
                    onEvent(MenuEvent.WindowOp(selectedIdx, "remove"))
                }.apply {
                    xDeg = +23.8f
                    yDeg = rowAY
                    wDeg = 14.4f
                    hDeg = 4.8f
                    enabled = canControl
                    allowDwell = false
                },
            )
        }

        // Action Row B: Scale Stepper (75-125%) + Curved/Flat toggle
        val rowBY = pDeg - 5.0f
        val selScalePct = (selSlot.scale * 100f).roundToInt().coerceIn(75, 125)
        val (scaleWidgets, scaleChrome) = P0Screens.buildStepperPair(
            idPrefix = "wm:scale",
            label = "Window Scale (${slotShortName(selectedIdx)})",
            valueText = "$selScalePct%",
            cx = -16.0f,
            cy = rowBY,
            w = 30.4f,
            h = 5.0f,
            onDec = {
                onEvent(MenuEvent.WindowOp(selectedIdx, "scale", stepWindowScale(selSlot.scale, -0.05f)))
            },
            onInc = {
                onEvent(MenuEvent.WindowOp(selectedIdx, "scale", stepWindowScale(selSlot.scale, +0.05f)))
            },
        )
        scaleWidgets.forEach { it.enabled = canControl && selAssigned }
        widgets.addAll(scaleWidgets)
        extraChrome.add(scaleChrome)

        widgets.add(
            ToggleWidget(
                id = "wm:shape",
                label = if (selSlot.curved) "Curved Surface" else "Flat Surface",
                iconName = "monitor",
                checked = selSlot.curved,
            ) {
                onEvent(MenuEvent.WindowOp(selectedIdx, "curved", !selSlot.curved))
            }.apply {
                xDeg = +16.0f
                yDeg = rowBY
                wDeg = 30.4f
                hDeg = 5.0f
                enabled = canControl && selAssigned
            },
        )

        // Action Row C: Swap with the other two slots
        val rowCY = pDeg - 10.8f
        val otherSlots = (0..2).filter { it != selectedIdx }
        widgets.add(
            ButtonWidget("wm:swap:${otherSlots[0]}", "Swap with ${slotShortName(otherSlots[0])}", "refresh-cw", variant = ButtonVariant.SECONDARY) {
                onEvent(MenuEvent.WindowOp(selectedIdx, "swap", otherSlots[0]))
            }.apply {
                xDeg = -16.0f
                yDeg = rowCY
                wDeg = 30.4f
                hDeg = 4.4f
                enabled = canControl && selAssigned
            },
        )
        widgets.add(
            ButtonWidget("wm:swap:${otherSlots[1]}", "Swap with ${slotShortName(otherSlots[1])}", "refresh-cw", variant = ButtonVariant.SECONDARY) {
                onEvent(MenuEvent.WindowOp(selectedIdx, "swap", otherSlots[1]))
            }.apply {
                xDeg = +16.0f
                yDeg = rowCY
                wDeg = 30.4f
                hDeg = 4.4f
                enabled = canControl && selAssigned
            },
        )

        // Action Row D: Freeform spatial positioning (Place Here, Panorama 3x, Reset Layout)
        val rowDY = pDeg - 16.0f
        widgets.add(
            ButtonWidget("wm:place", "Place Here", "compass", variant = ButtonVariant.SECONDARY) {
                onEvent(MenuEvent.WindowOp(selectedIdx, "move_to_gaze"))
            }.apply {
                xDeg = -21.4f
                yDeg = rowDY
                wDeg = 19.6f
                hDeg = 4.2f
                enabled = canControl && selAssigned
            },
        )
        widgets.add(
            ButtonWidget("wm:pano", "Panorama 3x", "layers", variant = ButtonVariant.SECONDARY) {
                onEvent(MenuEvent.WindowOp(selectedIdx, "preset_panorama"))
            }.apply {
                xDeg = 0f
                yDeg = rowDY
                wDeg = 19.6f
                hDeg = 4.2f
                enabled = canControl
            },
        )
        widgets.add(
            ButtonWidget("wm:resetpos", "Reset Pos", "rotate-ccw", variant = ButtonVariant.SECONDARY) {
                onEvent(MenuEvent.WindowOp(selectedIdx, "reset_layout"))
            }.apply {
                xDeg = +21.4f
                yDeg = rowDY
                wDeg = 19.6f
                hDeg = 4.2f
                enabled = canControl
            },
        )

        // Footer: Activate Windows Mode if not already active
        val footY = pDeg - 21.2f
        if (snap.pcMode != "windows" && canControl) {
            widgets.add(
                ButtonWidget("wm:activate", "Switch to Window Displays Mode", "app-window", variant = ButtonVariant.PRIMARY) {
                    onEvent(MenuEvent.SetMode("windows"))
                }.apply { xDeg = 0f; yDeg = footY; wDeg = 42.0f; hDeg = 4.2f },
            )
        }

        val badgeText = when {
            !canControl -> "Helper not built"
            snap.pcMode == "windows" -> "Windows Mode Active"
            else -> "Mode: ${snap.pcMode}"
        }

        return P0Screens.BuiltScreen(panelW, panelH, pDeg, widgets, "wm:slot:$selectedIdx", PANEL_RADIUS_DEG) { ctx ->
            emitGlassPanelBackground(ctx, 0f, pDeg, panelW, panelH, PANEL_RADIUS_DEG, snap.solidGlass)
            emitLabel(
                ctx, "Window Displays", -12.0f, headY, ctx.tokens.deg.textTitle, true, 26.0f,
                1f, 1f, 1f, ctx.tokens.color.text1, alignLeft = true, leftEdgeDeg = -25.4f,
            )
            emitLabel(
                ctx, badgeText, +14.0f, headY, ctx.tokens.deg.textSmall, false, 22.0f,
                1f, 1f, 1f,
                if (snap.pcMode == "windows" && canControl) ctx.tokens.color.ok[1] else ctx.tokens.color.text2,
                maxChars = 28,
            )
            extraChrome.forEach { it(ctx) }
            if (!canControl) {
                emitLabel(
                    ctx, "Build pc-host/native/build_capture.ps1 to enable WGC windows",
                    0f, footY, ctx.tokens.deg.textSmall, false, 58.0f,
                    1f, 1f, 1f, ctx.tokens.color.text2, maxChars = 56,
                )
            } else if (snap.pcMode == "windows") {
                emitLabel(
                    ctx, "Selected: ${slotYawLabel(selectedIdx)} · ${if (selAssigned) selSlot.title else "Empty"}",
                    0f, footY, ctx.tokens.deg.textSmall, false, 58.0f,
                    1f, 1f, 1f, ctx.tokens.color.text2, maxChars = 52,
                )
            }
        }
    }

    private fun buildWindowPicker(
        snap: MenuSnapshot,
        onEvent: (MenuEvent) -> Unit,
    ): P0Screens.BuiltScreen {
        val panelW = WINDOWS_PANEL_W
        val panelH = WINDOWS_PANEL_H
        val pDeg = WINDOWS_PITCH_DEG
        val widgets = ArrayList<Widget>()
        val selectedIdx = snap.selectedWindowSlot.coerceIn(0, 2)

        // Header
        val headY = pDeg + 17.2f
        widgets.add(
            ButtonWidget("wp:back", "", "arrow-left", roundIconOnly = true) {
                onEvent(MenuEvent.CloseWindowPicker)
            }.apply { xDeg = -29.0f; yDeg = headY; wDeg = 4.4f; hDeg = 4.4f },
        )
        widgets.add(
            ButtonWidget("wp:refresh", "", "refresh-cw", roundIconOnly = true) {
                onEvent(MenuEvent.RefreshCatalog("windows"))
            }.apply { xDeg = +23.8f; yDeg = headY; wDeg = 4.2f; hDeg = 4.2f },
        )
        widgets.add(
            ButtonWidget("wp:close", "", "x", roundIconOnly = true) {
                onEvent(MenuEvent.Close)
            }.apply { xDeg = +29.0f; yDeg = headY; wDeg = 4.4f; hDeg = 4.4f; allowDwell = false },
        )

        // Paged open windows list (6 per page)
        val items = snap.pcWindowsCatalog.take(CATALOG_PAGE_SIZE)
        val topRowY = pDeg + 11.5f
        val stepY = 4.6f
        items.forEachIndexed { idx, item ->
            widgets.add(
                ListRowWidget(
                    id = "wp:item:$idx",
                    title = item.title,
                    iconName = "app-window",
                    trailingText = "Assign",
                    trailingChevron = true,
                ) {
                    onEvent(MenuEvent.AssignWindow(selectedIdx, item.id))
                }.apply {
                    xDeg = 0f
                    yDeg = topRowY - idx * stepY
                    wDeg = 62.4f
                    hDeg = 4.0f
                },
            )
        }

        if (items.isEmpty() && !snap.catalogLoading) {
            widgets.add(
                ButtonWidget("wp:empty_refresh", "Refresh", "refresh-cw", variant = ButtonVariant.ACCENT) {
                    onEvent(MenuEvent.RefreshCatalog("windows"))
                }.apply { xDeg = 0f; yDeg = pDeg - 4.0f; wDeg = 18.0f; hDeg = 4.8f },
            )
        }

        // Pagination footer
        val footY = pDeg - 17.8f
        val totalPages = pageCount(snap.catalogTotal)
        val curPage = currentPage(snap.catalogOffset, snap.catalogTotal)
        widgets.add(
            ButtonWidget("wp:prev", "Prev", "chevron-left", variant = ButtonVariant.SECONDARY) {
                onEvent(MenuEvent.CatalogPage("windows", -CATALOG_PAGE_SIZE))
            }.apply {
                xDeg = -23.0f
                yDeg = footY
                wDeg = 14.0f
                hDeg = 4.4f
                enabled = snap.catalogOffset > 0
            },
        )
        widgets.add(
            ButtonWidget("wp:next", "Next", "chevron-right", variant = ButtonVariant.SECONDARY) {
                onEvent(MenuEvent.CatalogPage("windows", +CATALOG_PAGE_SIZE))
            }.apply {
                xDeg = +23.0f
                yDeg = footY
                wDeg = 14.0f
                hDeg = 4.4f
                enabled = (snap.catalogOffset + CATALOG_PAGE_SIZE) < snap.catalogTotal
            },
        )

        val defaultFocus = when {
            items.isNotEmpty() -> "wp:item:0"
            !snap.catalogLoading -> "wp:empty_refresh"
            else -> "wp:back"
        }

        return P0Screens.BuiltScreen(panelW, panelH, pDeg, widgets, defaultFocus, PANEL_RADIUS_DEG) { ctx ->
            emitGlassPanelBackground(ctx, 0f, pDeg, panelW, panelH, PANEL_RADIUS_DEG, snap.solidGlass)
            emitLabel(
                ctx, "Pick Window · ${slotShortName(selectedIdx)}", -4.0f, headY, ctx.tokens.deg.textTitle, true, 42.0f,
                1f, 1f, 1f, ctx.tokens.color.text1, alignLeft = true, leftEdgeDeg = -25.4f,
            )
            if (items.isEmpty()) {
                val msg = when {
                    snap.catalogLoading -> "Scanning open windows..."
                    snap.catalogError.isNotEmpty() -> snap.catalogError
                    else -> "No open windows found"
                }
                emitLabel(
                    ctx, msg, 0f, pDeg + 1.0f, ctx.tokens.deg.textBody, false, 54.0f,
                    1f, 1f, 1f, ctx.tokens.color.text2, maxChars = 48,
                )
            }
            emitLabel(
                ctx, "Page $curPage / $totalPages · ${snap.catalogTotal} windows",
                0f, footY, ctx.tokens.deg.textSmall, false, 28.0f,
                1f, 1f, 1f, ctx.tokens.color.text2, maxChars = 34,
            )
        }
    }
}
