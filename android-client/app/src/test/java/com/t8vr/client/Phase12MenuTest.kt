package com.t8vr.client

import com.t8vr.client.menu.screens.P0Screens
import com.t8vr.client.menu.screens.P1Screens
import com.t8vr.client.menu.state.MenuEvent
import com.t8vr.client.menu.state.MenuSnapshot
import com.t8vr.client.menu.state.MenuStateStore
import com.t8vr.client.menu.state.ScreenId
import com.t8vr.client.menu.state.SettingsTab
import com.t8vr.client.menu.state.WindowSlotState
import com.t8vr.client.menu.ui.Widget
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.sin

class Phase12MenuTest {

    private fun assertWidgetsFitAndNonOverlapping(widgets: List<Widget>, panelW: Float, panelH: Float, pitchDeg: Float) {
        val left = -panelW * 0.5f
        val right = panelW * 0.5f
        val bottom = pitchDeg - panelH * 0.5f
        val top = pitchDeg + panelH * 0.5f
        for (w in widgets) {
            val wl = w.xDeg - w.wDeg * 0.5f
            val wr = w.xDeg + w.wDeg * 0.5f
            val wb = w.yDeg - w.hDeg * 0.5f
            val wt = w.yDeg + w.hDeg * 0.5f
            assertTrue("Widget ${w.id} left out of bounds ($wl < $left)", wl >= left + 0.1f)
            assertTrue("Widget ${w.id} right out of bounds ($wr > $right)", wr <= right - 0.1f)
            assertTrue("Widget ${w.id} bottom out of bounds ($wb < $bottom)", wb >= bottom + 0.1f)
            assertTrue("Widget ${w.id} top out of bounds ($wt > $top)", wt <= top - 0.1f)
        }
        for (i in widgets.indices) {
            for (j in i + 1 until widgets.size) {
                val a = widgets[i]
                val b = widgets[j]
                val al = a.xDeg - a.wDeg * 0.5f
                val ar = a.xDeg + a.wDeg * 0.5f
                val ab = a.yDeg - a.hDeg * 0.5f
                val at = a.yDeg + a.hDeg * 0.5f
                val bl = b.xDeg - b.wDeg * 0.5f
                val br = b.xDeg + b.wDeg * 0.5f
                val bb = b.yDeg - b.hDeg * 0.5f
                val bt = b.yDeg + b.hDeg * 0.5f
                val overlapX = al < br - 0.1f && ar > bl + 0.1f
                val overlapY = ab < bt - 0.1f && at > bb + 0.1f
                assertTrue("Widgets ${a.id} and ${b.id} overlap", !(overlapX && overlapY))
            }
        }
    }

