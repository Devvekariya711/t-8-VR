package com.t8vr.client.menu.ui

import com.t8vr.client.FocusPoint
import com.t8vr.client.menu.input.HitTarget
import com.t8vr.client.menu.motion.Spring
import com.t8vr.client.menu.motion.SpringSet
import com.t8vr.client.menu.render.Batch
import com.t8vr.client.menu.text.BitmapTextAtlas
import com.t8vr.client.menu.text.IconAtlas
import com.t8vr.client.menu.text.ThumbAtlas
import com.t8vr.client.menu.tokens.UiTokens
import kotlin.math.abs
import kotlin.math.max

/** Context shared when building angular UI widgets into the batched vertex stream. */
class UiBuildContext(
    val tokens: UiTokens,
    val batch: Batch,
    val textAtlas: BitmapTextAtlas,
    val iconAtlas: IconAtlas,
    val springs: SpringSet,
    val springCache: HashMap<String, WidgetSprings>,
    val parentOpacity: Float = 1.0f,
    val staggerOffsetYDeg: Float = 0f,
    val thumbAtlas: ThumbAtlas? = null,
) {
    fun getSprings(id: String): WidgetSprings =
        springCache.getOrPut(id) {
            WidgetSprings(
                hover = Spring(tokens.motion.hover, 0f),
                press = Spring(tokens.motion.press, 0f),
                selected = Spring(tokens.motion.selected, 0f),
                focus = Spring(tokens.motion.hover, 0f),
                aux = Spring(tokens.motion.toggle, 0f),
            )
        }
}

class WidgetSprings(
    val hover: Spring,
    val press: Spring,
    val selected: Spring,
    val focus: Spring,
    val aux: Spring,
)

abstract class Widget(val id: String) {
    var xDeg: Float = 0f
    var yDeg: Float = 0f
    var wDeg: Float = 0f
    var hDeg: Float = 0f
    var hitW: Float = 0f
    var hitH: Float = 0f
    var enabled: Boolean = true
    var focusable: Boolean = true
    var allowDwell: Boolean = true
    var destructive: Boolean = false

    fun syncState(
        ctx: UiBuildContext,
        hoveredId: String?,
        pressedId: String?,
        focusedId: String?,
        isSelected: Boolean,
        auxTarget: Float = if (isSelected) 1f else 0f,
    ): WidgetSprings {
        val ws = ctx.getSprings(id)
        val wantHover = if (enabled && hoveredId == id) 1f else 0f
        val wantPress = if (enabled && pressedId == id) 1f else 0f
        val wantSel = if (isSelected) 1f else 0f
        val wantFocus = if (enabled && focusedId == id) 1f else 0f
        if (abs(ws.hover.target - wantHover) > 1e-3f) ctx.springs.retarget(ws.hover, wantHover, ctx.tokens.motion.hover)
        if (abs(ws.press.target - wantPress) > 1e-3f) ctx.springs.retarget(ws.press, wantPress, ctx.tokens.motion.press)
        if (abs(ws.selected.target - wantSel) > 1e-3f) ctx.springs.retarget(ws.selected, wantSel, ctx.tokens.motion.selected)
        if (abs(ws.focus.target - wantFocus) > 1e-3f) ctx.springs.retarget(ws.focus, wantFocus, ctx.tokens.motion.hover)
        if (abs(ws.aux.target - auxTarget) > 1e-3f) ctx.springs.retarget(ws.aux, auxTarget, ctx.tokens.motion.toggle)
        return ws
    }

    open fun collectHitTargets(out: MutableList<HitTarget>, hitMin: Float) {
        if (!enabled) return
        val hw = max(wDeg, hitMin) * 0.5f
        val hh = max(hDeg, hitMin) * 0.5f
        out.add(
            HitTarget(
                id = id,
                centerXDeg = xDeg,
                centerYDeg = yDeg,
                halfWDeg = hw,
                halfHDeg = hh,
                allowDwell = allowDwell,
                destructive = destructive,
            ),
        )
    }

    open fun collectFocusPoints(out: MutableList<FocusPoint>) {
        if (enabled && focusable) {
            out.add(FocusPoint(id, xDeg, yDeg, halfW = (wDeg * 0.45f).coerceAtLeast(0f), halfH = (hDeg * 0.45f).coerceAtLeast(0f)))
        }
    }

    open fun onPress(): Unit = Unit
    open fun onHoldStep(stepCount: Int): Unit = Unit
    open fun onDrag(cursorXDeg: Float): Unit = Unit

    abstract fun emit(
        ctx: UiBuildContext,
        hoveredId: String?,
        pressedId: String?,
        focusedId: String?,
        spinnerAngleRad: Float,
    )
}
