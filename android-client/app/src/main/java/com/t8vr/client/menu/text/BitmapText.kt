package com.t8vr.client.menu.text

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Typeface
import android.opengl.GLES30
import android.opengl.GLUtils
import com.t8vr.client.menu.tokens.UiTokens
import kotlin.math.ceil
import kotlin.math.max
import kotlin.math.min

/**
 * 1.5x supersampled shelf-packed Bitmap text atlas (1024x1024 premultiplied white alpha)
 * using bundled Inter-Medium.ttf and Inter-Bold.ttf.
 * Caches glyph slots per text key so cursor/hover/spring animations perform ZERO Canvas
 * draws and ZERO glTexSubImage2D uploads unless text actually changes.
 */
class BitmapTextAtlas(context: Context, @Suppress("UNUSED_PARAMETER") tokens: UiTokens) {
    val scaleFactor = 2.0f
    val texWidth = 1024
    val texHeight = 1024

    val bitmap: Bitmap = Bitmap.createBitmap(texWidth, texHeight, Bitmap.Config.ARGB_8888)
    private val canvas = Canvas(bitmap)

    private val typeMedium: Typeface = try {
        Typeface.createFromAsset(context.assets, "ui/fonts/Inter-Medium.ttf")
    } catch (_: Exception) {
        Typeface.create("sans-serif-medium", Typeface.NORMAL)
    }

    private val typeBold: Typeface = try {
        Typeface.createFromAsset(context.assets, "ui/fonts/Inter-Bold.ttf")
    } catch (_: Exception) {
        Typeface.create("sans-serif-medium", Typeface.BOLD)
    }

    private val mediumPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        typeface = typeMedium
        color = Color.WHITE
        textAlign = Paint.Align.CENTER
    }
    private val boldPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        typeface = typeBold
        color = Color.WHITE
        textAlign = Paint.Align.CENTER
    }

    private var cursorX = 4f
    private var cursorY = 4f
    private var shelfHeight = 0f
    private var uploadedVersion = -1
    private var rebuilding = false
    private val slotCache = HashMap<String, TextSlot>(64)

    var version = 0
        private set

    data class TextSlot(
        val u0: Float,
        val v0: Float,
        val u1: Float,
        val v1: Float,
        val widthDeg: Float,
        val heightDeg: Float,
    )

    fun invalidate() {
        slotCache.clear()
    }

    fun beginRebuildIfDirty() {
        if (slotCache.isNotEmpty()) {
            rebuilding = false
            return
        }
        rebuilding = true
        bitmap.eraseColor(0x00FFFFFF)
        cursorX = 4f
        cursorY = 4f
        shelfHeight = 0f
    }

    fun addText(
        textRaw: String,
        sizeDeg: Float,
        bold: Boolean,
        pxPerDeg: Float,
        maxWidthDeg: Float,
        alignLeft: Boolean = false,
        maxChars: Int = 38,
    ): TextSlot {
        val key = "$textRaw|${(sizeDeg * 10).toInt()}|$bold|${(pxPerDeg * 10).toInt()}|${(maxWidthDeg * 10).toInt()}|$alignLeft|$maxChars"
        slotCache[key]?.let { return it }

        // If a new string appears while not explicitly rebuilding, draw it into free atlas space incrementally!
        val paint = if (bold) boldPaint else mediumPaint
        paint.textAlign = if (alignLeft) Paint.Align.LEFT else Paint.Align.CENTER
        val pxSize = sizeDeg * pxPerDeg * scaleFactor
        paint.textSize = pxSize

        var text = if (textRaw.length > maxChars) {
            textRaw.take((maxChars - 1).coerceAtLeast(1)) + "…"
        } else {
            textRaw
        }
        val maxBoxPx = (maxWidthDeg * pxPerDeg * scaleFactor).coerceAtLeast(24f)
        while (text.length > 2 && paint.measureText(text) > maxBoxPx) {
            text = text.dropLast(2) + "…"
        }

        val fm = paint.fontMetrics
        val rowH = (ceil((fm.bottom - fm.top).toDouble()).toFloat() + 6f).coerceAtLeast(pxSize * 1.25f)
        val measuredW = min(maxBoxPx, paint.measureText(text) + 12f).coerceAtLeast(14f)

        if (cursorX + measuredW + 6f > texWidth - 4f) {
            cursorX = 4f
            cursorY += shelfHeight + 6f
            shelfHeight = 0f
        }
        if (cursorY + rowH >= texHeight - 4f) {
            // Atlas full: wipe and start fresh cleanly
            bitmap.eraseColor(0x00FFFFFF)
            slotCache.clear()
            cursorX = 4f
            cursorY = 4f
            shelfHeight = 0f
        }

        val xLeft = cursorX
        val yTop = cursorY
        val baseline = yTop + 2f - fm.top
        val drawX = if (alignLeft) xLeft + 6f else (xLeft + measuredW * 0.5f)
        canvas.drawText(text, drawX, baseline, paint)

        cursorX += measuredW + 6f
        shelfHeight = max(shelfHeight, rowH)

        val slot = TextSlot(
            u0 = xLeft / texWidth.toFloat(),
            v0 = yTop / texHeight.toFloat(),
            u1 = (xLeft + measuredW) / texWidth.toFloat(),
            v1 = (yTop + rowH) / texHeight.toFloat(),
            widthDeg = measuredW / (pxPerDeg * scaleFactor),
            heightDeg = rowH / (pxPerDeg * scaleFactor),
        )
        slotCache[key] = slot
        rebuilding = true
        return slot
    }

    fun finishRebuild() {
        if (rebuilding) {
            version += 1
            rebuilding = false
        }
    }

    fun uploadIfNeeded(texId: Int): Boolean {
        if (uploadedVersion == version) return false
        GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, texId)
        GLUtils.texSubImage2D(GLES30.GL_TEXTURE_2D, 0, 0, 0, bitmap)
        GLES30.glGenerateMipmap(GLES30.GL_TEXTURE_2D)
        uploadedVersion = version
        return true
    }
}
