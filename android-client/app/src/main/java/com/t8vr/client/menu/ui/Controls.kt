package com.t8vr.client.menu.ui

import com.t8vr.client.FocusPoint
import com.t8vr.client.menu.input.HitTarget
import com.t8vr.client.menu.motion.Spring
import com.t8vr.client.menu.render.Batch
import kotlin.math.abs
import kotlin.math.max

/** Emits drop-shadow + fake-glass panel container (static glass layers back-to-front). */
fun emitGlassPanelBackground(
    ctx: UiBuildContext,
    cxDeg: Float,
    cyDeg: Float,
    wDeg: Float,
    hDeg: Float,
    radiusDeg: Float,
    solidGlass: Boolean,
    fillTint: FloatArray = ctx.tokens.color.glassBase,
    alphaScale: Float = 1f,
) {
    val hw = wDeg * 0.5f
    val hh = hDeg * 0.5f
    // 1. Exponential Drop Shadow (1.8 deg padded)
    ctx.batch.addQuad(
        cxDeg = cxDeg,
        cyDeg = cyDeg - 0.45f,
        halfWDeg = hw,
        halfHDeg = hh,
        radiusDeg = radiusDeg,
        kind = Batch.KIND_SHADOW,
        r = 0f, g = 0f, b = 0f,
        a = 0.44f * alphaScale * ctx.parentOpacity,
        padGeomDeg = 1.8f,
    )
    // 2. Base glass tint (85% default or 95% Solid Glass accessibility mode)
    val a = (if (solidGlass) max(fillTint[3], 0.94f) else fillTint[3]) * alphaScale * ctx.parentOpacity
    ctx.batch.addQuad(
        cxDeg = cxDeg,
        cyDeg = cyDeg,
        halfWDeg = hw,
        halfHDeg = hh,
        radiusDeg = radiusDeg,
        kind = Batch.KIND_GLASS,
        r = fillTint[0], g = fillTint[1], b = fillTint[2], a = a,
    )
}

/** Emits a crisp Lucide icon quad if found in the packed atlas. */
fun emitLucideIcon(
    ctx: UiBuildContext,
    iconName: String?,
    cxDeg: Float,
    cyDeg: Float,
    sizeDeg: Float,
    r: Float,
    g: Float,
    b: Float,
    a: Float,
    pressScale: Float = 1f,
    hover: Float = 0f,
) {
    if (iconName.isNullOrEmpty()) return
    val glyph = ctx.iconAtlas[iconName] ?: return
    val h = sizeDeg * 0.5f
    ctx.batch.addQuad(
        cxDeg = cxDeg,
        cyDeg = cyDeg,
        halfWDeg = h,
        halfHDeg = h,
        radiusDeg = 0f,
        kind = Batch.KIND_ICON,
        u0 = glyph.u0, v0 = glyph.v0, u1 = glyph.u1, v1 = glyph.v1,
        r = r, g = g, b = b, a = a * ctx.parentOpacity,
        s0 = hover,
        pressScale = pressScale,
        subdivide = false,
    )
}

/** Emits an aspect-preserving rounded thumbnail quad from ThumbAtlas (KIND_THUMB on unit 7). */
fun emitThumbnail(
    ctx: UiBuildContext,
    thumbKey: String?,
    cxDeg: Float,
    cyDeg: Float,
    maxWDeg: Float,
    maxHDeg: Float,
    radiusDeg: Float = 1.0f,
    hover: Float = 0f,
    pressScale: Float = 1f,
    alpha: Float = 1f,
): Boolean {
    if (thumbKey.isNullOrEmpty()) return false
    val slot = ctx.thumbAtlas?.getSlot(thumbKey) ?: return false
    val boxAspect = maxWDeg / maxHDeg.coerceAtLeast(0.01f)
    val srcAspect = slot.aspectRatio.coerceIn(0.25f, 4.0f)
    val drawW: Float
    val drawH: Float
    if (srcAspect >= boxAspect) {
        drawW = maxWDeg
        drawH = (maxWDeg / srcAspect).coerceAtMost(maxHDeg)
    } else {
        drawH = maxHDeg
        drawW = (maxHDeg * srcAspect).coerceAtMost(maxWDeg)
    }
    ctx.batch.addQuad(
        cxDeg = cxDeg,
        cyDeg = cyDeg,
        halfWDeg = drawW * 0.5f,
        halfHDeg = drawH * 0.5f,
        radiusDeg = radiusDeg.coerceAtMost(minOf(drawW, drawH) * 0.5f),
        kind = Batch.KIND_THUMB,
        u0 = slot.u0, v0 = slot.v0, u1 = slot.u1, v1 = slot.v1,
        r = 1f, g = 1f, b = 1f, a = alpha * ctx.parentOpacity,
        s0 = hover,
        pressScale = pressScale,
        subdivide = false,
    )
    return true
}

