package com.t8vr.client

import com.t8vr.client.FocusPoint
import com.t8vr.client.menu.input.FocusNav
import com.t8vr.client.menu.screens.P0Screens
import com.t8vr.client.menu.screens.P1Screens
import com.t8vr.client.menu.state.CatalogItem
import com.t8vr.client.menu.state.MenuEvent
import com.t8vr.client.menu.state.MenuSnapshot
import com.t8vr.client.menu.state.MenuStateStore
import com.t8vr.client.menu.state.ScreenId
import com.t8vr.client.menu.state.WindowSlotState
import com.t8vr.client.menu.text.ThumbSlot
import com.t8vr.client.menu.text.ThumbSlotAllocator
import com.t8vr.client.menu.ui.ButtonWidget
import com.t8vr.client.menu.ui.ToggleWidget
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import sun.misc.Unsafe
import kotlin.math.abs

class Phase10MenuTest {

    @Test
    fun thumbSlotAllocator_boundsGutterAndAspect() {
        val alloc = ThumbSlotAllocator()
        assertEquals(6, alloc.capacity)

        val slots = ArrayList<ThumbSlot>()
        for (i in 0 until 6) {
            val w = if (i % 2 == 0) 128 else 1920
            val h = if (i % 2 == 0) 128 else 1080
            val slot = alloc.allocate("apps:item_$i", w, h)
            slots.add(slot)

            val col = slot.slotIndex % ThumbSlotAllocator.COLS
            val row = slot.slotIndex / ThumbSlotAllocator.COLS
            val cellLeft = col * ThumbSlotAllocator.CELL_W
            val cellTop = row * ThumbSlotAllocator.CELL_H

            // Strictly inside 2px gutter within 340x254 cell and inside 1024x512 atlas
            assertTrue(slot.xPx >= cellLeft + ThumbSlotAllocator.PAD_PX)
            assertTrue(slot.yPx >= cellTop + ThumbSlotAllocator.PAD_PX)
            assertTrue(slot.xPx + slot.widthPx <= cellLeft + ThumbSlotAllocator.CELL_W)
            assertTrue(slot.yPx + slot.heightPx <= cellTop + ThumbSlotAllocator.CELL_H)
            assertTrue(slot.xPx + slot.widthPx <= ThumbSlotAllocator.ATLAS_W)
            assertTrue(slot.yPx + slot.heightPx <= ThumbSlotAllocator.ATLAS_H)

            assertTrue(slot.u0 in 0f..1f && slot.u1 in 0f..1f && slot.u0 < slot.u1)
            assertTrue(slot.v0 in 0f..1f && slot.v1 in 0f..1f && slot.v0 < slot.v1)

            if (i % 2 == 0) {
                // 1:1 icon fits vertically in 252 px
                assertEquals(ThumbSlotAllocator.SLOT_H, slot.widthPx)
                assertEquals(ThumbSlotAllocator.SLOT_H, slot.heightPx)
            } else {
                // 16:9 thumbnail fits horizontally in 338 px
                assertEquals(ThumbSlotAllocator.SLOT_W, slot.widthPx)
                assertEquals(190, slot.heightPx)
            }
        }
        assertEquals(6, alloc.size())
    }

    @Test
    fun thumbSlotAllocator_lruEvictionProtectsActiveKeys() {
        val alloc = ThumbSlotAllocator()
        for (i in 0 until 6) {
            alloc.allocate("k$i", 128, 128)
        }
        // Touch k0 so k1 becomes the oldest inactive key
        assertNotNull(alloc.get("k0"))
        // Protect k1 as active on the visible page -> k2 (oldest inactive) should be evicted instead
        val active = setOf("k1")
        alloc.allocate("k6", 128, 128, activeKeys = active)

        assertEquals(6, alloc.size())
        assertTrue(alloc.contains("k0"))
        assertTrue(alloc.contains("k1"))
        assertFalse(alloc.contains("k2"))
        assertTrue(alloc.contains("k6"))

        assertTrue(alloc.evict("k6"))
        assertNull(alloc.peek("k6"))
        assertEquals(5, alloc.size())

        alloc.clear()
        assertEquals(0, alloc.size())
    }

