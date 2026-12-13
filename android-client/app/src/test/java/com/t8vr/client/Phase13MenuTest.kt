package com.t8vr.client

import android.view.Surface
import com.t8vr.client.menu.input.FocusNav
import com.t8vr.client.menu.motion.SpringSet
import com.t8vr.client.menu.render.Batch
import com.t8vr.client.menu.screens.P0Screens
import com.t8vr.client.menu.state.MenuEvent
import com.t8vr.client.menu.state.MenuSnapshot
import com.t8vr.client.menu.state.MenuStateStore
import com.t8vr.client.menu.state.ScreenId
import com.t8vr.client.menu.state.SettingsTab
import com.t8vr.client.menu.text.BitmapTextAtlas
import com.t8vr.client.menu.text.IconAtlas
import com.t8vr.client.menu.text.IconGlyph
import com.t8vr.client.menu.tokens.UiTokens
import com.t8vr.client.menu.ui.ButtonWidget
import com.t8vr.client.menu.ui.ListRowWidget
import com.t8vr.client.menu.ui.SliderWidget
import com.t8vr.client.menu.ui.ToggleWidget
import com.t8vr.client.menu.ui.UiBuildContext
import com.t8vr.client.menu.ui.Widget
import com.t8vr.client.menu.ui.WidgetSprings
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import sun.misc.Unsafe
import java.io.File
import kotlin.math.abs
import kotlin.math.min

class Phase13MenuTest {

    private fun allocTestBuildContext(batch: Batch): UiBuildContext {
        val unsafeField = Unsafe::class.java.getDeclaredField("theUnsafe").apply { isAccessible = true }
        val unsafe = unsafeField.get(null) as Unsafe

        val textAtlas = unsafe.allocateInstance(BitmapTextAtlas::class.java) as BitmapTextAtlas
        val cacheField = BitmapTextAtlas::class.java.getDeclaredField("slotCache").apply { isAccessible = true }
        cacheField.set(
            textAtlas,
            object : HashMap<String, BitmapTextAtlas.TextSlot>() {
                override fun get(key: String): BitmapTextAtlas.TextSlot {
                    val parts = key.split("|")
                    val text = parts.firstOrNull().orEmpty()
                    val sizeDeg = (parts.getOrNull(1)?.toIntOrNull() ?: 17) / 10f
                    val maxW = (parts.getOrNull(4)?.toIntOrNull() ?: 100) / 10f
                    val estW = min(maxW, (text.length * sizeDeg * 0.58f).coerceAtLeast(1.2f))
                    return BitmapTextAtlas.TextSlot(0f, 0f, 0.1f, 0.1f, estW, sizeDeg * 1.25f)
                }
            },
        )

        val iconAtlas = unsafe.allocateInstance(IconAtlas::class.java) as IconAtlas
        val glyphsField = IconAtlas::class.java.getDeclaredField("glyphs").apply { isAccessible = true }
        glyphsField.set(iconAtlas, HashMap<String, IconGlyph>())

        return UiBuildContext(
            tokens = UiTokens.defaults(),
            batch = batch,
            textAtlas = textAtlas,
            iconAtlas = iconAtlas,
            springs = SpringSet(),
            springCache = HashMap<String, WidgetSprings>(),
        )
    }

    private fun extractTextQuadXSpans(batch: Batch): List<Pair<Float, Float>> {
        val spans = ArrayList<Pair<Float, Float>>()
        var v = 0
        while (v + 3 < batch.vertexCount) {
            val kind = batch.vData[v * Batch.FLOATS_PER_VERTEX + 9]
            if (abs(kind - Batch.KIND_TEXT) < 0.01f) {
                var minX = Float.POSITIVE_INFINITY
                var maxX = Float.NEGATIVE_INFINITY
                for (k in 0 until 4) {
                    val ax = batch.vData[(v + k) * Batch.FLOATS_PER_VERTEX]
                    if (ax < minX) minX = ax
                    if (ax > maxX) maxX = ax
                }
                spans.add(minX to maxX)
                v += 4
            } else {
                v += 1
            }
        }
        return spans
    }