/** Emits a 1.5x supersampled BitmapText label quad. */
fun emitLabel(
    ctx: UiBuildContext,
    text: String,
    cxDeg: Float,
    cyDeg: Float,
    sizeDeg: Float,
    bold: Boolean,
    maxWidthDeg: Float,
    r: Float,
    g: Float,
    b: Float,
    a: Float,
    alignLeft: Boolean = false,
    leftEdgeDeg: Float = cxDeg - maxWidthDeg * 0.5f,
    pressScale: Float = 1f,
    maxChars: Int = 38,
    hover: Float = 0f,
    alignRight: Boolean = false,
    rightEdgeDeg: Float = cxDeg + maxWidthDeg * 0.5f,
) {
    if (text.isEmpty()) return
    val slot = ctx.textAtlas.addText(
        textRaw = text,
        sizeDeg = sizeDeg,
        bold = bold,
        pxPerDeg = ctx.tokens.pxPerDeg,
        maxWidthDeg = maxWidthDeg,
        alignLeft = alignLeft,
        maxChars = maxChars,
    )
    val hw = slot.widthDeg * 0.5f
    val hh = slot.heightDeg * 0.5f
    val qCx = when {
        alignLeft -> leftEdgeDeg + hw * pressScale
        alignRight -> rightEdgeDeg - hw * pressScale
        else -> cxDeg
    }
    ctx.batch.addQuad(
        cxDeg = qCx,
        cyDeg = cyDeg,
        halfWDeg = hw,
        halfHDeg = hh,
        radiusDeg = 0f,
        kind = Batch.KIND_TEXT,
        u0 = slot.u0, v0 = slot.v0, u1 = slot.u1, v1 = slot.v1,
        r = r, g = g, b = b, a = a * ctx.parentOpacity,
        s0 = hover,
        pressScale = pressScale,
        subdivide = false,
    )
}

enum class ButtonVariant { SECONDARY, PRIMARY, ACCENT, DESTRUCTIVE }

class ButtonWidget(
    id: String,
    var label: String,
    var iconName: String? = null,
    var selected: Boolean = false,
    var variant: ButtonVariant = ButtonVariant.SECONDARY,
    var isCapsule: Boolean = true,
    var roundIconOnly: Boolean = false,
    private val onClick: () -> Unit,
) : Widget(id) {
    init {
        if (variant == ButtonVariant.DESTRUCTIVE) {
            allowDwell = false
            destructive = true
        }
    }

    override fun onPress() {
        if (enabled) onClick()
    }

    override fun emit(
        ctx: UiBuildContext,
        hoveredId: String?,
        pressedId: String?,
        focusedId: String?,
        spinnerAngleRad: Float,
    ) {
        val ws = syncState(ctx, hoveredId, pressedId, focusedId, selected || variant == ButtonVariant.PRIMARY)
        val scale = 1f - 0.03f * ws.press.x
        val disMul = if (enabled) 1f else 0.40f
        val rad = if (roundIconOnly || isCapsule) hDeg * 0.5f else 1.8f
        val c = ctx.tokens.color

        val baseRgba = when (variant) {
            ButtonVariant.PRIMARY -> floatArrayOf(0.95f, 0.97f, 0.99f, 0.95f)
            ButtonVariant.ACCENT -> floatArrayOf(0.14f, 0.34f, 0.46f, 0.90f)
            ButtonVariant.DESTRUCTIVE -> floatArrayOf(0.42f, 0.14f, 0.16f, 0.88f)
            ButtonVariant.SECONDARY -> c.controlTint
        }
        ctx.batch.addQuad(
            cxDeg = xDeg,
            cyDeg = yDeg + ctx.staggerOffsetYDeg,
            halfWDeg = wDeg * 0.5f,
            halfHDeg = hDeg * 0.5f,
            radiusDeg = rad,
            kind = Batch.KIND_GLASS,
            r = baseRgba[0], g = baseRgba[1], b = baseRgba[2],
            a = baseRgba[3] * disMul * ctx.parentOpacity,
            s0 = ws.hover.x, s1 = ws.press.x, s2 = ws.selected.x, s3 = ws.focus.x,
            pressScale = scale,
        )

        val darkFg = ws.selected.x > 0.5f
        val fgR = if (darkFg) 0.07f else if (variant == ButtonVariant.DESTRUCTIVE) 1.0f else 1.0f
        val fgG = if (darkFg) 0.08f else if (variant == ButtonVariant.DESTRUCTIVE) 0.84f else 1.0f
        val fgB = if (darkFg) 0.10f else if (variant == ButtonVariant.DESTRUCTIVE) 0.84f else 1.0f

        val cy = yDeg + ctx.staggerOffsetYDeg
        if (roundIconOnly) {
            emitLucideIcon(
                ctx, iconName, xDeg, cy, ctx.tokens.deg.iconControl,
                fgR, fgG, fgB, disMul, pressScale = scale,
            )
            return
        }

        val hasIcon = !iconName.isNullOrEmpty() && ctx.iconAtlas[iconName!!] != null
        val iconW = if (hasIcon) ctx.tokens.deg.iconControl * 0.70f else 0f
        val textShift = if (hasIcon) 1.30f else 0f
        if (hasIcon) {
            val ix = xDeg - (wDeg * 0.5f - 1.85f) * scale
            emitLucideIcon(
                ctx, iconName, ix, cy, iconW,
                fgR, fgG, fgB, disMul, pressScale = scale,
            )
        }
        emitLabel(
            ctx, label, xDeg + textShift * scale, cy, ctx.tokens.deg.textBody, true,
            wDeg - (if (hasIcon) 4.1f else 1.2f), fgR, fgG, fgB, disMul, pressScale = scale,
        )
    }
}