    @Test
    fun menuStateStore_navigationAndPreserveBackStack() {
        val store = MenuStateStore()
        assertFalse(store.open)
        assertEquals(0, store.backStackDepth())

        store.openScreen(ScreenId.CONTROL_CENTER)
        assertTrue(store.open)
        assertEquals(ScreenId.CONTROL_CENTER, store.screen)
        assertEquals(0, store.backStackDepth())

        store.openScreen(ScreenId.HOME_APPS)
        assertEquals(ScreenId.HOME_APPS, store.screen)
        assertEquals(1, store.backStackDepth())

        // Suspend menu for local search keyboard while preserving CONTROL_CENTER on backStack
        store.close(preserveBackStack = true)
        assertFalse(store.open)
        assertEquals(1, store.backStackDepth())

        // Re-opening HOME_APPS restores preserved backStack
        store.openScreen(ScreenId.HOME_APPS)
        assertTrue(store.open)
        assertEquals(ScreenId.HOME_APPS, store.screen)
        assertEquals(1, store.backStackDepth())

        // Navigating back pops to CONTROL_CENTER, then closes at root
        assertTrue(store.navigateBack())
        assertEquals(ScreenId.CONTROL_CENTER, store.screen)
        assertEquals(0, store.backStackDepth())
        assertFalse(store.navigateBack())
        assertFalse(store.open)

        // Closing without preserveBackStack clears stack
        store.openScreen(ScreenId.CONTROL_CENTER)
        store.openScreen(ScreenId.WINDOWS_MANAGER)
        assertEquals(1, store.backStackDepth())
        store.close(preserveBackStack = false)
        assertEquals(0, store.backStackDepth())
    }

    @Test
    fun p1Screens_paginationAndNonOverlappingRects() {
        assertEquals(1, P1Screens.pageCount(0))
        assertEquals(1, P1Screens.pageCount(6))
        assertEquals(2, P1Screens.pageCount(7))
        assertEquals(2, P1Screens.pageCount(12))
        assertEquals(3, P1Screens.pageCount(13))

        assertEquals(1, P1Screens.currentPage(0, 13))
        assertEquals(2, P1Screens.currentPage(6, 13))
        assertEquals(3, P1Screens.currentPage(99, 13))

        val halfPanelW = P1Screens.CATALOG_PANEL_W * 0.5f
        val halfPanelH = P1Screens.CATALOG_PANEL_H * 0.5f
        val cards = (0 until 6).map { P1Screens.catalogCardRect(it) }
        for (r in cards) {
            val (cx, cy, w, h) = r
            assertTrue(cx - w * 0.5f >= -halfPanelW)
            assertTrue(cx + w * 0.5f <= halfPanelW)
            assertTrue(cy - h * 0.5f >= P1Screens.CATALOG_PITCH_DEG - halfPanelH)
            assertTrue(cy + h * 0.5f <= P1Screens.CATALOG_PITCH_DEG + halfPanelH)
        }
        // Verify pairwise non-overlapping 3x2 cards
        for (i in cards.indices) {
            for (j in i + 1 until cards.size) {
                val overlapX = abs(cards[i][0] - cards[j][0]) < (cards[i][2] + cards[j][2]) * 0.5f
                val overlapY = abs(cards[i][1] - cards[j][1]) < (cards[i][3] + cards[j][3]) * 0.5f
                assertFalse("Cards $i and $j overlap", overlapX && overlapY)
            }
        }

        // Verify 3 window slot rects ordered left -> center -> right inside WINDOWS_MANAGER panel
        val winHalfW = P1Screens.WINDOWS_PANEL_W * 0.5f
        val winHalfH = P1Screens.WINDOWS_PANEL_H * 0.5f
        val slots = (0 until 3).map { P1Screens.windowSlotRect(it) }
        assertTrue(slots[0][0] < slots[1][0] && slots[1][0] < slots[2][0])
        for (s in slots) {
            assertTrue(s[0] - s[2] * 0.5f >= -winHalfW)
            assertTrue(s[0] + s[2] * 0.5f <= winHalfW)
            assertTrue(s[1] - s[3] * 0.5f >= P1Screens.WINDOWS_PITCH_DEG - winHalfH)
            assertTrue(s[1] + s[3] * 0.5f <= P1Screens.WINDOWS_PITCH_DEG + winHalfH)
        }

        assertEquals(0.75f, P1Screens.clampWindowScale(0.2f), 1e-4f)
        assertEquals(1.25f, P1Screens.clampWindowScale(2.0f), 1e-4f)
        assertEquals(1.05f, P1Screens.stepWindowScale(1.0f, +0.05f), 1e-4f)
        assertEquals(0.75f, P1Screens.stepWindowScale(0.75f, -0.05f), 1e-4f)
        assertEquals(1.25f, P1Screens.stepWindowScale(1.25f, +0.05f), 1e-4f)
    }

