package com.t8vr.client.menu.render

import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.nio.FloatBuffer
import java.nio.ShortBuffer
import kotlin.math.ceil
import kotlin.math.max

/**
 * Zero-allocation-per-frame batched angular quad geometry for SDF glass panels, icons, and text.
 * Vertex layout (16 floats = 64 bytes per vertex):
 *  - aAngleDeg (2): yawDeg, pitchDeg
 *  - aLocalDeg (2): local offset from widget center (-w/2..w/2, -h/2..h/2)
 *  - aUv       (2): [u, v]
 *  - aParams   (4): halfWDeg, halfHDeg, radiusDeg, kind
 *  - aColor    (4): r, g, b, a
 *  - aState    (4): hover, press, selected, focus/aux -> wait: 2+2+2+4+4+4 = 18 floats!
 */
class Batch(maxQuads: Int = 512) {
    companion object {
        const val FLOATS_PER_VERTEX = 18
        const val STRIDE_BYTES = FLOATS_PER_VERTEX * 4
        const val KIND_GLASS = 0f
        const val KIND_SHADOW = 1f
        const val KIND_ARC_DOT = 2f
        const val KIND_TEXT = 3f
        const val KIND_ICON = 4f
        const val KIND_FLAT = 5f
        const val KIND_THUMB = 6f
    }

    private val maxVerts = maxQuads * 4 * 12 // room for tessellation
    private val maxIndices = maxQuads * 6 * 12
    val vData = FloatArray(maxVerts * FLOATS_PER_VERTEX)
    val iData = ShortArray(maxIndices)

    val vertexBuf: FloatBuffer = ByteBuffer
        .allocateDirect(vData.size * 4)
        .order(ByteOrder.nativeOrder())
        .asFloatBuffer()
    val indexBuf: ShortBuffer = ByteBuffer
        .allocateDirect(iData.size * 2)
        .order(ByteOrder.nativeOrder())
        .asShortBuffer()

    var vertexCount = 0
        private set
    var indexCount = 0
        private set
    var dirty = true

    fun clear() {
        if (vertexCount != 0 || indexCount != 0) {
            vertexCount = 0
            indexCount = 0
            dirty = true
        }
    }

    private fun pushVert(
        ax: Float, ay: Float,
        lx: Float, ly: Float,
        u: Float, v: Float,
        p0: Float, p1: Float, p2: Float, p3: Float,
        r: Float, g: Float, b: Float, a: Float,
        s0: Float, s1: Float, s2: Float, s3: Float,
    ): Short {
        val idx = vertexCount
        if (idx >= maxVerts) return (maxVerts - 1).toShort()
        val off = idx * FLOATS_PER_VERTEX
        vData[off] = ax
        vData[off + 1] = ay
        vData[off + 2] = lx
        vData[off + 3] = ly
        vData[off + 4] = u
        vData[off + 5] = v
        vData[off + 6] = p0
        vData[off + 7] = p1
        vData[off + 8] = p2
        vData[off + 9] = p3
        vData[off + 10] = r
        vData[off + 11] = g
        vData[off + 12] = b
        vData[off + 13] = a
        vData[off + 14] = s0
        vData[off + 15] = s1
        vData[off + 16] = s2
        vData[off + 17] = s3
        vertexCount += 1
        return idx.toShort()
    }