/** 6.0° × 3.2° pill Toggle with overshoot thumb spring & Lucide check/minus icon cue. */
class ToggleWidget(
    id: String,
    var label: String,
    var iconName: String?,
    var checked: Boolean,
    private val onToggle: () -> Unit,
) : Widget(id) {
    override fun onPress() {
        if (enabled) onToggle()
    }

    override fun emit(
        ctx: UiBuildContext,
        hoveredId: String?,
        pressedId: String?,
        focusedId: String?,
        spinnerAngleRad: Float,
    ) {
        val ws = syncState(ctx, hoveredId, pressedId, focusedId, checked, auxTarget = if (checked) 1f else 0f)
        val scale = 1f - 0.03f * ws.press.x
        val disMul = if (enabled) 1f else 0.40f
        val cy = yDeg + ctx.staggerOffsetYDeg
        val c = ctx.tokens.color

        // Row glass card backdrop
        ctx.batch.addQuad(
            cxDeg = xDeg,
            cyDeg = cy,
            halfWDeg = wDeg * 0.5f,
            halfHDeg = hDeg * 0.5f,
            radiusDeg = 1.6f,
            kind = Batch.KIND_GLASS,
            r = c.controlTint[0], g = c.controlTint[1], b = c.controlTint[2],
            a = c.controlTint[3] * disMul * ctx.parentOpacity,
            s0 = ws.hover.x, s1 = ws.press.x, s2 = 0f, s3 = ws.focus.x,
            pressScale = scale,
        )

        val pad = 1.8f
        if (!iconName.isNullOrEmpty() && ctx.iconAtlas[iconName!!] != null) {
            val ix = xDeg - wDeg * 0.5f + pad + 1.4f
            emitLucideIcon(ctx, iconName, ix, cy, 2.7f, 1f, 1f, 1f, disMul, pressScale = scale)
        }
        val textX = xDeg - wDeg * 0.5f + (if (!iconName.isNullOrEmpty()) 4.6f else 1.6f)
        emitLabel(
            ctx, label, xDeg, cy, ctx.tokens.deg.textBody, false,
            wDeg - (if (!iconName.isNullOrEmpty()) 13.6f else 10.6f), 1f, 1f, 1f, c.text1 * disMul,
            alignLeft = true, leftEdgeDeg = textX, pressScale = scale,
        )

        // Track 7.6 x 4.0 deg at right side
        val trackW = 7.6f
        val trackH = 4.0f
        val trackX = xDeg + wDeg * 0.5f - pad - trackW * 0.5f
        val tProgress = ws.aux.x.coerceIn(0f, 1f)
        val tr = c.controlTint[0] + (c.accent[0] * 0.68f - c.controlTint[0]) * tProgress
        val tg = c.controlTint[1] + (c.accent[1] * 0.68f - c.controlTint[1]) * tProgress
        val tb = c.controlTint[2] + (c.accent[2] * 0.68f - c.controlTint[2]) * tProgress
        ctx.batch.addQuad(
            cxDeg = trackX, cyDeg = cy, halfWDeg = trackW * 0.5f, halfHDeg = trackH * 0.5f,
            radiusDeg = trackH * 0.5f, kind = Batch.KIND_FLAT,
            r = tr, g = tg, b = tb, a = 0.95f * disMul * ctx.parentOpacity,
            pressScale = scale, subdivide = false,
        )

        // Thumb 3.2 deg diameter sliding smoothly + check/minus icon inside
        val thumbR = 1.6f
        val travel = (trackW - 3.8f) * 0.5f
        val thumbX = trackX + (-travel + 2f * travel * tProgress)
        ctx.batch.addQuad(
            cxDeg = thumbX, cyDeg = cy, halfWDeg = thumbR, halfHDeg = thumbR,
            radiusDeg = thumbR, kind = Batch.KIND_FLAT,
            r = 0.97f, g = 0.98f, b = 1.0f, a = 0.98f * disMul * ctx.parentOpacity,
            pressScale = scale, subdivide = false,
        )
        emitLucideIcon(
            ctx,
            if (checked) "check" else "minus",
            thumbX, cy, 1.9f,
            0.07f, 0.10f, 0.14f, disMul, pressScale = scale,
        )
    }
}

/**
 * Slider (0.8° track, 2.4° thumb, >= 3.5° hit box) with press-and-drag AND - / + 5/s steppers.
 */
