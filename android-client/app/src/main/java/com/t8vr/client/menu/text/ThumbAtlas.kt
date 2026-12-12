package com.t8vr.client.menu.text

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.PorterDuff
import android.graphics.PorterDuffXfermode
import android.graphics.Rect
import android.opengl.GLES30
import android.opengl.GLUtils
import kotlin.math.roundToInt

/** UV and pixel placement metadata for one slot inside the 1024x512 thumbnail atlas. */
data class ThumbSlot(
    val slotIndex: Int,
    val key: String,
    val xPx: Int,
    val yPx: Int,
    val widthPx: Int,
    val heightPx: Int,
    val u0: Float,
    val v0: Float,
    val u1: Float,
    val v1: Float,
    val aspectRatio: Float,
)

/**
 * Pure-Kotlin 6-slot LRU allocator for a 3x2 thumbnail atlas (1024x512 px).
 * Each 340x254 px cell reserves a 2 px transparent gutter around a 338x252 px content box
 * (3 * 340 = 1020 <= 1024, 2 * 254 = 508 <= 512).
 * Zero Android dependencies so JVM unit tests can exercise eviction and UV math directly.
 */
class ThumbSlotAllocator(val capacity: Int = CAPACITY) {
    companion object {
        const val ATLAS_W = 1024
        const val ATLAS_H = 512
        const val COLS = 3
        const val ROWS = 2
        const val CAPACITY = COLS * ROWS
        const val CELL_W = 340
        const val CELL_H = 254
        const val SLOT_W = 338
        const val SLOT_H = 252
        const val PAD_PX = 2

        fun keyFor(kind: String, id: String): String = "$kind:$id"
    }

    private val slots = arrayOfNulls<ThumbSlot>(capacity)
    private val lastUsedTick = LongArray(capacity)
    private val keyToSlot = HashMap<String, Int>(capacity * 2)
    private var tick = 0L

    fun size(): Int = keyToSlot.size

    fun contains(key: String): Boolean = keyToSlot.containsKey(key)

    fun keys(): Set<String> = keyToSlot.keys.toSet()

    fun peek(key: String): ThumbSlot? {
        val idx = keyToSlot[key] ?: return null
        return slots[idx]
    }

    fun get(key: String): ThumbSlot? {
        val idx = keyToSlot[key] ?: return null
        lastUsedTick[idx] = ++tick
        return slots[idx]
    }

    fun allocate(
        key: String,
        srcWidth: Int,
        srcHeight: Int,
        activeKeys: Set<String> = emptySet(),
    ): ThumbSlot {
        val existingIdx = keyToSlot[key]
        val slotIndex = if (existingIdx != null) {
            existingIdx
        } else {
            val emptyIdx = slots.indexOfFirst { it == null }
            if (emptyIdx >= 0) {
                emptyIdx
            } else {
                chooseEvictionIndex(activeKeys).also { victim ->
                    slots[victim]?.let { old -> keyToSlot.remove(old.key) }
                }
            }
        }

        val col = slotIndex % COLS
        val row = slotIndex / COLS
        val xPx = col * CELL_W + PAD_PX
        val yPx = row * CELL_H + PAD_PX

        val safeW = if (srcWidth > 0) srcWidth else SLOT_W
        val safeH = if (srcHeight > 0) srcHeight else SLOT_H
        val aspect = (safeW.toFloat() / safeH.toFloat()).coerceIn(0.2f, 5.0f)
        val drawW: Int
        val drawH: Int
        if (aspect >= SLOT_W.toFloat() / SLOT_H.toFloat()) {
            drawW = SLOT_W
            drawH = (SLOT_W / aspect).roundToInt().coerceIn(1, SLOT_H)
        } else {
            drawH = SLOT_H
            drawW = (SLOT_H * aspect).roundToInt().coerceIn(1, SLOT_W)
        }

        val insetX = if (drawW >= 4) 0.5f else 0f
        val insetY = if (drawH >= 4) 0.5f else 0f
        val slot = ThumbSlot(
            slotIndex = slotIndex,
            key = key,
            xPx = xPx,
            yPx = yPx,
            widthPx = drawW,
            heightPx = drawH,
            u0 = (xPx + insetX) / ATLAS_W.toFloat(),
            v0 = (yPx + insetY) / ATLAS_H.toFloat(),
            u1 = (xPx + drawW - insetX) / ATLAS_W.toFloat(),
            v1 = (yPx + drawH - insetY) / ATLAS_H.toFloat(),
            aspectRatio = aspect,
        )
        slots[slotIndex] = slot
        lastUsedTick[slotIndex] = ++tick
        keyToSlot[key] = slotIndex
        return slot
    }

