package com.t8vr.client.menu.motion

import com.t8vr.client.menu.tokens.SpringSpec
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.min

/**
 * Interruptible mass-1 spring parameterized by (response, zeta) matching SwiftUI / visionOS motion.
 * Substeps at <= 1/240 s so 60 Hz and 120 Hz modes feel identical.
 */
class Spring(
    var response: Float = 0.30f,
    var zeta: Float = 1.0f,
    initial: Float = 0f,
) {
    constructor(spec: SpringSpec, initial: Float = 0f) : this(spec.response, spec.zeta, initial)

    var x: Float = initial
    var v: Float = 0f
    var target: Float = initial

    val resting: Boolean
        get() = abs(x - target) < 1e-3f && abs(v) < 1e-2f

    fun configure(spec: SpringSpec) {
        response = spec.response
        zeta = spec.zeta
    }

    fun snap(value: Float) {
        x = value
        target = value
        v = 0f
    }

    fun step(dt: Float, reduceMotion: Boolean = false): Boolean {
        val effResp = if (reduceMotion) 0.05f else response.coerceAtLeast(0.03f)
        val effZeta = if (reduceMotion) 1.0f else zeta.coerceIn(0.4f, 1.5f)
        val w = (2.0 * PI / effResp).toFloat()
        val k = w * w
        val c = 2f * effZeta * w
        var t = dt.coerceIn(0f, 1f / 20f)
        while (t > 0f) {
            val h = min(t, 1f / 240f)
            val a = k * (target - x) - c * v
            v += a * h
            x += v * h
            t -= h
        }
        if (resting) {
            x = target
            v = 0f
            return true
        }
        return false
    }
}
