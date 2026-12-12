package com.t8vr.client.menu.ui

import com.t8vr.client.menu.motion.Spring
import com.t8vr.client.menu.motion.SpringSet
import com.t8vr.client.menu.render.Batch
import com.t8vr.client.menu.state.PendingDialog
import com.t8vr.client.menu.state.ToastSeverity
import com.t8vr.client.menu.text.BitmapTextAtlas
import com.t8vr.client.menu.text.IconAtlas
import com.t8vr.client.menu.tokens.UiTokens
import kotlin.math.abs

/** 28° × 16° Confirm Dialog modal: dims parent behind to 40%, focuses Cancel first, disables dwell on Confirm. */
class DialogOverlay(
    private val pending: PendingDialog,
    private val onConfirm: () -> Unit,
    private val onCancel: () -> Unit,
) {
    val widthDeg = 38.0f
    val heightDeg = 22.0f

    val cancelButton = ButtonWidget(
        id = "dlg:cancel",
        label = pending.cancelLabel,
        iconName = "x",
        variant = ButtonVariant.SECONDARY,
        onClick = onCancel,
    ).apply {
        xDeg = -7.6f
        yDeg = -10.8f
        wDeg = 13.0f
        hDeg = 5.0f
    }

    val confirmButton = ButtonWidget(
        id = "dlg:confirm",
        label = pending.confirmLabel,
        iconName = if (pending.destructive) "triangle-alert" else "check",
        variant = if (pending.destructive) ButtonVariant.DESTRUCTIVE else ButtonVariant.PRIMARY,
        onClick = onConfirm,
    ).apply {
        xDeg = 7.6f
        yDeg = -10.8f
        wDeg = 13.0f
        hDeg = 5.0f
        allowDwell = false
        destructive = pending.destructive
    }

    fun widgets(): List<Widget> = listOf(cancelButton, confirmButton)

    fun emit(
        ctx: UiBuildContext,
        centerPitchDeg: Float,
        scale: Float,
        hoveredId: String?,
        pressedId: String?,
        focusedId: String?,
        spinnerRad: Float,
    ) {
        emitGlassPanelBackground(
            ctx,
            cxDeg = 0f,
            cyDeg = centerPitchDeg,
            wDeg = widthDeg * scale,
            hDeg = heightDeg * scale,
            radiusDeg = ctx.tokens.deg.panelRadius,
            solidGlass = true,
        )
        emitLabel(
            ctx, pending.title, 0f, centerPitchDeg + 5.8f * scale,
            ctx.tokens.deg.textTitle, true, widthDeg - 5f, 1f, 1f, 1f, 1f,
        )
        emitLabel(
            ctx, pending.body, 0f, centerPitchDeg + 0.8f * scale,
            ctx.tokens.deg.textBody, false, widthDeg - 5f, 1f, 1f, 1f, ctx.tokens.color.text2, maxChars = 48,
        )
        cancelButton.yDeg = centerPitchDeg - 5.6f * scale
        confirmButton.yDeg = centerPitchDeg - 5.6f * scale
        cancelButton.emit(ctx, hoveredId, pressedId, focusedId, spinnerRad)
        confirmButton.emit(ctx, hoveredId, pressedId, focusedId, spinnerRad)
    }
}

/** Queued peripheral head-locked Toast (up to 30° × 5°, 10° below horizon, slides 2° & fades). */
class ToastManager(private val tokens: UiTokens) {
    data class Entry(
        val text: String,
        val icon: String,
        val severity: ToastSeverity,
        val key: String = text,
    )

    private val queue = ArrayDeque<Entry>()
    var active: Entry? = null
        private set
    private var elapsedSec = 0f
    private val progressSpring = Spring(tokens.motion.toast, 0f)

    val isVisible: Boolean
        get() = active != null || progressSpring.x > 0.01f

    fun show(text: String, icon: String = "check", severity: ToastSeverity = ToastSeverity.INFO, key: String = text) {
        val current = active
        if (current != null && current.key == key) {
            // Refresh duration in-place cleanly without spamming queue
            elapsedSec = 0f
            progressSpring.target = 1f
            active = current.copy(text = text, icon = icon, severity = severity)
            return
        }
        val e = Entry(text, icon, severity, key)
        if (active == null) {
            active = e
            elapsedSec = 0f
            progressSpring.target = 1f
        } else if (severity == ToastSeverity.CRITICAL && active?.severity != ToastSeverity.CRITICAL) {
            queue.addFirst(active!!)
            active = e
            elapsedSec = 0f
            progressSpring.target = 1f
        } else if (queue.size < 6 && queue.none { it.key == key }) {
            queue.addLast(e)
        }
    }

    fun dismissCritical() {
        if (active?.severity == ToastSeverity.CRITICAL) {
            progressSpring.target = 0f
        }
    }

    fun clearKey(key: String) {
        if (active?.key == key) {
            progressSpring.target = 0f
        }
        queue.removeAll { it.key == key }
    }

    fun step(dt: Float, reduceMotion: Boolean): Boolean {
        val cur = active
        if (cur != null) {
            elapsedSec += dt
            if (cur.severity != ToastSeverity.CRITICAL && elapsedSec >= cur.severity.durationSec) {
                progressSpring.target = 0f
            }
        }
        val rested = progressSpring.step(dt, reduceMotion)
        if (rested && progressSpring.target <= 0.01f && cur != null) {
            active = queue.removeFirstOrNull()
            elapsedSec = 0f
            if (active != null) {
                progressSpring.target = 1f
                return true
            }
        }
        return isVisible
    }

    fun emit(
        batch: Batch,
        textAtlas: BitmapTextAtlas,
        iconAtlas: IconAtlas,
        springs: SpringSet,
        springCache: HashMap<String, WidgetSprings>,
        menuOpen: Boolean = false,
    ) {
        val entry = active ?: return
        val p = progressSpring.x.coerceIn(0f, 1f)
        if (p <= 0.01f) return
        val wDeg = (10.5f + entry.text.length.coerceIn(6, 48) * 1.05f).coerceIn(24f, 52f)
        val hDeg = 6.2f
        val baseY = if (menuOpen) 21.5f else -13.0f
        val cyDeg = if (menuOpen) baseY + (1f - p) * 2.5f else baseY - (1f - p) * 2.5f
        val ctx = UiBuildContext(tokens, batch, textAtlas, iconAtlas, springs, springCache, parentOpacity = p)

        // Shadow + 78% opacity glass pill
        emitGlassPanelBackground(
            ctx = ctx,
            cxDeg = 0f,
            cyDeg = cyDeg,
            wDeg = wDeg,
            hDeg = hDeg,
            radiusDeg = hDeg * 0.5f,
            solidGlass = false,
            fillTint = tokens.color.glassToast,
            alphaScale = 1f,
        )

        val icColor = when (entry.severity) {
            ToastSeverity.CRITICAL -> tokens.color.err
            ToastSeverity.WARN -> tokens.color.warn
            ToastSeverity.INFO -> tokens.color.ok
        }
        emitLucideIcon(
            ctx, entry.icon,
            cxDeg = -wDeg * 0.5f + 2.9f,
            cyDeg = cyDeg,
            sizeDeg = 3.1f,
            r = icColor[0], g = icColor[1], b = icColor[2], a = 1f,
        )
        emitLabel(
            ctx, entry.text, 0f, cyDeg, tokens.deg.textBody, true,
            wDeg - 7.0f, 1f, 1f, 1f, 1f,
            alignLeft = true, leftEdgeDeg = -wDeg * 0.5f + 5.4f, maxChars = 48,
        )
    }
}
