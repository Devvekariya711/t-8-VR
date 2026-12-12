package com.t8vr.client.menu.motion

import com.t8vr.client.menu.tokens.SpringSpec

/** Tracks active springs and reports `anyMoving` so idle frames do zero work. */
class SpringSet {
    private val active = ArrayList<Spring>(64)

    val anyMoving: Boolean
        get() = active.isNotEmpty()

    fun retarget(spring: Spring, to: Float, spec: SpringSpec? = null) {
        if (spec != null) {
            spring.configure(spec)
        }
        spring.target = to
        if (!active.contains(spring)) {
            active.add(spring)
        }
    }

    fun snap(spring: Spring, to: Float) {
        spring.snap(to)
        active.remove(spring)
    }

    fun clear() {
        active.clear()
    }

    /** Steps all moving springs, clamping stalls to <= 1/30 s; returns true while anything still moves. */
    fun update(dtRaw: Float, reduceMotion: Boolean = false): Boolean {
        if (active.isEmpty()) return false
        val dt = dtRaw.coerceIn(0f, 1f / 30f)
        active.removeAll { s -> s.step(dt, reduceMotion) }
        return active.isNotEmpty()
    }
}
