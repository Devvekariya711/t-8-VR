package com.t8vr.client

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.abs
import kotlin.math.sin

class Phase13SensorsTest {

    @Test
    fun thermalGovernorCameraSteppingAndRecoveryDwell() {
        val gov = ThermalGovernor(upDwellMs = 10_000L, downDwellMs = 45_000L)

        // Cool baseline: 20 fps, not throttled, 6DoF allowed
        val cool = gov.evaluate(
            nowMs = 0L,
            headroom = 0.50f,
            thermalStatus = 0,
            batTempC = 32.0f,
            connected = true,
            skinTempC = 35.0f,
            cameraActive = true,
        )
        assertEquals(20, cool.cameraMaxFps)
        assertFalse(cool.cameraThrottled)
        assertFalse(cool.disableCamera6Dof)

        // Skin >= 38.5 C -> 10 fps; cameraThrottled gated on cameraActive
        val warmNoCam = gov.evaluate(
            nowMs = 1_000L,
            headroom = 0.50f,
            thermalStatus = 0,
            batTempC = 34.0f,
            connected = true,
            skinTempC = 38.5f,
            cameraActive = false,
        )
        assertEquals(10, warmNoCam.cameraMaxFps)
        assertFalse(warmNoCam.cameraThrottled)
        assertFalse(warmNoCam.disableCamera6Dof)

        val warmWithCam = gov.evaluate(
            nowMs = 2_000L,
            headroom = 0.50f,
            thermalStatus = 0,
            batTempC = 34.0f,
            connected = true,
            skinTempC = 38.6f,
            cameraActive = true,
        )
        assertEquals(10, warmWithCam.cameraMaxFps)
        assertTrue(warmWithCam.cameraThrottled)
        assertFalse(warmWithCam.disableCamera6Dof)

        // Skin >= 40.0 C -> 0 fps & disableCamera6Dof
        val hotSkin = gov.evaluate(
            nowMs = 3_000L,
            headroom = 0.50f,
            thermalStatus = 0,
            batTempC = 34.0f,
            connected = true,
            skinTempC = 40.0f,
            cameraActive = true,
        )
        assertEquals(0, hotSkin.cameraMaxFps)
        assertTrue(hotSkin.cameraThrottled)
        assertTrue(hotSkin.disableCamera6Dof)

        // Recovery requires effSkinC <= 37.5 C && thermalStatus == 0 held for 45_000 ms
        val coolingTooWarm = gov.evaluate(
            nowMs = 10_000L,
            headroom = 0.50f,
            thermalStatus = 0,
            batTempC = 33.0f,
            connected = true,
            skinTempC = 37.8f,
            cameraActive = true,
        )
        assertEquals(0, coolingTooWarm.cameraMaxFps)

        val coolStart = gov.evaluate(
            nowMs = 20_000L,
            headroom = 0.50f,
            thermalStatus = 0,
            batTempC = 33.0f,
            connected = true,
            skinTempC = 37.5f,
            cameraActive = true,
        )
        assertEquals(0, coolStart.cameraMaxFps)

        val beforeDwell = gov.evaluate(
            nowMs = 64_999L,
            headroom = 0.50f,
            thermalStatus = 0,
            batTempC = 33.0f,
            connected = true,
            skinTempC = 37.0f,
            cameraActive = true,
        )
        assertEquals(0, beforeDwell.cameraMaxFps)
        assertTrue(beforeDwell.disableCamera6Dof)

        val afterDwell = gov.evaluate(
            nowMs = 65_000L,
            headroom = 0.50f,
            thermalStatus = 0,
            batTempC = 33.0f,
            connected = true,
            skinTempC = 37.0f,
            cameraActive = true,
        )
        assertEquals(20, afterDwell.cameraMaxFps)
        assertFalse(afterDwell.cameraThrottled)
        assertFalse(afterDwell.disableCamera6Dof)
    }

