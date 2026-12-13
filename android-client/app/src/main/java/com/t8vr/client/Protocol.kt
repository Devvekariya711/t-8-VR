package com.t8vr.client

import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.sqrt

object Protocol {
    const val DEFAULT_HOST = "127.0.0.1"
    const val POSE_PORT = 9944
    const val VIDEO_PORT = 9945
    const val DISCOVERY_PORT = 9946
    const val DISCOVERY_PREFIX = "T8VR1"
    const val DISCOVERY_PROBE = "T8VR_DISCOVER"

    const val POSE_MAGIC = 0x31505256 // "VRP1" LE
    const val VIDEO_MAGIC = 0x31465256 // "VRF1" LE
    const val CALIB_MAGIC = 0x31435256 // "VRC1" LE
    const val INPUT_MAGIC = 0x31495256 // "VRI1" LE
    const val AUTH_CHALLENGE_MAGIC = 0x31415256 // "VRA1" LE
    const val AUTH_RESPONSE_MAGIC = 0x32415256 // "VRA2" LE
    const val AUTH_RESULT_MAGIC = 0x33415256 // "VRA3" LE
    const val AUDIO_MAGIC = 0x55415256 // "VRAU" LE
    const val SYNC_MAGIC = 0x31535256 // "VRS1" LE
    const val UPLINK_MAGIC = 0x31555256 // "VRU1" LE

    const val AUTH_ROLE_POSE = 1
    const val AUTH_ROLE_VIDEO = 2

    const val POSE_PACKET_BYTES = 32
    const val INPUT_PACKET_BYTES = 32
    const val FRAME_HEADER_BYTES = 44
    const val CALIB_PACKET_BYTES = 44
    const val AUTH_CHALLENGE_BYTES = 24
    const val AUTH_RESPONSE_BYTES = 36
    const val AUTH_RESULT_BYTES = 8
    const val AUDIO_HEADER_BYTES = 16
    const val AUDIO_CODEC_PCM16 = 0
    const val AUDIO_CODEC_IMA_ADPCM = 1
    const val SYNC_PACKET_BYTES = 32
    const val UPLINK_HEADER_BYTES = 24
    const val UPLINK_MAX_PAYLOAD_BYTES = 65536

    const val UPLINK_KIND_MIC_PCM16 = 1
    const val UPLINK_KIND_MIC_ADPCM = 2
    const val UPLINK_KIND_CAM_GRAY8 = 3
    const val UPLINK_KIND_CAM_JPEG = 4

    const val UPLINK_FLAG_END = 1 shl 0
    const val UPLINK_FLAG_PTT = 1 shl 1
    const val UPLINK_FLAG_DIM = 1 shl 2

    const val FLAG_KEYFRAME = 1 shl 0
    const val FLAG_CODEC_HEVC = 1 shl 1

    const val INPUT_ACTION_CLICK = 1
    const val INPUT_ACTION_RIGHT_CLICK = 2
    const val INPUT_ACTION_DOUBLE_CLICK = 3
    const val INPUT_ACTION_SCROLL = 4
    const val INPUT_ACTION_RECENTER = 5
    const val INPUT_ACTION_MENU = 6
    const val INPUT_ACTION_MEDIA_SEEK = 7
    const val INPUT_ACTION_BUTTON_STATE = 8
    const val INPUT_ACTION_THERMAL_HINT = 9
    const val INPUT_ACTION_KEY_UNICODE = 10
    const val INPUT_ACTION_KEY_VK = 11
    const val INPUT_ACTION_DICTATE = 12
    const val INPUT_ACTION_KB_ACTIVE = 13
    const val INPUT_ACTION_PEEK = 14
    const val INPUT_ACTION_THEATER_MODE = 15
    const val INPUT_ACTION_GAZE_AUTOHIDE = 16

    const val INPUT_BTN_TRIGGER = 1 shl 0
    const val INPUT_BTN_GRIP = 1 shl 1
    const val INPUT_BTN_SYSTEM = 1 shl 2
    const val INPUT_BTN_A = 1 shl 3

