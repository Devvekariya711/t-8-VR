package com.t8vr.client.menu.input

import com.t8vr.client.FocusPoint
import com.t8vr.client.focusNext
import kotlin.math.hypot

/**
 * Gamepad D-pad focus controller matching Section 9:
 * - Searches 90 deg cone in direction (dx, dy) without wrap-around
 * - Hides head cursor dot while gamepad owns focus until head moves > 2 deg
 */
class FocusNav {
    var gamepadMode: Boolean = false
        private set
    var focusedId: String? = null
        private set
    private var anchorHeadX = 0f
    private var anchorHeadY = 0f

    fun reset(defaultFocusId: String? = null) {
        focusedId = defaultFocusId
        gamepadMode = false
    }

    /** Switches screens while optionally preserving active gamepad ownership (avoids re-arming hidden gaze dwell). */
    fun enterScreen(defaultFocusId: String?, keepGamepad: Boolean) {
        focusedId = defaultFocusId
        gamepadMode = keepGamepad
    }

    fun focusDefault(
        points: List<FocusPoint>,
        preferredId: String? = null,
        replaceIds: Set<String> = emptySet(),
    ) {
        val cur = focusedId
        val keepExisting = cur != null &&
            points.any { it.id == cur } &&
            !(cur in replaceIds && preferredId != null && preferredId !in replaceIds && points.any { it.id == preferredId })
        focusedId = when {
            keepExisting -> cur
            preferredId != null && points.any { it.id == preferredId } -> preferredId
            else -> points.firstOrNull()?.id
        }
    }

    fun move(points: List<FocusPoint>, dx: Int, dy: Int, headXDeg: Float, headYDeg: Float): String? {
        if (points.isEmpty()) return null
        val cur = focusedId
        val next = focusNext(points, cur, dx, dy)
        focusedId = next ?: cur ?: points.first().id
        gamepadMode = true
        anchorHeadX = headXDeg
        anchorHeadY = headYDeg
        return focusedId
    }

    fun reanchorHead(headXDeg: Float, headYDeg: Float) {
        if (!gamepadMode) return
        anchorHeadX = headXDeg
        anchorHeadY = headYDeg
    }

    fun onHeadSample(headXDeg: Float, headYDeg: Float) {
        if (!gamepadMode) return
        if (hypot(headXDeg - anchorHeadX, headYDeg - anchorHeadY) > 2.0f) {
            gamepadMode = false
        }
    }

    fun activeTargetId(headHoveredId: String?): String? =
        if (gamepadMode) focusedId else headHoveredId
}