    @Test
    fun thermalGovernorStatusAndDisabledBypass() {
        val gov = ThermalGovernor()

        // thermalStatus >= 1 -> 0 fps & disableCamera6Dof even if skin temp is low
        val statusHot = gov.evaluate(
            nowMs = 1_000L,
            headroom = 0.40f,
            thermalStatus = 1,
            batTempC = 32.0f,
            connected = true,
            skinTempC = 35.0f,
            cameraActive = true,
        )
        assertEquals(0, statusHot.cameraMaxFps)
        assertTrue(statusHot.cameraThrottled)
        assertTrue(statusHot.disableCamera6Dof)

        // enabled == false bypasses all throttling
        gov.enabled = false
        val bypassed = gov.evaluate(
            nowMs = 2_000L,
            headroom = 0.99f,
            thermalStatus = 3,
            batTempC = 45.0f,
            connected = true,
            skinTempC = 46.0f,
            cameraActive = true,
        )
        assertEquals(20, bypassed.cameraMaxFps)
        assertFalse(bypassed.cameraThrottled)
        assertFalse(bypassed.disableCamera6Dof)
    }

    @Test
    fun imaAdpcmMonoEncoderMatchesWireFormatAndRoundTrips() {
        assertEquals(89, ImaAdpcmMonoEncoder.STEP_TABLE.size)
        assertEquals(0, ImaAdpcmMonoEncoder.encode(ShortArray(0)).size)

        val samples = ShortArray(MicUplink.CHUNK_SAMPLES) { i ->
            (sin(i * 0.14) * 14000.0).toInt().toShort()
        }
        val encoded = ImaAdpcmMonoEncoder.encode(samples)
        assertEquals(4 + 320, encoded.size)

        val hdr = ByteBuffer.wrap(encoded, 0, 4).order(ByteOrder.LITTLE_ENDIAN)
        val initPred = hdr.short.toInt()
        val initIdx = hdr.get().toInt() and 0xFF
        val reserved = hdr.get().toInt() and 0xFF
        assertEquals(samples[0].toInt(), initPred)
        assertTrue(initIdx in 0..88)
        assertEquals(0, reserved)

        // Verify low-then-high nibble decode matches reference round-trip (4-bit IMA-ADPCM ~0.7% FS quantization)
        val decoded = ImaAdpcmMonoEncoder.decode(encoded)
        assertEquals(MicUplink.CHUNK_SAMPLES, decoded.size)
        var errSum = 0L
        for (i in samples.indices) {
            errSum += abs(decoded[i].toInt() - samples[i].toInt())
        }
        val meanErr = errSum.toDouble() / samples.size
        assertTrue("ADPCM mono mean error too high: $meanErr", meanErr < 150.0)

        // Verify low-nibble-first byte packing on a step input
        val stepPcm = shortArrayOf(0, 1000)
        val stepEnc = ImaAdpcmMonoEncoder.encode(stepPcm)
        assertEquals(5, stepEnc.size)
        val packedByte = stepEnc[4].toInt() and 0xFF
        assertEquals(0, packedByte and 0x0F) // sample 0 == pred -> nibble 0 in low nibble
        assertTrue((packedByte ushr 4) and 0x0F != 0) // sample 1 > pred -> non-zero in high nibble
    }

    @Test
    fun voiceEnergyVad600MsHangoverAndSilenceDrop() {
        val vad = VoiceEnergyVad(speechThreshold = 0.02f, hangoverMs = 600L)
        assertEquals(600L, vad.hangoverMs)

        val silent = ShortArray(640) { 0 }
        val speech = ShortArray(640) { i -> (sin(i * 0.2) * 8000.0).toInt().toShort() }

        val s0 = vad.process(silent, nowMs = 100L)
        assertFalse(s0.active)
        assertFalse(s0.justEnded)

        val sp1 = vad.process(speech, nowMs = 200L)
        assertTrue(sp1.active)
        assertFalse(sp1.justEnded)
        assertTrue(sp1.rms > 0.02f)

        // Silence within 600 ms hangover stays active
        val tail1 = vad.process(silent, nowMs = 500L)
        assertTrue(tail1.active)
        assertFalse(tail1.justEnded)

        val tail2 = vad.process(silent, nowMs = 799L)
        assertTrue(tail2.active)
        assertFalse(tail2.justEnded)

        // Hangover expires at 200 + 600 = 800 ms -> emits justEnded once
        val end = vad.process(silent, nowMs = 800L)
        assertFalse(end.active)
        assertTrue(end.justEnded)

        // Subsequent silence does not re-fire justEnded
        val s2 = vad.process(silent, nowMs = 840L)
        assertFalse(s2.active)
        assertFalse(s2.justEnded)
    }