class SliderWidget(
    id: String,
    var label: String,
    var valueText: String,
    var normalized: Float,
    var stepNorm: Float = 0.05f,
    private val onValueChange: (Float) -> Unit,
) : Widget(id) {
    private var trackLeftDeg = 0f
    private var trackWidthDeg = 10f

    fun stepperIds(): Pair<String, String> = "${id}:dec" to "${id}:inc"

    fun createSteppers(stepIntervalHandler: (Float) -> Unit): List<Widget> {
        val (decId, incId) = stepperIds()
        val decBtn = object : Widget(decId) {
            override fun onPress() = stepIntervalHandler(-stepNorm)
            override fun onHoldStep(stepCount: Int) = stepIntervalHandler(-stepNorm)
            override fun emit(ctx: UiBuildContext, hoveredId: String?, pressedId: String?, focusedId: String?, spinnerAngleRad: Float) {
                val ws = syncState(ctx, hoveredId, pressedId, focusedId, false)
                val sc = 1f - 0.03f * ws.press.x
                ctx.batch.addQuad(
                    cxDeg = xDeg, cyDeg = yDeg + ctx.staggerOffsetYDeg,
                    halfWDeg = wDeg * 0.5f, halfHDeg = hDeg * 0.5f, radiusDeg = hDeg * 0.5f,
                    kind = Batch.KIND_GLASS,
                    r = ctx.tokens.color.controlTint[0], g = ctx.tokens.color.controlTint[1],
                    b = ctx.tokens.color.controlTint[2], a = ctx.tokens.color.controlTint[3] * ctx.parentOpacity,
                    s0 = ws.hover.x, s1 = ws.press.x, s2 = 0f, s3 = ws.focus.x, pressScale = sc,
                )
                emitLucideIcon(ctx, "minus", xDeg, yDeg + ctx.staggerOffsetYDeg, 2.1f, 1f, 1f, 1f, 1f, pressScale = sc)
            }
        }
        val incBtn = object : Widget(incId) {
            override fun onPress() = stepIntervalHandler(+stepNorm)
            override fun onHoldStep(stepCount: Int) = stepIntervalHandler(+stepNorm)
            override fun emit(ctx: UiBuildContext, hoveredId: String?, pressedId: String?, focusedId: String?, spinnerAngleRad: Float) {
                val ws = syncState(ctx, hoveredId, pressedId, focusedId, false)
                val sc = 1f - 0.03f * ws.press.x
                ctx.batch.addQuad(
                    cxDeg = xDeg, cyDeg = yDeg + ctx.staggerOffsetYDeg,
                    halfWDeg = wDeg * 0.5f, halfHDeg = hDeg * 0.5f, radiusDeg = hDeg * 0.5f,
                    kind = Batch.KIND_GLASS,
                    r = ctx.tokens.color.controlTint[0], g = ctx.tokens.color.controlTint[1],
                    b = ctx.tokens.color.controlTint[2], a = ctx.tokens.color.controlTint[3] * ctx.parentOpacity,
                    s0 = ws.hover.x, s1 = ws.press.x, s2 = 0f, s3 = ws.focus.x, pressScale = sc,
                )
                emitLucideIcon(ctx, "plus", xDeg, yDeg + ctx.staggerOffsetYDeg, 2.1f, 1f, 1f, 1f, 1f, pressScale = sc)
            }
        }
        return listOf(decBtn, incBtn)
    }

    fun layoutWithSteppers(decBtn: Widget, incBtn: Widget, cx: Float, cy: Float, totalW: Float, rowH: Float) {
        xDeg = cx
        yDeg = cy
        wDeg = totalW - 11.2f
        hDeg = rowH
        decBtn.xDeg = cx - totalW * 0.5f + 2.4f
        decBtn.yDeg = cy
        decBtn.wDeg = 4.6f
        decBtn.hDeg = 4.6f
        incBtn.xDeg = cx + totalW * 0.5f - 2.4f
        incBtn.yDeg = cy
        incBtn.wDeg = 4.6f
        incBtn.hDeg = 4.6f
        trackWidthDeg = (wDeg - 3.6f).coerceAtLeast(8f)
        trackLeftDeg = xDeg - trackWidthDeg * 0.5f
    }

    override fun onDrag(cursorXDeg: Float) {
        if (!enabled) return
        val norm = ((cursorXDeg - trackLeftDeg) / trackWidthDeg).coerceIn(0f, 1f)
        onValueChange(norm)
    }

    override fun onPress() {
        // Quick step + on tap when focused via gamepad/tap
        if (enabled) onValueChange((normalized + stepNorm).coerceIn(0f, 1f))
    }

    override fun emit(
        ctx: UiBuildContext,
        hoveredId: String?,
        pressedId: String?,
        focusedId: String?,
        spinnerAngleRad: Float,
    ) {
        val ws = syncState(ctx, hoveredId, pressedId, focusedId, false, auxTarget = normalized.coerceIn(0f, 1f))
        val cy = yDeg + ctx.staggerOffsetYDeg
        val c = ctx.tokens.color

        // Top row label + right readout
        if (trackWidthDeg < 24f) {
            val valueMaxW = 5.2f
            val labelMaxW = (trackWidthDeg - valueMaxW - 0.8f).coerceAtLeast(4.0f)
            emitLabel(
                ctx, label, xDeg, cy + 1.45f, ctx.tokens.deg.textSmall, true,
                labelMaxW, 1f, 1f, 1f, c.text2,
                alignLeft = true, leftEdgeDeg = trackLeftDeg,
            )
            emitLabel(
                ctx, valueText, trackLeftDeg + trackWidthDeg - valueMaxW * 0.5f, cy + 1.45f,
                ctx.tokens.deg.textSmall, true, valueMaxW, 1f, 1f, 1f, c.text1,
            )
        } else {
            emitLabel(
                ctx, label, xDeg, cy + 1.45f, ctx.tokens.deg.textSmall, true,
                wDeg * 0.65f, 1f, 1f, 1f, c.text2,
                alignLeft = true, leftEdgeDeg = trackLeftDeg,
            )
            emitLabel(
                ctx, valueText, trackLeftDeg + trackWidthDeg - 4.0f, cy + 1.45f,
                ctx.tokens.deg.textSmall, true, 8.5f, 1f, 1f, 1f, c.text1,
            )
        }

        // Track background at bottom half
        val ty = cy - 1.05f
        ctx.batch.addQuad(
            cxDeg = xDeg, cyDeg = ty, halfWDeg = trackWidthDeg * 0.5f, halfHDeg = 0.55f,
            radiusDeg = 0.55f, kind = Batch.KIND_GLASS,
            r = c.controlTint[0], g = c.controlTint[1], b = c.controlTint[2],
            a = 0.85f * ctx.parentOpacity, s0 = ws.hover.x, s3 = ws.focus.x,
        )
        // Filled progress
        val tNorm = ws.aux.x.coerceIn(0f, 1f)
        val fillW = (trackWidthDeg * tNorm).coerceAtLeast(1.1f)
        ctx.batch.addQuad(
            cxDeg = trackLeftDeg + fillW * 0.5f, cyDeg = ty,
            halfWDeg = fillW * 0.5f, halfHDeg = 0.55f, radiusDeg = 0.55f,
            kind = Batch.KIND_FLAT,
            r = c.accent[0], g = c.accent[1], b = c.accent[2], a = 0.92f * ctx.parentOpacity,
            subdivide = false,
        )
        // Thumb (3.0 deg diameter)
        val thumbX = trackLeftDeg + trackWidthDeg * tNorm
        val thR = 1.5f * (1f + 0.08f * ws.hover.x) * (1f - 0.05f * ws.press.x)
        ctx.batch.addQuad(
            cxDeg = thumbX, cyDeg = ty, halfWDeg = thR, halfHDeg = thR,
            radiusDeg = thR, kind = Batch.KIND_FLAT,
            r = 1f, g = 1f, b = 1f, a = 0.98f * ctx.parentOpacity, subdivide = false,
        )
    }
}

