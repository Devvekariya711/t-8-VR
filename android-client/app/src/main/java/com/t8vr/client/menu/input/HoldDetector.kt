package com.t8vr.client.menu.input

/**
 * Pure timing detector for JioDive physical button:
 * - < 0.5 s release => TAP
 * - @ 0.5 s held    => RECENTER (once)
 * - 0.5..1.4 s held => linear holdRingProgress [0..1]
 * - @ 1.4 s held    => TOGGLE_MENU (once)
 */
class HoldDetector {
    enum class Event { NONE, TAP, RECENTER, TOGGLE_MENU }

    private var down = false
    private var downMs = 0L
    private var recenterFired = false
    private var menuFired = false

    var holdRingProgress: Float = 0f
        private set

    fun onDown(nowMs: Long) {
        down = true
        downMs = nowMs
        recenterFired = false
        menuFired = false
        holdRingProgress = 0f
    }

    fun step(nowMs: Long): Event {
        if (!down) {
            holdRingProgress = 0f
            return Event.NONE
        }
        val elapsed = (nowMs - downMs).coerceAtLeast(0L)
        if (!recenterFired && elapsed >= 500L) {
            recenterFired = true
            return Event.RECENTER
        }
        if (elapsed >= 500L && !menuFired) {
            holdRingProgress = ((elapsed - 500L).toFloat() / 900f).coerceIn(0f, 1f)
            if (elapsed >= 1400L) {
                menuFired = true
                holdRingProgress = 0f
                return Event.TOGGLE_MENU
            }
        }
        return Event.NONE
    }

    fun onUp(nowMs: Long): Event {
        if (!down) return Event.NONE
        val elapsed = (nowMs - downMs).coerceAtLeast(0L)
        val shouldTap = !recenterFired && !menuFired && elapsed < 500L
        down = false
        holdRingProgress = 0f
        return if (shouldTap) Event.TAP else Event.NONE
    }

    fun cancel() {
        down = false
        recenterFired = false
        menuFired = false
        holdRingProgress = 0f
    }

    val isPressed: Boolean get() = down
}
