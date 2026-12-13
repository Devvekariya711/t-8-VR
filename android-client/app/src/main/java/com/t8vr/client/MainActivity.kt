package com.t8vr.client

import android.Manifest
import android.app.Activity
import android.app.AlertDialog
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Color
import android.hardware.SensorManager
import android.hardware.display.DisplayManager
import android.opengl.GLSurfaceView
import android.os.BatteryManager
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.os.SystemClock
import android.text.InputType
import android.util.Log
import android.view.Gravity
import android.view.InputDevice
import android.view.KeyEvent
import android.view.MotionEvent
import android.view.View
import android.view.WindowInsets
import android.view.WindowInsetsController
import android.view.WindowManager
import android.widget.Button
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import android.util.Base64
import com.t8vr.client.menu.audio.UiSoundPool
import com.t8vr.client.menu.input.HoldDetector
import com.t8vr.client.menu.render.MenuRenderer
import com.t8vr.client.menu.state.CatalogItem
import com.t8vr.client.menu.state.ConnectionPhase
import com.t8vr.client.menu.state.MenuEvent
import com.t8vr.client.menu.state.MenuSnapshot
import com.t8vr.client.menu.state.ScreenId
import com.t8vr.client.menu.state.ToastSeverity
import com.t8vr.client.menu.state.WindowSlotState
import com.t8vr.client.menu.text.ThumbSlotAllocator
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.security.MessageDigest
import java.util.Locale
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.Executors
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min
import kotlin.math.round

class MainActivity : Activity() {
    private data class PendingAsset(
        val kind: String,
        val id: String,
        val hash: String,
        val chunks: Array<ByteArray?>,
        var receivedBytes: Int = 0,
    )

    private lateinit var glView: GLSurfaceView
    private lateinit var renderer: VrGlRenderer
    private lateinit var imuTracker: ImuTracker
    private lateinit var netClient: NetClient
    private val metaRing = FrameMetaRing(256)

    @Volatile private var decoder: VideoDecoder? = null
    private var phoneAudioSink: PhoneAudioSink? = null
    @Volatile private var poseConnected = false
    @Volatile private var videoConnected = false

    private lateinit var hudPanel: LinearLayout
    private lateinit var hudText: TextView
    private lateinit var calibDrawer: LinearLayout
    private lateinit var calibValueText: TextView
    private lateinit var toastText: TextView
    private lateinit var btnLink: Button
    private lateinit var btnRefresh: Button
    private lateinit var btnBright: Button
    private lateinit var btnCalib: Button
    private lateinit var btnMenu: Button
    private lateinit var btnSetup: Button
    private lateinit var btnKeybd: Button
    private lateinit var btnRecenter: Button
    private lateinit var btnHide: Button
    private lateinit var btnCas: Button
    private lateinit var btnGov: Button
    private lateinit var btnBreak: Button
    private lateinit var btnColorBlind: Button

    private val soundEngine = UiSoundEngine()
    private lateinit var uiSoundPool: UiSoundPool
    private lateinit var menuRenderer: MenuRenderer
    private lateinit var setupSheet: PhoneSetupSheet
    private var pcState = JSONObject()
    private val pcCatalogItems = mutableMapOf<String, MutableList<SpatialSystemOverlay.RemoteItem>>()
    private val pcCatalogEntries = mutableMapOf<String, MutableList<CatalogItem>>()
    private val pcCatalogQueries = mutableMapOf<String, String>()
    private var activePcCatalog = ""
    private var pcCatalogQuery = ""
    private var pcCatalogOffset = 0
    private var pcCatalogTotal = 0
    private var pcCatalogLoading = false
    private var pcCatalogError = ""
    private var selectedWindowSlot = 1
    private var windowPickerOpen = false
    @Volatile private var activeSearchCatalogKind: String? = null
    private var lastIntegrityWarning = false
    private val menuCommandId = AtomicInteger(0)
    private val pendingAssets = mutableMapOf<String, PendingAsset>()
    private val assetDecodeWorker = Executors.newSingleThreadExecutor { r -> Thread(r, "MenuAssetDecode") }

    private val thermalGovernor = ThermalGovernor()
    private var powerManager: PowerManager? = null
    private var cachedHeadroom = -1f
    private var lastHeadroomMs = -20_000L
    private var govStage = ThermalGovernor.STAGE_COOL
    private var govForce60Hz = false
    private var govMinPanel = 0.15f
    private var forcedGovStage = -1
    private var lastSentThermalStage = ThermalGovernor.STAGE_COOL
    private var lastSentThermalFps = 0
    private var nativeSurfaceW = 0
    private var nativeSurfaceH = 0
    private var appliedScale = 1.0f

    private val hideToastRunnable = Runnable {
        if (::toastText.isInitialized) toastText.visibility = View.GONE
    }
    private val autoHideHudRunnable = Runnable {
        if (autoHideHud && hudVisible && !calibVisible && poseConnected && videoConnected) {
            setHudVisible(false)
        }
    }

    private val uiHandler = Handler(Looper.getMainLooper())
    private var hudVisible = true
    private var calibVisible = false
    private var setupVisible = false
    private var dimIdx = 0  // 0=35%, 1=15%, 2=70%
    private var use60Hz = true
    private var wifiMode = false
    private var wifiHost = ""
    private var wifiPin = ""
    private var casStrength = 0.55f
    private var cbMode = 0  // 0=OFF, 1=Protan, 2=Deutan, 3=Tritan
    private var theaterMode = false
    private var ambientLighting = true
    private var pcImmersion = 0f
    private var depthCardEnabled = false
    private var pcEnvironmentLocal = "studio"
    private var activeMediaId = ""
    private var mediaCatalogFilter = "all"
    private var autoHideCursor = true
    private var reclineMode = false
    private var solidGlass = false
    private var reduceMotion = false
    private var uiSoundsEnabled = true
    private var uiHapticsEnabled = true
    private var uiBrightness = 0.35f
    private var breakIntervalMin = 20
    private var spatialAudioEnabled = true
    private var audioOutputMode = "pc"
    private var lutEnabled = false
    private var lensPresetId = "jiodive_stock"
    private var pendingModeRequested: String? = null
    private var uiDwellMs = 850L
    private var lastBatteryPct = 100
    private var lastBatTempC = 32f
    private var disconnectSinceMs = 0L
    private var disconnectAlertDismissed = false
    private var wasLinkUp = false
    private var initKbOpen = false
    private var thermalGovEnabled = true
    private var breakReminderEnabled = true
    private var autoHideHud = true
    private var coolIdle = false
    private var benchmarkMode = false
    private var displayListener: DisplayManager.DisplayListener? = null
    private var lastMotionScrollMs = 0L
    private var prevHatX = 0f
    private var prevLTrigDown = false
    private var prevRTrigDown = false

    private lateinit var micUplink: MicUplink
    private lateinit var cameraPipeline: PhoneCameraPipeline
    private var voiceMode = "off"
    private var phonePeek = false
    private var camMix = 0f
    private var camBackdrop = false
    private var handPinch = false
    private var cam6dof = false
    private var lastHandledVoiceSeq = 0
    private var camFps = 0
    private var camMaxFps = 20
    private var skinTempC = Float.NaN
    private var lastDimRoom = false
    private var lastCameraThrottled = false
    private var lastDisableCamera6Dof = false
    private var pendingVoiceMode: String? = null
    private var pendingCameraFeature: String? = null

    @Volatile private var isResumed = false
    private var hudTickCount = 0

    private val telemetryTicker = object : Runnable {
        override fun run() {
            updateHud()
            uiHandler.postDelayed(this, 500L)
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        if (coolIdle) return
        applyIntentOverrides()
        applyEffectiveRefreshRate()
        applyEffectiveBrightness()
        if (::renderer.isInitialized && initKbOpen != renderer.keyboardOverlay.visible) {
            setKeyboardVisible(initKbOpen)
        }
        if (intent.getBooleanExtra("auto_enter_vr", false) || intent.hasExtra("use_60hz")) {
            setSetupVisible(false)
        }
        updateAccessibilityLabels()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        coolIdle = intent.getBooleanExtra("cool_idle", false)
        if (coolIdle) {
            use60Hz = true
            configureWindowParams()
            applyBrightness(0.01f)
            setContentView(View(this).apply { setBackgroundColor(Color.BLACK) })
            applyImmersiveInsets()
            return
        }

        powerManager = getSystemService(POWER_SERVICE) as PowerManager
        val initPrefs = getSharedPreferences("t8vr_calib", MODE_PRIVATE)
        benchmarkMode = intent.getBooleanExtra("benchmark", false)
        setupVisible = !benchmarkMode && !intent.getBooleanExtra("auto_enter_vr", false) && !intent.hasExtra("use_60hz")
        use60Hz = initPrefs.getBoolean("use_60hz", true)
        wifiMode = initPrefs.getBoolean("wifi_mode", false)
        wifiHost = initPrefs.getString("wifi_host", "") ?: ""
        wifiPin = initPrefs.getString("wifi_pin", "") ?: ""
        casStrength = initPrefs.getFloat("cas_strength", 0.55f).coerceIn(0f, 1f)
        cbMode = initPrefs.getInt("cb_mode", 0).coerceIn(0, 3)
        thermalGovEnabled = initPrefs.getBoolean("thermal_gov_enabled", true)
        breakReminderEnabled = initPrefs.getBoolean("break_reminder", true)
        autoHideHud = !benchmarkMode
        dimIdx = initPrefs.getInt("dim_idx", 0).coerceIn(0, 2)
        applyIntentOverrides()
        configureWindowParams()
        applyEffectiveBrightness()

        val sensorManager = getSystemService(SENSOR_SERVICE) as SensorManager
        imuTracker = ImuTracker(sensorManager) { seq, tsNs, qw, qx, qy, qz ->
            netClient.submitPose(seq, tsNs, qw, qx, qy, qz)
        }

        val initialHost = if (wifiMode && wifiHost.isNotBlank()) wifiHost else Protocol.DEFAULT_HOST
        netClient = NetClient(
            host = initialHost,
            pairPin = wifiPin,
            onVideoFrame = { pkt -> decoder?.submitFrame(pkt) },
            onConnectionChanged = { pConn, vConn ->
                poseConnected = pConn
                videoConnected = vConn
                uiHandler.post {
                    if (!pConn) {
                        pcState = JSONObject()
                        pendingAssets.clear()
                        activePcCatalog = ""
                        pcCatalogItems.clear()
                        pcCatalogEntries.clear()
                        pcCatalogOffset = 0
                        pcCatalogTotal = 0
                        pcCatalogLoading = false
                        pcCatalogError = ""
                        windowPickerOpen = false
                        lastIntegrityWarning = false
                        if (::menuRenderer.isInitialized) menuRenderer.clearThumbs()
                        if (::renderer.isInitialized) renderer.spatialOverlay.setHostPage("home")
                    }
                    uiHandler.removeCallbacks(autoHideHudRunnable)
                    val bothUp = pConn && vConn
                    if (bothUp) {
                        disconnectSinceMs = 0L
                        disconnectAlertDismissed = false
                        if (!wasLinkUp) {
                            wasLinkUp = true
                            soundEngine.play(UiSoundEngine.Cue.CONNECT)
                            if (::menuRenderer.isInitialized) {
                                if (menuRenderer.isMenuOpen && menuRenderer.store.screen == ScreenId.CONNECT) {
                                    menuRenderer.closeMenu(SystemClock.uptimeMillis())
                                }
                                if (!setupVisible) {
                                    menuRenderer.showToast(
                                        if (wifiMode) "Connected · 5 GHz Wi-Fi" else "Connected · USB",
                                        if (wifiMode) "wifi" else "usb",
                                        ToastSeverity.INFO,
                                        key = "conn",
                                    )
                                }
                            }
                        }
                        netClient.sendInputAction(Protocol.INPUT_ACTION_GAZE_AUTOHIDE, flags = if (autoHideCursor) 1 else 2)
                    } else {
                        wasLinkUp = false
                    }
                    if (pConn && ::renderer.isInitialized && renderer.keyboardOverlay.visible) {
                        netClient.sendInputAction(Protocol.INPUT_ACTION_KB_ACTIVE, flags = 1)
                    }
                    if (bothUp && !setupVisible && autoHideHud && hudVisible && !calibVisible) {
                        uiHandler.postDelayed(autoHideHudRunnable, 5000L)
                    }
                    syncSpatialUiSnapshot()
                }
            },
            onVideoReconnect = { decoder?.resetWaitForKeyframe() },
            onCalibrationReceived = { pkt -> applyRemoteCalibration(pkt) },
            onMenuMessage = { kind, value -> uiHandler.post { handleMenuMessage(kind, value) } },
            onAudioPacket = { _seq, codecFlags, payload -> phoneAudioSink?.submitPacket(codecFlags, payload) },
            onClockSync = { _offsetNs, rttMs ->
                if (::renderer.isInitialized) {
                    renderer.predictLeadSec = ((rttMs * 0.45f) + 4.0f).coerceIn(3f, 18f) * 0.001f
                }
            },
            onAuthRequired = { rejected ->
                uiHandler.post {
                    showCalibToast(if (rejected) "Wrong Wi-Fi Pair Code" else "Enter PC Wi-Fi Pair Code")
                    showManualIpDialog(authRejected = rejected)
                }
            },
        )

        renderer = VrGlRenderer(imuTracker, metaRing) { surface ->
            synchronized(this@MainActivity) {
                decoder?.stop()
                val dec = VideoDecoder(surface, metaRing) { w, h ->
                    if (w > 0 && h > 0) {
                        renderer.videoWidthPx = w
                        renderer.videoHeightPx = h
                        renderer.renderAspect = (w * 0.5f) / h.toFloat()
                    }
                }
                decoder = dec
                if (isResumed) {
                    dec.start()
                    netClient.start()
                }
            }
        }
        // Compute landscape physical pixels-per-mm and invariant display size from real metrics
        val dm = resources.displayMetrics
        val landscapeDpi = max(dm.xdpi, dm.ydpi).coerceAtLeast(120f)
        renderer.pxPerMm = landscapeDpi / 25.4f
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            val b = windowManager.currentWindowMetrics.bounds
            renderer.physicalWidthPx = max(b.width(), b.height())
            renderer.physicalHeightPx = min(b.width(), b.height())
        } else {
            renderer.physicalWidthPx = max(dm.widthPixels, dm.heightPixels)
            renderer.physicalHeightPx = min(dm.widthPixels, dm.heightPixels)
        }
        renderer.onKeyboardOutcome = { outcome -> dispatchKeyboardOutcome(outcome) }
        renderer.onSpatialAction = { act -> uiHandler.post { dispatchSpatialAction(act) } }
        renderer.onCameraSurfaceReady = { uiHandler.post { updateCameraPassthroughAndPipeline() } }
        currentDisplay()?.let { renderer.cameraDisplayRotation = it.rotation }
        micUplink = MicUplink(netClient) { err ->
            uiHandler.post { handleMicError(err) }
        }
        cameraPipeline = PhoneCameraPipeline(
            this,
            netClient,
            renderer,
            onDimRoomChanged = { dim -> uiHandler.post { handleDimRoomChanged(dim) } },
            onError = { err -> uiHandler.post { handleCameraError(err) } },
        )
        loadSavedCalibration()
        applyIntentOverrides()
        imuTracker.reclineEnabled = reclineMode
        soundEngine.enabled = uiSoundsEnabled
        phoneAudioSink = PhoneAudioSink().apply { start() }

        uiSoundPool = UiSoundPool(this).apply {
            soundsEnabled = uiSoundsEnabled
            hapticsEnabled = uiHapticsEnabled
        }
        menuRenderer = MenuRenderer(this, uiSoundPool)
        menuRenderer.onMenuOpenFlagChanged = { open ->
            uiHandler.post {
                if (open) {
                    netClient.sendInputAction(Protocol.INPUT_ACTION_BUTTON_STATE, flags = 0)
                } else if (windowPickerOpen) {
                    windowPickerOpen = false
                }
                sendCaptureLease()
            }
        }
        menuRenderer.onScreenChanged = { screen ->
            uiHandler.post {
                if (screen != ScreenId.WINDOWS_MANAGER && windowPickerOpen) {
                    windowPickerOpen = false
                }
                if (screen != ScreenId.HOME_MEDIA && activeSearchCatalogKind != "media") {
                    mediaCatalogFilter = "all"
                }
                sendCaptureLease()
                when (screen) {
                    ScreenId.HOME_APPS -> {
                        requestHostCatalog("apps", offset = 0, query = pcCatalogQueries["apps"] ?: "")
                    }
                    ScreenId.HOME_MEDIA -> {
                        requestHostCatalog(
                            "media",
                            offset = 0,
                            query = pcCatalogQueries["media"] ?: "",
                            filter = mediaCatalogFilter,
                        )
                    }
                    ScreenId.WINDOWS_MANAGER -> {
                        if (windowPickerOpen) {
                            requestHostCatalog("windows", offset = 0, query = "")
                        }
                    }
                    else -> Unit
                }
            }
        }
        menuRenderer.onEvent = { ev -> uiHandler.post { dispatchMenuEvent(ev) } }
        renderer.menuRenderer = menuRenderer
        syncSpatialUiSnapshot()

        glView = GLSurfaceView(this).apply {
            setEGLContextClientVersion(3)
            preserveEGLContextOnPause = true
            setRenderer(renderer)
            renderMode = GLSurfaceView.RENDERMODE_CONTINUOUSLY
            contentDescription = "VR viewport. Tap to click, hold 0.5 seconds to recenter, hold 1.4 seconds to open the menu."
            setOnTouchListener { _, ev ->
                val nowMs = SystemClock.uptimeMillis()
                when (ev.actionMasked) {
                    MotionEvent.ACTION_DOWN -> {
                        if (::menuRenderer.isInitialized) {
                            menuRenderer.onJioDiveDown(nowMs)
                        }
                    }
                    MotionEvent.ACTION_UP -> {
                        val holdEv = if (::menuRenderer.isInitialized) menuRenderer.onJioDiveUp(nowMs) else HoldDetector.Event.TAP
                        if (holdEv == HoldDetector.Event.TAP && (!::menuRenderer.isInitialized || !menuRenderer.isInteractive)) {
                            if (renderer.keyboardOverlay.visible) {
                                renderer.triggerHoveredKey()
                            } else if (poseConnected && videoConnected) {
                                netClient.sendInputAction(
                                    Protocol.INPUT_ACTION_CLICK,
                                    flags = Protocol.INPUT_BTN_TRIGGER or Protocol.INPUT_BTN_A,
                                )
                            } else {
                                imuTracker.recenterYaw()
                            }
                        }
                    }
                    MotionEvent.ACTION_CANCEL -> {
                        if (::menuRenderer.isInitialized) menuRenderer.onJioDiveCancel()
                    }
                }
                true
            }
        }

        setupSheet = PhoneSetupSheet(
            this,
            uiHandler,
            object : PhoneSetupSheet.Callbacks {
                override fun onSelectLink(wifi: Boolean) {
                    soundEngine.play(UiSoundEngine.Cue.CLICK)
                    setLinkMode(wifi)
                }

                override fun onScanWifi() {
                    soundEngine.play(UiSoundEngine.Cue.CLICK)
                    triggerWifiDiscovery(showPromptIfMissing = false)
                }

                override fun onApplyWifi(ip: String, pin: String) {
                    soundEngine.play(UiSoundEngine.Cue.CLICK)
                    if (pin.isNotEmpty()) wifiPin = pin
                    if (ip.isNotEmpty()) {
                        wifiMode = true
                        wifiHost = ip
                        if (::btnLink.isInitialized) btnLink.text = "WIFI"
                        netClient.setTargetHost(ip, wifiPin)
                    } else if (pin.isNotEmpty()) {
                        netClient.setAuthPin(wifiPin)
                    }
                    saveCalibration()
                    refreshCalibText()
                    syncSetupSheet()
                }

                override fun onToggleRefresh() {
                    soundEngine.play(UiSoundEngine.Cue.CLICK)
                    toggleRefreshRate()
                }

                override fun onCycleCas() {
                    soundEngine.play(UiSoundEngine.Cue.CLICK)
                    cycleCasStrength()
                }

                override fun onCycleDim() {
                    soundEngine.play(UiSoundEngine.Cue.CLICK)
                    cycleBrightness()
                }

                override fun onToggleRecline() {
                    soundEngine.play(UiSoundEngine.Cue.CLICK)
                    reclineMode = !reclineMode
                    imuTracker.reclineEnabled = reclineMode
                    saveCalibration()
                    syncSetupSheet()
                    syncSpatialUiSnapshot()
                }

                override fun onToggleSolidGlass() {
                    soundEngine.play(UiSoundEngine.Cue.CLICK)
                    solidGlass = !solidGlass
                    saveCalibration()
                    syncSetupSheet()
                    syncSpatialUiSnapshot()
                }

                override fun onToggleReduceMotion() {
                    soundEngine.play(UiSoundEngine.Cue.CLICK)
                    reduceMotion = !reduceMotion
                    saveCalibration()
                    syncSetupSheet()
                    syncSpatialUiSnapshot()
                }

                override fun onEnterVrImmediate() {
                    soundEngine.play(UiSoundEngine.Cue.OPEN)
                    setSetupVisible(false)
                }
            },
        )

        val root = FrameLayout(this)
        root.setBackgroundColor(Color.BLACK)
        root.addView(glView)
        root.addView(buildCalibDrawer())
        root.addView(buildToastBanner())
        root.addView(buildHudOverlay())
        root.addView(setupSheet.rootView)
        setContentView(root)
        setSetupVisible(setupVisible, immediate = true)
        syncSpatialUiSnapshot()
        syncSetupSheet()
        applyImmersiveInsets()
        refreshCalibText()
        if (initKbOpen) {
            setKeyboardVisible(true)
        }
        updateAccessibilityLabels()

        registerDisplayRotationListener()
        if (wifiMode && wifiHost.isBlank()) {
            triggerWifiDiscovery(showPromptIfMissing = false)
        }
    }