/** 3.5° segmented capsule TabBar with smoothly gliding spring highlight pill (max 4 tabs). */
class TabBarWidget(
    id: String,
    val tabs: List<String>,
    var selectedIndex: Int,
    private val onSelect: (Int) -> Unit,
) : Widget(id) {
    val segButtons: List<Widget> = tabs.mapIndexed { idx, title ->
        object : Widget("$id:seg:$idx") {
            override fun onPress() = onSelect(idx)
            override fun emit(ctx: UiBuildContext, hoveredId: String?, pressedId: String?, focusedId: String?, spinnerAngleRad: Float) {
                val isSel = selectedIndex == idx
                val ws = syncState(ctx, hoveredId, pressedId, focusedId, isSel)
                val sc = 1f - 0.03f * ws.press.x
                val segHi = max(ws.hover.x, ws.focus.x)
                if (segHi > 0.02f) {
                    val cy = yDeg + ctx.staggerOffsetYDeg
                    ctx.batch.addQuad(
                        cxDeg = xDeg,
                        cyDeg = cy,
                        halfWDeg = (wDeg - 0.5f) * 0.5f,
                        halfHDeg = (hDeg - 0.5f) * 0.5f,
                        radiusDeg = (hDeg - 0.5f) * 0.5f,
                        kind = Batch.KIND_GLASS,
                        r = 0.22f,
                        g = 0.28f,
                        b = 0.36f,
                        a = (if (isSel) 0.22f * ws.focus.x else 0.72f * segHi) * ctx.parentOpacity,
                        s0 = ws.hover.x,
                        s1 = ws.press.x,
                        s2 = if (isSel) 1f else 0f,
                        s3 = ws.focus.x,
                        pressScale = sc,
                    )
                }
                val darkFg = ws.selected.x > 0.5f
                val fg = if (darkFg) 0.07f else 1f
                emitLabel(
                    ctx, title, xDeg, yDeg + ctx.staggerOffsetYDeg, ctx.tokens.deg.textSmall, true,
                    wDeg - 0.8f, fg, fg, fg, if (darkFg) 1f else (0.72f + 0.28f * segHi), pressScale = sc,
                )
            }
        }
    }

    fun layoutBar(cx: Float, cy: Float, totalW: Float, h: Float = 3.5f) {
        xDeg = cx
        yDeg = cy
        wDeg = totalW
        hDeg = h
        focusable = false
        allowDwell = false
        val segW = totalW / max(1, tabs.size)
        val left0 = cx - totalW * 0.5f
        segButtons.forEachIndexed { i, w ->
            w.xDeg = left0 + (i + 0.5f) * segW
            w.yDeg = cy
            w.wDeg = segW
            w.hDeg = h
        }
    }

    override fun collectHitTargets(out: MutableList<HitTarget>, hitMin: Float) {
        // Hit boxes live on segButtons
    }

    override fun collectFocusPoints(out: MutableList<FocusPoint>) {
        // Focus points live on segButtons
    }

    override fun emit(ctx: UiBuildContext, hoveredId: String?, pressedId: String?, focusedId: String?, spinnerAngleRad: Float) {
        val segW = wDeg / max(1, tabs.size)
        val left0 = xDeg - wDeg * 0.5f
        val targetPillX = left0 + (selectedIndex.coerceIn(0, tabs.size - 1) + 0.5f) * segW
        val ws = ctx.getSprings("$id:pill")
        if (abs(ws.aux.target - targetPillX) > 1e-3f) {
            if (ws.aux.x == 0f && ws.aux.v == 0f) ws.aux.snap(targetPillX)
            else ctx.springs.retarget(ws.aux, targetPillX, ctx.tokens.motion.selected)
        }
        val cy = yDeg + ctx.staggerOffsetYDeg
        // Outer dark glass capsule
        ctx.batch.addQuad(
            cxDeg = xDeg, cyDeg = cy, halfWDeg = wDeg * 0.5f, halfHDeg = hDeg * 0.5f,
            radiusDeg = hDeg * 0.5f, kind = Batch.KIND_GLASS,
            r = 0.05f, g = 0.06f, b = 0.08f, a = 0.90f * ctx.parentOpacity,
        )
        // Sliding white capsule indicator
        ctx.batch.addQuad(
            cxDeg = ws.aux.x, cyDeg = cy,
            halfWDeg = (segW - 0.5f) * 0.5f, halfHDeg = (hDeg - 0.5f) * 0.5f,
            radiusDeg = (hDeg - 0.5f) * 0.5f, kind = Batch.KIND_GLASS,
            r = 0.96f, g = 0.97f, b = 0.99f, a = 0.95f * ctx.parentOpacity,
            s2 = 1f,
        )
    }
}

