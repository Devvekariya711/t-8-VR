package com.t8vr.client

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.RectF
import android.graphics.Typeface
import kotlin.math.max

/**
 * World-locked stereoscopic QWERTY gaze/dwell keyboard overlay rendered into OpenGL texture.
 * Redraws only when hover/state/preview changes so idle CPU overhead stays ~0%.
 */
class VrKeyboardOverlay {

    companion object {
        const val WIDTH = 1024
        const val HEIGHT = 440

        const val PANEL_HALF_W = 0.62f
        const val PANEL_HALF_H = 0.27f
        const val PANEL_CENTER_Y = -0.06f

        const val DWELL_MS = 650L
        const val REPEAT_MS = 450L

        const val VK_BACK = 0x08
        const val VK_TAB = 0x09
        const val VK_RETURN = 0x0D
        const val VK_LEFT = 0x25
        const val VK_RIGHT = 0x27
    }

    sealed class KeyOutcome {
        data class Text(val text: String) : KeyOutcome()
        data class VirtualKey(val vkCode: Int, val previewLabel: String) : KeyOutcome()
        data class SearchSubmit(val query: String) : KeyOutcome()
        data object Dictate : KeyOutcome()
        data object OpenMenu : KeyOutcome()
        data object Close : KeyOutcome()
    }

    private data class KeyRect(
        val id: String,
        val rect: RectF,
        val bgColor: Int = 0xFF1A2838.toInt(),
        val accent: Boolean = false,
        val repeatable: Boolean = false,
    )

    private val keys = ArrayList<KeyRect>()
    private val keyLabels = HashMap<String, String>()
    private val lowerChars = HashMap<String, String>()
    private val shiftChars = HashMap<String, String>()

    @Volatile var visible = false
    @Volatile var dwellEnabled = true
    @Volatile var searchMode: Boolean = false
        private set
    private var shiftOn = false
    private var hoveredId: String? = null
    private var hoverStartMs = 0L
    private var lastTriggerId: String? = null
    private var lastTriggerFlashMs = 0L
    private var dwellFiredForHover = false
    private var previewBuf = StringBuilder()