    private fun applyIntentOverrides() {
        val it = intent ?: return
        if (it.hasExtra("use_60hz")) {
            use60Hz = it.getBooleanExtra("use_60hz", use60Hz)
        }
        if (it.hasExtra("wifi_mode")) {
            wifiMode = it.getBooleanExtra("wifi_mode", wifiMode)
        }
        if (it.hasExtra("wifi_host")) {
            wifiHost = it.getStringExtra("wifi_host") ?: wifiHost
        }
        if (it.hasExtra("wifi_pin")) {
            val newPin = it.getStringExtra("wifi_pin")?.trim().orEmpty()
            if (newPin.isNotEmpty()) {
                wifiPin = newPin
                getSharedPreferences("t8vr_calib", MODE_PRIVATE).edit().putString("wifi_pin", wifiPin).apply()
                if (::netClient.isInitialized) netClient.setAuthPin(wifiPin)
            }
        }
        if (it.hasExtra("dim_idx")) {
            dimIdx = it.getIntExtra("dim_idx", dimIdx).coerceIn(0, 2)
        }
        if (it.hasExtra("auto_hide_hud")) {
            autoHideHud = it.getBooleanExtra("auto_hide_hud", autoHideHud)
        }
        if (it.hasExtra("cas_strength")) {
            casStrength = it.getFloatExtra("cas_strength", casStrength).coerceIn(0f, 1f)
        }
        if (it.hasExtra("cb_mode")) {
            cbMode = it.getIntExtra("cb_mode", cbMode).coerceIn(0, 3)
        }
        if (it.hasExtra("kb_open")) {
            initKbOpen = it.getBooleanExtra("kb_open", false)
        }
        if (it.hasExtra("gov_enabled")) {
            thermalGovEnabled = it.getBooleanExtra("gov_enabled", thermalGovEnabled)
        }
        if (it.hasExtra("gov_stage")) {
            forcedGovStage = it.getIntExtra("gov_stage", -1)
        }
        if (it.hasExtra("break_reminder")) {
            breakReminderEnabled = it.getBooleanExtra("break_reminder", breakReminderEnabled)
        }
        if (::renderer.isInitialized) {
            renderer.casStrength = casStrength
            renderer.colorBlindMode = cbMode
        }
        thermalGovernor.enabled = thermalGovEnabled
        thermalGovernor.breakReminderEnabled = breakReminderEnabled
    }

    private fun dimLevelValue(idx: Int): Float = when (idx) {
        1 -> 0.15f
        2 -> 0.70f
        else -> 0.35f
    }

    private fun dimLevelLabel(idx: Int): String = when (idx) {
        1 -> "DIM:15%"
        2 -> "DIM:70%"
        else -> "DIM:35%"
    }

    private fun loadSavedCalibration() {
        val prefs = getSharedPreferences("t8vr_calib", MODE_PRIVATE)
        renderer.screenIpdMm = prefs.getFloat("screen_ipd_mm", 71.5f)
        renderer.zoom = prefs.getFloat("zoom", 0.87f)
        renderer.k1 = prefs.getFloat("k1", 0.55f)
        renderer.k2 = prefs.getFloat("k2", -0.04f)
        renderer.caOffset = prefs.getFloat("ca_offset", 0.012f)
        renderer.renderFovDeg = prefs.getFloat("render_fov_deg", 110.0f)
        renderer.viewFovDeg = prefs.getFloat("view_fov_deg", 96.0f)
        renderer.atwEnabled = true
        renderer.lensWarpEnabled = true
        renderer.predictEnabled = false
        renderer.gridEnabled = false
        imuTracker.smoothEnabled = true
        use60Hz = prefs.getBoolean("use_60hz", true)
        wifiMode = prefs.getBoolean("wifi_mode", false)
        wifiHost = prefs.getString("wifi_host", "") ?: ""
        wifiPin = prefs.getString("wifi_pin", "") ?: ""
        casStrength = prefs.getFloat("cas_strength", 0.55f).coerceIn(0f, 1f)
        cbMode = prefs.getInt("cb_mode", 0).coerceIn(0, 3)
        thermalGovEnabled = prefs.getBoolean("thermal_gov_enabled", true)
        breakReminderEnabled = prefs.getBoolean("break_reminder", true)
        renderer.casStrength = casStrength
        renderer.colorBlindMode = cbMode
        thermalGovernor.enabled = thermalGovEnabled
        thermalGovernor.breakReminderEnabled = breakReminderEnabled
        autoHideHud = !benchmarkMode
        dimIdx = prefs.getInt("dim_idx", 0).coerceIn(0, 2)
        theaterMode = prefs.getBoolean("theater_mode", false)
        ambientLighting = prefs.getBoolean("ambient_lighting", true)
        pcImmersion = prefs.getFloat("immersion", 0f).coerceIn(0f, 1f)
        depthCardEnabled = prefs.getBoolean("depth_card_enabled", false)
        pcEnvironmentLocal = prefs.getString("pc_environment", "studio") ?: "studio"
        autoHideCursor = prefs.getBoolean("auto_hide_cursor", true)
        reclineMode = prefs.getBoolean("recline_mode", false)
        solidGlass = prefs.getBoolean("solid_glass", false)
        reduceMotion = prefs.getBoolean("reduce_motion", false)
        uiSoundsEnabled = prefs.getBoolean("ui_sounds", true)
        uiHapticsEnabled = prefs.getBoolean("ui_haptics", true)
        uiBrightness = prefs.getFloat("ui_brightness", dimLevelValue(dimIdx)).coerceIn(0.05f, 1.0f)
        breakIntervalMin = prefs.getInt("break_interval_min", if (breakReminderEnabled) 20 else 0)
        uiDwellMs = prefs.getLong("ui_dwell_ms", 850L).coerceIn(450L, 1500L)
        if (::imuTracker.isInitialized) imuTracker.reclineEnabled = reclineMode
        soundEngine.enabled = uiSoundsEnabled
        phoneAudioSink = PhoneAudioSink().apply { start() }
        if (::uiSoundPool.isInitialized) {
            uiSoundPool.soundsEnabled = uiSoundsEnabled
            uiSoundPool.hapticsEnabled = uiHapticsEnabled
        }
    }

    private fun saveCalibration(syncHost: Boolean = false) {
        if (benchmarkMode) return
        getSharedPreferences("t8vr_calib", MODE_PRIVATE).edit()
            .putFloat("screen_ipd_mm", renderer.screenIpdMm)
            .putFloat("zoom", renderer.zoom)
            .putFloat("k1", renderer.k1)
            .putFloat("k2", renderer.k2)
            .putFloat("ca_offset", renderer.caOffset)
            .putFloat("render_fov_deg", renderer.renderFovDeg)
            .putFloat("view_fov_deg", renderer.viewFovDeg)
            .putBoolean("use_60hz", use60Hz)
            .putBoolean("wifi_mode", wifiMode)
            .putString("wifi_host", wifiHost)
            .putString("wifi_pin", wifiPin)
            .putFloat("cas_strength", casStrength)
            .putInt("cb_mode", cbMode)
            .putBoolean("thermal_gov_enabled", thermalGovEnabled)
            .putBoolean("break_reminder", breakReminderEnabled)
            .putInt("dim_idx", dimIdx)
            .putBoolean("theater_mode", theaterMode)
            .putBoolean("ambient_lighting", ambientLighting)
            .putFloat("immersion", pcImmersion)
            .putBoolean("depth_card_enabled", depthCardEnabled)
            .putString("pc_environment", pcEnvironmentLocal)
            .putBoolean("auto_hide_cursor", autoHideCursor)
            .putBoolean("recline_mode", reclineMode)
            .putBoolean("solid_glass", solidGlass)
            .putBoolean("reduce_motion", reduceMotion)
            .putBoolean("ui_sounds", uiSoundsEnabled)
            .putBoolean("ui_haptics", uiHapticsEnabled)
            .putFloat("ui_brightness", uiBrightness)
            .putInt("break_interval_min", breakIntervalMin)
            .putLong("ui_dwell_ms", uiDwellMs)
            .apply()
        if (syncHost) sendHostCalibration()
    }

    private fun applyRemoteCalibration(pkt: CalibrationPacket) {
        uiHandler.post {
            renderer.screenIpdMm = pkt.screenIpdMm.coerceIn(52f, 78f)
            renderer.zoom = pkt.zoom.coerceIn(0.55f, 1.30f)
            renderer.k1 = pkt.k1.coerceIn(-0.25f, 0.55f)
            renderer.k2 = pkt.k2.coerceIn(-0.20f, 0.30f)
            renderer.caOffset = pkt.caOffset.coerceIn(0f, 0.04f)
            renderer.renderFovDeg = pkt.renderFovDeg.coerceIn(70f, 130f)
            renderer.viewFovDeg = pkt.viewFovDeg.coerceIn(70f, 120f)

            if ((pkt.actionFlags and Protocol.CALIB_ACTION_RECENTER) != 0) {
                imuTracker.recenterYaw()
            }
            if ((pkt.actionFlags and Protocol.CALIB_FLAG_SYNC_STATES) != 0) {
                renderer.atwEnabled = (pkt.actionFlags and Protocol.CALIB_STATE_ATW_ON) != 0
                renderer.lensWarpEnabled = (pkt.actionFlags and Protocol.CALIB_STATE_WARP_ON) != 0
                renderer.predictEnabled = (pkt.actionFlags and Protocol.CALIB_STATE_PREDICT_ON) != 0
                renderer.gridEnabled = (pkt.actionFlags and Protocol.CALIB_STATE_GRID_ON) != 0
            } else {
                if ((pkt.actionFlags and Protocol.CALIB_ACTION_TOGGLE_ATW) != 0) {
                    renderer.atwEnabled = !renderer.atwEnabled
                }
                if ((pkt.actionFlags and Protocol.CALIB_ACTION_TOGGLE_WARP) != 0) {
                    renderer.lensWarpEnabled = !renderer.lensWarpEnabled
                }
            }

            saveCalibration(syncHost = false)
            refreshGlLut()
            refreshCalibText()
            if (pkt.seq > 1) {
                showCalibToast(
                    String.format(
                        Locale.US,
                        "IPD %.1fmm | Zoom %.2f",
                        renderer.screenIpdMm,
                        renderer.zoom,
                    ),
                )
            }
        }
    }

    private fun refreshGlLut() {
        if (!::renderer.isInitialized) return
        if (lutEnabled) {
            val eyeAspect = (resources.displayMetrics.widthPixels * 0.5f / resources.displayMetrics.heightPixels.coerceAtLeast(1)).coerceIn(0.6f, 1.5f)
            val leftPts = VrGlRenderer.generateRadialLutMesh(17, renderer.k1, renderer.k2, renderer.zoom, eyeAspect, -1f)
            val rightPts = VrGlRenderer.generateRadialLutMesh(17, renderer.k1, renderer.k2, renderer.zoom, eyeAspect, +1f)
            renderer.uploadLutMesh(17, leftPts, rightPts)
        }
        renderer.lutEnabled = lutEnabled
    }

    private fun nextMenuCommandId(): Int = menuCommandId.updateAndGet { if (it >= Int.MAX_VALUE - 1) 1 else it + 1 }

    private fun sendHostCommand(action: String, value: Any? = null, extras: JSONObject? = null) {
        if (!netClient.menuReady) {
            if (::renderer.isInitialized) renderer.spatialOverlay.showBanner("PC menu channel is reconnecting", tone = 3)
            return
        }
        val packet = JSONObject().put("id", nextMenuCommandId()).put("action", action)
        if (value != null) packet.put("value", value)
        if (extras != null) {
            val keys = extras.keys()
            while (keys.hasNext()) {
                val key = keys.next()
                packet.put(key, extras.get(key))
            }
        }
        if (!netClient.sendMenu(MenuWire.COMMAND, packet)) {
            renderer.spatialOverlay.showBanner("PC command queue is full", tone = 3)
        }
    }

    private fun requestHostCatalog(
        kind: String,
        offset: Int = 0,
        refresh: Boolean = false,
        query: String = pcCatalogQueries[kind] ?: "",
        filter: String = if (kind == "media") mediaCatalogFilter else "all",
    ) {
        pendingAssets.clear()
        activePcCatalog = kind
        pcCatalogQuery = query
        pcCatalogQueries[kind] = query
        pcCatalogOffset = offset.coerceAtLeast(0)
        pcCatalogLoading = true
        pcCatalogError = ""
        pcCatalogItems[kind] = mutableListOf()
        pcCatalogEntries[kind] = mutableListOf()
        syncSpatialUiSnapshot()
        val command = JSONObject()
            .put("id", nextMenuCommandId())
            .put("action", "catalog")
            .put("kind", kind)
            .put("offset", pcCatalogOffset)
            .put("query", query.take(120))
            .put("refresh", refresh)
        if (kind == "media") {
            command.put("filter", filter)
        }
        if (!netClient.sendMenu(MenuWire.COMMAND, command)) {
            pcCatalogLoading = false
            pcCatalogError = "PC library is reconnecting"
            syncSpatialUiSnapshot()
        }
    }

    private fun sendHostCalibration() {
        if (!::renderer.isInitialized || !netClient.menuReady) return
        val value = JSONObject()
            .put("screen_ipd_mm", Math.round(renderer.screenIpdMm * 100.0) / 100.0)
            .put("zoom", Math.round(renderer.zoom * 1000.0) / 1000.0)
            .put("k1", Math.round(renderer.k1 * 1000.0) / 1000.0)
            .put("k2", Math.round(renderer.k2 * 1000.0) / 1000.0)
            .put("ca_offset", Math.round(renderer.caOffset * 10000.0) / 10000.0)
        sendHostCommand("calibration", value)
    }

    private fun sendCaptureLease() {
        if (!::renderer.isInitialized || !netClient.menuReady || !poseConnected) return
        val newMenuOpen = ::menuRenderer.isInitialized && menuRenderer.isInteractive
        val owner = when {
            renderer.keyboardOverlay.visible && activeSearchCatalogKind != null -> "local_keyboard"
            renderer.keyboardOverlay.visible -> "keyboard"
            newMenuOpen && menuRenderer.store.screen == ScreenId.CONNECT -> "recovery"
            newMenuOpen -> "menu"
            else -> "none"
        }
        val packet = JSONObject().put("owner", owner)
        if (owner == "menu" || owner == "recovery") {
            val anchor = JSONArray()
            renderer.spatialAnchorQuaternion().forEach { anchor.put(it.toDouble()) }
            packet.put("anchor", anchor)
            val rect = JSONArray()
            menuRenderer.activePanelRect().forEach { rect.put(it.toDouble()) }
            packet.put("rect", rect)
        }
        netClient.sendMenu(MenuWire.CAPTURE, packet)
    }

    private fun sendHostTelemetry() {
        if (!netClient.menuReady || !poseConnected) return
        val dec = decoder
        val packet = JSONObject()
            .put("maxMbps", 80)
            .put("queue", dec?.queuedFrameCount ?: 0)
            .put("decodeMs", (dec?.lastDecodeMs ?: 0f).toDouble())
            .put("jitterMs", netClient.jitterMs.toDouble())
            .put("stage", govStage)
            .put("thermal", govStage)
            .put("batteryC", lastBatTempC.toDouble())
            .put("headroom", cachedHeadroom.toDouble())
            .put("dropped", dec?.droppedFrames ?: 0L)
            .put("clockRttMs", netClient.syncRttMs.toDouble())
            .put("clockOffsetNs", netClient.clockOffsetNs)
            .put("skinC", ((if (!skinTempC.isNaN() && skinTempC > 0f) skinTempC else lastBatTempC + 2.3f).coerceIn(0f, 85f)).toDouble())
            .put("camFps", camFps.coerceIn(0, 30))
            .put("dimRoom", if (lastDimRoom) 1 else 0)
        netClient.sendMenu(MenuWire.TELEMETRY, packet)
    }