    @Test
    fun imaAdpcmDecoderMatchesReferenceEncode() {
        val frames = 240
        val pcm = ShortArray(frames * 2)
        for (i in 0 until frames) {
            pcm[i * 2] = (sin(i * 0.0576) * 12000.0).toInt().toShort()
            pcm[i * 2 + 1] = (cos(i * 0.0432) * 9000.0).toInt().toShort()
        }

        val indexTable = intArrayOf(-1, -1, -1, -1, 2, 4, 6, 8, -1, -1, -1, -1, 2, 4, 6, 8)
        val stepTable = intArrayOf(
            7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 19, 21, 23, 25, 28, 31, 34, 37, 41, 45,
            50, 55, 60, 66, 73, 80, 88, 97, 107, 118, 130, 143, 157, 173, 190, 209, 230, 253, 279, 307,
            337, 371, 408, 449, 494, 544, 598, 658, 724, 796, 876, 963, 1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066,
            2272, 2499, 2749, 3024, 3327, 3660, 4026, 4428, 4871, 5358, 5894, 6484, 7132, 7845, 8630, 9493, 10442, 11487, 12635, 13899,
            15289, 16818, 18500, 20350, 22385, 24623, 27086, 29794, 32767,
        )

        var lp = pcm[0].toInt()
        var rp = pcm[1].toInt()
        val dl = abs(pcm[2].toInt() - lp)
        val dr = abs(pcm[3].toInt() - rp)
        var li = 0
        var ri = 0
        while (li < 88 && stepTable[li] < dl) li++
        while (ri < 88 && stepTable[ri] < dr) ri++
        val packet = ByteArray(8 + frames)
        val hdr = ByteBuffer.wrap(packet, 0, 8).order(ByteOrder.LITTLE_ENDIAN)
        hdr.putShort(lp.toShort()).put(li.toByte()).put(0)
        hdr.putShort(rp.toShort()).put(ri.toByte()).put(0)

        fun encSample(s: Int, pIn: Int, iIn: Int): Triple<Int, Int, Int> {
            val step = stepTable[iIn]
            var diff = s - pIn
            var nib = 0
            if (diff < 0) {
                nib = 8
                diff = -diff
            }
            var delta = step shr 3
            if (diff >= step) { nib = nib or 4; diff -= step; delta += step }
            if (diff >= (step shr 1)) { nib = nib or 2; diff -= step shr 1; delta += step shr 1 }
            if (diff >= (step shr 2)) { nib = nib or 1; delta += step shr 2 }
            val pOut = (if ((nib and 8) != 0) pIn - delta else pIn + delta).coerceIn(-32768, 32767)
            val iOut = (iIn + indexTable[nib]).coerceIn(0, 88)
            return Triple(nib, pOut, iOut)
        }

        val expected = ShortArray(frames * 2)
        for (i in 0 until frames) {
            val (nl, pL, iL) = encSample(pcm[i * 2].toInt(), lp, li)
            val (nr, pR, iR) = encSample(pcm[i * 2 + 1].toInt(), rp, ri)
            lp = pL; li = iL
            rp = pR; ri = iR
            expected[i * 2] = lp.toShort()
            expected[i * 2 + 1] = rp.toShort()
            packet[8 + i] = ((nl and 0xF) or ((nr and 0xF) shl 4)).toByte()
        }

        val decoded = ImaAdpcmDecoder.decodeStereo(packet)
        assertEquals(frames * 2, decoded.size)
        var errSum = 0L
        for (i in decoded.indices) {
            assertEquals("Decoder diverged from encoder predictor at sample $i", expected[i], decoded[i])
            errSum += abs(decoded[i] - pcm[i])
        }
        val meanErr = errSum.toDouble() / decoded.size
        assertTrue("ADPCM mean error too high: $meanErr", meanErr < 60.0)
    }

    @Test
    fun protocolClockSyncPackLayoutIs32Bytes() {
        val out = ByteArray(Protocol.SYNC_PACKET_BYTES)
        Protocol.packClockSync(out, seq = 9, t1ClientNs = 123456789L, t2HostNs = 222L, t3HostNs = 333L)
        val buf = ByteBuffer.wrap(out).order(ByteOrder.LITTLE_ENDIAN)
        assertEquals(Protocol.SYNC_MAGIC, buf.int)
        assertEquals(9, buf.int)
        assertEquals(123456789L, buf.long)
        assertEquals(222L, buf.long)
        assertEquals(333L, buf.long)
    }

    @Test
    fun lutRgba8EncodingPreservesSubpixelCoordinates() {
        val pts = VrGlRenderer.generateRadialLutMesh(17, 0.34f, 0.08f, 0.94f, 1.08f, -1f)
        val rgba = VrGlRenderer.encodeLutRgba8(17, pts)
        assertEquals(17 * 17 * 4, rgba.size)
        for (i in 0 until 17 * 17) {
            val uHi = rgba[i * 4].toInt() and 0xFF
            val uLo = rgba[i * 4 + 1].toInt() and 0xFF
            val vHi = rgba[i * 4 + 2].toInt() and 0xFF
            val vLo = rgba[i * 4 + 3].toInt() and 0xFF
            val uDec = ((uHi * 256 + uLo) / 65535f) * 2f - 0.5f
            val vDec = ((vHi * 256 + vLo) / 65535f) * 2f - 0.5f
            assertTrue(abs(uDec - pts[i * 2]) < 1e-4f)
            assertTrue(abs(vDec - pts[i * 2 + 1]) < 1e-4f)
        }
    }