    const val CALIB_ACTION_RECENTER = 1 shl 0
    const val CALIB_ACTION_TOGGLE_ATW = 1 shl 1
    const val CALIB_ACTION_TOGGLE_WARP = 1 shl 2
    const val CALIB_FLAG_SYNC_STATES = 1 shl 3
    const val CALIB_STATE_ATW_ON = 1 shl 4
    const val CALIB_STATE_WARP_ON = 1 shl 5
    const val CALIB_STATE_PREDICT_ON = 1 shl 6
    const val CALIB_STATE_GRID_ON = 1 shl 7

    fun packPose(
        buf: ByteBuffer,
        seqId: Int,
        clientTsNs: Long,
        qw: Float,
        qx: Float,
        qy: Float,
        qz: Float,
    ) {
        buf.clear()
        buf.order(ByteOrder.LITTLE_ENDIAN)
        buf.putInt(POSE_MAGIC)
        buf.putInt(seqId)
        buf.putLong(clientTsNs)
        buf.putFloat(qw)
        buf.putFloat(qx)
        buf.putFloat(qy)
        buf.putFloat(qz)
        buf.flip()
    }

    fun packInput(
        bytesOut: ByteArray,
        seqId: Int,
        action: Int,
        clientTsNs: Long,
        arg0: Float = 0f,
        arg1: Float = 0f,
        flags: Int = 0,
    ) {
        val buf = ByteBuffer.wrap(bytesOut).order(ByteOrder.LITTLE_ENDIAN)
        buf.putInt(INPUT_MAGIC)
        buf.putInt(seqId)
        buf.putInt(action)
        buf.putLong(clientTsNs)
        buf.putFloat(arg0)
        buf.putFloat(arg1)
        buf.putInt(flags)
    }

    fun packClockSync(
        bytesOut: ByteArray,
        seq: Int,
        t1ClientNs: Long,
        t2HostNs: Long = 0L,
        t3HostNs: Long = 0L,
    ) {
        val buf = ByteBuffer.wrap(bytesOut).order(ByteOrder.LITTLE_ENDIAN)
        buf.putInt(SYNC_MAGIC)
        buf.putInt(seq)
        buf.putLong(t1ClientNs)
        buf.putLong(t2HostNs)
        buf.putLong(t3HostNs)
    }

    fun packUplink(
        streamKind: Int,
        flags: Int,
        seq: Int,
        tsNs: Long,
        payload: ByteArray,
    ): ByteArray {
        require(payload.size <= UPLINK_MAX_PAYLOAD_BYTES) {
            "Uplink payload too large: ${payload.size} > $UPLINK_MAX_PAYLOAD_BYTES"
        }
        val out = ByteArray(UPLINK_HEADER_BYTES + payload.size)
        val buf = ByteBuffer.wrap(out).order(ByteOrder.LITTLE_ENDIAN)
        buf.putInt(UPLINK_MAGIC)
        buf.putShort((streamKind and 0xFFFF).toShort())
        buf.putShort((flags and 0xFFFF).toShort())
        buf.putInt(seq)
        buf.putInt(payload.size)
        buf.putLong(tsNs)
        if (payload.isNotEmpty()) {
            payload.copyInto(out, destinationOffset = UPLINK_HEADER_BYTES)
        }
        return out
    }

    fun unpackCalibration(bytes: ByteArray): CalibrationPacket? {
        if (bytes.size != CALIB_PACKET_BYTES) return null
        val buf = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN)
        if (buf.int != CALIB_MAGIC) return null
        return CalibrationPacket(
            seq = buf.int,
            screenIpdMm = buf.float,
            zoom = buf.float,
            k1 = buf.float,
            k2 = buf.float,
            camIpdMm = buf.float,
            renderFovDeg = buf.float,
            viewFovDeg = buf.float,
            caOffset = buf.float,
            actionFlags = buf.int,
        )
    }
}