    private fun handleMenuMessage(kind: Int, value: JSONObject) {
        when (kind) {
            MenuWire.HELLO -> {
                sendHostCalibration()
                sendHostCommand(
                    "device_info",
                    JSONObject()
                        .put("model", Build.MODEL ?: "")
                        .put("manufacturer", Build.MANUFACTURER ?: ""),
                )
                sendCaptureLease()
                sendHostTelemetry()
            }
            MenuWire.STATE -> {
                pcState = value
                if (value.has("environment")) {
                    pcEnvironmentLocal = value.optString("environment", pcEnvironmentLocal)
                }
                if (value.has("theater")) {
                    theaterMode = value.optBoolean("theater", theaterMode)
                }
                if (value.has("immersion")) {
                    pcImmersion = value.optDouble("immersion", pcImmersion.toDouble()).toFloat().coerceIn(0f, 1f)
                    updateCameraPassthroughAndPipeline()
                }
                if (value.has("ambientLight")) {
                    ambientLighting = value.optBoolean("ambientLight", ambientLighting)
                }
                if (value.has("depthCard")) {
                    depthCardEnabled = value.optBoolean("depthCard", depthCardEnabled)
                }
                if (value.has("spatialAudio")) {
                    spatialAudioEnabled = value.optBoolean("spatialAudio", spatialAudioEnabled)
                }
                if (value.has("audioOutput")) {
                    audioOutputMode = value.optString("audioOutput", audioOutputMode)
                    phoneAudioSink?.enabled = (audioOutputMode != "pc")
                }
                if (value.has("lensPreset")) {
                    lensPresetId = value.optString("lensPreset", lensPresetId)
                }
                if (value.has("sceneLuminance") && ::menuRenderer.isInitialized) {
                    val lum = value.optDouble("sceneLuminance", 0.15).toFloat()
                    if (lum.isFinite()) menuRenderer.setTargetSceneLuminance(lum)
                }
                val confirmedMode = value.optString("mode", "desktop")
                if (pendingModeRequested == confirmedMode) {
                    pendingModeRequested = null
                }
                val warning = value.optBoolean("elevatedWarning", false)
                if (warning && !lastIntegrityWarning && ::menuRenderer.isInitialized) {
                    menuRenderer.showToast(
                        "Admin window — run PC host as Admin",
                        "shield-alert",
                        ToastSeverity.WARN,
                        key = "uipi",
                    )
                } else if (!warning && lastIntegrityWarning && ::menuRenderer.isInitialized) {
                    menuRenderer.clearToast("uipi")
                }
                lastIntegrityWarning = warning
                if (value.has("voiceMode")) {
                    val remoteVm = value.optString("voiceMode", voiceMode)
                    if (remoteVm == "off") {
                        voiceMode = "off"
                        if (::micUplink.isInitialized) {
                            micUplink.setMode("off")
                            micUplink.stop()
                        }
                    } else if (hasRecordAudioPermission() && remoteVm != voiceMode && (remoteVm == "ptt" || remoteVm == "vad")) {
                        voiceMode = remoteVm
                        if (::micUplink.isInitialized) {
                            micUplink.setMode(remoteVm)
                            if (isResumed) micUplink.start()
                        }
                    }
                }
                if (value.has("camMix")) {
                    val nextMix = value.optDouble("camMix", camMix.toDouble()).toFloat().coerceIn(0f, 1f)
                    if (abs(nextMix - camMix) > 1e-4f) {
                        camMix = nextMix
                        updateCameraPassthroughAndPipeline()
                    }
                }
                val vSeq = value.optInt("voiceSeq", 0)
                if (vSeq > lastHandledVoiceSeq) {
                    lastHandledVoiceSeq = vSeq
                    handleVoiceUiAction(
                        value.optString("voiceUiAction", ""),
                        value.optString("voiceSearchQuery", ""),
                        value.optString("lastVoiceText", ""),
                    )
                }
                syncSpatialUiSnapshot()
            }
            MenuWire.RESULT -> {
                if (value.optBoolean("ok", false)) {
                    if (value.has("clipText")) {
                        val txt = value.optString("clipText", "")
                        if (txt.isNotEmpty()) {
                            val cm = getSystemService(CLIPBOARD_SERVICE) as? ClipboardManager
                            cm?.setPrimaryClip(ClipData.newPlainText("t8vr", txt))
                            if (::menuRenderer.isInitialized) {
                                menuRenderer.showToast("Clipboard pulled from PC", "layers", ToastSeverity.INFO, key = "clip")
                            }
                        }
                    }
                    if (value.has("lutPath") && ::menuRenderer.isInitialized) {
                        menuRenderer.showToast("LUT calibration saved", "layers", ToastSeverity.INFO, key = "lut")
                    }
                } else {
                    pendingModeRequested = null
                    val error = value.optString("error", "PC command failed")
                    if (::menuRenderer.isInitialized) {
                        menuRenderer.showToast(error.take(36), "triangle-alert", ToastSeverity.WARN)
                    }
                    syncSpatialUiSnapshot()
                }
            }
            MenuWire.CATALOG -> {
                val kindName = value.optString("kind", activePcCatalog)
                if (kindName.isEmpty()) return
                if (activePcCatalog.isEmpty() || kindName != activePcCatalog) return
                activePcCatalog = kindName
                if (value.optBoolean("reset", false)) {
                    pendingAssets.clear()
                    pcCatalogItems[kindName] = mutableListOf()
                    pcCatalogEntries[kindName] = mutableListOf()
                    pcCatalogOffset = value.optInt("offset", 0)
                    pcCatalogTotal = value.optInt("total", 0)
                    pcCatalogError = ""
                }
                val item = value.optJSONObject("item")
                if (item != null) {
                    val id = item.optString("id", "")
                    val title = item.optString("title", "")
                    val icon = item.optString("icon", "")
                    val format = item.optString("format", "")
                    val itemKind = item.optString("kind", "")
                    if (id.isNotEmpty() && title.isNotEmpty()) {
                        pcCatalogItems.getOrPut(kindName) { mutableListOf() }
                            .add(SpatialSystemOverlay.RemoteItem(id, title))
                        pcCatalogEntries.getOrPut(kindName) { mutableListOf() }
                            .add(CatalogItem(id = id, title = title, icon = icon, format = format, kind = itemKind))
                        if (kindName == "apps" || kindName == "media") requestHostAsset(kindName, id)
                    }
                }
                val error = value.optString("error", "")
                if (error.isNotEmpty()) {
                    pcCatalogLoading = false
                    pcCatalogError = error
                    if (::menuRenderer.isInitialized) {
                        menuRenderer.showToast(error.take(36), "triangle-alert", ToastSeverity.WARN)
                    }
                }
                if (value.optBoolean("done", false)) pcCatalogLoading = false
                syncSpatialUiSnapshot()
            }
            MenuWire.ASSET -> handleMenuAsset(value)
        }
    }

    private fun assetPrefKey(kind: String, id: String) = "$kind:$id"

    private fun assetFile(hash: String): File? {
        if (!hash.matches(Regex("[0-9a-f]{64}"))) return null
        return File(File(cacheDir, "menu-assets"), "$hash.bin")
    }

    private fun requestHostAsset(kind: String, id: String) {
        val prefs = getSharedPreferences("t8vr_menu_assets", MODE_PRIVATE)
        val prefKey = assetPrefKey(kind, id)
        val savedHash = prefs.getString(prefKey, "") ?: ""
        val file = assetFile(savedHash)
        val knownHash = if (file?.isFile == true) savedHash else ""
        val alreadyInAtlas = ::menuRenderer.isInitialized && menuRenderer.hasThumbKey(prefKey)
        if (knownHash.isNotEmpty() && !alreadyInAtlas) {
            assetDecodeWorker.execute {
                val bitmap = BitmapFactory.decodeFile(file!!.absolutePath)
                if (bitmap != null) uiHandler.post { attachRemoteAsset(kind, id, bitmap) }
            }
        }
        sendHostCommand("asset", id, JSONObject().put("kind", kind).put("known", knownHash))
    }

    private fun handleMenuAsset(value: JSONObject) {
        val kind = value.optString("kind", "")
        val id = value.optString("id", "")
        val hash = value.optString("hash", "")
        val index = value.optInt("index", -1)
        val total = value.optInt("total", 0)
        if ((kind != "apps" && kind != "media") || kind != activePcCatalog || id.isEmpty() ||
            assetFile(hash) == null || total !in 1..256 || index !in 0 until total) return
        if (pcCatalogEntries[kind]?.none { it.id == id } != false) return
        val key = assetPrefKey(kind, id)
        var transfer = pendingAssets[key]
        if (transfer == null || transfer.hash != hash || transfer.chunks.size != total) {
            transfer = PendingAsset(kind, id, hash, arrayOfNulls(total))
            pendingAssets[key] = transfer
        }
        if (transfer.chunks[index] == null) {
            val chunk = try { Base64.decode(value.optString("data", ""), Base64.DEFAULT) } catch (_: IllegalArgumentException) { return }
            transfer.chunks[index] = chunk
            transfer.receivedBytes += chunk.size
            if (transfer.receivedBytes > 128 * 1024) {
                pendingAssets.remove(key)
                return
            }
        }
        if (transfer.chunks.any { it == null }) return
        pendingAssets.remove(key)
        val data = ByteArray(transfer.receivedBytes)
        var offset = 0
        for (chunk in transfer.chunks) {
            val bytes = chunk ?: return
            bytes.copyInto(data, offset)
            offset += bytes.size
        }
        assetDecodeWorker.execute {
            val digest = MessageDigest.getInstance("SHA-256").digest(data)
                .joinToString("") { "%02x".format(it.toInt() and 0xff) }
            if (digest != hash) return@execute
            val file = assetFile(hash) ?: return@execute
            try {
                file.parentFile?.mkdirs()
                file.writeBytes(data)
                val bitmap = BitmapFactory.decodeByteArray(data, 0, data.size) ?: return@execute
                getSharedPreferences("t8vr_menu_assets", MODE_PRIVATE).edit()
                    .putString(assetPrefKey(kind, id), hash).apply()
                uiHandler.post { attachRemoteAsset(kind, id, bitmap) }
            } catch (_: Exception) { }
        }
    }

    private fun attachRemoteAsset(kind: String, id: String, bitmap: Bitmap) {
        if (kind != activePcCatalog) {
            bitmap.recycle()
            return
        }
        val entries = pcCatalogEntries[kind]
        if (entries == null || entries.none { it.id == id }) {
            bitmap.recycle()
            return
        }
        if (::menuRenderer.isInitialized) {
            val activeKeys = entries.take(6).mapTo(HashSet()) { ThumbSlotAllocator.keyFor(kind, it.id) }
            menuRenderer.putThumbBitmap(ThumbSlotAllocator.keyFor(kind, id), bitmap, activeKeys)
        }
        bitmap.recycle()
    }