    @Test
    fun p1Screens_buildsAppsMediaAndWindowsEvents() {
        val events = ArrayList<MenuEvent>()
        val mediaSnap = MenuSnapshot(
            pcMediaCatalog = listOf(CatalogItem("m1", "Clip One", format = "vr180")),
            catalogQuery = "clip",
            catalogOffset = 0,
            catalogTotal = 8,
        )
        val mediaScreen = P1Screens.buildMedia(mediaSnap, 100L, 0f) { events.add(it) }
        assertEquals(P1Screens.CATALOG_PANEL_W, mediaScreen.widthDeg, 1e-4f)
        assertEquals(P1Screens.CATALOG_PANEL_H, mediaScreen.heightDeg, 1e-4f)
        val searchBtn = mediaScreen.widgets.first { it.id == "p1:search" } as ButtonWidget
        val clearBtn = mediaScreen.widgets.first { it.id == "p1:clear" } as ButtonWidget
        val card0 = mediaScreen.widgets.first { it.id == "p1:card:0" }
        val nextBtn = mediaScreen.widgets.first { it.id == "p1:next" } as ButtonWidget
        assertTrue(nextBtn.enabled)
        searchBtn.onPress()
        clearBtn.onPress()
        card0.onPress()
        nextBtn.onPress()
        assertTrue(events.contains(MenuEvent.OpenSearchKeyboard("media")))
        assertTrue(events.contains(MenuEvent.ClearSearch("media")))
        assertTrue(events.contains(MenuEvent.PlayMedia("m1", "Clip One")))
        assertTrue(events.contains(MenuEvent.CatalogPage("media", +6)))

        events.clear()
        val winSnap = MenuSnapshot(
            pcMode = "windows",
            windowCaptureAvailable = true,
            selectedWindowSlot = 1,
            windowSlots = listOf(
                WindowSlotState(0),
                WindowSlotState(1, id = "w1", title = "Code", scale = 1.0f, curved = true),
                WindowSlotState(2),
            ),
        )
        val winScreen = P1Screens.buildWindowsManager(winSnap) { events.add(it) }
        assertEquals(P1Screens.WINDOWS_PANEL_W, winScreen.widthDeg, 1e-4f)
        assertEquals(P1Screens.WINDOWS_PANEL_H, winScreen.heightDeg, 1e-4f)
        (winScreen.widgets.first { it.id == "wm:shape" } as ToggleWidget).onPress()
        (winScreen.widgets.first { it.id == "wm:scale:inc" } as ButtonWidget).onPress()
        assertTrue(events.contains(MenuEvent.WindowOp(1, "curved", false)))
        assertTrue(events.any { it is MenuEvent.WindowOp && it.slot == 1 && it.op == "scale" })
    }

