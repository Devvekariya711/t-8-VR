package com.t8vr.client

data class GovernorDecision(
    val stage: Int,
    val softDim: Float,
    val force60Hz: Boolean,
    val renderScale: Float,
    val minPanelBrightness: Float,
    val stageChanged: Boolean,
    val breakMinutesDue: Int,
) {
    val label: String
        get() = when (stage) {
            ThermalGovernor.STAGE_SOFT_DIM -> "DIM"
            ThermalGovernor.STAGE_REFRESH_60 -> "60HZ"
            ThermalGovernor.STAGE_SCALE_DOWN -> "SCALE"
            else -> "COOL"
        }
}

/**
 * Physically ordered thermal governor for Galaxy A35 VR streaming.
 *
 * Step order matches measured power levers:
 * 1) Shader software dim (u_soft_dim=0.72, panel >= 35% to avoid low-brightness PWM flicker)
 * 2) Display refresh 120 Hz -> 60 Hz (453-650 MHz -> 221 MHz Mali GPU drop)
 * 3) Render resolution scale step-down (0.80x GPU fragment budget + PC hint)
 */
class ThermalGovernor(
    private val upDwellMs: Long = 10_000L,
    private val downDwellMs: Long = 45_000L,
    private val breakIntervalMs: Long = 20L * 60_000L,
) {
    companion object {
        const val STAGE_COOL = 0
        const val STAGE_SOFT_DIM = 1
        const val STAGE_REFRESH_60 = 2
        const val STAGE_SCALE_DOWN = 3
    }

    var enabled = true
    var breakReminderEnabled = true
    var currentStage = STAGE_COOL
        private set

    private var upCandidateSinceMs = -1L
    private var downCandidateSinceMs = -1L
    private var activeConnectedMs = 0L
    private var lastTickMs = -1L
    private var nextBreakMilestone = 1

    fun reset() {
        currentStage = STAGE_COOL
        upCandidateSinceMs = -1L
        downCandidateSinceMs = -1L
        activeConnectedMs = 0L
        lastTickMs = -1L
        nextBreakMilestone = 1
    }

    fun evaluate(
        nowMs: Long,
        headroom: Float,
        thermalStatus: Int,
        batTempC: Float,
        connected: Boolean,
        forcedStage: Int = -1,
    ): GovernorDecision {
        if (lastTickMs >= 0L && connected) {
            val dt = (nowMs - lastTickMs).coerceIn(0L, 10_000L)
            activeConnectedMs += dt
        }
        lastTickMs = nowMs

        var breakMinDue = 0
        if (breakReminderEnabled && activeConnectedMs >= nextBreakMilestone * breakIntervalMs) {
            breakMinDue = nextBreakMilestone * 20
            nextBreakMilestone += 1
        }

        val prevStage = currentStage
        if (!enabled) {
            currentStage = STAGE_COOL
            upCandidateSinceMs = -1L
            downCandidateSinceMs = -1L
            return buildDecision(prevStage, breakMinDue)
        }

        if (forcedStage in STAGE_COOL..STAGE_SCALE_DOWN) {
            currentStage = forcedStage
            return buildDecision(prevStage, breakMinDue)
        }

        val validHr = headroom >= 0f && !headroom.isNaN()
        val desiredUp = when {
            thermalStatus >= 1 || (validHr && headroom >= 0.93f) || batTempC >= 36.6f -> STAGE_SCALE_DOWN
            (validHr && headroom >= 0.86f) || batTempC >= 35.6f -> STAGE_REFRESH_60
            (validHr && headroom >= 0.80f) || batTempC >= 34.8f -> STAGE_SOFT_DIM
            else -> STAGE_COOL
        }

        if (desiredUp > currentStage) {
            downCandidateSinceMs = -1L
            if (thermalStatus >= 1) {
                currentStage = desiredUp
                upCandidateSinceMs = -1L
            } else {
                if (upCandidateSinceMs < 0L) upCandidateSinceMs = nowMs
                if (nowMs - upCandidateSinceMs >= upDwellMs) {
                    currentStage = (currentStage + 1).coerceAtMost(desiredUp)
                    upCandidateSinceMs = -1L
                }
            }
        } else {
            upCandidateSinceMs = -1L
            val coolEnough = thermalStatus == 0 && when (currentStage) {
                STAGE_SCALE_DOWN -> (!validHr || headroom <= 0.84f) && batTempC <= 35.4f
                STAGE_REFRESH_60 -> (!validHr || headroom <= 0.78f) && batTempC <= 34.4f
                STAGE_SOFT_DIM -> (!validHr || headroom <= 0.72f) && batTempC <= 33.8f
                else -> false
            }
            if (coolEnough && currentStage > STAGE_COOL) {
                if (downCandidateSinceMs < 0L) downCandidateSinceMs = nowMs
                if (nowMs - downCandidateSinceMs >= downDwellMs) {
                    currentStage -= 1
                    downCandidateSinceMs = -1L
                }
            } else {
                downCandidateSinceMs = -1L
            }
        }

        return buildDecision(prevStage, breakMinDue)
    }

    private fun buildDecision(prevStage: Int, breakMinDue: Int): GovernorDecision = when (currentStage) {
        STAGE_SOFT_DIM -> GovernorDecision(
            stage = currentStage,
            softDim = 0.72f,
            force60Hz = false,
            renderScale = 1.0f,
            minPanelBrightness = 0.35f,
            stageChanged = currentStage != prevStage,
            breakMinutesDue = breakMinDue,
        )
        STAGE_REFRESH_60 -> GovernorDecision(
            stage = currentStage,
            softDim = 0.72f,
            force60Hz = true,
            renderScale = 1.0f,
            minPanelBrightness = 0.35f,
            stageChanged = currentStage != prevStage,
            breakMinutesDue = breakMinDue,
        )
        STAGE_SCALE_DOWN -> GovernorDecision(
            stage = currentStage,
            softDim = 0.72f,
            force60Hz = true,
            renderScale = 0.80f,
            minPanelBrightness = 0.35f,
            stageChanged = currentStage != prevStage,
            breakMinutesDue = breakMinDue,
        )
        else -> GovernorDecision(
            stage = currentStage,
            softDim = 1.0f,
            force60Hz = false,
            renderScale = 1.0f,
            minPanelBrightness = 0.15f,
            stageChanged = currentStage != prevStage,
            breakMinutesDue = breakMinDue,
        )
    }
}
