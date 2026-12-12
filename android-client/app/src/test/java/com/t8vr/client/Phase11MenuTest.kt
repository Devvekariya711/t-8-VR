package com.t8vr.client

import com.t8vr.client.menu.input.FocusNav
import com.t8vr.client.menu.motion.SpringSet
import com.t8vr.client.menu.render.Batch
import com.t8vr.client.menu.screens.P0Screens
import com.t8vr.client.menu.screens.P1Screens
import com.t8vr.client.menu.state.CatalogItem
import com.t8vr.client.menu.state.MenuEvent
import com.t8vr.client.menu.state.MenuSnapshot
import com.t8vr.client.menu.state.MenuStateStore
import com.t8vr.client.menu.state.ScreenId
import com.t8vr.client.menu.state.SettingsTab
import com.t8vr.client.menu.text.BitmapTextAtlas
import com.t8vr.client.menu.text.IconAtlas
import com.t8vr.client.menu.text.IconGlyph
import com.t8vr.client.menu.tokens.UiTokens
import com.t8vr.client.menu.ui.ButtonVariant
import com.t8vr.client.menu.ui.ButtonWidget
import com.t8vr.client.menu.ui.ListRowWidget
import com.t8vr.client.menu.ui.MediaCardWidget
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
import kotlin.math.abs
import kotlin.math.min