    @Test
    fun phase12ScreensFitAndDispatchEventsCleanly() {
        val store = MenuStateStore()
        val snap = MenuSnapshot(
            pcMode = "desktop",
            pcFormat = "ultrawide",
            windowCaptureAvailable = true,
            windowSlots = listOf(
                WindowSlotState(0, "w0", "Terminal", 1.0f, true, -48f, 0f, 2.1f),
                WindowSlotState(1, "w1", "Browser", 1.05f, true, 0f, 10f, 2.0f),
                WindowSlotState(2),
            ),
            spatialAudio = true,
            audioOutput = "phone",
            recording = false,
            lensPreset = "aspheric_42mm",
            lutEnabled = true,
            clockRttMs = 2.4f,
        )
        store.snapshot = snap
        val events = mutableListOf<MenuEvent>()

        // Lens settings tab
        store.openScreen(ScreenId.SETTINGS)
        store.switchTab(SettingsTab.LENS)
        val lensBuilt = P0Screens.build(store, 100L, 0L, 0L, 0f) { events.add(it) }
        assertWidgetsFitAndNonOverlapping(lensBuilt.widgets.filter { it.id != "st:tabs" }, lensBuilt.widthDeg, lensBuilt.heightDeg, lensBuilt.pitchDeg)
        lensBuilt.widgets.first { it.id == "st:lens_preset" }.onPress()
        lensBuilt.widgets.first { it.id == "st:lut" }.onPress()

        // System settings tab
        store.switchTab(SettingsTab.SYSTEM)
        val sysBuilt = P0Screens.build(store, 100L, 0L, 0L, 0f) { events.add(it) }
        assertWidgetsFitAndNonOverlapping(sysBuilt.widgets.filter { it.id != "st:tabs" }, sysBuilt.widthDeg, sysBuilt.heightDeg, sysBuilt.pitchDeg)
        sysBuilt.widgets.first { it.id == "st:clip" }.onPress()
        sysBuilt.widgets.first { it.id == "st:rec" }.onPress()
        sysBuilt.widgets.first { it.id == "st:spatial_audio" }.onPress()
        sysBuilt.widgets.first { it.id == "st:audio_out" }.onPress()

        // ModeSwitcher (Ultrawide)
        store.openScreen(ScreenId.MODE_SWITCHER)
        val modeBuilt = P0Screens.build(store, 100L, 0L, 0L, 0f) { events.add(it) }
        assertWidgetsFitAndNonOverlapping(modeBuilt.widgets, modeBuilt.widthDeg, modeBuilt.heightDeg, modeBuilt.pitchDeg)
        modeBuilt.widgets.first { it.id == "md:ultrawide" }.onPress()

        // WindowsManager (Place Here, Panorama 3x, Reset Pos)
        store.openScreen(ScreenId.WINDOWS_MANAGER)
        val winBuilt = P0Screens.build(store, 100L, 0L, 0L, 0f) { events.add(it) }
        assertWidgetsFitAndNonOverlapping(winBuilt.widgets, winBuilt.widthDeg, winBuilt.heightDeg, winBuilt.pitchDeg)
        winBuilt.widgets.first { it.id == "wm:place" }.onPress()
        winBuilt.widgets.first { it.id == "wm:pano" }.onPress()
        winBuilt.widgets.first { it.id == "wm:resetpos" }.onPress()

        assertTrue(events.contains(MenuEvent.CycleLensPreset))
        assertTrue(events.contains(MenuEvent.ToggleLut))
        assertTrue(events.contains(MenuEvent.SyncClipboard(true)))
        assertTrue(events.contains(MenuEvent.ToggleRecord))
        assertTrue(events.contains(MenuEvent.ToggleSpatialAudio))
        assertTrue(events.contains(MenuEvent.CycleAudioOutput))
        assertTrue(events.contains(MenuEvent.ToggleUltrawide))
        assertTrue(events.any { it is MenuEvent.WindowOp && it.op == "move_to_gaze" })
        assertTrue(events.any { it is MenuEvent.WindowOp && it.op == "preset_panorama" })
        assertTrue(events.any { it is MenuEvent.WindowOp && it.op == "reset_layout" })
    }
}