    private fun assertWidgetsFitAndNonOverlapping(
        widgets: List<Widget>,
        panelW: Float,
        panelH: Float,
        pitchDeg: Float,
    ) {
        val left = -panelW * 0.5f
        val right = panelW * 0.5f
        val bottom = pitchDeg - panelH * 0.5f
        val top = pitchDeg + panelH * 0.5f
        for (w in widgets) {
            val wl = w.xDeg - w.wDeg * 0.5f
            val wr = w.xDeg + w.wDeg * 0.5f
            val wb = w.yDeg - w.hDeg * 0.5f
            val wt = w.yDeg + w.hDeg * 0.5f
            assertTrue("Widget ${w.id} left out of bounds ($wl < $left)", wl >= left - 0.01f)
            assertTrue("Widget ${w.id} right out of bounds ($wr > $right)", wr <= right + 0.01f)
            assertTrue("Widget ${w.id} bottom out of bounds ($wb < $bottom)", wb >= bottom - 0.01f)
            assertTrue("Widget ${w.id} top out of bounds ($wt > $top)", wt <= top + 0.01f)
        }
        for (i in widgets.indices) {
            for (j in i + 1 until widgets.size) {
                val a = widgets[i]
                val b = widgets[j]
                if (a.id.startsWith("st:tabs") && b.id.startsWith("st:tabs")) continue
                if (a.id.startsWith("cc:env") && b.id.startsWith("cc:env")) continue
                val overlapX = abs(a.xDeg - b.xDeg) < (a.wDeg + b.wDeg) * 0.5f - 0.05f
                val overlapY = abs(a.yDeg - b.yDeg) < (a.hDeg + b.hDeg) * 0.5f - 0.05f
                assertFalse("Widgets ${a.id} and ${b.id} overlap", overlapX && overlapY)
            }
        }
    }

    @Test
    fun phase13MenuStateDefaultsAreOffAndIdle() {
        val snap = MenuSnapshot()
        assertEquals("off", snap.voiceMode)
        assertEquals("unavailable", snap.voiceBackend)
        assertEquals("", snap.lastVoiceText)
        assertEquals(0, snap.voiceSeq)
        assertEquals("", snap.voiceUiAction)
        assertEquals("", snap.voiceSearchQuery)
        assertFalse(snap.peek)
        assertEquals(0f, snap.camMix, 1e-4f)
        assertFalse(snap.camBackdrop)
        assertFalse(snap.handPinch)
        assertFalse(snap.cam6dof)
        assertFalse(snap.cam6dofTracking)
        assertEquals("", snap.cam6dofFallback)
        assertEquals(0, snap.camFps)
        assertTrue(snap.skinTempC.isNaN())
        assertFalse(snap.dimRoom)

        assertEquals(5, SettingsTab.entries.size)
        assertEquals(4, SettingsTab.SENSORS.ordinal)
        assertEquals("Sensors", SettingsTab.SENSORS.title)

        // Baseline defaults preserved
        assertTrue(snap.use60Hz)
        assertEquals(71.5f, snap.ipdMm, 1e-4f)
        assertEquals(0.87f, snap.zoom, 1e-4f)
        assertEquals(30f, snap.pcMbps, 1e-4f)
    }