    private fun buildToastBanner(): View {
        toastText = TextView(this).apply {
            setTextColor(0xFF99EEFF.toInt())
            setBackgroundColor(0xBB000000.toInt())
            textSize = 10f
            setPadding(18, 6, 18, 6)
            visibility = View.GONE
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        }
        return FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.WRAP_CONTENT,
            FrameLayout.LayoutParams.WRAP_CONTENT,
            Gravity.TOP or Gravity.CENTER_HORIZONTAL,
        ).let { lp ->
            lp.topMargin = 10
            toastText.layoutParams = lp
            toastText
        }
    }

    private fun showCalibToast(msg: String) {
        if (!::toastText.isInitialized || calibVisible) return
        toastText.text = msg
        toastText.visibility = View.VISIBLE
        uiHandler.removeCallbacks(hideToastRunnable)
        uiHandler.postDelayed(hideToastRunnable, 1800L)
    }

    private fun buildCalibDrawer(): View {
        calibDrawer = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER_HORIZONTAL
            setBackgroundColor(0xCC0D1824.toInt())
            setPadding(24, 14, 24, 14)
            visibility = View.GONE
        }

        calibValueText = TextView(this).apply {
            setTextColor(Color.WHITE)
            textSize = 11f
            setPadding(0, 0, 0, 8)
        }
        calibDrawer.addView(calibValueText)

        val row1 = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        row1.addView(makeToggleButton("IPD -", "Decrease screen IPD by 0.5 millimeters") { adjustIpd(-0.5f) })
        row1.addView(makeToggleButton("IPD +", "Increase screen IPD by 0.5 millimeters") { adjustIpd(+0.5f) })
        row1.addView(makeToggleButton("ZOOM -", "Decrease optical zoom") { adjustZoom(-0.02f) })
        row1.addView(makeToggleButton("ZOOM +", "Increase optical zoom") { adjustZoom(+0.02f) })
        calibDrawer.addView(row1)

        val row2 = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT,
                LinearLayout.LayoutParams.WRAP_CONTENT,
            ).apply { topMargin = 8 }
        }
        btnRefresh = makeToggleButton(if (use60Hz) "60Hz COOL" else "120Hz SMOOTH") {
            use60Hz = !use60Hz
            applyEffectiveRefreshRate()
            btnRefresh.text = if (use60Hz) "60Hz COOL" else "120Hz SMOOTH"
            saveCalibration()
            updateAccessibilityLabels()
            showCalibToast(
                if (govForce60Hz && !use60Hz) "Thermal Gov holding 60Hz" else if (use60Hz) "60Hz Cool Mode" else "120Hz Smooth Mode",
            )
        }
        row2.addView(btnRefresh)
        row2.addView(makeToggleButton("RESET", "Reset optical fit, thermal, CAS, and color-blind defaults") {
            renderer.screenIpdMm = 71.5f
            renderer.zoom = 0.87f
            renderer.k1 = 0.55f
            renderer.k2 = -0.04f
            renderer.caOffset = 0.012f
            casStrength = 0.55f
            cbMode = 0
            renderer.casStrength = casStrength
            renderer.colorBlindMode = 0
            thermalGovEnabled = true
            breakReminderEnabled = true
            thermalGovernor.enabled = true
            thermalGovernor.breakReminderEnabled = true
            thermalGovernor.reset()
            use60Hz = true
            govStage = ThermalGovernor.STAGE_COOL
            govForce60Hz = false
            govMinPanel = 0.15f
            renderer.softDim = 1.0f
            applyEffectiveRefreshRate()
            applyEffectiveBrightness()
            applyRenderScale(1.0f)
            btnRefresh.text = "60Hz COOL"
            btnCas.text = casLabel(casStrength)
            btnGov.text = "GOV:AUTO"
            btnBreak.text = "BRK:20M"
            btnColorBlind.text = cbLabel(cbMode)
            saveCalibration()
            refreshCalibText()
            updateAccessibilityLabels()
            showCalibToast("Reset to JioDive defaults")
        })
        calibDrawer.addView(row2)

        val row3 = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT,
                LinearLayout.LayoutParams.WRAP_CONTENT,
            ).apply { topMargin = 8 }
        }
        btnCas = makeToggleButton(casLabel(casStrength)) {
            casStrength = nextCasStrength(casStrength)
            renderer.casStrength = casStrength
            btnCas.text = casLabel(casStrength)
            saveCalibration()
            updateAccessibilityLabels()
            showCalibToast("${casLabel(casStrength)} sharpen")
        }
        btnGov = makeToggleButton(if (thermalGovEnabled) "GOV:AUTO" else "GOV:OFF") {
            thermalGovEnabled = !thermalGovEnabled
            thermalGovernor.enabled = thermalGovEnabled
            if (!thermalGovEnabled) {
                thermalGovernor.reset()
                govStage = ThermalGovernor.STAGE_COOL
                govForce60Hz = false
                govMinPanel = 0.15f
                renderer.softDim = 1.0f
                applyEffectiveRefreshRate()
                applyEffectiveBrightness()
                applyRenderScale(1.0f)
            }
            btnGov.text = if (thermalGovEnabled) "GOV:AUTO" else "GOV:OFF"
            saveCalibration()
            updateAccessibilityLabels()
            showCalibToast(if (thermalGovEnabled) "Thermal Governor AUTO" else "Thermal Governor OFF")
        }
        btnBreak = makeToggleButton(if (breakReminderEnabled) "BRK:20M" else "BRK:OFF") {
            breakReminderEnabled = !breakReminderEnabled
            thermalGovernor.breakReminderEnabled = breakReminderEnabled
            btnBreak.text = if (breakReminderEnabled) "BRK:20M" else "BRK:OFF"
            saveCalibration()
            updateAccessibilityLabels()
            showCalibToast(if (breakReminderEnabled) "20m Break Reminder ON" else "Break Reminder OFF")
        }
        btnColorBlind = makeToggleButton(cbLabel(cbMode)) {
            cbMode = (cbMode + 1) % 4
            renderer.colorBlindMode = cbMode
            btnColorBlind.text = cbLabel(cbMode)
            saveCalibration()
            updateAccessibilityLabels()
            showCalibToast(cbToast(cbMode))
        }
        row3.addView(btnCas)
        row3.addView(btnGov)
        row3.addView(btnBreak)
        row3.addView(btnColorBlind)
        calibDrawer.addView(row3)

        return FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.WRAP_CONTENT,
            FrameLayout.LayoutParams.WRAP_CONTENT,
            Gravity.TOP or Gravity.CENTER_HORIZONTAL,
        ).let { lp ->
            lp.topMargin = 14
            calibDrawer.layoutParams = lp
            calibDrawer
        }
    }

    private fun adjustIpd(delta: Float) {
        renderer.screenIpdMm = (round((renderer.screenIpdMm + delta) * 2f) / 2f).coerceIn(52f, 78f)
        saveCalibration(syncHost = true)
        refreshCalibText()
    }

    private fun adjustZoom(delta: Float) {
        renderer.zoom = (round((renderer.zoom + delta) * 100f) / 100f).coerceIn(0.55f, 1.30f)
        saveCalibration(syncHost = true)
        refreshCalibText()
    }

    private fun refreshCalibText() {
        if (!::calibValueText.isInitialized) return
        val target = if (wifiMode) wifiHost.ifBlank { "scanning..." } else "USB"
        calibValueText.text = String.format(
            Locale.US,
            "JioDive | IPD: %.1fmm | Zoom: %.2f | %s",
            renderer.screenIpdMm,
            renderer.zoom,
            target,
        )
    }

    private fun triggerWifiDiscovery(showPromptIfMissing: Boolean) {
        showCalibToast("Scanning 5 GHz Wi-Fi for PC...")
        Thread({
            val found = NetClient.discoverPcHost(this, timeoutMs = 2400)
            uiHandler.post {
                if (found != null) {
                    wifiMode = true
                    wifiHost = found.first
                    if (::btnLink.isInitialized) btnLink.text = "WIFI"
                    saveCalibration()
                    netClient.setTargetHost(found.first)
                    refreshCalibText()
                    showCalibToast("Found ${found.second}: ${found.first}")
                } else {
                    showCalibToast("No PC beacon found — run server.py --wifi")
                    if (showPromptIfMissing) showManualIpDialog()
                }
            }
        }, "WifiDiscoverThread").start()
    }

    private fun showManualIpDialog(authRejected: Boolean = false) {
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(40, 16, 40, 8)
        }
        val ipInput = EditText(this).apply {
            hint = "PC IP (e.g. 192.168.137.1)"
            setText(wifiHost)
            inputType = InputType.TYPE_CLASS_TEXT
            setSingleLine(true)
        }
        val pinInput = EditText(this).apply {
            hint = "Pair Code (shown on PC, e.g. XXXX-XXXX)"
            setText(wifiPin)
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_CAP_CHARACTERS
            setSingleLine(true)
        }
        box.addView(ipInput)
        box.addView(pinInput)
        val title = if (authRejected) "Wi-Fi Pair Code Mismatch" else "PC Wi-Fi IP & Pair Code"
        AlertDialog.Builder(this)
            .setTitle(title)
            .setMessage("Start server.py --wifi on your PC and enter its Wi-Fi IP and Pair Code:")
            .setView(box)
            .setPositiveButton("Connect Wi-Fi") { _, _ ->
                val ip = ipInput.text.toString().trim()
                val pin = pinInput.text.toString().trim()
                if (pin.isNotEmpty()) {
                    wifiPin = pin
                }
                if (ip.isNotEmpty()) {
                    wifiMode = true
                    wifiHost = ip
                    if (::btnLink.isInitialized) btnLink.text = "WIFI"
                    saveCalibration()
                    netClient.setTargetHost(ip, wifiPin)
                    refreshCalibText()
                    showCalibToast("Connecting Wi-Fi: $ip")
                } else if (pin.isNotEmpty()) {
                    saveCalibration()
                    netClient.setAuthPin(wifiPin)
                }
            }
            .setNeutralButton("Scan") { _, _ ->
                val pin = pinInput.text.toString().trim()
                if (pin.isNotEmpty()) {
                    wifiPin = pin
                    saveCalibration()
                    netClient.setAuthPin(wifiPin)
                }
                triggerWifiDiscovery(showPromptIfMissing = true)
            }
            .setNegativeButton("Cancel", null)
            .show()
    }

    private fun setHudVisible(visible: Boolean) {
        hudVisible = visible
        val vis = if (hudVisible) View.VISIBLE else View.GONE
        hudText.visibility = vis
        btnBright.visibility = vis
        btnLink.visibility = vis
        btnCalib.visibility = vis
        btnMenu.visibility = vis
        btnSetup.visibility = vis
        btnKeybd.visibility = vis
        btnRecenter.visibility = vis
        if (!hudVisible) {
            calibVisible = false
            calibDrawer.visibility = View.GONE
        }
        btnHide.text = if (hudVisible) "HIDE" else "HUD"
        updateAccessibilityLabels()
    }

    private fun buildHudOverlay(): View {
        val container = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER_HORIZONTAL
            setBackgroundColor(0x99000000.toInt())
            setPadding(16, 6, 16, 6)
        }
        hudPanel = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }

        hudText = TextView(this).apply {
            setTextColor(0xFFCCE8FF.toInt())
            textSize = 10f
            setPadding(0, 0, 0, 4)
            text = "Connecting..."
        }
        container.addView(hudText)
        container.addView(hudPanel)

        btnBright = makeToggleButton(dimLevelLabel(dimIdx)) {
            cycleBrightness()
        }
        btnLink = makeToggleButton(if (wifiMode) "WIFI" else "USB") {
            setLinkMode(!wifiMode)
        }.apply {
            setOnLongClickListener {
                showManualIpDialog()
                true
            }
        }
        btnCalib = makeToggleButton("FIT") {
            calibVisible = !calibVisible
            calibDrawer.visibility = if (calibVisible) View.VISIBLE else View.GONE
            uiHandler.removeCallbacks(autoHideHudRunnable)
            refreshCalibText()
            updateAccessibilityLabels()
        }
        btnMenu = makeToggleButton("MENU") {
            uiHandler.removeCallbacks(autoHideHudRunnable)
            val isCtrlOpen = ::menuRenderer.isInitialized && menuRenderer.isInteractive && menuRenderer.store.screen != ScreenId.CONNECT
            setSpatialMenuVisible(!isCtrlOpen)
        }
        btnSetup = makeToggleButton("SETUP") {
            uiHandler.removeCallbacks(autoHideHudRunnable)
            setSetupVisible(true)
        }
        btnKeybd = makeToggleButton("KEYBD") {
            uiHandler.removeCallbacks(autoHideHudRunnable)
            setKeyboardVisible(!renderer.keyboardOverlay.visible)
        }
        btnRecenter = makeToggleButton("CENTER") {
            imuTracker.recenterYaw()
            netClient.sendInputAction(Protocol.INPUT_ACTION_RECENTER)
        }
        btnHide = makeToggleButton("HIDE") {
            uiHandler.removeCallbacks(autoHideHudRunnable)
            setHudVisible(!hudVisible)
        }

        listOf(btnBright, btnLink, btnMenu, btnSetup, btnCalib, btnKeybd, btnRecenter, btnHide).forEach { hudPanel.addView(it) }

        return FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.WRAP_CONTENT,
            FrameLayout.LayoutParams.WRAP_CONTENT,
            Gravity.BOTTOM or Gravity.CENTER_HORIZONTAL,
        ).let { lp ->
            lp.bottomMargin = 10
            container.layoutParams = lp
            container
        }
    }

    private fun makeToggleButton(
        label: String,
        desc: String = label,
        onClick: (View) -> Unit,
    ): Button {
        return Button(this).apply {
            text = label
            contentDescription = desc
            textSize = 9.5f
            isSingleLine = true
            setTextColor(Color.WHITE)
            setBackgroundColor(0x66224466)
            setPadding(14, 4, 14, 4)
            minWidth = 0
            minHeight = 0
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT,
                LinearLayout.LayoutParams.WRAP_CONTENT,
            ).apply { leftMargin = 6 }
            setOnClickListener(onClick)
        }
    }

    private fun cbLabel(mode: Int): String = when (mode) {
        1 -> "CB:PROT"
        2 -> "CB:DEUT"
        3 -> "CB:TRIT"
        else -> "CB:OFF"
    }

    private fun cbToast(mode: Int): String = when (mode) {
        1 -> "Color-Blind Filter: Protanopia"
        2 -> "Color-Blind Filter: Deuteranopia"
        3 -> "Color-Blind Filter: Tritanopia"
        else -> "Color-Blind Filter: OFF"
    }

    private fun setKeyboardVisible(visible: Boolean) {
        if (!::renderer.isInitialized) return
        if (visible) {
            calibVisible = false
            if (::calibDrawer.isInitialized) calibDrawer.visibility = View.GONE
            if (::menuRenderer.isInitialized && menuRenderer.isInteractive) {
                menuRenderer.closeMenu(SystemClock.uptimeMillis(), immediate = true, preserveBackStack = (activeSearchCatalogKind != null))
            }
            if (renderer.spatialOverlay.isInteractive) {
                renderer.spatialOverlay.hide(immediate = true)
            }
            renderer.openKeyboard()
            if (activeSearchCatalogKind == null) {
                netClient.sendInputAction(Protocol.INPUT_ACTION_KB_ACTIVE, flags = 1)
            }
            if (::menuRenderer.isInitialized) {
                val msg = if (activeSearchCatalogKind != null) "Catalog Search Keyboard" else "Gaze Keyboard ON"
                menuRenderer.showToast(msg, "keyboard", ToastSeverity.INFO, key = "kb")
            }
        } else {
            if (activeSearchCatalogKind != null) {
                finishLocalSearch(applyQuery = false, query = "", reopenCatalog = true)
                return
            }
            renderer.closeKeyboard()
            netClient.sendInputAction(Protocol.INPUT_ACTION_KB_ACTIVE, flags = 0)
        }
        sendCaptureLease()
        if (::btnKeybd.isInitialized) {
            btnKeybd.text = if (visible) "KEYBD*" else "KEYBD"
            btnKeybd.setBackgroundColor(if (visible) 0xAA196E94.toInt() else 0x66224466)
        }
        updateAccessibilityLabels()
    }

    private fun finishLocalSearch(applyQuery: Boolean, query: String, reopenCatalog: Boolean) {
        val kind = activeSearchCatalogKind
        activeSearchCatalogKind = null
        renderer.keyboardOverlay.setSearchMode(false)
        if (::menuRenderer.isInitialized) {
            menuRenderer.suppressMenuHold = false
        }
        setKeyboardVisible(false)
        if (kind != null) {
            if (applyQuery) {
                val clean = query.trim().take(120)
                pcCatalogQueries[kind] = clean
                if (activePcCatalog == kind) pcCatalogQuery = clean
            }
            if (reopenCatalog && ::menuRenderer.isInitialized) {
                val targetScreen = if (kind == "media") ScreenId.HOME_MEDIA else ScreenId.HOME_APPS
                syncSpatialUiSnapshot()
                menuRenderer.openMenu(targetScreen, SystemClock.uptimeMillis())
            }
        }
    }

    private fun setSpatialMenuVisible(visible: Boolean, tab: SpatialSystemOverlay.MenuTab = SpatialSystemOverlay.MenuTab.CONTROLS) {
        if (!::renderer.isInitialized) return
        if (visible) {
            calibVisible = false
            if (::calibDrawer.isInitialized) calibDrawer.visibility = View.GONE
            if (activeSearchCatalogKind != null) {
                activeSearchCatalogKind = null
                renderer.keyboardOverlay.setSearchMode(false)
                if (::menuRenderer.isInitialized) menuRenderer.suppressMenuHold = false
            }
            if (renderer.keyboardOverlay.visible) {
                setKeyboardVisible(false)
            }
            syncSpatialUiSnapshot()
            if (::menuRenderer.isInitialized) {
                val targetScreen = when (tab) {
                    SpatialSystemOverlay.MenuTab.DISPLAY, SpatialSystemOverlay.MenuTab.COMFORT -> ScreenId.SETTINGS
                    SpatialSystemOverlay.MenuTab.PC -> ScreenId.MODE_SWITCHER
                    else -> ScreenId.CONTROL_CENTER
                }
                menuRenderer.openMenu(targetScreen, SystemClock.uptimeMillis())
            }
        } else {
            if (::menuRenderer.isInitialized) {
                menuRenderer.closeMenu(SystemClock.uptimeMillis())
            }
            renderer.spatialOverlay.hide()
        }
        sendCaptureLease()
        if (::btnMenu.isInitialized) {
            btnMenu.setBackgroundColor(if (visible) 0xAA196E94.toInt() else 0x66224466)
        }
        updateAccessibilityLabels()
    }

    private fun setSetupVisible(visible: Boolean, immediate: Boolean = false) {
        setupVisible = visible
        if (!::setupSheet.isInitialized) return
        if (!visible) setupSheet.cancelCountdown()
        if (visible && ::renderer.isInitialized && renderer.spatialOverlay.isInteractive) {
            renderer.spatialOverlay.hide(immediate = true)
            sendCaptureLease()
        }
        syncSetupSheet()
        if (immediate || reduceMotion) {
            setupSheet.rootView.alpha = 1f
            setupSheet.rootView.visibility = if (visible) View.VISIBLE else View.GONE
        } else if (visible) {
            setupSheet.rootView.alpha = 0f
            setupSheet.rootView.visibility = View.VISIBLE
            setupSheet.rootView.animate().alpha(1f).setDuration(220L).start()
        } else {
            setupSheet.rootView.animate().alpha(0f).setDuration(200L).withEndAction {
                if (!setupVisible) setupSheet.rootView.visibility = View.GONE
            }.start()
        }
    }

    private fun setLinkMode(wifi: Boolean) {
        wifiMode = wifi
        if (::btnLink.isInitialized) btnLink.text = if (wifiMode) "WIFI" else "USB"
        saveCalibration()
        if (wifiMode) {
            if (wifiHost.isNotBlank()) {
                netClient.setTargetHost(wifiHost)
                showCalibToast("Wi-Fi: $wifiHost")
            }
            triggerWifiDiscovery(showPromptIfMissing = wifiHost.isBlank() && !setupVisible && (!::renderer.isInitialized || !renderer.spatialOverlay.isInteractive))
        } else {
            netClient.setTargetHost(Protocol.DEFAULT_HOST)
            showCalibToast("USB Mode")
        }
        updateCameraPassthroughAndPipeline()
        refreshCalibText()
        syncSetupSheet()
        syncSpatialUiSnapshot()
        updateAccessibilityLabels()
    }

    private fun toggleRefreshRate() {
        use60Hz = !use60Hz
        applyEffectiveRefreshRate()
        if (::btnRefresh.isInitialized) btnRefresh.text = if (use60Hz) "60Hz COOL" else "120Hz SMOOTH"
        saveCalibration()
        syncSetupSheet()
        syncSpatialUiSnapshot()
        updateAccessibilityLabels()
        showCalibToast(if (govForce60Hz && !use60Hz) "Thermal Gov holding 60Hz" else if (use60Hz) "60Hz Cool Mode" else "120Hz Smooth Mode")
    }

    private fun cycleCasStrength() {
        casStrength = nextCasStrength(casStrength)
        renderer.casStrength = casStrength
        if (::btnCas.isInitialized) btnCas.text = casLabel(casStrength)
        saveCalibration()
        syncSetupSheet()
        syncSpatialUiSnapshot()
        updateAccessibilityLabels()
    }

    private fun cycleBrightness() {
        dimIdx = (dimIdx + 1) % 3
        uiBrightness = dimLevelValue(dimIdx)
        applyEffectiveBrightness()
        if (::btnBright.isInitialized) btnBright.text = dimLevelLabel(dimIdx)
        saveCalibration()
        syncSetupSheet()
        syncSpatialUiSnapshot()
        updateAccessibilityLabels()
    }

    private fun setBrightnessContinuous(level: Float) {
        uiBrightness = level.coerceIn(0.05f, 1.0f)
        dimIdx = when {
            uiBrightness < 0.24f -> 1
            uiBrightness > 0.52f -> 2
            else -> 0
        }
        applyEffectiveBrightness()
        if (::btnBright.isInitialized) btnBright.text = "${(uiBrightness * 100).toInt()}%"
        saveCalibration()
        syncSpatialUiSnapshot()
    }

    private fun syncSetupSheet() {
        if (!::setupSheet.isInitialized) return
        setupSheet.syncState(
            wifiMode = wifiMode,
            wifiHost = wifiHost,
            wifiPin = wifiPin,
            use60Hz = use60Hz,
            casStrength = casStrength,
            dimIdx = dimIdx,
            recline = reclineMode,
            solidGlass = solidGlass,
            reduceMotion = reduceMotion,
            linkOk = poseConnected && videoConnected,
            tempC = lastBatTempC,
        )
    }

    private fun syncSpatialUiSnapshot() {
        if (!::renderer.isInitialized) return
        val remoteSlots = ArrayList<SpatialSystemOverlay.RemoteWindowSlot>(3)
        val menuSlots = ArrayList<WindowSlotState>(3)
        val slotArray = pcState.optJSONArray("windowSlots")
        for (i in 0 until 3) {
            val slot = slotArray?.optJSONObject(i)
            if (slot != null) {
                val title = slot.optString("title", "")
                val scale = slot.optDouble("scale", 1.0).toFloat().coerceIn(0.75f, 1.25f)
                val curved = slot.optBoolean("curved", true)
                val yaw = slot.optDouble("yaw", 0.0).toFloat()
                val pitch = slot.optDouble("pitch", 0.0).toFloat()
                val distance = slot.optDouble("distance", 2.2).toFloat().coerceIn(1.2f, 4.0f)
                remoteSlots.add(SpatialSystemOverlay.RemoteWindowSlot(title = title, scale = scale, curved = curved))
                menuSlots.add(
                    WindowSlotState(
                        slot = slot.optInt("slot", i),
                        id = slot.optString("id", ""),
                        title = title,
                        scale = scale,
                        curved = curved,
                        yaw = yaw,
                        pitch = pitch,
                        distance = distance,
                    ),
                )
            } else {
                menuSlots.add(WindowSlotState(i))
            }
        }
        val freshFrame = netClient.lastVideoReceivedNs > 0L &&
            System.nanoTime() - netClient.lastVideoReceivedNs < 300_000_000L
        val linkOk = poseConnected && videoConnected && freshFrame
        val linkText = when {
            linkOk -> if (wifiMode) "5 GHz Wi-Fi Active" else "USB Stream Active"
            netClient.authNeeded -> "Wi-Fi Pair Code Needed"
            wifiMode -> "Wi-Fi Reconnecting..."
            else -> "Waiting for USB PC"
        }
        if (::menuRenderer.isInitialized) {
            val phase = when {
                linkOk && wasLinkUp -> ConnectionPhase.RECOVERED
                linkOk -> ConnectionPhase.CONNECTED
                netClient.authNeeded -> ConnectionPhase.LOST
                disconnectSinceMs > 0L -> ConnectionPhase.LOST
                else -> ConnectionPhase.CONNECTING
            }
            val nowMs = SystemClock.uptimeMillis()
            menuRenderer.updateSnapshot(
                MenuSnapshot(
                    linkOk = linkOk,
                    connPhase = phase,
                    linkReason = netClient.statusHint,
                    wifiMode = wifiMode,
                    batteryPct = lastBatteryPct,
                    batTempC = lastBatTempC,
                    echoMs = renderer.echoLatencyMs,
                    fps = renderer.renderFps,
                    brightness = uiBrightness,
                    use60Hz = use60Hz,
                    ipdMm = renderer.screenIpdMm,
                    zoom = renderer.zoom,
                    k1 = renderer.k1,
                    k2 = renderer.k2,
                    caOffset = renderer.caOffset,
                    casStrength = casStrength,
                    colorBlindMode = cbMode,
                    govEnabled = thermalGovEnabled,
                    breakIntervalMin = breakIntervalMin,
                    theaterMode = theaterMode,
                    autoHideCursor = autoHideCursor,
                    reclineMode = reclineMode,
                    dwellEnabled = uiDwellMs < 1400L,
                    solidGlass = solidGlass,
                    reduceMotion = reduceMotion,
                    soundsEnabled = uiSoundsEnabled,
                    hapticsEnabled = uiHapticsEnabled,
                    pcMode = pcState.optString("mode", "desktop"),
                    pendingMode = pendingModeRequested,
                    pcPlaying = pcState.optBoolean("play", false),
                    pcPosSec = pcState.optDouble("pos", 0.0).toFloat(),
                    pcDurSec = pcState.optDouble("dur", 0.0).toFloat(),
                    pcFormat = pcState.optString("format", "flat"),
                    pcArcDeg = pcState.optDouble("arc", 90.0).toFloat(),
                    pcSubsEnabled = pcState.optBoolean("subs", false),
                    pcGazeEnabled = pcState.optBoolean("gaze", true),
                    pcMirrorEnabled = pcState.optBoolean("mirror", false),
                    pcMbps = pcState.optDouble("mbps", 30.0).toFloat(),
                    pcJitterMs = netClient.jitterMs,
                    pcEnvironment = pcState.optString("environment", pcEnvironmentLocal),
                    pcImmersion = if (pcState.has("immersion")) {
                        pcState.optDouble("immersion", pcImmersion.toDouble()).toFloat().coerceIn(0f, 1f)
                    } else {
                        pcImmersion
                    },
                    pcAmbientLight = if (pcState.has("ambientLight")) {
                        pcState.optBoolean("ambientLight", ambientLighting)
                    } else {
                        ambientLighting
                    },
                    pcHasCustomSkybox = pcState.optBoolean("hasCustomSkybox", false),
                    pcMediaKind = pcState.optString("mediaKind", "none"),
                    pcDepthCard = if (pcState.has("depthCard")) {
                        pcState.optBoolean("depthCard", depthCardEnabled)
                    } else {
                        depthCardEnabled
                    },
                    pcMediaId = activeMediaId,
                    mediaFilter = mediaCatalogFilter,
                    windowCaptureAvailable = pcState.optBoolean("windowCaptureAvailable", false),
                    windowSlots = menuSlots,
                    selectedWindowSlot = selectedWindowSlot,
                    windowPickerOpen = windowPickerOpen,
                    pcAppsCatalog = pcCatalogEntries["apps"]?.toList() ?: emptyList(),
                    pcMediaCatalog = pcCatalogEntries["media"]?.toList() ?: emptyList(),
                    pcWindowsCatalog = pcCatalogEntries["windows"]?.toList() ?: emptyList(),
                    activeCatalogKind = activePcCatalog,
                    catalogQuery = pcCatalogQuery,
                    catalogOffset = pcCatalogOffset,
                    catalogTotal = pcCatalogTotal,
                    catalogLoading = pcCatalogLoading,
                    catalogError = pcCatalogError,
                    spatialAudio = spatialAudioEnabled,
                    audioOutput = audioOutputMode,
                    recording = pcState.optBoolean("recording", false),
                    recordSec = pcState.optDouble("recordSec", 0.0).toFloat(),
                    lensPreset = lensPresetId,
                    lutEnabled = lutEnabled,
                    clockRttMs = netClient.syncRttMs,
                    voiceMode = voiceMode,
                    voiceBackend = pcState.optString("voiceBackend", "unavailable"),
                    lastVoiceText = pcState.optString("lastVoiceText", ""),
                    voiceSeq = pcState.optInt("voiceSeq", 0),
                    voiceUiAction = pcState.optString("voiceUiAction", ""),
                    voiceSearchQuery = pcState.optString("voiceSearchQuery", ""),
                    peek = phonePeek,
                    camMix = camMix,
                    camBackdrop = camBackdrop,
                    handPinch = handPinch,
                    cam6dof = cam6dof,
                    cam6dofTracking = pcState.optBoolean("cam6dofTracking", false),
                    cam6dofFallback = pcState.optString("cam6dofFallback", ""),
                    camFps = camFps,
                    skinTempC = if (!skinTempC.isNaN() && skinTempC > 0f) skinTempC else (lastBatTempC + 2.3f),
                    dimRoom = lastDimRoom,
                ),
                nowMs,
            )
            if (::btnMenu.isInitialized) {
                btnMenu.setBackgroundColor(if (menuRenderer.isInteractive) 0xAA196E94.toInt() else 0x66224466)
            }
        }
        renderer.spatialOverlay.updateSnapshot(
            SpatialSystemOverlay.HostSnapshot(
                batteryPct = lastBatteryPct,
                batTempC = lastBatTempC,
                linkOk = linkOk,
                linkText = linkText,
                linkHint = netClient.statusHint,
                echoMs = renderer.echoLatencyMs,
                wifiMode = wifiMode,
                use60Hz = use60Hz,
                casStrength = casStrength,
                dimIdx = dimIdx,
                ipdMm = renderer.screenIpdMm,
                zoom = renderer.zoom,
                cbMode = cbMode,
                govEnabled = thermalGovEnabled,
                breakEnabled = breakReminderEnabled,
                theaterMode = theaterMode,
                autoHideCursor = autoHideCursor,
                reclineMode = reclineMode,
                solidGlass = solidGlass,
                reduceMotion = reduceMotion,
                soundsEnabled = uiSoundsEnabled,
                dwellMs = uiDwellMs,
                pcMode = pcState.optString("mode", "desktop"),
                pcPlaying = pcState.optBoolean("play", false),
                pcPositionSec = pcState.optDouble("pos", 0.0).toFloat(),
                pcDurationSec = pcState.optDouble("dur", 0.0).toFloat(),
                pcFormat = pcState.optString("format", "flat"),
                pcArcDeg = pcState.optDouble("arc", 90.0).toFloat(),
                pcMbps = pcState.optDouble("mbps", 30.0).toFloat(),
                pcLimitMbps = pcState.optDouble("limitMbps", 30.0).toFloat(),
                pcMaxMbps = pcState.optDouble("maxMbps", 68.0).toFloat(),
                pcAutoBitrate = pcState.optBoolean("autoBitrate", true),
                pcQualityReason = pcState.optString("qualityReason", "Waiting for PC"),
                pcEnvironment = pcState.optString("environment", "studio"),
                pcSubsEnabled = pcState.optBoolean("subs", false),
                pcGazeEnabled = pcState.optBoolean("gaze", true),
                pcTheater = pcState.optBoolean("theater", false),
                pcBlur = pcState.optBoolean("blur", false),
                pcWindowCaptureAvailable = pcState.optBoolean("windowCaptureAvailable", false),
                pcWindowSlots = remoteSlots,
                pcCatalogKind = activePcCatalog,
                pcItems = pcCatalogItems[activePcCatalog]?.toList() ?: emptyList(),
                pcCatalogLoading = pcCatalogLoading,
                pcCatalogOffset = pcCatalogOffset,
                pcCatalogTotal = pcCatalogTotal,
                selectedWindowSlot = selectedWindowSlot,
            ),
        )
    }

    private fun dispatchMenuEvent(ev: MenuEvent) {
        when (ev) {
            MenuEvent.Recenter -> {
                imuTracker.recenterYaw()
                netClient.sendInputAction(Protocol.INPUT_ACTION_RECENTER)
                if (::menuRenderer.isInitialized) {
                    menuRenderer.showToast(if (reclineMode) "Recline View Centered" else "View Centered", "compass", ToastSeverity.INFO, key = "recenter")
                }
            }
            MenuEvent.OpenKeyboard -> {
                if (::menuRenderer.isInitialized) menuRenderer.closeMenu(SystemClock.uptimeMillis(), immediate = true)
                setKeyboardVisible(true)
            }
            MenuEvent.OpenPhoneSetup -> {
                if (::menuRenderer.isInitialized) menuRenderer.closeMenu(SystemClock.uptimeMillis(), immediate = true)
                setSetupVisible(true)
            }
            MenuEvent.ToggleRefresh -> toggleRefreshRate()
            MenuEvent.ToggleLink -> {
                disconnectAlertDismissed = false
                setLinkMode(!wifiMode)
            }
            MenuEvent.RetryConnect -> {
                disconnectAlertDismissed = false
                disconnectSinceMs = SystemClock.uptimeMillis()
                netClient.reconnectNow()
                if (::menuRenderer.isInitialized) {
                    menuRenderer.showToast("Retrying connection...", "refresh-cw", ToastSeverity.INFO, key = "conn")
                }
            }
            is MenuEvent.SetBrightness -> setBrightnessContinuous(ev.value)
            is MenuEvent.AdjustIpd -> {
                adjustIpd(ev.delta)
                sendHostCalibration()
                syncSpatialUiSnapshot()
            }
            is MenuEvent.AdjustZoom -> {
                adjustZoom(ev.delta)
                sendHostCalibration()
                syncSpatialUiSnapshot()
            }
            is MenuEvent.AdjustK1 -> {
                renderer.k1 = (round((renderer.k1 + ev.delta) * 100f) / 100f).coerceIn(-0.25f, 0.55f)
                saveCalibration(syncHost = true)
                syncSpatialUiSnapshot()
            }
            is MenuEvent.AdjustK2 -> {
                renderer.k2 = (round((renderer.k2 + ev.delta) * 100f) / 100f).coerceIn(-0.20f, 0.30f)
                saveCalibration(syncHost = true)
                syncSpatialUiSnapshot()
            }
            is MenuEvent.AdjustCa -> {
                renderer.caOffset = (round((renderer.caOffset + ev.delta) * 1000f) / 1000f).coerceIn(0f, 0.04f)
                saveCalibration(syncHost = true)
                syncSpatialUiSnapshot()
            }
            MenuEvent.CycleCas -> cycleCasStrength()
            MenuEvent.CycleColorBlind -> {
                cbMode = (cbMode + 1) % 4
                renderer.colorBlindMode = cbMode
                if (::btnColorBlind.isInitialized) btnColorBlind.text = cbLabel(cbMode)
                saveCalibration()
                syncSpatialUiSnapshot()
            }
            MenuEvent.ToggleGov -> dispatchSpatialAction(SpatialSystemOverlay.Action.ToggleGov)
            MenuEvent.CycleBreakInterval -> {
                val opts = listOf(0, 15, 20, 30)
                val idx = opts.indexOf(breakIntervalMin).coerceAtLeast(0)
                breakIntervalMin = opts[(idx + 1) % opts.size]
                breakReminderEnabled = breakIntervalMin > 0
                thermalGovernor.breakReminderEnabled = breakReminderEnabled
                if (::btnBreak.isInitialized) btnBreak.text = if (breakReminderEnabled) "BRK:${breakIntervalMin}M" else "BRK:OFF"
                saveCalibration()
                syncSpatialUiSnapshot()
            }
            MenuEvent.ToggleTheater -> dispatchSpatialAction(SpatialSystemOverlay.Action.ToggleTheater)
            MenuEvent.ToggleAutoHideCursor -> dispatchSpatialAction(SpatialSystemOverlay.Action.ToggleAutoHide)
            MenuEvent.ToggleRecline -> dispatchSpatialAction(SpatialSystemOverlay.Action.ToggleRecline)
            MenuEvent.ToggleDwell -> {
                uiDwellMs = if (uiDwellMs < 1400L) 9999L else 850L
                saveCalibration()
                syncSpatialUiSnapshot()
            }
            MenuEvent.ToggleReduceMotion -> dispatchSpatialAction(SpatialSystemOverlay.Action.ToggleReduceMotion)
            MenuEvent.ToggleSolidGlass -> dispatchSpatialAction(SpatialSystemOverlay.Action.ToggleSolidGlass)
            MenuEvent.ToggleSounds -> {
                uiSoundsEnabled = !uiSoundsEnabled
                soundEngine.enabled = uiSoundsEnabled
                if (::uiSoundPool.isInitialized) uiSoundPool.soundsEnabled = uiSoundsEnabled
                saveCalibration()
                syncSpatialUiSnapshot()
            }
            MenuEvent.ToggleHaptics -> {
                uiHapticsEnabled = !uiHapticsEnabled
                if (::uiSoundPool.isInitialized) uiSoundPool.hapticsEnabled = uiHapticsEnabled
                saveCalibration()
                syncSpatialUiSnapshot()
            }
            MenuEvent.ConfirmResetFit -> {
                dispatchSpatialAction(SpatialSystemOverlay.Action.ResetCalibration)
                if (::menuRenderer.isInitialized) {
                    menuRenderer.showToast("Restored JioDive defaults", "check", ToastSeverity.INFO, key = "reset")
                }
            }
            is MenuEvent.SetMode -> {
                pendingModeRequested = ev.mode
                sendHostCommand("mode", ev.mode)
                syncSpatialUiSnapshot()
            }
            MenuEvent.TogglePlayPause -> {
                val cur = pcState.optBoolean("play", false)
                sendHostCommand("play", !cur)
            }
            is MenuEvent.SeekMedia -> sendHostCommand("seek", ev.deltaSec.toDouble())
            MenuEvent.CycleFormat -> sendHostCommand("cycle_format")
            MenuEvent.ToggleSubtitles -> {
                val cur = pcState.optBoolean("subs", false)
                sendHostCommand("subtitles", !cur)
            }
            is MenuEvent.AdjustArc -> {
                val cur = pcState.optDouble("arc", 90.0).toFloat()
                val next = (cur + ev.deltaDeg).coerceIn(55f, 155f)
                sendHostCommand("arc", next.toDouble())
            }
            MenuEvent.ToggleGazeMouse -> {
                val cur = pcState.optBoolean("gaze", true)
                sendHostCommand("gaze", !cur)
            }
            is MenuEvent.OpenSearchKeyboard -> {
                activeSearchCatalogKind = ev.kind
                val curQuery = pcCatalogQueries[ev.kind] ?: pcCatalogQuery
                if (::menuRenderer.isInitialized) {
                    menuRenderer.suppressMenuHold = true
                    menuRenderer.closeMenu(SystemClock.uptimeMillis(), immediate = true, preserveBackStack = true)
                }
                renderer.keyboardOverlay.setSearchMode(true, curQuery)
                setKeyboardVisible(true)
            }
            is MenuEvent.ClearSearch -> {
                pcCatalogQueries[ev.kind] = ""
                if (activePcCatalog == ev.kind) pcCatalogQuery = ""
                requestHostCatalog(ev.kind, offset = 0, refresh = false, query = "")
            }
            is MenuEvent.RefreshCatalog -> {
                requestHostCatalog(
                    ev.kind,
                    offset = pcCatalogOffset,
                    refresh = true,
                    query = pcCatalogQueries[ev.kind] ?: "",
                )
            }
            is MenuEvent.CatalogPage -> {
                val nextOffset = (pcCatalogOffset + ev.delta).coerceAtLeast(0)
                requestHostCatalog(
                    ev.kind,
                    offset = nextOffset,
                    refresh = false,
                    query = pcCatalogQueries[ev.kind] ?: "",
                )
            }
            is MenuEvent.LaunchApp -> {
                sendHostCommand("launch", ev.id)
                if (::menuRenderer.isInitialized) {
                    val label = ev.title.ifEmpty { "App" }.take(28)
                    menuRenderer.showToast("Launching $label", "app-window", ToastSeverity.INFO, key = "launch")
                    menuRenderer.closeMenu(SystemClock.uptimeMillis())
                }
            }
            is MenuEvent.PlayMedia -> {
                activeMediaId = ev.id
                sendHostCommand("play_file", ev.id)
                if (::menuRenderer.isInitialized) {
                    menuRenderer.closeMenu(SystemClock.uptimeMillis())
                }
            }
            is MenuEvent.SelectWindowSlot -> {
                selectedWindowSlot = ev.slot.coerceIn(0, 2)
                syncSpatialUiSnapshot()
            }
            MenuEvent.OpenWindowPicker -> {
                windowPickerOpen = true
                syncSpatialUiSnapshot()
                requestHostCatalog("windows", offset = 0, refresh = false, query = "")
            }
            MenuEvent.CloseWindowPicker -> {
                windowPickerOpen = false
                syncSpatialUiSnapshot()
            }
            is MenuEvent.AssignWindow -> {
                val slot = ev.slot.coerceIn(0, 2)
                val extras = JSONObject().put("slot", slot).put("op", "assign").put("value", ev.id)
                sendHostCommand("window", extras = extras)
                windowPickerOpen = false
                syncSpatialUiSnapshot()
            }
            is MenuEvent.WindowOp -> {
                val slot = ev.slot.coerceIn(0, 2)
                val extras = JSONObject().put("slot", slot).put("op", ev.op)
                if (ev.value != null) extras.put("value", ev.value)
                sendHostCommand("window", extras = extras)
                if (ev.op == "swap" && ev.value is Int) {
                    selectedWindowSlot = ev.value.coerceIn(0, 2)
                    syncSpatialUiSnapshot()
                }
            }
            is MenuEvent.SetEnvironment -> {
                val env = ev.environment
                val hasCustom = pcState.optBoolean("hasCustomSkybox", false)
                if (env == "studio" || env == "lounge" || env == "cinema" || (env == "custom" && hasCustom)) {
                    theaterMode = (env == "cinema")
                    pcEnvironmentLocal = env
                    if (env == "cinema") {
                        pcImmersion = 1.0f
                    } else if (pcImmersion >= 0.99f) {
                        pcImmersion = 0.0f
                    }
                    pcState.put("environment", env)
                    pcState.put("theater", theaterMode)
                    pcState.put("immersion", pcImmersion.toDouble())
                    sendHostCommand("environment", env)
                    updateCameraPassthroughAndPipeline()
                    saveCalibration()
                    syncSpatialUiSnapshot()
                }
            }
            is MenuEvent.SetImmersion -> {
                val v = ev.value.coerceIn(0f, 1f)
                pcImmersion = v
                theaterMode = v >= 0.999f
                if (v >= 0.999f) {
                    pcState.put("environment", "cinema")
                } else if (pcState.optString("environment", pcEnvironmentLocal) == "cinema") {
                    val prev = if (pcEnvironmentLocal != "cinema") pcEnvironmentLocal else "studio"
                    pcState.put("environment", prev)
                }
                pcState.put("immersion", v.toDouble())
                pcState.put("theater", theaterMode)
                sendHostCommand("immersion", v.toDouble())
                updateCameraPassthroughAndPipeline()
                saveCalibration()
                syncSpatialUiSnapshot()
            }
            MenuEvent.ToggleAmbientLight -> {
                ambientLighting = !ambientLighting
                pcState.put("ambientLight", ambientLighting)
                sendHostCommand("ambient_light", ambientLighting)
                saveCalibration()
                syncSpatialUiSnapshot()
            }
            is MenuEvent.SetCustomSkybox -> {
                sendHostCommand("set_skybox", ev.mediaId)
                if (ev.mediaId.isNotEmpty()) {
                    pcEnvironmentLocal = "custom"
                    theaterMode = false
                    if (pcImmersion >= 0.99f) pcImmersion = 0f
                    pcState.put("hasCustomSkybox", true)
                    pcState.put("environment", "custom")
                    pcState.put("theater", false)
                    pcState.put("immersion", pcImmersion.toDouble())
                } else {
                    pcState.put("hasCustomSkybox", false)
                    if (pcEnvironmentLocal == "custom") {
                        pcEnvironmentLocal = "studio"
                        pcState.put("environment", "studio")
                    }
                }
                saveCalibration()
                syncSpatialUiSnapshot()
            }
            MenuEvent.SetActiveAsSkybox -> {
                val targetId = when {
                    pcState.optString("mediaKind") == "image" -> "__active__"
                    activeMediaId.isNotEmpty() -> activeMediaId
                    else -> ""
                }
                if (targetId.isNotEmpty()) {
                    sendHostCommand("set_skybox", targetId)
                    pcEnvironmentLocal = "custom"
                    theaterMode = false
                    if (pcImmersion >= 0.99f) pcImmersion = 0f
                    pcState.put("hasCustomSkybox", true)
                    pcState.put("environment", "custom")
                    pcState.put("theater", false)
                    pcState.put("immersion", pcImmersion.toDouble())
                    saveCalibration()
                    syncSpatialUiSnapshot()
                    if (::menuRenderer.isInitialized) {
                        menuRenderer.showToast("Custom Skybox Applied", "layers", ToastSeverity.INFO, key = "skybox")
                    }
                } else {
                    mediaCatalogFilter = "image"
                    if (::menuRenderer.isInitialized) {
                        menuRenderer.openMenu(ScreenId.HOME_MEDIA, SystemClock.uptimeMillis())
                        menuRenderer.showToast("Pick a photo to set as Skybox", "sparkles", ToastSeverity.INFO, key = "skybox")
                    }
                }
            }
            is MenuEvent.StepMedia -> {
                val step = if (ev.delta >= 0) 1 else -1
                val imgs = pcCatalogEntries["media"]?.filter { it.kind == "image" }
                if (imgs != null && imgs.isNotEmpty() && activeMediaId.isNotEmpty()) {
                    val idx = imgs.indexOfFirst { it.id == activeMediaId }
                    if (idx >= 0) {
                        activeMediaId = imgs[(idx + step + imgs.size) % imgs.size].id
                    }
                }
                sendHostCommand("media_step", step)
            }
            MenuEvent.ToggleDepthCard -> {
                depthCardEnabled = !depthCardEnabled
                pcState.put("depthCard", depthCardEnabled)
                sendHostCommand("depth_card", depthCardEnabled)
                saveCalibration()
                syncSpatialUiSnapshot()
            }
            is MenuEvent.OpenMediaGallery -> {
                mediaCatalogFilter = ev.filter
                if (::menuRenderer.isInitialized) {
                    menuRenderer.openMenu(ScreenId.HOME_MEDIA, SystemClock.uptimeMillis())
                }
            }
            MenuEvent.ToggleSpatialAudio -> {
                spatialAudioEnabled = !spatialAudioEnabled
                pcState.put("spatialAudio", spatialAudioEnabled)
                sendHostCommand("spatial_audio", spatialAudioEnabled)
                syncSpatialUiSnapshot()
            }
            MenuEvent.CycleAudioOutput -> {
                audioOutputMode = when (audioOutputMode) {
                    "pc" -> "phone"
                    "phone" -> "both"
                    else -> "pc"
                }
                phoneAudioSink?.enabled = (audioOutputMode != "pc")
                pcState.put("audioOutput", audioOutputMode)
                sendHostCommand("audio_output", audioOutputMode)
                syncSpatialUiSnapshot()
            }
            MenuEvent.ToggleRecord -> {
                val nextRec = !pcState.optBoolean("recording", false)
                pcState.put("recording", nextRec)
                sendHostCommand("record", nextRec)
                if (::menuRenderer.isInitialized) {
                    menuRenderer.showToast(
                        if (nextRec) "Recording NVENC clip..." else "Clip saved in captures/",
                        "film", ToastSeverity.INFO, key = "rec",
                    )
                }
                syncSpatialUiSnapshot()
            }
            MenuEvent.CycleLensPreset -> {
                lensPresetId = if (lensPresetId == "aspheric_42mm") "jiodive_stock" else "aspheric_42mm"
                pcState.put("lensPreset", lensPresetId)
                sendHostCommand("lens_preset", lensPresetId)
                if (lutEnabled) refreshGlLut()
                syncSpatialUiSnapshot()
            }
            MenuEvent.ToggleLut -> {
                lutEnabled = !lutEnabled
                refreshGlLut()
                if (lutEnabled) {
                    sendHostCommand("export_lut")
                }
                syncSpatialUiSnapshot()
            }
            MenuEvent.ToggleUltrawide -> {
                val curFmt = pcState.optString("format", "flat")
                val nextFmt = if (curFmt == "ultrawide") "flat" else "ultrawide"
                pcState.put("format", nextFmt)
                if (pcState.optString("mode", "desktop") != "desktop") {
                    pendingModeRequested = "desktop"
                    sendHostCommand("mode", "desktop")
                }
                sendHostCommand("format", nextFmt)
                syncSpatialUiSnapshot()
            }
            is MenuEvent.SyncClipboard -> {
                val cm = getSystemService(CLIPBOARD_SERVICE) as? ClipboardManager
                val clipText = cm?.primaryClip?.takeIf { it.itemCount > 0 }?.getItemAt(0)?.coerceToText(this)?.toString().orEmpty()
                if (ev.toPc && clipText.isNotBlank()) {
                    sendHostCommand("clipboard_push", clipText.take(700))
                    if (::menuRenderer.isInitialized) {
                        menuRenderer.showToast("Clipboard pushed to PC", "layers", ToastSeverity.INFO, key = "clip")
                    }
                } else {
                    sendHostCommand("clipboard_pull")
                }
            }
            is MenuEvent.SetVoiceMode -> applyVoiceMode(ev.mode)
            MenuEvent.ToggleQuickVoice -> applyVoiceMode(if (voiceMode == "off") "ptt" else "off")
            is MenuEvent.SetPeek -> {
                if (!ev.enabled && camMix > 0f) {
                    camMix = 0f
                    if (netClient.menuReady) sendHostCommand("cam_mix", 0.0)
                }
                applyCameraToggles(peek = ev.enabled, requestedFeature = if (ev.enabled) "peek" else null)
            }
            is MenuEvent.SetCamMix -> {
                val prevCamFps = camFps
                camMix = ev.value.coerceIn(0f, 1f)
                if (camMix > 0.01f && !phonePeek && camBackdrop) {
                    camBackdrop = false
                    if (netClient.menuReady) sendHostCommand("cam_backdrop", false)
                }
                if (camMix > 0.01f && !hasCameraPermission()) {
                    pendingCameraFeature = "cam_mix"
                    requestPermissions(arrayOf(Manifest.permission.CAMERA), REQ_PERM_CAMERA)
                }
                sendHostCommand("cam_mix", camMix.toDouble())
                updateCameraPassthroughAndPipeline()
                if (camFps != prevCamFps) {
                    sendHostTelemetry()
                }
                syncSpatialUiSnapshot()
            }
            is MenuEvent.SetCamBackdrop -> {
                if (ev.enabled && !phonePeek && camMix > 0f) {
                    camMix = 0f
                    if (netClient.menuReady) sendHostCommand("cam_mix", 0.0)
                }
                applyCameraToggles(backdrop = ev.enabled, requestedFeature = if (ev.enabled) "backdrop" else null)
            }
            is MenuEvent.SetHandPinch -> applyCameraToggles(pinch = ev.enabled, requestedFeature = if (ev.enabled) "hand_pinch" else null)
            is MenuEvent.SetCam6Dof -> applyCameraToggles(sixDof = ev.enabled, requestedFeature = if (ev.enabled) "cam_6dof" else null)
            MenuEvent.Recenter6Dof -> {
                imuTracker.recenterYaw()
                netClient.sendInputAction(Protocol.INPUT_ACTION_RECENTER)
                sendHostCommand("recenter")
                if (::menuRenderer.isInitialized) {
                    menuRenderer.showToast("6DoF Recentered", "compass", ToastSeverity.INFO, key = "recenter")
                }
            }
            MenuEvent.DismissToast -> if (::menuRenderer.isInitialized) menuRenderer.toasts.dismissCritical()
            else -> Unit
        }
    }

    private fun dispatchSpatialAction(act: SpatialSystemOverlay.Action) {
        soundEngine.play(UiSoundEngine.Cue.CLICK)
        when (act) {
            SpatialSystemOverlay.Action.Close -> setSpatialMenuVisible(false)
            SpatialSystemOverlay.Action.DismissDisconnect -> {
                disconnectAlertDismissed = true
                renderer.spatialOverlay.hide()
                soundEngine.play(UiSoundEngine.Cue.CLOSE)
            }
            SpatialSystemOverlay.Action.RetryConnect -> {
                disconnectAlertDismissed = false
                disconnectSinceMs = SystemClock.uptimeMillis()
                netClient.reconnectNow()
                renderer.spatialOverlay.showBanner("Retrying connection...", tone = 1)
            }
            SpatialSystemOverlay.Action.ToggleLink -> {
                disconnectAlertDismissed = false
                setLinkMode(!wifiMode)
            }
            SpatialSystemOverlay.Action.OpenPhoneSetup -> setSetupVisible(true)
            SpatialSystemOverlay.Action.RecenterYaw -> {
                imuTracker.recenterYaw()
                netClient.sendInputAction(Protocol.INPUT_ACTION_RECENTER)
                renderer.spatialOverlay.showBanner(if (reclineMode) "Recline View Centered" else "View Centered", tone = 1)
            }
            SpatialSystemOverlay.Action.ToggleRecline -> {
                reclineMode = !reclineMode
                imuTracker.reclineEnabled = reclineMode
                saveCalibration()
                syncSpatialUiSnapshot()
                syncSetupSheet()
                if (reclineMode) {
                    imuTracker.recenterView(includePitch = true)
                    netClient.sendInputAction(Protocol.INPUT_ACTION_RECENTER)
                }
            }
            SpatialSystemOverlay.Action.OpenKeyboard -> setKeyboardVisible(true)
            SpatialSystemOverlay.Action.ToggleTheater -> {
                theaterMode = !theaterMode
                if (theaterMode) {
                    pcImmersion = 1.0f
                } else if (pcImmersion >= 0.99f) {
                    pcImmersion = 0.0f
                }
                saveCalibration()
                updateCameraPassthroughAndPipeline()
                syncSpatialUiSnapshot()
                netClient.sendInputAction(Protocol.INPUT_ACTION_THEATER_MODE, flags = if (theaterMode) 1 else 2)
                renderer.spatialOverlay.showBanner(if (theaterMode) "Theater Black Void ON" else "Dim Room Grid", tone = 1)
            }
            SpatialSystemOverlay.Action.ToggleAutoHide -> {
                autoHideCursor = !autoHideCursor
                saveCalibration()
                syncSpatialUiSnapshot()
                netClient.sendInputAction(Protocol.INPUT_ACTION_GAZE_AUTOHIDE, flags = if (autoHideCursor) 1 else 2)
            }
            SpatialSystemOverlay.Action.ToggleRefresh -> toggleRefreshRate()
            SpatialSystemOverlay.Action.CycleDim -> cycleBrightness()
            is SpatialSystemOverlay.Action.AdjustIpd -> {
                if (act.delta != 0f) adjustIpd(act.delta)
                syncSpatialUiSnapshot()
            }
            is SpatialSystemOverlay.Action.AdjustZoom -> {
                if (act.delta != 0f) adjustZoom(act.delta)
                syncSpatialUiSnapshot()
            }
            SpatialSystemOverlay.Action.CycleCas -> cycleCasStrength()
            SpatialSystemOverlay.Action.CycleColorBlind -> {
                cbMode = (cbMode + 1) % 4
                renderer.colorBlindMode = cbMode
                if (::btnColorBlind.isInitialized) btnColorBlind.text = cbLabel(cbMode)
                saveCalibration()
                syncSpatialUiSnapshot()
            }
            SpatialSystemOverlay.Action.ToggleGov -> {
                thermalGovEnabled = !thermalGovEnabled
                thermalGovernor.enabled = thermalGovEnabled
                if (!thermalGovEnabled) {
                    thermalGovernor.reset()
                    govStage = ThermalGovernor.STAGE_COOL
                    govForce60Hz = false
                    govMinPanel = 0.15f
                    renderer.softDim = 1.0f
                    applyEffectiveRefreshRate()
                    applyEffectiveBrightness()
                    applyRenderScale(1.0f)
                }
                if (::btnGov.isInitialized) btnGov.text = if (thermalGovEnabled) "GOV:AUTO" else "GOV:OFF"
                saveCalibration()
                syncSpatialUiSnapshot()
            }
            SpatialSystemOverlay.Action.ToggleBreak -> {
                breakReminderEnabled = !breakReminderEnabled
                thermalGovernor.breakReminderEnabled = breakReminderEnabled
                if (::btnBreak.isInitialized) btnBreak.text = if (breakReminderEnabled) "BRK:20M" else "BRK:OFF"
                saveCalibration()
                syncSpatialUiSnapshot()
            }
            SpatialSystemOverlay.Action.ToggleSolidGlass -> {
                solidGlass = !solidGlass
                saveCalibration()
                syncSpatialUiSnapshot()
                syncSetupSheet()
            }
            SpatialSystemOverlay.Action.ToggleReduceMotion -> {
                reduceMotion = !reduceMotion
                saveCalibration()
                syncSpatialUiSnapshot()
                syncSetupSheet()
            }
            SpatialSystemOverlay.Action.ToggleSounds -> {
                uiSoundsEnabled = !uiSoundsEnabled
                soundEngine.enabled = uiSoundsEnabled
        phoneAudioSink = PhoneAudioSink().apply { start() }
                saveCalibration()
                syncSpatialUiSnapshot()
            }
            SpatialSystemOverlay.Action.ToggleDwellSpeed -> {
                uiDwellMs = if (uiDwellMs < 750L) 950L else 650L
                saveCalibration()
                syncSpatialUiSnapshot()
            }
            SpatialSystemOverlay.Action.ResetCalibration -> {
                renderer.screenIpdMm = 71.5f
                renderer.zoom = 0.87f
                renderer.k1 = 0.55f
                renderer.k2 = -0.04f
                renderer.caOffset = 0.012f
                casStrength = 0.55f
                cbMode = 0
                use60Hz = true
                reclineMode = false
                imuTracker.reclineEnabled = false
                renderer.casStrength = casStrength
                renderer.colorBlindMode = 0
                saveCalibration(syncHost = true)
                applyEffectiveRefreshRate()
                refreshCalibText()
                syncSpatialUiSnapshot()
                syncSetupSheet()
                renderer.spatialOverlay.showBanner("Restored JioDive Defaults", tone = 2)
            }
            is SpatialSystemOverlay.Action.HostPage -> {
                if (act.page == "windows" && !pcState.optBoolean("windowCaptureAvailable", false)) {
                    renderer.spatialOverlay.showBanner("Build pc-host/native/build_capture.ps1 first", tone = 3)
                } else {
                    activePcCatalog = ""
                    pcCatalogLoading = false
                    renderer.spatialOverlay.setHostPage(act.page)
                    if (act.page == "windows") sendHostCommand("mode", "windows")
                    syncSpatialUiSnapshot()
                }
            }
            is SpatialSystemOverlay.Action.HostCommand -> dispatchHostCommand(act.action, act.value)
            is SpatialSystemOverlay.Action.HostCatalog -> {
                if (act.kind == "windows" && !pcState.optBoolean("windowCaptureAvailable", false)) {
                    renderer.spatialOverlay.showBanner("Windows capture helper is unavailable", tone = 3)
                } else requestHostCatalog(act.kind, act.offset, act.refresh)
            }
            is SpatialSystemOverlay.Action.HostSelect -> {
                when (act.kind) {
                    "apps" -> {
                        sendHostCommand("launch", act.id)
                        renderer.spatialOverlay.showBanner("Launching ${act.title.take(35)}", tone = 1)
                    }
                    "media" -> {
                        activeMediaId = act.id
                        sendHostCommand("play_file", act.id)
                    }
                    "windows" -> {
                        val extra = JSONObject().put("slot", selectedWindowSlot).put("op", "assign").put("value", act.id)
                        sendHostCommand("window", extras = extra)
                        activePcCatalog = ""
                        pcCatalogLoading = false
                        renderer.spatialOverlay.setHostPage("windows")
                    }
                }
                syncSpatialUiSnapshot()
            }
            is SpatialSystemOverlay.Action.HostWindowSlot -> {
                selectedWindowSlot = act.slot.coerceIn(0, 2)
                syncSpatialUiSnapshot()
            }
            SpatialSystemOverlay.Action.HostBack -> {
                activePcCatalog = ""
                pcCatalogLoading = false
                renderer.spatialOverlay.setHostPage("home")
                syncSpatialUiSnapshot()
            }
        }
    }

    private fun dispatchHostCommand(action: String, value: String) {
        when (action) {
            "bitrate" -> {
                val current = pcState.optDouble("mbps", 30.0)
                val limit = pcState.optDouble("maxMbps", 68.0)
                val requested: Any = if (current >= limit - 0.5) "auto" else (min(limit, current + 10.0)).toInt()
                sendHostCommand("bitrate", requested)
            }
            "environment" -> {
                val values = listOf("studio", "lounge", "cinema")
                val current = pcState.optString("environment", "studio")
                val next = values[(values.indexOf(current).coerceAtLeast(0) + 1) % values.size]
                sendHostCommand("environment", next)
            }
            "window_remove" -> sendWindowCommand("remove")
            "window_focus" -> sendWindowCommand("focus")
            "window_shape" -> {
                val slot = pcState.optJSONArray("windowSlots")?.optJSONObject(selectedWindowSlot)
                sendWindowCommand("curved", !(slot?.optBoolean("curved", true) ?: true))
            }
            "window_scale" -> sendWindowCommand("scale", value.toFloatOrNull()?.toDouble())
            else -> {
                val typed: Any? = when (action) {
                    "play", "subtitles", "gaze", "theater", "blur" -> value.toBooleanStrictOrNull()
                    "cycle_format" -> null
                    else -> value.ifEmpty { null }
                }
                sendHostCommand(action, typed)
            }
        }
    }

    private fun sendWindowCommand(op: String, value: Any? = null) {
        val extras = JSONObject().put("slot", selectedWindowSlot).put("op", op)
        if (value != null) extras.put("value", value)
        sendHostCommand("window", extras = extras)
    }

    private fun dispatchKeyboardOutcome(outcome: VrKeyboardOverlay.KeyOutcome) {
        if (activeSearchCatalogKind != null) {
            when (outcome) {
                is VrKeyboardOverlay.KeyOutcome.SearchSubmit -> {
                    uiHandler.post { finishLocalSearch(applyQuery = true, query = outcome.query, reopenCatalog = true) }
                }
                VrKeyboardOverlay.KeyOutcome.Close -> {
                    uiHandler.post { finishLocalSearch(applyQuery = false, query = "", reopenCatalog = true) }
                }
                VrKeyboardOverlay.KeyOutcome.OpenMenu -> {
                    uiHandler.post {
                        finishLocalSearch(
                            applyQuery = true,
                            query = renderer.keyboardOverlay.currentPreviewText(),
                            reopenCatalog = false,
                        )
                        setSpatialMenuVisible(true)
                    }
                }
                is VrKeyboardOverlay.KeyOutcome.Text,
                is VrKeyboardOverlay.KeyOutcome.VirtualKey,
                VrKeyboardOverlay.KeyOutcome.Dictate -> Unit
            }
            return
        }
        when (outcome) {
            is VrKeyboardOverlay.KeyOutcome.Text -> {
                var idx = 0
                while (idx < outcome.text.length) {
                    val cp = Character.codePointAt(outcome.text, idx)
                    netClient.sendInputAction(Protocol.INPUT_ACTION_KEY_UNICODE, flags = cp)
                    idx += Character.charCount(cp)
                }
            }
            is VrKeyboardOverlay.KeyOutcome.VirtualKey -> {
                netClient.sendInputAction(Protocol.INPUT_ACTION_KEY_VK, flags = outcome.vkCode)
            }
            is VrKeyboardOverlay.KeyOutcome.SearchSubmit -> Unit
            VrKeyboardOverlay.KeyOutcome.Dictate -> {
                if (voiceMode == "off") {
                    netClient.sendInputAction(Protocol.INPUT_ACTION_DICTATE)
                    uiHandler.post { showCalibToast("Windows Dictation (Win+H)") }
                } else {
                    uiHandler.post {
                        if (!hasRecordAudioPermission()) {
                            pendingVoiceMode = voiceMode
                            requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), REQ_PERM_RECORD_AUDIO)
                        } else if (::micUplink.isInitialized) {
                            if (!micUplink.isRunning) micUplink.start()
                            if (voiceMode == "ptt") {
                                val nextPtt = !micUplink.pttActive
                                micUplink.setPttActive(nextPtt)
                                if (::menuRenderer.isInitialized) {
                                    menuRenderer.showToast(
                                        if (nextPtt) "Listening (PTT)..." else "Processing voice...",
                                        "volume-2",
                                        ToastSeverity.INFO,
                                        key = "voice_ptt",
                                    )
                                }
                            } else if (::menuRenderer.isInitialized) {
                                menuRenderer.showToast("Voice VAD Active", "volume-2", ToastSeverity.INFO, key = "voice_ptt")
                            }
                        }
                    }
                }
            }
            VrKeyboardOverlay.KeyOutcome.OpenMenu -> {
                uiHandler.post { setSpatialMenuVisible(true) }
            }
            VrKeyboardOverlay.KeyOutcome.Close -> {
                uiHandler.post { setKeyboardVisible(false) }
            }
        }
    }

    private fun updateAccessibilityLabels() {
        if (!::btnBright.isInitialized) return
        val kbOn = ::renderer.isInitialized && renderer.keyboardOverlay.visible
        hudText.contentDescription = "Live telemetry status bar"
        calibValueText.contentDescription = "Current JioDive optical fit parameters"
        btnBright.contentDescription = "Display brightness ${dimLevelLabel(dimIdx).removePrefix("DIM:")}. Tap to cycle 15, 35, or 70 percent."
        btnLink.contentDescription = if (wifiMode) "Connection Wi-Fi. Tap to switch to USB, long press for manual IP." else "Connection USB. Tap to switch to Wi-Fi, long press for manual IP."
        btnCalib.contentDescription = if (calibVisible) "Close optical fit and settings drawer." else "Open optical fit and settings drawer."
        btnMenu.contentDescription = "Open in-VR spatial Control Center and Settings."
        btnSetup.contentDescription = "Open flat phone setup screen."
        btnKeybd.contentDescription = if (kbOn) "In-VR gaze keyboard open. Tap to close." else "In-VR gaze keyboard closed. Tap to open."
        btnRecenter.contentDescription = "Recenter head orientation yaw."
        btnHide.contentDescription = if (hudVisible) "Hide bottom HUD bar." else "Show bottom HUD bar."
        btnRefresh.contentDescription = if (use60Hz) "Refresh rate 60 hertz cool mode. Tap to switch to 120 hertz." else "Refresh rate 120 hertz smooth mode. Tap to switch to 60 hertz."
        btnCas.contentDescription = "Post-decode sharpening ${casLabel(casStrength).removePrefix("CAS:")}. Tap to cycle."
        btnGov.contentDescription = if (thermalGovEnabled) "Thermal governor automatic. Tap to turn off." else "Thermal governor off. Tap for automatic."
        btnBreak.contentDescription = if (breakReminderEnabled) "20-minute eye break reminder enabled. Tap to turn off." else "Eye break reminder off. Tap to enable."
        btnColorBlind.contentDescription = "Color blind correction filter ${cbLabel(cbMode).removePrefix("CB:")}. Tap to cycle Off, Protanopia, Deuteranopia, Tritanopia."
    }

    private fun configureWindowParams() {
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        val lp = window.attributes
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
            lp.layoutInDisplayCutoutMode = WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES
        }
        lp.screenBrightness = dimLevelValue(dimIdx)
        window.attributes = lp
        applyEffectiveRefreshRate()
        currentDisplay()?.let { disp ->
            imuTrackerOrNull()?.displayRotation = disp.rotation
            if (::renderer.isInitialized) renderer.cameraDisplayRotation = disp.rotation
        }
    }

    private fun casLabel(strength: Float): String = when {
        strength >= 0.75f -> "CAS:HIGH"
        strength >= 0.25f -> "CAS:MED"
        else -> "CAS:OFF"
    }

    private fun casTagShort(strength: Float): String = when {
        strength >= 0.75f -> "H"
        strength >= 0.25f -> "M"
        else -> "0"
    }

    private fun nextCasStrength(strength: Float): Float = when {
        strength < 0.25f -> 0.55f
        strength < 0.75f -> 0.85f
        else -> 0.0f
    }

    private fun applyEffectiveBrightness() {
        val target = if (govStage > ThermalGovernor.STAGE_COOL) {
            max(uiBrightness, govMinPanel)
        } else {
            uiBrightness
        }
        applyBrightness(target)
    }

    private fun applyEffectiveRefreshRate() {
        applyDisplayRefreshRate(use60Hz || govForce60Hz)
    }

    private fun applyRenderScale(scale: Float) {
        if (!::glView.isInitialized) return
        if (nativeSurfaceW <= 0 && glView.width > 0 && glView.height > 0) {
            nativeSurfaceW = glView.width
            nativeSurfaceH = glView.height
        }
        if (nativeSurfaceW <= 0 || nativeSurfaceH <= 0) return
        renderer.physicalWidthPx = nativeSurfaceW
        renderer.physicalHeightPx = nativeSurfaceH
        renderer.renderScale = scale
        if (abs(scale - appliedScale) < 0.02f) return
        appliedScale = scale
        val targetW = ((nativeSurfaceW * scale).toInt() and 0x7FFFFFFE).coerceAtLeast(960)
        val targetH = ((nativeSurfaceH * scale).toInt() and 0x7FFFFFFE).coerceAtLeast(540)
        glView.holder.setFixedSize(targetW, targetH)
    }

    private fun evaluateThermalGovernor(batTempC: Float) {
        val nowMs = SystemClock.elapsedRealtime()
        val pm = powerManager
        val thStatus = if (pm != null) pm.currentThermalStatus else 0
        if (pm != null && Build.VERSION.SDK_INT >= Build.VERSION_CODES.R && (nowMs - lastHeadroomMs) >= 10_000L) {
            lastHeadroomMs = nowMs
            val hr = try {
                pm.getThermalHeadroom(0)
            } catch (_: Exception) {
                Float.NaN
            }
            if (!hr.isNaN() && hr >= 0f) {
                cachedHeadroom = hr
            }
        }

        val peekOrMixActive = phonePeek || camMix > 0.01f
        val anyCam = peekOrMixActive || camBackdrop || handPinch || cam6dof
        val dec = thermalGovernor.evaluate(
            nowMs = nowMs,
            headroom = cachedHeadroom,
            thermalStatus = thStatus,
            batTempC = batTempC,
            connected = poseConnected && videoConnected,
            forcedStage = forcedGovStage,
            skinTempC = skinTempC,
            cameraActive = anyCam,
        )
        if (dec.cameraMaxFps != camMaxFps) {
            camMaxFps = dec.cameraMaxFps
            updateCameraPassthroughAndPipeline()
            sendHostTelemetry()
        } else if (anyCam) {
            camFps = if ((handPinch || cam6dof) && wifiMode) min(camMaxFps, 15) else camMaxFps
        } else {
            camFps = 0
        }
        if (::menuRenderer.isInitialized) {
            if (dec.cameraMaxFps == 20) {
                menuRenderer.clearToast("cam_therm")
            } else if ((dec.cameraThrottled && !lastCameraThrottled) ||
                (anyCam && dec.disableCamera6Dof && !lastDisableCamera6Dof)
            ) {
                val msg = if (dec.disableCamera6Dof) {
                    "Phone hot — camera paused / 3DoF"
                } else {
                    "Phone warm — camera capped 10fps"
                }
                menuRenderer.showToast(msg, "flame", ToastSeverity.WARN, key = "cam_therm")
            }
        }
        lastCameraThrottled = dec.cameraThrottled
        lastDisableCamera6Dof = dec.disableCamera6Dof

        if (dec.stageChanged || abs(renderer.softDim - dec.softDim) > 0.02f || abs(dec.renderScale - appliedScale) >= 0.02f) {
            govStage = dec.stage
            govForce60Hz = dec.force60Hz
            govMinPanel = dec.minPanelBrightness
            renderer.softDim = dec.softDim
            applyEffectiveBrightness()
            applyEffectiveRefreshRate()
            applyRenderScale(dec.renderScale)
            if (dec.stageChanged) {
                val effFps = if (use60Hz || dec.force60Hz) 60 else 120
                Log.i("T8VR", "ThermalGovernor -> stage=${dec.stage} (${dec.label}) softDim=${dec.softDim} scale=${dec.renderScale} fpsCap=$effFps")
                if (!benchmarkMode && ::menuRenderer.isInitialized) {
                    if (dec.stage >= ThermalGovernor.STAGE_SCALE_DOWN || batTempC >= 42.5f) {
                        menuRenderer.showToast("Phone is hot, take a break", "flame", ToastSeverity.CRITICAL, key = "thermal")
                    } else if (dec.stage > ThermalGovernor.STAGE_COOL) {
                        menuRenderer.showToast("Phone is warm, reducing quality", "flame", ToastSeverity.WARN, key = "thermal")
                    } else {
                        menuRenderer.clearToast("thermal")
                    }
                }
            }
        }
        if (lastBatteryPct <= 15 && ::menuRenderer.isInitialized) {
            menuRenderer.showToast("Battery low ($lastBatteryPct%)", "battery-warning", ToastSeverity.WARN, key = "low_bat")
        } else if (lastBatteryPct >= 20 && ::menuRenderer.isInitialized) {
            menuRenderer.clearToast("low_bat")
        }
        if (wifiMode && netClient.jitterMs >= 25f && ::menuRenderer.isInitialized) {
            menuRenderer.showToast("Weak Wi-Fi, try USB", "wifi", ToastSeverity.WARN, key = "weak_wifi")
        } else if (::menuRenderer.isInitialized) {
            menuRenderer.clearToast("weak_wifi")
        }
        val effFps = if (use60Hz || govForce60Hz) 60 else 120
        if (poseConnected && (dec.stage != lastSentThermalStage || effFps != lastSentThermalFps) &&
            (dec.stage > ThermalGovernor.STAGE_COOL || lastSentThermalStage > ThermalGovernor.STAGE_COOL)
        ) {
            lastSentThermalStage = dec.stage
            lastSentThermalFps = effFps
            netClient.sendInputAction(
                Protocol.INPUT_ACTION_THERMAL_HINT,
                arg0 = dec.renderScale,
                arg1 = batTempC,
                flags = effFps,
            )
        }
        if (dec.breakMinutesDue > 0 && !benchmarkMode && ::menuRenderer.isInitialized) {
            menuRenderer.showToast("Time for a break", "coffee", ToastSeverity.INFO, key = "break")
        }
    }

    private fun applyDisplayRefreshRate(prefer60Hz: Boolean) {
        val disp = currentDisplay() ?: return
        val chosenMode = if (prefer60Hz) {
            disp.supportedModes.minByOrNull { abs(it.refreshRate - 60f) }
        } else {
            disp.supportedModes.maxByOrNull { it.refreshRate }
        } ?: return
        val lp = window.attributes
        if (lp.preferredDisplayModeId != chosenMode.modeId) {
            lp.preferredDisplayModeId = chosenMode.modeId
            window.attributes = lp
        }
    }

    private fun applyImmersiveInsets() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            window.setDecorFitsSystemWindows(false)
            window.insetsController?.apply {
                hide(WindowInsets.Type.statusBars() or WindowInsets.Type.navigationBars())
                systemBarsBehavior = WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
            }
        }
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (hasFocus) {
            applyImmersiveInsets()
        }
    }

    @Suppress("DEPRECATION")
    private fun currentDisplay() =
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) display else windowManager.defaultDisplay

    private fun imuTrackerOrNull(): ImuTracker? = if (::imuTracker.isInitialized) imuTracker else null

    private fun applyBrightness(level: Float) {
        val lp = window.attributes
        lp.screenBrightness = level
        window.attributes = lp
    }

    private fun registerDisplayRotationListener() {
        val dm = getSystemService(DISPLAY_SERVICE) as DisplayManager
        val listener = object : DisplayManager.DisplayListener {
            override fun onDisplayAdded(displayId: Int) = Unit
            override fun onDisplayRemoved(displayId: Int) = Unit
            override fun onDisplayChanged(displayId: Int) {
                currentDisplay()?.let { disp ->
                    imuTracker.displayRotation = disp.rotation
                    if (::renderer.isInitialized) renderer.cameraDisplayRotation = disp.rotation
                }
            }
        }
        displayListener = listener
        dm.registerDisplayListener(listener, uiHandler)
    }

    private fun updateHud() {
        val battIntent = registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
        val tempTenths = battIntent?.getIntExtra(BatteryManager.EXTRA_TEMPERATURE, 0) ?: 0
        val tempC = tempTenths / 10f
        val lvl = battIntent?.getIntExtra(BatteryManager.EXTRA_LEVEL, -1) ?: -1
        val scl = battIntent?.getIntExtra(BatteryManager.EXTRA_SCALE, 100) ?: 100
        if (lvl >= 0 && scl > 0) {
            lastBatteryPct = (lvl * 100 / scl).coerceIn(0, 100)
        }
        lastBatTempC = tempC

        if ((hudTickCount % 4) == 0) {
            evaluateThermalGovernor(tempC)
        }

        val nowMs = SystemClock.uptimeMillis()
        val lastFrameNs = netClient.lastVideoReceivedNs
        val frameStale = lastFrameNs > 0L && System.nanoTime() - lastFrameNs >= 300_000_000L
        val streamFresh = poseConnected && videoConnected && !frameStale
        if (!setupVisible && (!poseConnected || !videoConnected || frameStale)) {
            if (disconnectSinceMs == 0L) disconnectSinceMs = nowMs
            val waitElapsed = nowMs - disconnectSinceMs
            val immediateAuthAlert = netClient.authNeeded && waitElapsed >= 300L
            val staleFrameAlert = frameStale && waitElapsed >= 300L
            if (!disconnectAlertDismissed &&
                !renderer.keyboardOverlay.visible &&
                (immediateAuthAlert || staleFrameAlert || waitElapsed >= 1500L) &&
                ::menuRenderer.isInitialized &&
                !menuRenderer.isInteractive
            ) {
                menuRenderer.showConnectPanel(nowMs)
            }
        } else {
            disconnectSinceMs = 0L
            if (streamFresh && ::menuRenderer.isInitialized && menuRenderer.isInteractive &&
                menuRenderer.store.screen == ScreenId.CONNECT
            ) {
                menuRenderer.closeMenu(nowMs)
                menuRenderer.showToast("Reconnected", "check", ToastSeverity.INFO, key = "conn")
                disconnectAlertDismissed = false
            }
        }

        sendHostTelemetry()
        sendCaptureLease()
        syncSpatialUiSnapshot()
        if (setupVisible) syncSetupSheet()
        val dec = decoder
        val modeTag = if (wifiMode) "WIFI" else "USB"
        val linkStr = if (poseConnected && videoConnected) {
            "$modeTag OK"
        } else if (poseConnected || videoConnected) {
            "$modeTag HALF"
        } else {
            "$modeTag WAIT"
        }
        val line = String.format(
            Locale.US,
            "%s | IMU %.0fHz | Disp %.0f | Vid %.0f | Echo %.1fms | Jit %.1fms | Dec %.1fms | Draw %.2fms | %.1f°C | CAS:%s | G%d",
            linkStr,
            imuTracker.measuredHz,
            renderer.renderFps,
            dec?.videoFps ?: 0f,
            renderer.echoLatencyMs,
            netClient.jitterMs,
            dec?.lastDecodeMs ?: 0f,
            renderer.drawSubmitMs,
            tempC,
            casTagShort(casStrength),
            govStage,
        )
        hudText.text = line
        if ((hudTickCount++ % 2) == 0) {
            Log.i("T8VR", line)
        }
    }

    override fun onGenericMotionEvent(event: MotionEvent): Boolean {
        if (coolIdle) return super.onGenericMotionEvent(event)
        val src = event.source
        if ((src and InputDevice.SOURCE_JOYSTICK) != 0 || (src and InputDevice.SOURCE_GAMEPAD) != 0) {
            val nowMs = SystemClock.uptimeMillis()
            val hatX = event.getAxisValue(MotionEvent.AXIS_HAT_X)
            val hatY = event.getAxisValue(MotionEvent.AXIS_HAT_Y)
            val stickY = event.getAxisValue(MotionEvent.AXIS_Y)
            val lTrig = event.getAxisValue(MotionEvent.AXIS_LTRIGGER) > 0.55f
            val rTrig = event.getAxisValue(MotionEvent.AXIS_RTRIGGER) > 0.55f

            if (rTrig && !prevRTrigDown) {
                if (::renderer.isInitialized && renderer.keyboardOverlay.visible) {
                    renderer.triggerHoveredKey()
                } else {
                    netClient.sendInputAction(Protocol.INPUT_ACTION_CLICK, flags = Protocol.INPUT_BTN_TRIGGER)
                }
            }
            if (lTrig && !prevLTrigDown) {
                netClient.sendInputAction(Protocol.INPUT_ACTION_RIGHT_CLICK, flags = Protocol.INPUT_BTN_GRIP)
            }
            prevRTrigDown = rTrig
            prevLTrigDown = lTrig

            if (abs(hatX) > 0.5f && abs(prevHatX) <= 0.5f) {
                netClient.sendInputAction(
                    Protocol.INPUT_ACTION_MEDIA_SEEK,
                    arg0 = if (hatX < 0f) -10.0f else 10.0f,
                )
            }
            prevHatX = hatX

            val scrollAxis = when {
                abs(hatY) > 0.5f -> -hatY
                abs(stickY) > 0.35f -> -stickY
                else -> 0f
            }
            if (scrollAxis != 0f && (nowMs - lastMotionScrollMs) >= 120L) {
                lastMotionScrollMs = nowMs
                netClient.sendInputAction(Protocol.INPUT_ACTION_SCROLL, arg0 = scrollAxis)
            }
            return true
        }
        return super.onGenericMotionEvent(event)
    }

    override fun dispatchKeyEvent(event: KeyEvent): Boolean {
        if (coolIdle || calibVisible) return super.dispatchKeyEvent(event)
        val code = event.keyCode
        val kbOpen = ::renderer.isInitialized && renderer.keyboardOverlay.visible
        val menuOpen = ::menuRenderer.isInitialized && menuRenderer.isInteractive
        if (event.action == KeyEvent.ACTION_DOWN) {
            when (code) {
                KeyEvent.KEYCODE_BUTTON_A, KeyEvent.KEYCODE_DPAD_CENTER, KeyEvent.KEYCODE_ENTER -> {
                    if (event.repeatCount == 0) {
                        if (menuOpen) {
                            menuRenderer.onGamepadAccept()
                        } else if (kbOpen) {
                            renderer.triggerHoveredKey()
                        } else {
                            netClient.sendInputAction(
                                Protocol.INPUT_ACTION_CLICK,
                                flags = Protocol.INPUT_BTN_TRIGGER or Protocol.INPUT_BTN_A,
                            )
                        }
                    }
                    return true
                }
                KeyEvent.KEYCODE_BUTTON_B -> {
                    if (event.repeatCount == 0) {
                        if (menuOpen) {
                            menuRenderer.onGamepadBack()
                        } else if (kbOpen) {
                            if (activeSearchCatalogKind != null) {
                                renderer.keyboardOverlay.backspaceLocal()
                            } else {
                                netClient.sendInputAction(Protocol.INPUT_ACTION_KEY_VK, flags = VrKeyboardOverlay.VK_BACK)
                            }
                        } else {
                            netClient.sendInputAction(Protocol.INPUT_ACTION_RIGHT_CLICK, flags = Protocol.INPUT_BTN_GRIP)
                        }
                    }
                    return true
                }
                KeyEvent.KEYCODE_BUTTON_X, KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE -> {
                    if (event.repeatCount == 0) {
                        netClient.sendInputAction(Protocol.INPUT_ACTION_DOUBLE_CLICK)
                    }
                    return true
                }
                KeyEvent.KEYCODE_BUTTON_L1, KeyEvent.KEYCODE_SEARCH -> {
                    if (event.repeatCount == 0) {
                        setKeyboardVisible(!kbOpen)
                    }
                    return true
                }
                KeyEvent.KEYCODE_BUTTON_R1 -> {
                    if (event.repeatCount == 0) {
                        if (voiceMode == "off") {
                            netClient.sendInputAction(Protocol.INPUT_ACTION_DICTATE)
                            showCalibToast("Windows Dictation (Win+H)")
                        } else if (!hasRecordAudioPermission()) {
                            pendingVoiceMode = voiceMode
                            requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), REQ_PERM_RECORD_AUDIO)
                        } else if (::micUplink.isInitialized) {
                            if (!micUplink.isRunning) micUplink.start()
                            if (voiceMode == "ptt") {
                                micUplink.setPttActive(true)
                                if (::menuRenderer.isInitialized) {
                                    menuRenderer.showToast("Listening (PTT)...", "volume-2", ToastSeverity.INFO, key = "voice_ptt")
                                }
                            }
                        }
                    }
                    return true
                }
                KeyEvent.KEYCODE_BUTTON_THUMBR -> {
                    if (event.repeatCount == 0) {
                        netClient.sendInputAction(Protocol.INPUT_ACTION_PEEK, flags = 0)
                        showCalibToast("Toggled Webcam Peek")
                    }
                    return true
                }
                KeyEvent.KEYCODE_BUTTON_Y, KeyEvent.KEYCODE_BUTTON_START -> {
                    if (event.repeatCount == 0) {
                        imuTracker.recenterYaw()
                        netClient.sendInputAction(Protocol.INPUT_ACTION_RECENTER)
                        showCalibToast("Recentered")
                    }
                    return true
                }
                KeyEvent.KEYCODE_BUTTON_SELECT, KeyEvent.KEYCODE_MENU -> {
                    if (event.repeatCount == 0) {
                        val ctrlOpen = ::menuRenderer.isInitialized && menuRenderer.isInteractive && menuRenderer.store.screen != ScreenId.CONNECT
                        setSpatialMenuVisible(!ctrlOpen)
                    }
                    return true
                }
                KeyEvent.KEYCODE_DPAD_UP, KeyEvent.KEYCODE_DPAD_DOWN -> {
                    if (menuOpen) menuRenderer.onGamepadDpad(0, if (code == KeyEvent.KEYCODE_DPAD_UP) +1 else -1)
                    else netClient.sendInputAction(Protocol.INPUT_ACTION_SCROLL,
                        arg0 = if (code == KeyEvent.KEYCODE_DPAD_UP) 1.0f else -1.0f)
                    return true
                }
                KeyEvent.KEYCODE_DPAD_LEFT, KeyEvent.KEYCODE_DPAD_RIGHT -> {
                    if (menuOpen) menuRenderer.onGamepadDpad(if (code == KeyEvent.KEYCODE_DPAD_LEFT) -1 else +1, 0)
                    else if (event.repeatCount == 0) {
                        netClient.sendInputAction(
                            Protocol.INPUT_ACTION_MEDIA_SEEK,
                            arg0 = if (code == KeyEvent.KEYCODE_DPAD_LEFT) -10.0f else 10.0f,
                        )
                    }
                    return true
                }
            }
        } else if (event.action == KeyEvent.ACTION_UP) {
            when (code) {
                KeyEvent.KEYCODE_BUTTON_R1 -> {
                    if (voiceMode != "off" && ::micUplink.isInitialized) {
                        micUplink.setPttActive(false)
                    }
                    return true
                }
                KeyEvent.KEYCODE_BUTTON_A, KeyEvent.KEYCODE_DPAD_CENTER, KeyEvent.KEYCODE_ENTER,
                KeyEvent.KEYCODE_BUTTON_B, KeyEvent.KEYCODE_BUTTON_SELECT, KeyEvent.KEYCODE_MENU -> {
                    netClient.sendInputAction(Protocol.INPUT_ACTION_BUTTON_STATE, flags = 0)
                    return true
                }
            }
        }
        return super.dispatchKeyEvent(event)
    }

    override fun onResume() {
        super.onResume()
        if (coolIdle) return
        isResumed = true
        currentDisplay()?.let { disp ->
            imuTracker.displayRotation = disp.rotation
            if (::renderer.isInitialized) renderer.cameraDisplayRotation = disp.rotation
        }
        glView.onResume()
        imuTracker.start()
        decoder?.let {
            it.start()
            netClient.start()
        }
        phoneAudioSink?.start()
        if (::micUplink.isInitialized && voiceMode != "off" && hasRecordAudioPermission()) {
            micUplink.setMode(voiceMode)
            micUplink.start()
        }
        updateCameraPassthroughAndPipeline()
        uiHandler.post(telemetryTicker)
    }

    override fun onPause() {
        if (coolIdle) {
            super.onPause()
            return
        }
        isResumed = false
        uiHandler.removeCallbacks(telemetryTicker)
        if (::micUplink.isInitialized) micUplink.stop()
        if (::cameraPipeline.isInitialized) cameraPipeline.stop()
        if (::renderer.isInitialized) renderer.setCameraPassthroughState(0f, 0)
        netClient.stop()
        phoneAudioSink?.flush()
        imuTracker.stop()
        decoder?.stop()
        glView.onPause()
        super.onPause()
    }

    override fun onDestroy() {
        assetDecodeWorker.shutdownNow()
        if (!coolIdle) {
            if (::micUplink.isInitialized) micUplink.stop()
            if (::cameraPipeline.isInitialized) cameraPipeline.stop()
            val dm = getSystemService(DISPLAY_SERVICE) as DisplayManager
            displayListener?.let { dm.unregisterDisplayListener(it) }
            decoder?.stop()
            phoneAudioSink?.release()
            phoneAudioSink = null
            if (::renderer.isInitialized) {
                renderer.releaseSurface()
            }
            if (::uiSoundPool.isInitialized) {
                uiSoundPool.release()
            }
        }
        super.onDestroy()
    }

    private fun hasRecordAudioPermission(): Boolean =
        checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED

    private fun hasCameraPermission(): Boolean =
        checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED

    private fun applyVoiceMode(requestedMode: String) {
        val target = when (requestedMode.lowercase(Locale.US)) {
            MicUplink.MODE_PTT -> MicUplink.MODE_PTT
            MicUplink.MODE_VAD -> MicUplink.MODE_VAD
            else -> MicUplink.MODE_OFF
        }
        if (target != MicUplink.MODE_OFF && !hasRecordAudioPermission()) {
            pendingVoiceMode = target
            requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), REQ_PERM_RECORD_AUDIO)
            syncSpatialUiSnapshot()
            return
        }
        voiceMode = target
        if (::micUplink.isInitialized) {
            micUplink.setMode(target)
            if (target == MicUplink.MODE_OFF) {
                micUplink.stop()
            } else if (isResumed) {
                micUplink.start()
            }
        }
        if (netClient.menuReady) {
            sendHostCommand("voice_mode", target)
        }
        syncSpatialUiSnapshot()
    }

    private fun applyCameraToggles(
        peek: Boolean = phonePeek,
        backdrop: Boolean = camBackdrop,
        pinch: Boolean = handPinch,
        sixDof: Boolean = cam6dof,
        requestedFeature: String? = null,
    ) {
        val anyRequested = peek || backdrop || pinch || sixDof
        if (anyRequested && !hasCameraPermission()) {
            pendingCameraFeature = requestedFeature
            requestPermissions(arrayOf(Manifest.permission.CAMERA), REQ_PERM_CAMERA)
            syncSpatialUiSnapshot()
            return
        }
        val prevPeek = phonePeek
        val prevBackdrop = camBackdrop
        val prevPinch = handPinch
        val prev6dof = cam6dof
        val prevCamFps = camFps
        phonePeek = peek
        camBackdrop = backdrop
        handPinch = pinch
        cam6dof = sixDof
        if (netClient.menuReady) {
            if (phonePeek != prevPeek) sendHostCommand("peek", phonePeek)
            if (camBackdrop != prevBackdrop) sendHostCommand("cam_backdrop", camBackdrop)
            if (handPinch != prevPinch) sendHostCommand("hand_pinch", handPinch)
            if (cam6dof != prev6dof) sendHostCommand("cam_6dof", cam6dof)
        }
        updateCameraPassthroughAndPipeline()
        if (cam6dof != prev6dof || camFps != prevCamFps) {
            sendHostTelemetry()
        }
        syncSpatialUiSnapshot()
    }

    private fun updateCameraPassthroughAndPipeline() {
        val (blend, mode) = resolvePassthroughBlend(phonePeek, camMix, camBackdrop, pcImmersion)
        if (::renderer.isInitialized) {
            renderer.setCameraPassthroughState(blend, mode)
        }
        val peekOrMixActive = phonePeek || camMix > 0.01f
        val anyCam = peekOrMixActive || camBackdrop || handPinch || cam6dof
        if (::cameraPipeline.isInitialized) {
            val cfg = CameraPipelineConfig(
                peekActive = peekOrMixActive,
                camBackdropWithImmersion = camBackdrop,
                handPinchEnabled = handPinch,
                cam6dofEnabled = cam6dof,
                maxFps = camMaxFps,
                wifiMode = wifiMode,
            )
            if (anyCam && isResumed && hasCameraPermission()) {
                cameraPipeline.start(cfg)
            } else {
                cameraPipeline.updateConfig(cfg)
                if (!anyCam || !isResumed) {
                    cameraPipeline.stop()
                }
            }
        }
        camFps = if (!anyCam) {
            0
        } else if ((handPinch || cam6dof) && wifiMode) {
            min(camMaxFps, 15)
        } else {
            camMaxFps
        }
    }

    private fun handleDimRoomChanged(dim: Boolean) {
        lastDimRoom = dim
        if (::menuRenderer.isInitialized) {
            if (dim) {
                menuRenderer.showToast(
                    "Dim room — passthrough/tracking limited",
                    "eye",
                    ToastSeverity.WARN,
                    key = "dim_room",
                )
            } else {
                menuRenderer.clearToast("dim_room")
            }
        }
        syncSpatialUiSnapshot()
    }

    private fun handleMicError(err: String) {
        voiceMode = MicUplink.MODE_OFF
        if (::micUplink.isInitialized) {
            micUplink.setMode(MicUplink.MODE_OFF)
            micUplink.stop()
        }
        if (netClient.menuReady) {
            sendHostCommand("voice_mode", MicUplink.MODE_OFF)
        }
        if (::menuRenderer.isInitialized) {
            val msg = if (err.contains("permission", ignoreCase = true)) "Mic permission required" else err.take(36)
            menuRenderer.showToast(msg, "volume-2", ToastSeverity.WARN, key = "perm_mic")
        }
        syncSpatialUiSnapshot()
    }

    private fun handleCameraError(err: String) {
        val hadPeek = phonePeek
        val hadMix = camMix > 0f
        val hadBackdrop = camBackdrop
        val hadPinch = handPinch
        val had6dof = cam6dof
        phonePeek = false
        camMix = 0f
        camBackdrop = false
        handPinch = false
        cam6dof = false
        updateCameraPassthroughAndPipeline()
        if (netClient.menuReady) {
            if (hadPeek) sendHostCommand("peek", false)
            if (hadMix) sendHostCommand("cam_mix", 0.0)
            if (hadBackdrop) sendHostCommand("cam_backdrop", false)
            if (hadPinch) sendHostCommand("hand_pinch", false)
            if (had6dof) sendHostCommand("cam_6dof", false)
        }
        if (::menuRenderer.isInitialized) {
            val msg = if (err.contains("permission", ignoreCase = true)) "Camera permission required" else err.take(36)
            menuRenderer.showToast(msg, "eye", ToastSeverity.WARN, key = "perm_cam")
        }
        syncSpatialUiSnapshot()
    }

    private fun handleVoiceUiAction(action: String, query: String, text: String) {
        when (action) {
            "open_media" -> {
                if (::menuRenderer.isInitialized) {
                    menuRenderer.openMenu(ScreenId.HOME_MEDIA, SystemClock.uptimeMillis())
                }
            }
            "open_apps" -> {
                if (::menuRenderer.isInitialized) {
                    menuRenderer.openMenu(ScreenId.HOME_APPS, SystemClock.uptimeMillis())
                }
            }
            "open_windows" -> {
                if (::menuRenderer.isInitialized) {
                    menuRenderer.openMenu(ScreenId.WINDOWS_MANAGER, SystemClock.uptimeMillis())
                }
            }
            "recenter" -> {
                imuTracker.recenterYaw()
                if (::menuRenderer.isInitialized) {
                    menuRenderer.showToast(
                        if (reclineMode) "Recline View Centered" else "View Centered",
                        "compass",
                        ToastSeverity.INFO,
                        key = "recenter",
                    )
                }
            }
            "peek_on" -> applyCameraToggles(peek = true, requestedFeature = "peek")
            "peek_off" -> {
                if (camMix > 0f) {
                    camMix = 0f
                    if (netClient.menuReady) sendHostCommand("cam_mix", 0.0)
                }
                applyCameraToggles(peek = false)
            }
            "search" -> {
                val cleanQuery = query.trim().take(120)
                if (cleanQuery.isNotEmpty()) {
                    val kind = if (activePcCatalog == "media" || pcState.optString("mode") == "media") "media" else "apps"
                    pcCatalogQueries[kind] = cleanQuery
                    if (::menuRenderer.isInitialized) {
                        val targetScreen = if (kind == "media") ScreenId.HOME_MEDIA else ScreenId.HOME_APPS
                        val alreadyOnTarget = menuRenderer.isMenuOpen && menuRenderer.store.screen == targetScreen
                        menuRenderer.openMenu(targetScreen, SystemClock.uptimeMillis())
                        if (alreadyOnTarget) {
                            requestHostCatalog(kind, offset = 0, query = cleanQuery)
                        }
                    } else {
                        requestHostCatalog(kind, offset = 0, query = cleanQuery)
                    }
                }
            }
            else -> {
                if (text.isNotEmpty() && ::menuRenderer.isInitialized) {
                    menuRenderer.showToast("Voice: ${text.take(28)}", "volume-2", ToastSeverity.INFO, key = "voice")
                }
            }
        }
    }

    override fun onRequestPermissionsResult(
        requestCode: Int,
        permissions: Array<out String>,
        grantResults: IntArray,
    ) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        val granted = grantResults.isNotEmpty() && grantResults[0] == PackageManager.PERMISSION_GRANTED
        when (requestCode) {
            REQ_PERM_RECORD_AUDIO -> {
                val target = pendingVoiceMode
                pendingVoiceMode = null
                if (granted && target != null && target != MicUplink.MODE_OFF) {
                    applyVoiceMode(target)
                } else {
                    voiceMode = MicUplink.MODE_OFF
                    if (::micUplink.isInitialized) {
                        micUplink.setMode(MicUplink.MODE_OFF)
                        micUplink.stop()
                    }
                    if (netClient.menuReady) sendHostCommand("voice_mode", MicUplink.MODE_OFF)
                    if (::menuRenderer.isInitialized) {
                        menuRenderer.showToast("Mic permission required", "volume-2", ToastSeverity.WARN, key = "perm_mic")
                    }
                    syncSpatialUiSnapshot()
                }
            }
            REQ_PERM_CAMERA -> {
                val feat = pendingCameraFeature
                pendingCameraFeature = null
                if (granted) {
                    when (feat) {
                        "peek" -> applyCameraToggles(peek = true)
                        "cam_mix" -> {
                            updateCameraPassthroughAndPipeline()
                            syncSpatialUiSnapshot()
                        }
                        "backdrop" -> applyCameraToggles(backdrop = true)
                        "hand_pinch" -> applyCameraToggles(pinch = true)
                        "cam_6dof" -> applyCameraToggles(sixDof = true)
                    }
                } else {
                    when (feat) {
                        "peek" -> phonePeek = false
                        "cam_mix" -> {
                            camMix = 0f
                            if (netClient.menuReady) sendHostCommand("cam_mix", 0.0)
                        }
                        "backdrop" -> camBackdrop = false
                        "hand_pinch" -> handPinch = false
                        "cam_6dof" -> cam6dof = false
                        else -> {
                            phonePeek = false
                            camMix = 0f
                            camBackdrop = false
                            handPinch = false
                            cam6dof = false
                        }
                    }
                    updateCameraPassthroughAndPipeline()
                    if (::menuRenderer.isInitialized) {
                        menuRenderer.showToast("Camera permission required", "eye", ToastSeverity.WARN, key = "perm_cam")
                    }
                    syncSpatialUiSnapshot()
                }
            }
        }
    }

    companion object {
        private const val REQ_PERM_RECORD_AUDIO = 1001
        private const val REQ_PERM_CAMERA = 1002
    }
}
