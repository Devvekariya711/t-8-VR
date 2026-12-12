package com.t8vr.client.menu.render

import com.t8vr.client.QuatMath
import com.t8vr.client.wrapDegrees
import kotlin.math.asin
import kotlin.math.atan2

/**
 * Maps head quaternion poses onto spherical angular coordinates (yawDeg, pitchDeg)
 * around a panel anchor, clamped to +/- 80 deg pitch to remain stable near poles.
 */
class PanelSpace {
    val relRotColMajor = FloatArray(9)
    private var anchorW = 1f
    private var anchorX = 0f
    private var anchorY = 0f
    private var anchorZ = 0f

    fun setAnchor(w: Float, x: Float, y: Float, z: Float) {
        anchorW = w
        anchorX = x
        anchorY = y
        anchorZ = z
    }

    fun anchorArray(): FloatArray = floatArrayOf(anchorW, anchorX, anchorY, anchorZ)

    /**
     * Computes `relRot = R_anchor^T * R_now` and returns head gaze angles (yawDeg, pitchDeg)
     * in anchor-local degrees. Pitch is clamped to +/- 80 deg.
     */
    fun toPanelAnglesDeg(nowW: Float, nowX: Float, nowY: Float, nowZ: Float, pitchOffsetDeg: Float = 0f): Pair<Float, Float> {
        QuatMath.computeAtwDeltaMat3(anchorW, anchorX, anchorY, anchorZ, nowW, nowX, nowY, nowZ, relRotColMajor)
        val kx = -relRotColMajor[6]
        val ky = -relRotColMajor[7]
        val kz = -relRotColMajor[8]
        val yawDeg = wrapDegrees(Math.toDegrees(atan2(kx.toDouble(), (-kz).toDouble())).toFloat())
        val pitchDeg = Math.toDegrees(asin(ky.coerceIn(-0.98480775f, 0.98480775f).toDouble())).toFloat() - pitchOffsetDeg
        return yawDeg to pitchDeg
    }
}