    @Test
    fun p0Screens_controlCenterLaunchersEnvironmentAndModeSwitcher() {
        val events = ArrayList<MenuEvent>()
        val store = MenuStateStore().apply {
            openScreen(ScreenId.CONTROL_CENTER)
            snapshot = MenuSnapshot(pcEnvironment = "studio", windowCaptureAvailable = true)
        }
        val cc = P0Screens.build(store, 100L, 0L, 0L, 0f) { events.add(it) }
        assertEquals(68f, cc.widthDeg, 1e-4f)
        assertEquals(47f, cc.heightDeg, 1e-4f)
        assertEquals(-2f, cc.pitchDeg, 1e-4f)

        cc.widgets.first { it.id == "cc:apps" }.onPress()
        cc.widgets.first { it.id == "cc:library" }.onPress()
        cc.widgets.first { it.id == "cc:windows" }.onPress()
        cc.widgets.first { it.id == "cc:env:seg:2" }.onPress()
        assertTrue(events.contains(MenuEvent.OpenScreen(ScreenId.HOME_APPS)))
        assertTrue(events.contains(MenuEvent.OpenScreen(ScreenId.HOME_MEDIA)))
        assertTrue(events.contains(MenuEvent.OpenScreen(ScreenId.WINDOWS_MANAGER)))
        assertTrue(events.contains(MenuEvent.SetEnvironment("cinema")))

        events.clear()
        store.openScreen(ScreenId.MODE_SWITCHER)
        val msEnabled = P0Screens.build(store, 100L, 0L, 0L, 0f) { events.add(it) }
        assertTrue(msEnabled.widgets.first { it.id == "md:windows" }.enabled)
        msEnabled.widgets.first { it.id == "md:windows" }.onPress()
        msEnabled.widgets.first { it.id == "md:winmgr" }.onPress()
        assertTrue(events.contains(MenuEvent.SetMode("windows")))
        assertTrue(events.contains(MenuEvent.OpenScreen(ScreenId.WINDOWS_MANAGER)))

        store.snapshot = store.snapshot.copy(windowCaptureAvailable = false)
        val msDisabled = P0Screens.build(store, 100L, 0L, 0L, 0f) { events.add(it) }
        assertFalse(msDisabled.widgets.first { it.id == "md:windows" }.enabled)
    }

    @Test
    fun vrKeyboardOverlay_localSearchModeAndSubmit() {
        // Allocate without running Bitmap.createBitmap()/Canvas() constructor on plain JVM stubs
        val unsafeField = Unsafe::class.java.getDeclaredField("theUnsafe").apply { isAccessible = true }
        val unsafe = unsafeField.get(null) as Unsafe
        val kb = unsafe.allocateInstance(VrKeyboardOverlay::class.java) as VrKeyboardOverlay

        fun setField(name: String, value: Any?) {
            val f = VrKeyboardOverlay::class.java.getDeclaredField(name)
            f.isAccessible = true
            f.set(kb, value)
        }
        setField("keys", ArrayList<Any>())
        setField("keyLabels", HashMap<String, String>())
        setField("lowerChars", HashMap<String, String>())
        setField("shiftChars", HashMap<String, String>())
        setField("previewBuf", StringBuilder())

        val buildLayout = VrKeyboardOverlay::class.java.getDeclaredMethod("buildLayout").apply { isAccessible = true }
        buildLayout.invoke(kb)

        kb.setSearchMode(true, "alien")
        assertTrue(kb.searchMode)
        assertEquals("alien", kb.currentPreviewText())

        kb.backspaceLocal()
        assertEquals("alie", kb.currentPreviewText())

        // Trigger ENTER key in searchMode -> returns SearchSubmit("alie") and preserves query
        @Suppress("UNCHECKED_CAST")
        val keysList = VrKeyboardOverlay::class.java.getDeclaredField("keys").apply { isAccessible = true }.get(kb) as List<Any>
        val keyRectClass = Class.forName("com.t8vr.client.VrKeyboardOverlay\$KeyRect")
        val idField = keyRectClass.getDeclaredField("id").apply { isAccessible = true }
        val enterKey = keysList.first { (idField.get(it) as String).endsWith(":ENTER") }
        val charKey = keysList.first { (idField.get(it) as String).endsWith(":s") }
        val fireKey = VrKeyboardOverlay::class.java.getDeclaredMethod("fireKey", keyRectClass, Long::class.javaPrimitiveType)
            .apply { isAccessible = true }

        val typed = fireKey.invoke(kb, charKey, 100L)
        assertEquals(VrKeyboardOverlay.KeyOutcome.Text("s"), typed)
        assertEquals("alies", kb.currentPreviewText())

        val submit = fireKey.invoke(kb, enterKey, 200L)
        assertEquals(VrKeyboardOverlay.KeyOutcome.SearchSubmit("alies"), submit)
        assertEquals("alies", kb.currentPreviewText())

        // In normal mode (searchMode = false), ENTER returns VirtualKey(VK_RETURN) and clears preview
        kb.setSearchMode(false)
        assertFalse(kb.searchMode)
        assertEquals("", kb.currentPreviewText())
        fireKey.invoke(kb, charKey, 300L)
        val normalEnter = fireKey.invoke(kb, enterKey, 400L)
        assertEquals(VrKeyboardOverlay.KeyOutcome.VirtualKey(VrKeyboardOverlay.VK_RETURN, "ENTER"), normalEnter)
        assertEquals("", kb.currentPreviewText())

        // Verify world-anchored aim projection math
        val identityRot = floatArrayOf(1f, 0f, 0f, 0f, 1f, 0f, 0f, 0f, 1f)
        val (u, v, onPanel) = kb.computeAimFromRelRot(identityRot)
        assertTrue(onPanel)
        assertEquals(0.5f, u, 1e-4f)
        assertTrue(v in 0f..1f)
    }