    private fun chooseEvictionIndex(activeKeys: Set<String>): Int {
        var bestInactive = -1
        var bestInactiveTick = Long.MAX_VALUE
        var bestAny = 0
        var bestAnyTick = Long.MAX_VALUE
        for (i in 0 until capacity) {
            val s = slots[i] ?: return i
            val t = lastUsedTick[i]
            if (t < bestAnyTick) {
                bestAnyTick = t
                bestAny = i
            }
            if (s.key !in activeKeys && t < bestInactiveTick) {
                bestInactiveTick = t
                bestInactive = i
            }
        }
        return if (bestInactive >= 0) bestInactive else bestAny
    }

    fun evict(key: String): Boolean {
        val idx = keyToSlot.remove(key) ?: return false
        slots[idx] = null
        lastUsedTick[idx] = 0L
        return true
    }

    fun clear() {
        for (i in 0 until capacity) {
            slots[i] = null
            lastUsedTick[i] = 0L
        }
        keyToSlot.clear()
        tick = 0L
    }
}

/**
 * 1024x512 ARGB_8888 6-slot thumbnail/icon atlas bound on GL_TEXTURE7 (uThumbAtlas).
 */
class ThumbAtlas {
    val texWidth = ThumbSlotAllocator.ATLAS_W
    val texHeight = ThumbSlotAllocator.ATLAS_H

    val bitmap: Bitmap = Bitmap.createBitmap(texWidth, texHeight, Bitmap.Config.ARGB_8888).apply {
        eraseColor(Color.TRANSPARENT)
    }
    private val canvas = Canvas(bitmap)
    private val allocator = ThumbSlotAllocator()
    private val clearPaint = Paint().apply { xfermode = PorterDuffXfermode(PorterDuff.Mode.CLEAR) }
    private val drawPaint = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG)
    private val srcRect = Rect()
    private val dstRect = Rect()

    var version = 0
        private set
    private var uploadedVersion = -1

    fun getSlot(key: String): ThumbSlot? = allocator.get(key)

    fun peekSlot(key: String): ThumbSlot? = allocator.peek(key)

    fun hasKey(key: String): Boolean = allocator.contains(key)

    fun putBitmap(
        key: String,
        src: Bitmap,
        activeKeys: Set<String> = emptySet(),
    ): ThumbSlot {
        val slot = allocator.allocate(key, src.width, src.height, activeKeys)
        val col = slot.slotIndex % ThumbSlotAllocator.COLS
        val row = slot.slotIndex / ThumbSlotAllocator.COLS
        val cellLeft = col * ThumbSlotAllocator.CELL_W
        val cellTop = row * ThumbSlotAllocator.CELL_H
        canvas.drawRect(
            cellLeft.toFloat(),
            cellTop.toFloat(),
            (cellLeft + ThumbSlotAllocator.CELL_W).toFloat(),
            (cellTop + ThumbSlotAllocator.CELL_H).toFloat(),
            clearPaint,
        )
        srcRect.set(0, 0, src.width, src.height)
        dstRect.set(slot.xPx, slot.yPx, slot.xPx + slot.widthPx, slot.yPx + slot.heightPx)
        canvas.drawBitmap(src, srcRect, dstRect, drawPaint)
        version += 1
        return slot
    }

    fun evict(key: String): Boolean {
        val slot = allocator.peek(key) ?: return false
        val col = slot.slotIndex % ThumbSlotAllocator.COLS
        val row = slot.slotIndex / ThumbSlotAllocator.COLS
        val cellLeft = col * ThumbSlotAllocator.CELL_W
        val cellTop = row * ThumbSlotAllocator.CELL_H
        canvas.drawRect(
            cellLeft.toFloat(),
            cellTop.toFloat(),
            (cellLeft + ThumbSlotAllocator.CELL_W).toFloat(),
            (cellTop + ThumbSlotAllocator.CELL_H).toFloat(),
            clearPaint,
        )
        allocator.evict(key)
        version += 1
        return true
    }

    fun clear() {
        if (allocator.size() == 0) return
        allocator.clear()
        bitmap.eraseColor(Color.TRANSPARENT)
        version += 1
    }

    fun uploadIfNeeded(texId: Int): Boolean {
        if (texId == 0 || uploadedVersion == version) return false
        GLES30.glActiveTexture(GLES30.GL_TEXTURE7)
        GLES30.glBindTexture(GLES30.GL_TEXTURE_2D, texId)
        GLUtils.texSubImage2D(GLES30.GL_TEXTURE_2D, 0, 0, 0, bitmap)
        GLES30.glGenerateMipmap(GLES30.GL_TEXTURE_2D)
        GLES30.glActiveTexture(GLES30.GL_TEXTURE0)
        uploadedVersion = version
        return true
    }
}