/** Quick Tile card (10.5° × 6.0° in Control Center, 10° × 10° in Home) with 300ms-gated spinner arc. */
class TileWidget(
    id: String,
    var title: String,
    var sublabel: String = "",
    var iconName: String,
    var selected: Boolean = false,
    var pendingSinceMs: Long = 0L,
    var nowMs: Long = 0L,
    private val onClick: () -> Unit,
) : Widget(id) {
    override fun onPress() {
        if (enabled) onClick()
    }

    override fun emit(
        ctx: UiBuildContext,
        hoveredId: String?,
        pressedId: String?,
        focusedId: String?,
        spinnerAngleRad: Float,
    ) {
        val ws = syncState(ctx, hoveredId, pressedId, focusedId, selected)
        val sc = 1f - 0.03f * ws.press.x
        val disMul = if (enabled) 1f else 0.40f
        val cy = yDeg + ctx.staggerOffsetYDeg
        val c = ctx.tokens.color

        ctx.batch.addQuad(
            cxDeg = xDeg, cyDeg = cy, halfWDeg = wDeg * 0.5f, halfHDeg = hDeg * 0.5f,
            radiusDeg = 2.0f, kind = Batch.KIND_GLASS,
            r = c.controlTint[0], g = c.controlTint[1], b = c.controlTint[2],
            a = c.controlTint[3] * disMul * ctx.parentOpacity,
            s0 = ws.hover.x, s1 = ws.press.x, s2 = ws.selected.x, s3 = ws.focus.x,
            pressScale = sc,
        )

        val darkFg = ws.selected.x > 0.5f
        val fgR = if (darkFg) 0.07f else 1f
        val fgG = if (darkFg) 0.08f else 1f
        val fgB = if (darkFg) 0.10f else 1f

        val iconY = if (sublabel.isEmpty()) cy + 1.2f else cy + 1.65f
        val showSpinner = pendingSinceMs > 0L && (nowMs - pendingSinceMs) >= 300L
        if (showSpinner) {
            ctx.batch.addArcDot(
                cxDeg = xDeg,
                cyDeg = iconY,
                outerRadiusDeg = 1.55f,
                innerRadiusDeg = 1.05f,
                progress = 0.72f,
                startAngleRad = spinnerAngleRad,
                fullCircle = false,
                r = c.accent[0], g = c.accent[1], b = c.accent[2], a = 0.95f * ctx.parentOpacity,
                pressScale = sc,
            )
        } else {
            emitLucideIcon(ctx, iconName, xDeg, iconY, 3.2f, fgR, fgG, fgB, disMul, pressScale = sc)
        }

        val titleY = if (sublabel.isEmpty()) cy - 1.85f else cy - 0.90f
        emitLabel(
            ctx, title, xDeg, titleY, ctx.tokens.deg.textSmall, true,
            wDeg - 1.4f, fgR, fgG, fgB, disMul, pressScale = sc,
        )
        if (sublabel.isNotEmpty()) {
            emitLabel(
                ctx, sublabel, xDeg, cy - 2.45f, 1.35f, false,
                wDeg - 1.4f, fgR, fgG, fgB, (if (darkFg) 0.72f else c.text2) * disMul, pressScale = sc,
            )
        }
    }
}