    @Test
    fun baselineDefaultsPreserved() {
        val snap = MenuSnapshot()
        assertTrue(snap.use60Hz)
        assertEquals(71.5f, snap.ipdMm, 1e-4f)
        assertEquals(0.87f, snap.zoom, 1e-4f)
        assertEquals(0.55f, snap.k1, 1e-4f)
        assertEquals(-0.04f, snap.k2, 1e-4f)
        assertEquals(0.012f, snap.caOffset, 1e-4f)
        assertEquals(0.55f, snap.casStrength, 1e-4f)
        assertEquals(30f, snap.pcMbps, 1e-4f)
        assertEquals("studio", snap.pcEnvironment)
        assertEquals(3, snap.windowSlots.size)

        val gov = ThermalGovernor()
        assertTrue(gov.enabled)
        assertEquals(ThermalGovernor.STAGE_COOL, gov.currentStage)
        val cool = gov.evaluate(nowMs = 1000L, headroom = 0.2f, thermalStatus = 0, batTempC = 31f, connected = true)
        assertEquals(1.0f, cool.softDim, 1e-4f)
        assertFalse(cool.force60Hz)
        assertEquals(1.0f, cool.renderScale, 1e-4f)

        assertEquals("127.0.0.1", Protocol.DEFAULT_HOST)
        assertEquals(9944, Protocol.POSE_PORT)
        assertEquals(9945, Protocol.VIDEO_PORT)
        assertEquals(32, Protocol.POSE_PACKET_BYTES)
        assertEquals(44, Protocol.FRAME_HEADER_BYTES)
    }