    val bitmap: Bitmap = Bitmap.createBitmap(WIDTH, HEIGHT, Bitmap.Config.ARGB_8888)
    private val canvas = Canvas(bitmap)
    private val bgPaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val borderPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeWidth = 3f
    }
    private val textPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        textAlign = Paint.Align.CENTER
        typeface = Typeface.create(Typeface.SANS_SERIF, Typeface.BOLD)
    }
    private val previewPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        textAlign = Paint.Align.LEFT
        typeface = Typeface.MONOSPACE
        textSize = 23f
        color = 0xFFCCF2FF.toInt()
    }

    @Volatile var textureVersion = 1
        private set
    private var dirty = true

    init {
        buildLayout()
        redrawIfNeeded(0L)
    }

    private fun buildLayout() {
        keys.clear()
        val padX = 14f
        val gap = 7f
        val innerW = WIDTH - padX * 2f

        // Header row: [MIC] [DWELL] [PREVIEW STRIP] [MENU] [CLOSE]
        addKey("MIC", padX, 12f, 134f, 64f, "Win+H", bg = 0xFF174A5A.toInt(), accent = true)
        addKey("DWELL", 142f, 12f, 272f, 64f, "DWELL:ON", bg = 0xFF1D354A.toInt())
        addKey("MENU", WIDTH - padX - 246f, 12f, WIDTH - padX - 130f, 64f, "VR MENU", bg = 0xFF1D4E73.toInt(), accent = true)
        addKey("CLOSE", WIDTH - padX - 122f, 12f, WIDTH - padX, 64f, "X CLOSE", bg = 0xFF6B2228.toInt(), accent = true)

        fun addCharRow(
            y0: Float,
            y1: Float,
            items: List<Triple<String, String, Float>>, // (lower, shift, weight)
        ) {
            val totalW = items.sumOf { it.third.toDouble() }.toFloat()
            val avail = innerW - gap * (items.size - 1)
            var x = padX
            for ((idx, item) in items.withIndex()) {
                val (lo, hi, wt) = item
                val w = avail * (wt / totalW)
                val id = "R_${y0.toInt()}_$idx:$lo"
                val isSpecial = lo in setOf("BKSP", "ENTER", "SHIFT", "TAB", "SPACE", "LEFT", "RIGHT")
                val bg = when (lo) {
                    "ENTER" -> 0xFF145374.toInt()
                    "BKSP" -> 0xFF3A252E.toInt()
                    "SHIFT" -> 0xFF22364A.toInt()
                    else -> 0xFF1A2838.toInt()
                }
                val label = when (lo) {
                    "LEFT" -> "<-"
                    "RIGHT" -> "->"
                    "SPACE" -> "SPACE"
                    else -> lo
                }
                addKey(
                    id = id,
                    x0 = x,
                    y0 = y0,
                    x1 = x + w,
                    y1 = y1,
                    label = label,
                    lower = if (isSpecial) "" else lo,
                    shifted = if (isSpecial) "" else hi,
                    bg = bg,
                    repeatable = lo in setOf("BKSP", "LEFT", "RIGHT"),
                )
                x += w + gap
            }
        }

        // Row 1: Numbers + Backspace
        addCharRow(
            76f, 138f,
            listOf(
                Triple("1", "!", 1f), Triple("2", "@", 1f), Triple("3", "#", 1f),
                Triple("4", "$", 1f), Triple("5", "%", 1f), Triple("6", "^", 1f),
                Triple("7", "&", 1f), Triple("8", "*", 1f), Triple("9", "(", 1f),
                Triple("0", ")", 1f), Triple("BKSP", "BKSP", 1.75f),
            ),
        )
        // Row 2: QWERTY + /
        addCharRow(
            146f, 208f,
            listOf(
                Triple("q", "Q", 1f), Triple("w", "W", 1f), Triple("e", "E", 1f),
                Triple("r", "R", 1f), Triple("t", "T", 1f), Triple("y", "Y", 1f),
                Triple("u", "U", 1f), Triple("i", "I", 1f), Triple("o", "O", 1f),
                Triple("p", "P", 1f), Triple("/", "?", 1.1f),
            ),
        )
        // Row 3: ASDF + ' + Enter
        addCharRow(
            216f, 278f,
            listOf(
                Triple("a", "A", 1f), Triple("s", "S", 1f), Triple("d", "D", 1f),
                Triple("f", "F", 1f), Triple("g", "G", 1f), Triple("h", "H", 1f),
                Triple("j", "J", 1f), Triple("k", "K", 1f), Triple("l", "L", 1f),
                Triple("'", "\"", 0.9f), Triple("ENTER", "ENTER", 1.65f),
            ),
        )
        // Row 4: Shift + ZXCV + punctuation
        addCharRow(
            286f, 348f,
            listOf(
                Triple("SHIFT", "SHIFT", 1.45f), Triple("z", "Z", 1f), Triple("x", "X", 1f),
                Triple("c", "C", 1f), Triple("v", "V", 1f), Triple("b", "B", 1f),
                Triple("n", "N", 1f), Triple("m", "M", 1f), Triple(",", "<", 0.9f),
                Triple(".", ">", 0.9f), Triple("-", "_", 0.9f), Triple(":", ";", 0.9f),
            ),
        )
        // Row 5: Tab + @ + + + Space + .com + Arrows
        addCharRow(
            356f, 424f,
            listOf(
                Triple("TAB", "TAB", 1.2f), Triple("@", "=", 0.9f), Triple("_", "+", 0.9f),
                Triple("SPACE", "SPACE", 4.1f), Triple(".com", "https://", 1.35f),
                Triple("LEFT", "LEFT", 0.95f), Triple("RIGHT", "RIGHT", 0.95f),
            ),
        )
    }

    private fun addKey(
        id: String,
        x0: Float,
        y0: Float,
        x1: Float,
        y1: Float,
        label: String,
        lower: String = "",
        shifted: String = "",
        bg: Int = 0xFF1A2838.toInt(),
        accent: Boolean = false,
        repeatable: Boolean = false,
    ) {
        keys.add(KeyRect(id, RectF(x0, y0, x1, y1), bg, accent, repeatable))
        keyLabels[id] = label
        if (lower.isNotEmpty()) lowerChars[id] = lower
        if (shifted.isNotEmpty()) shiftChars[id] = shifted
    }

    fun resetHover(nowMs: Long) {
        hoveredId = null
        hoverStartMs = nowMs
        dwellFiredForHover = false
        lastTriggerId = null
        lastTriggerFlashMs = 0L
        dirty = true
    }

    fun clearPreview() {
        previewBuf.clear()
        dirty = true
    }

    fun setSearchMode(enabled: Boolean, initialQuery: String = "") {
        searchMode = enabled
        previewBuf.clear()
        if (enabled && initialQuery.isNotEmpty()) {
            previewBuf.append(initialQuery.take(120))
        }
        dirty = true
    }

    fun backspaceLocal() {
        if (previewBuf.isNotEmpty()) {
            previewBuf.deleteCharAt(previewBuf.length - 1)
            dirty = true
        }
    }

    fun currentPreviewText(): String = previewBuf.toString()

    /**
     * Update head aim `(aimU, aimV)` in `[0, 1]^2` relative to the keyboard quad.
     * Returns `(dwellProgress01, triggeredOutcomeOrNull)`.
     */
    fun updateAim(aimU: Float, aimV: Float, onPanel: Boolean, nowMs: Long): Pair<Float, KeyOutcome?> {
        var newHover: KeyRect? = null
        if (onPanel && aimU in 0f..1f && aimV in 0f..1f) {
            val px = aimU * WIDTH
            val py = aimV * HEIGHT
            newHover = keys.firstOrNull { it.rect.contains(px, py) }
        }

        val newId = newHover?.id
        if (newId != hoveredId) {
            hoveredId = newId
            hoverStartMs = nowMs
            dwellFiredForHover = false
            dirty = true
        }

        if (lastTriggerId != null && (nowMs - lastTriggerFlashMs) >= 180L) {
            lastTriggerId = null
            dirty = true
        }

        if (newHover == null || !dwellEnabled) {
            return 0f to null
        }

        val elapsed = nowMs - hoverStartMs
        if (!dwellFiredForHover) {
            val prog = (elapsed.toFloat() / DWELL_MS).coerceIn(0f, 1f)
            if (elapsed >= DWELL_MS) {
                dwellFiredForHover = true
                hoverStartMs = nowMs
                return 0f to fireKey(newHover, nowMs)
            }
            return prog to null
        } else if (newHover.repeatable) {
            val prog = (elapsed.toFloat() / REPEAT_MS).coerceIn(0f, 1f)
            if (elapsed >= REPEAT_MS) {
                hoverStartMs = nowMs
                return 0f to fireKey(newHover, nowMs)
            }
            return prog to null
        }
        return 0f to null
    }

    /** Manually trigger the currently hovered key (e.g. JioDive capacitive tap or Gamepad A). */
    fun triggerHovered(nowMs: Long): KeyOutcome? {
        val hid = hoveredId ?: return null
        val key = keys.firstOrNull { it.id == hid } ?: return null
        dwellFiredForHover = true
        hoverStartMs = nowMs
        return fireKey(key, nowMs)
    }

    private fun fireKey(key: KeyRect, nowMs: Long): KeyOutcome? {
        lastTriggerId = key.id
        lastTriggerFlashMs = nowMs
        dirty = true

        val base = key.id.substringAfter(':', key.id)
        when (base) {
            "MIC" -> return KeyOutcome.Dictate
            "MENU" -> return KeyOutcome.OpenMenu
            "DWELL" -> {
                dwellEnabled = !dwellEnabled
                return null
            }
            "CLOSE" -> return KeyOutcome.Close
            "SHIFT" -> {
                shiftOn = !shiftOn
                return null
            }
            "BKSP" -> {
                if (previewBuf.isNotEmpty()) previewBuf.deleteCharAt(previewBuf.length - 1)
                return KeyOutcome.VirtualKey(VK_BACK, "BKSP")
            }
            "ENTER" -> {
                if (searchMode) {
                    return KeyOutcome.SearchSubmit(previewBuf.toString())
                }
                previewBuf.clear()
                return KeyOutcome.VirtualKey(VK_RETURN, "ENTER")
            }
            "TAB" -> {
                appendPreview("  ")
                return KeyOutcome.VirtualKey(VK_TAB, "TAB")
            }
            "SPACE" -> {
                appendPreview(" ")
                return KeyOutcome.Text(" ")
            }
            "LEFT" -> return KeyOutcome.VirtualKey(VK_LEFT, "<-")
            "RIGHT" -> return KeyOutcome.VirtualKey(VK_RIGHT, "->")
            else -> {
                val out = if (shiftOn) (shiftChars[key.id] ?: lowerChars[key.id]) else lowerChars[key.id]
                if (!out.isNullOrEmpty()) {
                    appendPreview(out)
                    // Auto-unshift single-character shifted uppercase unless it was a symbol macro
                    if (shiftOn && out.length == 1 && out[0].isUpperCase()) {
                        shiftOn = false
                    }
                    return KeyOutcome.Text(out)
                }
                return null
            }
        }
    }

    private fun appendPreview(s: String) {
        val maxLen = if (searchMode) 120 else 34
        previewBuf.append(s)
        if (previewBuf.length > maxLen) {
            previewBuf.delete(0, previewBuf.length - maxLen)
        }
    }

    fun redrawIfNeeded(nowMs: Long): Boolean {
        if (lastTriggerId != null && (nowMs - lastTriggerFlashMs) >= 180L) {
            lastTriggerId = null
            dirty = true
        }
        if (!dirty) return false
        dirty = false

        bitmap.eraseColor(Color.TRANSPARENT)
        val panelRect = RectF(2f, 2f, WIDTH - 2f, HEIGHT - 2f)
        // Match Section 5 fake-glass base rgb(18,20,26) at ~85% + vertical ramp + top-left rim + 1px top spec
        bgPaint.color = 0xDA12141A.toInt()
        canvas.drawRoundRect(panelRect, 26f, 26f, bgPaint)
        bgPaint.color = 0x0AFFFFFF
        canvas.drawRoundRect(RectF(2f, 2f, WIDTH - 2f, HEIGHT * 0.45f), 26f, 26f, bgPaint)
        borderPaint.color = 0x38FFFFFF
        borderPaint.strokeWidth = 3f
        canvas.drawRoundRect(panelRect, 26f, 26f, borderPaint)
        borderPaint.color = 0x33FFFFFF
        borderPaint.strokeWidth = 1f
        canvas.drawLine(28f, 4f, WIDTH - 28f, 4f, borderPaint)

        // Typed preview bar in header (darker section glass)
        val prevRect = RectF(282f, 14f, WIDTH - 268f, 62f)
        bgPaint.color = 0xE60B0D12.toInt()
        canvas.drawRoundRect(prevRect, 14f, 14f, bgPaint)
        borderPaint.color = 0x2EFFFFFF
        borderPaint.strokeWidth = 1.5f
        canvas.drawRoundRect(prevRect, 14f, 14f, borderPaint)
        val shown = if (previewBuf.length > 26) "…" + previewBuf.substring(previewBuf.length - 25) else previewBuf.toString()
        val prevTxt = when {
            searchMode && previewBuf.isEmpty() -> "Search: (type to search)"
            searchMode -> "Search: ${shown}_"
            previewBuf.isEmpty() -> "Gaze or Tap JioDive to type..."
            else -> "> ${shown}_"
        }
        previewPaint.color = if (previewBuf.isEmpty()) 0x80FFFFFF.toInt() else 0xFFFFFFFF.toInt()
        canvas.drawText(prevTxt, prevRect.left + 14f, prevRect.centerY() + 8f, previewPaint)

        for (k in keys) {
            val isHover = (k.id == hoveredId)
            val isFlash = (k.id == lastTriggerId)
            val base = k.id.substringAfter(':', k.id)
            val isSelectedShift = (base == "SHIFT" && shiftOn)

            var fill = if (k.accent) 0xE61F4D66.toInt() else 0xDE2B2E35.toInt()
            if (base == "CLOSE") fill = 0xDE66262B.toInt()
            if (isSelectedShift) fill = 0xF5F4F8FC.toInt()
            if (isHover && !isSelectedShift) fill = 0xEB3B4654.toInt()
            if (isFlash) fill = 0xF02AA16C.toInt()

            bgPaint.color = fill
            canvas.drawRoundRect(k.rect, 14f, 14f, bgPaint)

            borderPaint.color = when {
                isFlash -> 0xFF8CFFCE.toInt()
                isHover -> 0xFF5CE1FF.toInt()
                k.accent -> 0x55FFFFFF
                else -> 0x38FFFFFF
            }
            borderPaint.strokeWidth = if (isHover || isFlash) 3f else 1.5f
            canvas.drawRoundRect(k.rect, 14f, 14f, borderPaint)

            val label = when (base) {
                "DWELL" -> if (dwellEnabled) "DWELL:ON" else "DWELL:TAP"
                "SHIFT" -> if (shiftOn) "SHIFT*" else "SHIFT"
                "ENTER" -> if (searchMode) "SEARCH" else "ENTER"
                else -> {
                    val ch = if (shiftOn) shiftChars[k.id] else lowerChars[k.id]
                    ch ?: keyLabels[k.id] ?: base
                }
            }
            textPaint.color = when {
                isSelectedShift && !isFlash -> 0xFF12141A.toInt()
                isHover || isFlash -> Color.WHITE
                else -> 0xF0FFFFFF.toInt()
            }
            textPaint.textSize = when {
                label.length >= 6 -> 18f
                label.length >= 3 -> 20f
                else -> 27f
            }
            val ty = k.rect.centerY() - (textPaint.descent() + textPaint.ascent()) * 0.5f
            canvas.drawText(label, k.rect.centerX(), ty, textPaint)
        }

        textureVersion += 1
        return true
    }

    /** Compute world-anchored aim UV on the virtual keyboard quad from `kbRelRot = R_anchor^T * R_now`. */
    fun computeAimFromRelRot(relRotColMajor: FloatArray): Triple<Float, Float, Boolean> {
        val kx = -relRotColMajor[6]
        val ky = -relRotColMajor[7]
        val kz = -relRotColMajor[8]
        if (kz >= -0.05f) return Triple(0.5f, 0.5f, false)
        val invNegZ = 1.0f / max(0.05f, -kz)
        val hitX = kx * invNegZ
        val hitY = ky * invNegZ
        val aimU = 0.5f + (hitX / PANEL_HALF_W) * 0.5f
        val aimV = 0.5f - ((hitY - PANEL_CENTER_Y) / PANEL_HALF_H) * 0.5f
        val onPanel = (aimU in 0f..1f) && (aimV in 0f..1f)
        return Triple(aimU, aimV, onPanel)
    }
}