/** 4.0° tall Settings/Media list row without hairline dividers. */
class ListRowWidget(
    id: String,
    var title: String,
    var iconName: String?,
    var trailingText: String = "",
    var trailingChevron: Boolean = false,
    var selected: Boolean = false,
    private val onClick: () -> Unit,
) : Widget(id) {
    override fun onPress() {
        if (enabled) onClick()
    }

    override fun emit(
        ctx: UiBuildContext,
        hoveredId: String?,
        pressedId: String?,
        focusedId: String?,
        spinnerAngleRad: Float,
    ) {
        val ws = syncState(ctx, hoveredId, pressedId, focusedId, selected)
        val sc = 1f - 0.03f * ws.press.x
        val disMul = if (enabled) 1f else 0.40f
        val cy = yDeg + ctx.staggerOffsetYDeg
        val c = ctx.tokens.color

        ctx.batch.addQuad(
            cxDeg = xDeg, cyDeg = cy, halfWDeg = wDeg * 0.5f, halfHDeg = hDeg * 0.5f,
            radiusDeg = 1.6f, kind = Batch.KIND_GLASS,
            r = c.controlTint[0], g = c.controlTint[1], b = c.controlTint[2],
            a = c.controlTint[3] * disMul * ctx.parentOpacity,
            s0 = ws.hover.x, s1 = ws.press.x, s2 = ws.selected.x, s3 = ws.focus.x,
            pressScale = sc,
        )

        val darkFg = ws.selected.x > 0.5f
        val fgR = if (darkFg) 0.07f else 1f
        val fgG = if (darkFg) 0.08f else 1f
        val fgB = if (darkFg) 0.10f else 1f

        val pad = 1.4f
        val hasIcon = !iconName.isNullOrEmpty() && ctx.iconAtlas[iconName!!] != null
        if (hasIcon) {
            emitLucideIcon(ctx, iconName, xDeg - wDeg * 0.5f + pad + 1.3f, cy, 2.7f, fgR, fgG, fgB, disMul, pressScale = sc)
        }
        val textLeft = xDeg - wDeg * 0.5f + pad + (if (hasIcon) 3.4f else 0f)
        val rightEdge = xDeg + wDeg * 0.5f - pad - (if (trailingChevron) 2.8f else 0.4f)
        val hasTrail = trailingText.isNotEmpty()
        val trailingSlotW = if (hasTrail) kotlin.math.min(16.0f, wDeg * 0.46f) else 0f
        val leftUsed = textLeft - (xDeg - wDeg * 0.5f)
        val rightUsed = (xDeg + wDeg * 0.5f) - rightEdge
        val titleMaxW = (wDeg - leftUsed - rightUsed - (if (hasTrail) trailingSlotW + 0.8f else 0.4f)).coerceAtLeast(6.0f)
        emitLabel(
            ctx, title, xDeg, cy, ctx.tokens.deg.textBody, false,
            titleMaxW, fgR, fgG, fgB, disMul,
            alignLeft = true, leftEdgeDeg = textLeft, pressScale = sc,
        )
        if (hasTrail) {
            emitLabel(
                ctx, trailingText, rightEdge, cy, ctx.tokens.deg.textSmall, true,
                trailingSlotW, fgR, fgG, fgB, (if (darkFg) 0.8f else c.text2) * disMul,
                pressScale = sc, alignRight = true, rightEdgeDeg = rightEdge,
            )
        }
        if (trailingChevron) {
            emitLucideIcon(ctx, "chevron-right", xDeg + wDeg * 0.5f - pad - 1.3f, cy, 2.5f, fgR, fgG, fgB, 0.75f * disMul, pressScale = sc)
        }
    }
}

/**
 * 3x2 catalog glass card (~19.6° x 11.4°) with layered stereo hover depth:
 * KIND_GLASS base (+0.045m), KIND_THUMB/KIND_ICON (+0.070m / +0.045m), and KIND_TEXT (+0.045m).
 */