    @Test
    fun focusNav_controlCenterAndCatalogDpadRoutes() {
        val store = MenuStateStore().apply {
            openScreen(ScreenId.CONTROL_CENTER)
            snapshot = MenuSnapshot(pcEnvironment = "studio", windowCaptureAvailable = true)
        }
        val cc = P0Screens.build(store, 100L, 0L, 0L, 0f) { }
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
        assertEquals("cc:library", nav.move(pts, 0, +1, 0f, 0f).let {
            // Moving UP from Cinema (+23.87) reaches cc:ws_mode (+24); moving LEFT reaches Windows/Library
            assertEquals("cc:ws_mode", it)
            nav.move(pts, -1, 0, 0f, 0f)
        }.let {
            assertEquals("cc:windows", it)
            nav.move(pts, -1, 0, 0f, 0f)
        })

        // Verify HOME_APPS D-pad search & pagination route
        val appsScreen = P1Screens.buildApps(
            MenuSnapshot(
                pcAppsCatalog = (0 until 6).map { CatalogItem("id$it", "App $it") },
                catalogOffset = 0,
                catalogTotal = 18,
            ),
            100L, 0f,
        ) { }
        val appPts = ArrayList<FocusPoint>()
        appsScreen.widgets.forEach { it.collectFocusPoints(appPts) }
        nav.reset(appsScreen.defaultFocusId)
        assertEquals("p1:card:0", nav.focusedId)
        assertEquals("p1:card:3", nav.move(appPts, 0, -1, 0f, 0f))
        assertEquals("p1:card:4", nav.move(appPts, +1, 0, 0f, 0f))
        assertEquals("p1:card:5", nav.move(appPts, +1, 0, 0f, 0f))
        assertEquals("p1:next", nav.move(appPts, 0, -1, 0f, 0f))
        nav.reset(appsScreen.defaultFocusId)
        assertEquals("p1:back", nav.move(appPts, 0, +1, 0f, 0f))
        assertEquals("p1:search", nav.move(appPts, +1, 0, 0f, 0f))
    }

    @Test
    fun focusNav_windowsManagerRoutesAndAsyncPlaceholderPromotion() {
        val store = MenuStateStore().apply {
            openScreen(ScreenId.WINDOWS_MANAGER)
            snapshot = MenuSnapshot(
                windowCaptureAvailable = true,
                selectedWindowSlot = 1,
                windowSlots = listOf(WindowSlotState(0), WindowSlotState(1), WindowSlotState(2)),
            )
        }
        val wm = P0Screens.build(store, 100L, 0L, 0L, 0f) { }
        val wmPts = ArrayList<FocusPoint>()
        wm.widgets.forEach { it.collectFocusPoints(wmPts) }
        val nav = FocusNav()
        nav.reset(wm.defaultFocusId)
        assertEquals("wm:slot:1", nav.focusedId)
        // With full-width Choose Window on empty slots, both Center and Right reach Choose Window in 1 DPAD_DOWN
        assertEquals("wm:choose", nav.move(wmPts, 0, -1, 0f, 0f))
        nav.reset(wm.defaultFocusId)
        assertEquals("wm:slot:2", nav.move(wmPts, +1, 0, 0f, 0f))
        assertEquals("wm:choose", nav.move(wmPts, 0, -1, 0f, 0f))
        assertTrue(nav.gamepadMode)

        // Sub-screen navigation preserves gamepad ownership so hidden gaze dwell stays suppressed
        nav.enterScreen("wp:back", keepGamepad = nav.gamepadMode)
        assertTrue(nav.gamepadMode)

        // Async catalog load promotes placeholder wp:back -> wp:item:0 on content arrival
        val pickerLoaded = P1Screens.buildWindowsManager(
            MenuSnapshot(
                windowCaptureAvailable = true,
                selectedWindowSlot = 1,
                windowPickerOpen = true,
                catalogTotal = 12,
                pcWindowsCatalog = (0 until 6).map { CatalogItem("h$it", "Win $it") },
            ),
        ) { }
        val pickerPts = ArrayList<FocusPoint>()
        pickerLoaded.widgets.forEach { it.collectFocusPoints(pickerPts) }
        nav.focusDefault(pickerPts, pickerLoaded.defaultFocusId, setOf("wp:back", "wp:empty_refresh"))
        assertEquals("wp:item:0", nav.focusedId)
        assertEquals("wp:item:1", nav.move(pickerPts, 0, -1, 0f, 0f))
        assertEquals("wp:item:2", nav.move(pickerPts, 0, -1, 0f, 0f))
    }
}