class Phase11MenuTest {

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
        val halfW = panelW * 0.5f
        val halfH = panelH * 0.5f
        for (w in widgets) {
            assertTrue("${w.id} left out of bounds", w.xDeg - w.wDeg * 0.5f >= -halfW - 0.01f)
            assertTrue("${w.id} right out of bounds", w.xDeg + w.wDeg * 0.5f <= halfW + 0.01f)
            assertTrue("${w.id} bottom out of bounds", w.yDeg - w.hDeg * 0.5f >= pitchDeg - halfH - 0.01f)
            assertTrue("${w.id} top out of bounds", w.yDeg + w.hDeg * 0.5f <= pitchDeg + halfH + 0.01f)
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
    fun phase11SnapshotDefaultsPreserved() {
        val snap = MenuSnapshot()
        assertEquals(0f, snap.pcImmersion, 1e-4f)
        assertTrue(snap.pcAmbientLight)
        assertFalse(snap.pcHasCustomSkybox)
        assertEquals("none", snap.pcMediaKind)
        assertFalse(snap.pcDepthCard)
        // Phase 10 baseline fields preserved
        assertTrue(snap.use60Hz)
        assertEquals("studio", snap.pcEnvironment)
        assertEquals(30f, snap.pcMbps, 1e-4f)
    }

    @Test
    fun sliderWidget_compactBoundsPreventLabelValueOverlap() {
        val batch = Batch(maxQuads = 64)
        val ctx = allocTestBuildContext(batch)
        val slider = SliderWidget("cc:immersion", "Immersion", "100%", 1.0f, 0.05f) { }
        val steppers = slider.createSteppers { }
        slider.layoutWithSteppers(steppers[0], steppers[1], +16.0f, -8.7f, 30.4f, 5.0f)

        slider.emit(ctx, null, null, null, 0f)
        val spans = extractTextQuadXSpans(batch)
        assertEquals(2, spans.size)
        val labelSpan = spans[0]
        val valueSpan = spans[1]
        assertTrue(
            "Compact slider label [${labelSpan.first}..${labelSpan.second}] overlaps value [${valueSpan.first}..${valueSpan.second}]",
            labelSpan.second <= valueSpan.first + 0.05f,
        )
        val sliderLeft = slider.xDeg - slider.wDeg * 0.5f
        val sliderRight = slider.xDeg + slider.wDeg * 0.5f
        assertTrue(labelSpan.first >= sliderLeft - 0.1f)
        assertTrue(valueSpan.second <= sliderRight + 0.1f)
    }

    @Test
    fun controlCenter_sideBySideBrightnessAndImmersionPreservePhase10DpadRoutes() {
        val events = ArrayList<MenuEvent>()
        val store = MenuStateStore().apply {
            openScreen(ScreenId.CONTROL_CENTER)
            snapshot = MenuSnapshot(pcEnvironment = "studio", pcImmersion = 0.25f, windowCaptureAvailable = true)
        }
        val cc = P0Screens.build(store, 100L, 0L, 0L, 0f) { events.add(it) }
        assertEquals(68f, cc.widthDeg, 1e-4f)
        assertEquals(47f, cc.heightDeg, 1e-4f)
        assertEquals(-2f, cc.pitchDeg, 1e-4f)

        val bright = cc.widgets.first { it.id == "cc:bright" } as SliderWidget
        val immersion = cc.widgets.first { it.id == "cc:immersion" } as SliderWidget
        assertTrue(bright.xDeg < 0f && immersion.xDeg > 0f)
        assertEquals(bright.yDeg, immersion.yDeg, 1e-4f)

        cc.widgets.first { it.id == "cc:immersion:inc" }.onPress()
        assertTrue(events.any { it is MenuEvent.SetImmersion })

        assertWidgetsFitAndNonOverlapping(
            cc.widgets.filter { it.id != "cc:env" },
            cc.widthDeg,
            cc.heightDeg,
            cc.pitchDeg,
        )

        // Phase 10 Control Center D-pad route remains exact + navigates cleanly down to Row 5 sliders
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
    fun settings_5RowLayoutDisplayImmersionAmbientAndComfortSkybox() {
        val events = ArrayList<MenuEvent>()
        val store = MenuStateStore().apply {
            openScreen(ScreenId.SETTINGS)
            snapshot = MenuSnapshot(pcImmersion = 0.5f, pcAmbientLight = true, pcHasCustomSkybox = true)
        }

        store.switchTab(SettingsTab.DISPLAY)
        val disp = P0Screens.build(store, 100L, 0L, 0L, 0f) { events.add(it) }
        assertEquals(49f, disp.heightDeg, 1e-4f)
        assertWidgetsFitAndNonOverlapping(
            disp.widgets.filter { it.id != "st:tabs" },
            disp.widthDeg,
            disp.heightDeg,
            disp.pitchDeg,
        )
        assertTrue(disp.widgets.any { it.id == "st:immersion" })
        val ambientToggle = disp.widgets.first { it.id == "st:ambient" } as ToggleWidget
        ambientToggle.onPress()
        assertTrue(events.contains(MenuEvent.ToggleAmbientLight))
        disp.widgets.first { it.id == "st:immersion:inc" }.onPress()
        assertTrue(events.any { it is MenuEvent.SetImmersion })

        events.clear()
        store.switchTab(SettingsTab.COMFORT)
        val comfort = P0Screens.build(store, 100L, 0L, 0L, 0f) { events.add(it) }
        assertWidgetsFitAndNonOverlapping(
            comfort.widgets.filter { it.id != "st:tabs" },
            comfort.widthDeg,
            comfort.heightDeg,
            comfort.pitchDeg,
        )
        val skyboxRow = comfort.widgets.first { it.id == "st:skybox" } as ListRowWidget
        skyboxRow.onPress()
        assertTrue(events.isNotEmpty())
    }

    @Test
    fun mediaControls_imageModeSlotsAndHomeMediaBadges() {
        val events = ArrayList<MenuEvent>()
        val store = MenuStateStore().apply {
            openScreen(ScreenId.MEDIA_CONTROLS)
            snapshot = MenuSnapshot(pcMode = "media", pcMediaKind = "image", pcFormat = "flat", pcDepthCard = false)
        }
        val flatImg = P0Screens.build(store, 100L, 0L, 0L, 0f) { events.add(it) }
        val flatPlay = flatImg.widgets.first { it.id == "mc:play" } as ButtonWidget
        assertTrue(flatPlay.variant != ButtonVariant.PRIMARY)
        assertFalse(flatPlay.selected)
        (flatImg.widgets.first { it.id == "mc:seekback" } as ButtonWidget).onPress()
        flatPlay.onPress()
        (flatImg.widgets.first { it.id == "mc:seekfwd" } as ButtonWidget).onPress()
        flatImg.widgets.first { it.id == "mc:subs" }.onPress()
        assertTrue(events.contains(MenuEvent.StepMedia(-1)))
        assertTrue(events.contains(MenuEvent.ToggleDepthCard))
        assertTrue(events.contains(MenuEvent.StepMedia(+1)))
        assertTrue(events.contains(MenuEvent.SetActiveAsSkybox))

        store.snapshot = store.snapshot.copy(pcDepthCard = true)
        val flatImgDepthOn = P0Screens.build(store, 100L, 0L, 0L, 0f) { events.add(it) }
        val flatPlayDepthOn = flatImgDepthOn.widgets.first { it.id == "mc:play" } as ButtonWidget
        assertTrue(flatPlayDepthOn.variant != ButtonVariant.PRIMARY)
        assertTrue(flatPlayDepthOn.selected)

        events.clear()
        store.snapshot = store.snapshot.copy(pcFormat = "vr360_tb", pcDepthCard = false, pcEnvironment = "studio")
        val panoImg = P0Screens.build(store, 100L, 0L, 0L, 0f) { events.add(it) }
        val panoPlay = panoImg.widgets.first { it.id == "mc:play" } as ButtonWidget
        assertTrue(panoPlay.variant != ButtonVariant.PRIMARY)
        assertFalse(panoPlay.selected)
        panoPlay.onPress()
        assertTrue(events.contains(MenuEvent.SetActiveAsSkybox))

        store.snapshot = store.snapshot.copy(pcEnvironment = "custom")
        val panoImgCustom = P0Screens.build(store, 100L, 0L, 0L, 0f) { events.add(it) }
        val panoPlayCustom = panoImgCustom.widgets.first { it.id == "mc:play" } as ButtonWidget
        assertTrue(panoPlayCustom.variant != ButtonVariant.PRIMARY)
        assertTrue(panoPlayCustom.selected)

        events.clear()
        store.snapshot = MenuSnapshot(pcMode = "media", pcMediaKind = "video", pcFormat = "vr180", pcPlaying = true)
        val vid = P0Screens.build(store, 100L, 0L, 0L, 0f) { events.add(it) }
        vid.widgets.first { it.id == "mc:seekback" }.onPress()
        vid.widgets.first { it.id == "mc:play" }.onPress()
        vid.widgets.first { it.id == "mc:seekfwd" }.onPress()
        vid.widgets.first { it.id == "mc:subs" }.onPress()
        assertTrue(events.contains(MenuEvent.SeekMedia(-10f)))
        assertTrue(events.contains(MenuEvent.TogglePlayPause))
        assertTrue(events.contains(MenuEvent.SeekMedia(+10f)))
        assertTrue(events.contains(MenuEvent.ToggleSubtitles))

        // HOME_MEDIA distinguishes image vs video sublabels
        val mediaScreen = P1Screens.buildMedia(
            MenuSnapshot(
                pcMediaCatalog = listOf(
                    CatalogItem("i1", "Interior3", format = "vr360_tb", kind = "image"),
                    CatalogItem("v1", "Clip", format = "vr180", kind = "video"),
                ),
                catalogTotal = 2,
            ),
            100L,
            0f,
        ) { }
        val cardImg = mediaScreen.widgets.first { it.id == "p1:card:0" } as MediaCardWidget
        val cardVid = mediaScreen.widgets.first { it.id == "p1:card:1" } as MediaCardWidget
        assertTrue(cardImg.sublabel.contains("IMG", ignoreCase = true))
        assertTrue(cardVid.sublabel.contains("VR360", ignoreCase = true) || cardImg.sublabel.contains("VR360", ignoreCase = true))
        assertTrue(cardVid.sublabel.contains("VID", ignoreCase = true))
    }
}