    @Test
    fun controlCenterHeaderVoiceAndPeekNonOverlapAndEvents() {
        val events = ArrayList<MenuEvent>()
        val store = MenuStateStore().apply {
            openScreen(ScreenId.CONTROL_CENTER)
            snapshot = MenuSnapshot(
                pcEnvironment = "studio",
                windowCaptureAvailable = true,
                fps = 60f,
                batTempC = 32.4f,
                batteryPct = 88,
            )
        }
        val cc = P0Screens.build(store, 100L, 0L, 0L, 0f) { events.add(it) }
        assertWidgetsFitAndNonOverlapping(
            cc.widgets.filter { it.id != "cc:env" },
            cc.widthDeg,
            cc.heightDeg,
            cc.pitchDeg,
        )

        val voiceBtn = cc.widgets.first { it.id == "cc:voice" } as ButtonWidget
        val peekBtn = cc.widgets.first { it.id == "cc:peek" } as ButtonWidget
        val closeBtn = cc.widgets.first { it.id == "cc:close" } as ButtonWidget
        assertEquals(18.4f, voiceBtn.xDeg, 1e-4f)
        assertEquals(4.4f, voiceBtn.wDeg, 1e-4f)
        assertEquals(4.4f, voiceBtn.hDeg, 1e-4f)
        assertEquals("volume-2", voiceBtn.iconName)
        assertFalse(voiceBtn.selected)

        assertEquals(23.6f, peekBtn.xDeg, 1e-4f)
        assertEquals(4.4f, peekBtn.wDeg, 1e-4f)
        assertEquals(4.4f, peekBtn.hDeg, 1e-4f)
        assertEquals("eye", peekBtn.iconName)
        assertFalse(peekBtn.selected)

        assertEquals(29.0f, closeBtn.xDeg, 1e-4f)

        // Verify header text labels ("Control Center" and statusStr) do not overlap each other or cc:voice
        val batch = Batch(maxQuads = 128)
        val ctx = allocTestBuildContext(batch)
        cc.drawPanelChrome(ctx)
        val textSpans = extractTextQuadXSpans(batch)
        assertTrue(textSpans.size >= 2)
        val titleSpan = textSpans[0]
        val statusSpan = textSpans[1]
        val voiceLeft = voiceBtn.xDeg - voiceBtn.wDeg * 0.5f
        assertTrue("Title [${titleSpan.first}..${titleSpan.second}] overlaps status [${statusSpan.first}..${statusSpan.second}]", titleSpan.second <= statusSpan.first - 0.1f)
        assertTrue("Status [${statusSpan.first}..${statusSpan.second}] overlaps cc:voice [$voiceLeft..]", statusSpan.second <= voiceLeft - 0.1f)

        voiceBtn.onPress()
        peekBtn.onPress()
        assertTrue(events.contains(MenuEvent.ToggleQuickVoice))
        assertTrue(events.contains(MenuEvent.SetPeek(true)))

        events.clear()
        store.snapshot = store.snapshot.copy(voiceMode = "ptt", peek = true)
        val ccActive = P0Screens.build(store, 100L, 0L, 0L, 0f) { events.add(it) }
        val voiceActive = ccActive.widgets.first { it.id == "cc:voice" } as ButtonWidget
        val peekActive = ccActive.widgets.first { it.id == "cc:peek" } as ButtonWidget
        assertTrue(voiceActive.selected)
        assertTrue(peekActive.selected)
        peekActive.onPress()
        assertTrue(events.contains(MenuEvent.SetPeek(false)))

        // Existing Control Center D-pad routes stay intact
        val pts = ArrayList<FocusPoint>()
        cc.widgets.forEach { it.collectFocusPoints(pts) }
        val nav = FocusNav()
        nav.reset(cc.defaultFocusId)
        assertEquals("cc:recenter", nav.focusedId)
        assertEquals("cc:apps", nav.move(pts, 0, -1, 0f, 0f))
        assertEquals("cc:library", nav.move(pts, +1, 0, 0f, 0f))
        assertEquals("cc:env:seg:0", nav.move(pts, 0, -1, 0f, 0f))
        assertEquals("cc:env:seg:1", nav.move(pts, +1, 0, 0f, 0f))
        assertEquals("cc:env:seg:2", nav.move(pts, +1, 0, 0f, 0f))
        assertEquals("cc:ws_mode", nav.move(pts, 0, +1, 0f, 0f))
        assertEquals("cc:windows", nav.move(pts, -1, 0, 0f, 0f))
        assertEquals("cc:library", nav.move(pts, -1, 0, 0f, 0f))
    }

