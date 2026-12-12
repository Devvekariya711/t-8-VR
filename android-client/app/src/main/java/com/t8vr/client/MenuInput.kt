package com.t8vr.client

import kotlin.math.*

/** Numeric-only input primitives: no Android dependencies, deterministic at any refresh rate. */
class OneEuro(private val minCutoff: Float = 1.5f, private val beta: Float = .02f) {
    private var initialized = false
    private var value = 0f
    private var previousRaw = 0f
    private var derivative = 0f
    private fun alpha(cutoff: Float, dt: Float) = 1f / (1f + 1f / (2f * PI.toFloat() * cutoff * dt))
    fun reset() { initialized = false }
    fun filter(raw: Float, dtRaw: Float): Float {
        val dt = dtRaw.coerceIn(.001f, .05f)
        if (!initialized) { initialized = true; value = raw; previousRaw = raw; return raw }
        derivative += alpha(1f, dt) * ((raw - previousRaw) / dt - derivative)
        previousRaw = raw
        value += alpha(minCutoff + beta * abs(derivative), dt) * (raw - value)
        return value
    }
}

class DwellMachine {
    var progress = 0f; private set
    private var target: String? = null
    private var armed = 0f
    private var fired: String? = null
    private var cooldown = 0f
    fun reset() { target = null; armed = 0f; progress = 0f; fired = null; cooldown = 0f }
    fun press(id: String) { fired = id; cooldown = .5f; progress = 0f }
    fun step(id: String?, speed: Float, dt: Float, enabled: Boolean): Boolean {
        cooldown = max(0f, cooldown - dt)
        if (id != fired) fired = null
        if (!enabled || id == null || id != target || speed > 25f) {
            progress = max(0f, progress - dt * 3f / .65f)
            armed = 0f
            target = id
            return false
        }
        if (fired == id || cooldown > 0f) return false
        if (speed < 12f) armed += dt else armed = 0f
        if (armed < .15f) return false
        progress = min(1f, progress + dt / .65f)
        if (progress >= 1f) { press(id); return true }
        return false
    }
}

data class FocusPoint(
    val id: String,
    val x: Float,
    val y: Float,
    val halfW: Float = 0f,
    val halfH: Float = 0f,
)

fun focusNext(points: List<FocusPoint>, current: String?, dx: Int, dy: Int): String? {
    val origin = points.firstOrNull { it.id == current } ?: return points.firstOrNull()?.id
    return points.filter { p ->
        val forward = (p.x - origin.x) * dx + (p.y - origin.y) * dy
        val centerSide = abs((p.x - origin.x) * dy - (p.y - origin.y) * dx)
        val boxPad = abs(dy) * (origin.halfW + p.halfW)
        val sideways = maxOf(0f, centerSide - boxPad)
        forward > 0.1f && sideways <= forward
    }.minByOrNull { p ->
        val forward = (p.x - origin.x) * dx + (p.y - origin.y) * dy
        val centerSide = abs((p.x - origin.x) * dy - (p.y - origin.y) * dx)
        val boxPad = abs(dy) * (origin.halfW + p.halfW)
        val sideways = maxOf(0f, centerSide - boxPad)
        forward * forward + 8f * sideways * sideways + 0.02f * centerSide * centerSide
    }?.id ?: current
}

fun wrapDegrees(angle: Float): Float = ((angle + 180f) % 360f + 360f) % 360f - 180f