class MediaCardWidget(
    id: String,
    var title: String,
    var sublabel: String = "",
    var thumbKey: String? = null,
    var fallbackIconName: String = "film",
    var selected: Boolean = false,
    private val onClick: () -> Unit,
) : Widget(id) {
    override fun onPress() {
        if (enabled) onClick()
    }

    override fun emit(
        ctx: UiBuildContext,
        hoveredId: String?,
        pressedId: String?,
        focusedId: String?,
        spinnerAngleRad: Float,
    ) {
        val ws = syncState(ctx, hoveredId, pressedId, focusedId, selected)
        val sc = 1f - 0.03f * ws.press.x
        val disMul = if (enabled) 1f else 0.40f
        val cy = yDeg + ctx.staggerOffsetYDeg
        val c = ctx.tokens.color

        // 1. Glass card base (s0=hover -> +0.045m stereo lift)
        ctx.batch.addQuad(
            cxDeg = xDeg,
            cyDeg = cy,
            halfWDeg = wDeg * 0.5f,
            halfHDeg = hDeg * 0.5f,
            radiusDeg = 2.0f,
            kind = Batch.KIND_GLASS,
            r = c.controlTint[0], g = c.controlTint[1], b = c.controlTint[2],
            a = c.controlTint[3] * disMul * ctx.parentOpacity,
            s0 = ws.hover.x, s1 = ws.press.x, s2 = ws.selected.x, s3 = ws.focus.x,
            pressScale = sc,
        )

        val darkFg = ws.selected.x > 0.5f
        val fgR = if (darkFg) 0.07f else 1f
        val fgG = if (darkFg) 0.08f else 1f
        val fgB = if (darkFg) 0.10f else 1f

        // 2. Thumbnail or fallback Lucide icon
        val thumbCy = cy + hDeg * 0.16f * sc
        val thumbMaxW = (wDeg - 2.4f) * sc
        val thumbMaxH = (hDeg * 0.51f) * sc
        val hasThumb = emitThumbnail(
            ctx = ctx,
            thumbKey = thumbKey,
            cxDeg = xDeg,
            cyDeg = thumbCy,
            maxWDeg = thumbMaxW,
            maxHDeg = thumbMaxH,
            radiusDeg = 1.1f,
            hover = ws.hover.x,
            pressScale = sc,
            alpha = disMul,
        )
        if (!hasThumb) {
            ctx.batch.addQuad(
                cxDeg = xDeg,
                cyDeg = thumbCy,
                halfWDeg = thumbMaxW * 0.44f,
                halfHDeg = thumbMaxH * 0.48f,
                radiusDeg = 1.0f,
                kind = Batch.KIND_FLAT,
                r = 0.08f, g = 0.11f, b = 0.16f,
                a = 0.52f * disMul * ctx.parentOpacity,
                s0 = ws.hover.x,
                pressScale = sc,
                subdivide = false,
            )
            emitLucideIcon(
                ctx = ctx,
                iconName = fallbackIconName,
                cxDeg = xDeg,
                cyDeg = thumbCy,
                sizeDeg = minOf(wDeg, hDeg) * 0.33f,
                r = fgR, g = fgG, b = fgB, a = 0.88f * disMul,
                pressScale = sc,
                hover = ws.hover.x,
            )
        }

        // 3. Title + optional media format badge
        if (sublabel.isNotEmpty()) {
            emitLabel(
                ctx = ctx,
                text = title,
                cxDeg = xDeg,
                cyDeg = cy - hDeg * 0.21f * sc,
                sizeDeg = ctx.tokens.deg.textSmall,
                bold = true,
                maxWidthDeg = wDeg - 2.0f,
                r = fgR, g = fgG, b = fgB, a = disMul,
                pressScale = sc,
                maxChars = 20,
                hover = ws.hover.x,
            )
            emitLabel(
                ctx = ctx,
                text = sublabel,
                cxDeg = xDeg,
                cyDeg = cy - hDeg * 0.38f * sc,
                sizeDeg = 1.32f,
                bold = true,
                maxWidthDeg = wDeg - 2.4f,
                r = if (darkFg) 0.12f else c.accent[0],
                g = if (darkFg) 0.28f else c.accent[1],
                b = if (darkFg) 0.38f else c.accent[2],
                a = 0.95f * disMul,
                pressScale = sc,
                maxChars = 16,
                hover = ws.hover.x,
            )
        } else {
            emitLabel(
                ctx = ctx,
                text = title,
                cxDeg = xDeg,
                cyDeg = cy - hDeg * 0.28f * sc,
                sizeDeg = ctx.tokens.deg.textSmall,
                bold = true,
                maxWidthDeg = wDeg - 2.0f,
                r = fgR, g = fgG, b = fgB, a = disMul,
                pressScale = sc,
                maxChars = 20,
                hover = ws.hover.x,
            )
        }
    }
}