    @Test
    fun sensorsTabLayoutNonOverlapIconsAndEvents() {
        val events = ArrayList<MenuEvent>()
        val store = MenuStateStore().apply {
            openScreen(ScreenId.SETTINGS)
            switchTab(SettingsTab.SENSORS)
            snapshot = MenuSnapshot(
                voiceMode = "off",
                peek = false,
                camMix = 0.25f,
                camBackdrop = false,
                handPinch = false,
                cam6dof = false,
                cam6dofTracking = false,
                camFps = 0,
                batTempC = 32.0f,
                skinTempC = Float.NaN,
            )
        }
        val built = P0Screens.build(store, 100L, 0L, 0L, 0f) { events.add(it) }
        assertEquals(68f, built.widthDeg, 1e-4f)
        assertEquals(49f, built.heightDeg, 1e-4f)
        assertEquals(-3f, built.pitchDeg, 1e-4f)
        assertEquals("st:voice_mode", built.defaultFocusId)

        assertWidgetsFitAndNonOverlapping(
            built.widgets.filter { it.id != "st:tabs" },
            built.widthDeg,
            built.heightDeg,
            built.pitchDeg,
        )

        // Verify 5-tab bar wiring
        built.widgets.first { it.id == "st:tabs:seg:4" }.onPress()
        assertTrue(events.contains(MenuEvent.SelectSettingsTab(SettingsTab.SENSORS)))
        events.clear()

        // Verify Lucide icon names exist in lucide.json if accessible from test working dir
        val lucideFile = listOf(
            File("src/main/assets/ui/icons/lucide.json"),
            File("app/src/main/assets/ui/icons/lucide.json"),
        ).firstOrNull { it.isFile }
        val validIcons = lucideFile?.let { file ->
            Regex("\"([a-z0-9-]+)\"\\s*:\\s*\\{\\s*\"x\"").findAll(file.readText())
                .map { it.groupValues[1] }
                .toSet()
        }

        val voiceRow = built.widgets.first { it.id == "st:voice_mode" } as ListRowWidget
        val peekToggle = built.widgets.first { it.id == "st:peek" } as ToggleWidget
        val camMixSlider = built.widgets.first { it.id == "st:cam_mix" } as SliderWidget
        val camMixDec = built.widgets.first { it.id == "st:cam_mix:dec" }
        val camMixInc = built.widgets.first { it.id == "st:cam_mix:inc" }
        val camImmToggle = built.widgets.first { it.id == "st:cam_imm" } as ToggleWidget
        val handPinchToggle = built.widgets.first { it.id == "st:hand_pinch" } as ToggleWidget
        val cam6DofToggle = built.widgets.first { it.id == "st:cam_6dof" } as ToggleWidget
        val recenterBtn = built.widgets.first { it.id == "st:cam_recenter" } as ButtonWidget
        val statusRow = built.widgets.first { it.id == "st:cam_status" } as ListRowWidget

        assertEquals("Off", voiceRow.trailingText)
        assertFalse(voiceRow.trailingChevron)
        assertEquals("25%", camMixSlider.valueText)
        assertFalse(statusRow.trailingChevron)
        assertEquals("Cam / Skin", statusRow.title)
        assertEquals("0fps · 34°C · 3DoF", statusRow.trailingText)

        if (validIcons != null) {
            assertTrue("Failed to parse icons from lucide.json", validIcons.isNotEmpty())
            listOfNotNull(
                voiceRow.iconName,
                peekToggle.iconName,
                camImmToggle.iconName,
                handPinchToggle.iconName,
                cam6DofToggle.iconName,
                recenterBtn.iconName,
                statusRow.iconName,
                "volume-2",
                "eye",
            ).forEach { icon ->
                assertTrue("Missing Lucide glyph '$icon'", icon in validIcons)
            }
        }

        // Dispatch events from all st:* controls
        voiceRow.onPress()
        peekToggle.onPress()
        camMixInc.onPress()
        camMixDec.onPress()
        camImmToggle.onPress()
        handPinchToggle.onPress()
        cam6DofToggle.onPress()
        recenterBtn.onPress()

        assertTrue(events.contains(MenuEvent.SetVoiceMode("ptt")))
        assertTrue(events.contains(MenuEvent.SetPeek(true)))
        assertTrue(events.any { it is MenuEvent.SetCamMix && abs(it.value - 0.35f) < 1e-4f })
        assertTrue(events.any { it is MenuEvent.SetCamMix && abs(it.value - 0.15f) < 1e-4f })
        assertTrue(events.contains(MenuEvent.SetCamBackdrop(true)))
        assertTrue(events.contains(MenuEvent.SetHandPinch(true)))
        assertTrue(events.contains(MenuEvent.SetCam6Dof(true)))
        assertTrue(events.contains(MenuEvent.Recenter6Dof))

        // Voice mode cycling & active status readout
        events.clear()
        store.snapshot = store.snapshot.copy(
            voiceMode = "ptt",
            cam6dof = true,
            cam6dofTracking = true,
            camFps = 15,
            skinTempC = 38.2f,
        )
        val pttBuilt = P0Screens.build(store, 100L, 0L, 0L, 0f) { events.add(it) }
        val pttRow = pttBuilt.widgets.first { it.id == "st:voice_mode" } as ListRowWidget
        val activeStatus = pttBuilt.widgets.first { it.id == "st:cam_status" } as ListRowWidget
        assertEquals("PTT (R1)", pttRow.trailingText)
        assertEquals("15fps · 38°C · 6DoF", activeStatus.trailingText)
        pttRow.onPress()
        assertTrue(events.contains(MenuEvent.SetVoiceMode("vad")))

        events.clear()
        store.snapshot = store.snapshot.copy(voiceMode = "vad")
        val vadBuilt = P0Screens.build(store, 100L, 0L, 0L, 0f) { events.add(it) }
        val vadRow = vadBuilt.widgets.first { it.id == "st:voice_mode" } as ListRowWidget
        assertEquals("Auto VAD", vadRow.trailingText)
        vadRow.onPress()
        assertTrue(events.contains(MenuEvent.SetVoiceMode("off")))
    }