    @Test
    fun computeLumaDimWarningHysteresis() {
        val sm = LumaDimStateMachine()

        // Bright start
        assertFalse(sm.computeLumaDimWarning(0.45f, 0L))

        // Dim < 0.14f must persist for >= 2000 ms
        assertFalse(sm.computeLumaDimWarning(0.10f, 1_000L))
        assertFalse(sm.computeLumaDimWarning(0.12f, 2_999L))
        assertTrue(sm.computeLumaDimWarning(0.13f, 3_000L))

        // Deadband [0.14f, 0.18f) holds dimRoom = true indefinitely
        assertTrue(sm.computeLumaDimWarning(0.15f, 4_000L))
        assertTrue(sm.computeLumaDimWarning(0.179f, 10_000L))

        // Bright >= 0.18f must persist for >= 2000 ms to clear
        assertTrue(sm.computeLumaDimWarning(0.20f, 11_000L))
        assertTrue(sm.computeLumaDimWarning(0.18f, 12_999L))
        assertFalse(sm.computeLumaDimWarning(0.18f, 13_000L))
    }

    @Test
    fun gray8HeaderAndSubsamplingLayoutMatchesProtocol() {
        val srcW = 240
        val srcH = 180
        val buf = ByteBuffer.allocate(srcW * srcH)
        for (y in 0 until srcH) {
            for (x in 0 until srcW) {
                buf.put(((x + y) and 0xFF).toByte())
            }
        }
        buf.rewind()

        val out = PhoneCameraPipeline.encodeGray8HeaderAndY(
            yPlane = buf,
            srcW = srcW,
            srcH = srcH,
            rowStride = srcW,
            pixelStride = 1,
        )
        assertEquals(4 + 160 * 120, out.size)
        val hdr = ByteBuffer.wrap(out, 0, 4).order(ByteOrder.LITTLE_ENDIAN)
        assertEquals(160, hdr.short.toInt() and 0xFFFF)
        assertEquals(120, hdr.short.toInt() and 0xFFFF)
    }

    @Test
    fun uplinkSendQueueIsolatesCameraFromMicAndPreservesEndFlag() {
        val q = UplinkSendQueue(camCapacity = 2, micCapacity = 64)
        assertTrue(q.isEmpty())

        // Enqueue mic packets including END, then flood with camera frames
        val m1 = byteArrayOf(1)
        val m2 = byteArrayOf(2)
        val mEnd = byteArrayOf(3)
        q.enqueue(Protocol.UPLINK_KIND_MIC_ADPCM, 0, m1)
        q.enqueue(Protocol.UPLINK_KIND_MIC_PCM16, 0, m2)
        q.enqueue(Protocol.UPLINK_KIND_MIC_ADPCM, Protocol.UPLINK_FLAG_END, mEnd)

        for (i in 0 until 20) {
            val kind = if (i % 2 == 0) Protocol.UPLINK_KIND_CAM_JPEG else Protocol.UPLINK_KIND_CAM_GRAY8
            q.enqueue(kind, 0, byteArrayOf(i.toByte()))
        }
        assertEquals(3, q.micSize)
        assertEquals(2, q.camSize)

        val drainedMic = ArrayList<ByteArray>()
        q.drainMic(drainedMic)
        assertEquals(3, drainedMic.size)
        assertEquals(1, drainedMic[0][0].toInt())
        assertEquals(2, drainedMic[1][0].toInt())
        assertEquals(3, drainedMic[2][0].toInt())
        assertEquals(0, q.micSize)

        // Camera mailbox returns the latest frame (19) and clears camQueue
        val latestCam = q.pollLatestCam()
        assertEquals(19, latestCam!![0].toInt())
        assertEquals(0, q.camSize)
        assertTrue(q.isEmpty())

        // Fill micQueue to capacity (64) with 63 non-END + 1 END, then overflow with non-END
        for (i in 0 until 63) {
            q.enqueue(Protocol.UPLINK_KIND_MIC_ADPCM, 0, byteArrayOf(i.toByte()))
        }
        q.enqueue(Protocol.UPLINK_KIND_MIC_ADPCM, Protocol.UPLINK_FLAG_END, byteArrayOf(99))
        assertEquals(64, q.micSize)

        // Incoming non-END when full is dropped; END is NOT evicted
        q.enqueue(Protocol.UPLINK_KIND_MIC_ADPCM, 0, byteArrayOf(100))
        assertEquals(64, q.micSize)

        // Incoming END when full drops the newest non-END (index 62 -> value 62), preserving previous END (99) and new END (101)
        q.enqueue(Protocol.UPLINK_KIND_MIC_ADPCM, Protocol.UPLINK_FLAG_END, byteArrayOf(101))
        assertEquals(64, q.micSize)

        val fullDrained = ArrayList<ByteArray>()
        q.drainMic(fullDrained)
        assertEquals(64, fullDrained.size)
        assertEquals(0, fullDrained[0][0].toInt())
        assertEquals(61, fullDrained[61][0].toInt())
        assertEquals(99, fullDrained[62][0].toInt())
        assertEquals(101, fullDrained[63][0].toInt())
    }

