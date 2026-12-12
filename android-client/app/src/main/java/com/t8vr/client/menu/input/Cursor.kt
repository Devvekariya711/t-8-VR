package com.t8vr.client.menu.input

import com.t8vr.client.DwellMachine
import com.t8vr.client.OneEuro
import com.t8vr.client.menu.motion.Spring
import kotlin.math.abs
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min

/**
 * Spatial target hit-box in panel-local degrees.
 */
data class HitTarget(
    val id: String,
    val centerXDeg: Float,
    val centerYDeg: Float,
    val halfWDeg: Float,
    val halfHDeg: Float,
    val allowDwell: Boolean = true,
    val magnetPadDeg: Float = 1.0f,
    val pullFraction: Float = 0.35f,
    val destructive: Boolean = false,
) {
    fun contains(px: Float, py: Float, slopDeg: Float = 0f): Boolean =
        abs(px - centerXDeg) <= (halfWDeg + slopDeg) &&
            abs(py - centerYDeg) <= (halfHDeg + slopDeg)
}

data class CursorFrame(
    val rawXDeg: Float,
    val rawYDeg: Float,
    val drawnXDeg: Float,
    val drawnYDeg: Float,
    val hoveredId: String?,
    val magnetId: String?,
    val dwellProgress: Float,
    val dwellFiredId: String?,
    val radiusDeg: Float,
    val alpha: Float,
)

/**
 * Pure-Kotlin cursor pipeline implementing OneEuro jitter smoothing,
 * +1.0 deg / 35% magnetic pull, 0.3 deg / 150 ms hover hysteresis,
 * 3 s idle dim to 40%, and the 650 ms DwellMachine.
 */
class CursorController {
    private val filterX = OneEuro(minCutoff = 1.5f, beta = 0.02f)
    private val filterY = OneEuro(minCutoff = 1.5f, beta = 0.02f)
    val dwell = DwellMachine()

    private val pullX = Spring(0.12f, 1.0f, 0f)
    private val pullY = Spring(0.12f, 1.0f, 0f)
    private val radiusSpring = Spring(0.15f, 1.0f, 0.5f)
    private val alphaSpring = Spring(0.28f, 1.0f, 1.0f)

    private var prevRawX = 0f
    private var prevRawY = 0f
    private var hasPrevRaw = false
    private var lastMotionSec = 0f
    private var elapsedSec = 0f

    var hoveredId: String? = null
        private set
    private var exitPendingId: String? = null
    private var exitElapsedSec = 0f

    var drawnXDeg: Float = 0f
        private set
    var drawnYDeg: Float = 0f
        private set

    fun reset() {
        filterX.reset()
        filterY.reset()
        dwell.reset()
        hasPrevRaw = false
        hoveredId = null
        exitPendingId = null
        exitElapsedSec = 0f
        lastMotionSec = elapsedSec
        pullX.snap(0f)
        pullY.snap(0f)
        radiusSpring.snap(0.5f)
        alphaSpring.snap(1.0f)
    }

    fun markActive() {
        lastMotionSec = elapsedSec
        alphaSpring.target = 1.0f
    }

    fun pressHovered(): String? {
        val hid = hoveredId ?: return null
        dwell.press(hid)
        markActive()
        return hid
    }

    fun step(
        rawXDeg: Float,
        rawYDeg: Float,
        targets: List<HitTarget>,
        dtRaw: Float,
        dwellEnabled: Boolean,
        reduceMotion: Boolean = false,
        cursorIdleDeg: Float = 0.5f,
        cursorHoverDeg: Float = 0.9f,
    ): CursorFrame {
        val dt = dtRaw.coerceIn(0.001f, 0.05f)
        elapsedSec += dt

        val speedDegPerSec = if (hasPrevRaw) {
            hypot(rawXDeg - prevRawX, rawYDeg - prevRawY) / dt
        } else {
            0f
        }
        prevRawX = rawXDeg
        prevRawY = rawYDeg
        hasPrevRaw = true

        if (speedDegPerSec > 0.6f) {
            lastMotionSec = elapsedSec
        }
        val targetAlpha = if ((elapsedSec - lastMotionSec) >= 3.0f && hoveredId == null) 0.40f else 1.0f
        alphaSpring.target = targetAlpha

        val smoothX = filterX.filter(rawXDeg, dt)
        val smoothY = filterY.filter(rawYDeg, dt)

        // Direct hit test from top-most target
        val directHit = targets.asReversed().firstOrNull { it.contains(rawXDeg, rawYDeg, 0f) }

        var newHover: HitTarget? = directHit
        if (newHover == null && hoveredId != null) {
            val prevTarget = targets.firstOrNull { it.id == hoveredId }
            if (prevTarget != null) {
                val insideSlop = prevTarget.contains(rawXDeg, rawYDeg, slopDeg = 0.3f)
                if (insideSlop) {
                    newHover = prevTarget
                    exitElapsedSec = 0f
                } else {
                    if (exitPendingId != prevTarget.id) {
                        exitPendingId = prevTarget.id
                        exitElapsedSec = 0f
                    }
                    exitElapsedSec += dt
                    if (exitElapsedSec < 0.15f) {
                        newHover = prevTarget
                    }
                }
            }
        } else {
            exitPendingId = null
            exitElapsedSec = 0f
        }

        hoveredId = newHover?.id

        // Magnet pull: +1.0 deg margin, up to 35% offset toward target center (drawn dot only!)
        val magnetTarget = newHover ?: targets.asReversed().firstOrNull {
            it.contains(smoothX, smoothY, slopDeg = it.magnetPadDeg)
        }
        pullX.target = if (magnetTarget != null) {
            (magnetTarget.centerXDeg - smoothX) * magnetTarget.pullFraction
        } else 0f
        pullY.target = if (magnetTarget != null) {
            (magnetTarget.centerYDeg - smoothY) * magnetTarget.pullFraction
        } else 0f
        radiusSpring.target = if (newHover != null) cursorHoverDeg else cursorIdleDeg

        pullX.step(dt, reduceMotion)
        pullY.step(dt, reduceMotion)
        radiusSpring.step(dt, reduceMotion)
        alphaSpring.step(dt, reduceMotion)

        drawnXDeg = smoothX + pullX.x
        drawnYDeg = smoothY + pullY.x

        val canDwell = dwellEnabled && newHover != null && newHover.allowDwell && !newHover.destructive
        val fired = dwell.step(
            id = if (canDwell) newHover?.id else null,
            speed = speedDegPerSec,
            dt = dt,
            enabled = dwellEnabled,
        )

        return CursorFrame(
            rawXDeg = rawXDeg,
            rawYDeg = rawYDeg,
            drawnXDeg = drawnXDeg,
            drawnYDeg = drawnYDeg,
            hoveredId = hoveredId,
            magnetId = magnetTarget?.id,
            dwellProgress = dwell.progress,
            dwellFiredId = if (fired) newHover?.id else null,
            radiusDeg = radiusSpring.x,
            alpha = alphaSpring.x,
        )
    }
}