    /**
     * Emits an angular quad centered at (cxDeg, cyDeg) with logical SDF bounds (halfWDeg, halfHDeg).
     * For drop shadows, geometry bounds exceed logical bounds by padGeomDeg so the SDF halo fades outside.
     */
    fun addQuad(
        cxDeg: Float,
        cyDeg: Float,
        halfWDeg: Float,
        halfHDeg: Float,
        radiusDeg: Float,
        kind: Float,
        u0: Float = 0f,
        v0: Float = 0f,
        u1: Float = 1f,
        v1: Float = 1f,
        r: Float = 1f,
        g: Float = 1f,
        b: Float = 1f,
        a: Float = 1f,
        s0: Float = 0f,
        s1: Float = 0f,
        s2: Float = 0f,
        s3: Float = 0f,
        padGeomDeg: Float = 0f,
        pressScale: Float = 1f,
        subdivide: Boolean = true,
    ) {
        val geomHalfW = (halfWDeg + padGeomDeg) * pressScale
        val geomHalfH = (halfHDeg + padGeomDeg) * pressScale
        val logicalHalfW = halfWDeg
        val logicalHalfH = halfHDeg

        val nx = if (subdivide && geomHalfW > 2.2f) max(1, ceil((geomHalfW * 2f) / 3.2f).toInt()).coerceAtMost(24) else 1
        val ny = if (subdivide && geomHalfH > 4.0f) max(1, ceil((geomHalfH * 2f) / 5.5f).toInt()).coerceAtMost(8) else 1

        if (vertexCount + (nx + 1) * (ny + 1) > maxVerts || indexCount + nx * ny * 6 > maxIndices) {
            return
        }

        val baseVertex = vertexCount
        for (iy in 0..ny) {
            val fy = iy.toFloat() / ny.toFloat()
            val normY = 1f - 2f * fy // +1 at top (fy=0) -> -1 at bottom (fy=1)
            val lY = normY * (logicalHalfH + padGeomDeg)
            val angY = cyDeg + normY * geomHalfH
            val uvY = v0 + (v1 - v0) * fy
            for (ix in 0..nx) {
                val fx = ix.toFloat() / nx.toFloat()
                val normX = -1f + 2f * fx // -1 left -> +1 right
                val lX = normX * (logicalHalfW + padGeomDeg)
                val angX = cxDeg + normX * geomHalfW
                val uvX = u0 + (u1 - u0) * fx
                pushVert(
                    angX, angY,
                    lX, lY,
                    uvX, uvY,
                    logicalHalfW, logicalHalfH, radiusDeg, kind,
                    r, g, b, a,
                    s0, s1, s2, s3,
                )
            }
        }

        val cols = nx + 1
        for (iy in 0 until ny) {
            for (ix in 0 until nx) {
                val v00 = (baseVertex + iy * cols + ix).toShort()
                val v10 = (baseVertex + iy * cols + ix + 1).toShort()
                val v01 = (baseVertex + (iy + 1) * cols + ix).toShort()
                val v11 = (baseVertex + (iy + 1) * cols + ix + 1).toShort()
                iData[indexCount++] = v00
                iData[indexCount++] = v01
                iData[indexCount++] = v10
                iData[indexCount++] = v10
                iData[indexCount++] = v01
                iData[indexCount++] = v11
            }
        }
        dirty = true
    }

    /** Emits a single quad configured for SDF dots, dwell rings, hold rings, or spinners. */
    fun addArcDot(
        cxDeg: Float,
        cyDeg: Float,
        outerRadiusDeg: Float,
        innerRadiusDeg: Float,
        progress: Float,
        startAngleRad: Float = 0f,
        fullCircle: Boolean = (innerRadiusDeg <= 0.01f),
        r: Float = 1f,
        g: Float = 1f,
        b: Float = 1f,
        a: Float = 1f,
        pressScale: Float = 1f,
    ) {
        val pad = (outerRadiusDeg + 0.16f) * pressScale
        if (vertexCount + 4 > maxVerts || indexCount + 6 > maxIndices) return
        val base = vertexCount
        val fCircle = if (fullCircle) 1f else 0f
        pushVert(cxDeg - pad, cyDeg + pad, -pad, +pad, 0f, 0f, outerRadiusDeg, innerRadiusDeg, progress, KIND_ARC_DOT, r, g, b, a, startAngleRad, fCircle, 0f, 0f)
        pushVert(cxDeg + pad, cyDeg + pad, +pad, +pad, 1f, 0f, outerRadiusDeg, innerRadiusDeg, progress, KIND_ARC_DOT, r, g, b, a, startAngleRad, fCircle, 0f, 0f)
        pushVert(cxDeg - pad, cyDeg - pad, -pad, -pad, 0f, 1f, outerRadiusDeg, innerRadiusDeg, progress, KIND_ARC_DOT, r, g, b, a, startAngleRad, fCircle, 0f, 0f)
        pushVert(cxDeg + pad, cyDeg - pad, +pad, -pad, 1f, 1f, outerRadiusDeg, innerRadiusDeg, progress, KIND_ARC_DOT, r, g, b, a, startAngleRad, fCircle, 0f, 0f)
        iData[indexCount++] = base.toShort()
        iData[indexCount++] = (base + 2).toShort()
        iData[indexCount++] = (base + 1).toShort()
        iData[indexCount++] = (base + 1).toShort()
        iData[indexCount++] = (base + 2).toShort()
        iData[indexCount++] = (base + 3).toShort()
        dirty = true
    }

    fun syncBuffers() {
        vertexBuf.clear()
        vertexBuf.put(vData, 0, vertexCount * FLOATS_PER_VERTEX)
        vertexBuf.position(0)

        indexBuf.clear()
        indexBuf.put(iData, 0, indexCount)
        indexBuf.position(0)
        dirty = false
    }
}