    @Test
    fun resolvePassthroughBlendCoversAllModesAndPrecedence() {
        // Off -> 0f, mode 0
        val off = resolvePassthroughBlend(phonePeek = false, camMix = 0f, camBackdrop = false, pcImmersion = 0.3f)
        assertEquals(0f, off.first, 1e-4f)
        assertEquals(0, off.second)

        // phonePeek with default camMix -> 0.85f, mode 1
        val peekDefault = resolvePassthroughBlend(phonePeek = true, camMix = 0.005f, camBackdrop = true, pcImmersion = 0.2f)
        assertEquals(0.85f, peekDefault.first, 1e-4f)
        assertEquals(1, peekDefault.second)

        // phonePeek with explicit camMix > 0.01f -> camMix, mode 1
        val peekCustom = resolvePassthroughBlend(phonePeek = true, camMix = 0.42f, camBackdrop = false, pcImmersion = 0f)
        assertEquals(0.42f, peekCustom.first, 1e-4f)
        assertEquals(1, peekCustom.second)

        // camMix > 0.01f without phonePeek -> camMix, mode 1 (overrides camBackdrop)
        val mixOnly = resolvePassthroughBlend(phonePeek = false, camMix = 0.65f, camBackdrop = true, pcImmersion = 0f)
        assertEquals(0.65f, mixOnly.first, 1e-4f)
        assertEquals(1, mixOnly.second)

        // camMix clamped to [0, 1]
        val mixClamped = resolvePassthroughBlend(phonePeek = false, camMix = 1.5f, camBackdrop = false, pcImmersion = 0f)
        assertEquals(1.0f, mixClamped.first, 1e-4f)
        assertEquals(1, mixClamped.second)

        // camBackdrop -> (1 - pcImmersion) clamped to [0, 0.90f], mode 0
        val bd0 = resolvePassthroughBlend(phonePeek = false, camMix = 0f, camBackdrop = true, pcImmersion = 0f)
        assertEquals(0.90f, bd0.first, 1e-4f)
        assertEquals(0, bd0.second)

        val bdHalf = resolvePassthroughBlend(phonePeek = false, camMix = 0f, camBackdrop = true, pcImmersion = 0.50f)
        assertEquals(0.50f, bdHalf.first, 1e-4f)
        assertEquals(0, bdHalf.second)

        val bdFull = resolvePassthroughBlend(phonePeek = false, camMix = 0f, camBackdrop = true, pcImmersion = 1.0f)
        assertEquals(0.0f, bdFull.first, 1e-4f)
        assertEquals(0, bdFull.second)
    }
}