data class CalibrationPacket(
    val seq: Int,
    val screenIpdMm: Float,
    val zoom: Float,
    val k1: Float,
    val k2: Float,
    val camIpdMm: Float,
    val renderFovDeg: Float,
    val viewFovDeg: Float,
    val caOffset: Float,
    val actionFlags: Int,
)

data class VideoFramePacket(
    val frameId: Int,
    val echoSeqId: Int,
    val flags: Int,
    val echoClientTsNs: Long,
    val poseQw: Float,
    val poseQx: Float,
    val poseQy: Float,
    val poseQz: Float,
    val payload: ByteArray,
    val recvDoneNs: Long,
)

class FrameMetaRing(capacity: Int = 256) {
    class Entry {
        @Volatile var frameId: Int = -1
        @Volatile var echoClientTsNs: Long = 0L
        @Volatile var recvDoneNs: Long = 0L
        @Volatile var qw: Float = 1f
        @Volatile var qx: Float = 0f
        @Volatile var qy: Float = 0f
        @Volatile var qz: Float = 0f
    }

    private val mask = capacity - 1
    private val entries = Array(capacity) { Entry() }

    init {
        require(capacity > 0 && (capacity and mask) == 0) { "Capacity must be a power of 2" }
    }

    fun put(pkt: VideoFramePacket) {
        val slot = entries[pkt.frameId and mask]
        slot.echoClientTsNs = pkt.echoClientTsNs
        slot.recvDoneNs = pkt.recvDoneNs
        slot.qw = pkt.poseQw
        slot.qx = pkt.poseQx
        slot.qy = pkt.poseQy
        slot.qz = pkt.poseQz
        slot.frameId = pkt.frameId
    }

    fun find(frameId: Int): Entry? {
        val slot = entries[frameId and mask]
        return if (slot.frameId == frameId) slot else null
    }
}

object QuatMath {
    fun normalize(w: Float, x: Float, y: Float, z: Float, out: FloatArray) {
        val n = sqrt(w * w + x * x + y * y + z * z)
        if (n < 1e-6f || n.isNaN()) {
            out[0] = 1f
            out[1] = 0f
            out[2] = 0f
            out[3] = 0f
        } else {
            val inv = 1f / n
            out[0] = w * inv
            out[1] = x * inv
            out[2] = y * inv
            out[3] = z * inv
        }
    }

    /** Computes column-major 3x3 matrix `R_frame^T * R_now` for ATW rotational reprojection. */
    fun computeAtwDeltaMat3(
        fW: Float, fX: Float, fY: Float, fZ: Float,
        nW: Float, nX: Float, nY: Float, nZ: Float,
        outMat3: FloatArray,
    ) {
        val cw = fW
        val cx = -fX
        val cy = -fY
        val cz = -fZ

        val dw = cw * nW - cx * nX - cy * nY - cz * nZ
        val dx = cw * nX + cx * nW + cy * nZ - cz * nY
        val dy = cw * nY - cx * nZ + cy * nW + cz * nX
        val dz = cw * nZ + cx * nY - cy * nX + cz * nW

        val xx = dx * dx
        val yy = dy * dy
        val zz = dz * dz
        val xy = dx * dy
        val xz = dx * dz
        val yz = dy * dz
        val wx = dw * dx
        val wy = dw * dy
        val wz = dw * dz

        outMat3[0] = 1f - 2f * (yy + zz)
        outMat3[1] = 2f * (xy + wz)
        outMat3[2] = 2f * (xz - wy)

        outMat3[3] = 2f * (xy - wz)
        outMat3[4] = 1f - 2f * (xx + zz)
        outMat3[5] = 2f * (yz + wx)

        outMat3[6] = 2f * (xz + wy)
        outMat3[7] = 2f * (yz - wx)
        outMat3[8] = 1f - 2f * (xx + yy)
    }
}