    @Test
    fun sensorsTabFocusNavDpadRoutes() {
        val store = MenuStateStore().apply {
            openScreen(ScreenId.SETTINGS)
            switchTab(SettingsTab.SENSORS)
        }
        val built = P0Screens.build(store, 100L, 0L, 0L, 0f) { }
        val pts = ArrayList<FocusPoint>()
        built.widgets.forEach { it.collectFocusPoints(pts) }

        val nav = FocusNav()
        nav.reset(built.defaultFocusId)
        assertEquals("st:voice_mode", nav.focusedId)

        // Left-column vertical & slider traversal
        assertEquals("st:cam_mix:dec", nav.move(pts, 0, -1, 0f, 0f))
        assertEquals("st:voice_mode", nav.move(pts, 0, +1, 0f, 0f))
        assertEquals("st:cam_mix", nav.move(pts, +1, 0, 0f, 0f))
        assertEquals("st:peek", nav.move(pts, +1, 0, 0f, 0f))

        // Right-column vertical traversal down through row 4 and back up left column
        assertEquals("st:cam_mix:inc", nav.move(pts, 0, -1, 0f, 0f))
        assertEquals("st:hand_pinch", nav.move(pts, 0, -1, 0f, 0f))
        assertEquals("st:cam_6dof", nav.move(pts, 0, -1, 0f, 0f))
        assertEquals("st:cam_recenter", nav.move(pts, 0, -1, 0f, 0f))
        assertEquals("st:cam_6dof", nav.move(pts, 0, +1, 0f, 0f))
        assertEquals("st:cam_imm", nav.move(pts, 0, +1, 0f, 0f))
        assertEquals("st:cam_mix:dec", nav.move(pts, 0, +1, 0f, 0f))
        assertEquals("st:voice_mode", nav.move(pts, 0, +1, 0f, 0f))

        // Tab bar DPAD_DOWN reaches row 0 cleanly
        nav.reset("st:tabs:seg:0")
        assertEquals("st:voice_mode", nav.move(pts, 0, -1, 0f, 0f))
        nav.reset("st:tabs:seg:1")
        assertEquals("st:voice_mode", nav.move(pts, 0, -1, 0f, 0f))
        nav.reset("st:tabs:seg:4")
        assertEquals("st:peek", nav.move(pts, 0, -1, 0f, 0f))
    }

    @Test
    fun vrGlRendererCameraRotationMapsSensor90CcwLeft() {
        assertEquals(3, VrGlRenderer.cameraRotationSteps(Surface.ROTATION_90))
        assertEquals(1, VrGlRenderer.cameraRotationSteps(Surface.ROTATION_270))
        assertEquals(2, VrGlRenderer.cameraRotationSteps(Surface.ROTATION_180))
        assertEquals(0, VrGlRenderer.cameraRotationSteps(Surface.ROTATION_0))
    }
}
