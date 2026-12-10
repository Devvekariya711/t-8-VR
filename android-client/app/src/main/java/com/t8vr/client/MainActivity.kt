package com.t8vr.client

import android.app.Activity
import android.app.AlertDialog
import android.content.Intent
import android.content.IntentFilter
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
import java.util.Locale
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.round

class MainActivity : Activity() {

    private lateinit var glView: GLSurfaceView
    private lateinit var renderer: VrGlRenderer
    private lateinit var imuTracker: ImuTracker
    private lateinit var netClient: NetClient
    private val metaRing = FrameMetaRing(256)

    @Volatile private var decoder: VideoDecoder? = null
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
    private lateinit var btnRecenter: Button
    private lateinit var btnHide: Button
    private lateinit var btnCas: Button
    private lateinit var btnGov: Button
    private lateinit var btnBreak: Button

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
    @Volatile private var longRecenterTriggered = false
    private val longRecenterRunnable = Runnable {
        if (!coolIdle && ::imuTracker.isInitialized) {
            longRecenterTriggered = true
            imuTracker.recenterYaw()
            netClient.sendInputAction(Protocol.INPUT_ACTION_RECENTER)
            showCalibToast("Recentered")
        }
    }

    private val uiHandler = Handler(Looper.getMainLooper())
    private var hudVisible = true
    private var calibVisible = false
    private var dimIdx = 0  // 0=35%, 1=15%, 2=70%
    private var use60Hz = true
    private var wifiMode = false
    private var wifiHost = ""
    private var casStrength = 0.55f
    private var thermalGovEnabled = true
    private var breakReminderEnabled = true
    private var autoHideHud = true
    private var coolIdle = false
    private var benchmarkMode = false
    private var displayListener: DisplayManager.DisplayListener? = null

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
        recreate()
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
        use60Hz = initPrefs.getBoolean("use_60hz", true)
        wifiMode = initPrefs.getBoolean("wifi_mode", false)
        wifiHost = initPrefs.getString("wifi_host", "") ?: ""
        casStrength = initPrefs.getFloat("cas_strength", 0.55f).coerceIn(0f, 1f)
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
            onVideoFrame = { pkt -> decoder?.submitFrame(pkt) },
            onConnectionChanged = { pConn, vConn ->
                poseConnected = pConn
                videoConnected = vConn
                uiHandler.post {
                    uiHandler.removeCallbacks(autoHideHudRunnable)
                    if (pConn && vConn && autoHideHud && hudVisible && !calibVisible) {
                        uiHandler.postDelayed(autoHideHudRunnable, 5000L)
                    }
                }
            },
            onVideoReconnect = { decoder?.resetWaitForKeyframe() },
            onCalibrationReceived = { pkt -> applyRemoteCalibration(pkt) },
        )

        renderer = VrGlRenderer(imuTracker, metaRing) { surface ->
            decoder?.stop()
            val dec = VideoDecoder(surface, metaRing) { w, h ->
                if (w > 0 && h > 0) {
                    renderer.videoWidthPx = w
                    renderer.videoHeightPx = h
                    renderer.renderAspect = (w * 0.5f) / h.toFloat()
                }
            }
            decoder = dec
            dec.start()
            if (isResumed) {
                netClient.start()
            }
        }
        // Compute landscape physical pixels-per-mm from real display metrics
        val dm = resources.displayMetrics
        val landscapeDpi = max(dm.xdpi, dm.ydpi).coerceAtLeast(120f)
        renderer.pxPerMm = landscapeDpi / 25.4f
        loadSavedCalibration()
        applyIntentOverrides()

        glView = GLSurfaceView(this).apply {
            setEGLContextClientVersion(3)
            setRenderer(renderer)
            renderMode = GLSurfaceView.RENDERMODE_CONTINUOUSLY
            setOnTouchListener { _, ev ->
                when (ev.actionMasked) {
                    MotionEvent.ACTION_DOWN -> {
                        longRecenterTriggered = false
                        uiHandler.removeCallbacks(longRecenterRunnable)
                        uiHandler.postDelayed(longRecenterRunnable, 500L)
                    }
                    MotionEvent.ACTION_UP -> {
                        uiHandler.removeCallbacks(longRecenterRunnable)
                        if (!longRecenterTriggered) {
                            if (poseConnected && videoConnected) {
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
                        uiHandler.removeCallbacks(longRecenterRunnable)
                    }
                }
                true
            }
        }

        val root = FrameLayout(this)
        root.setBackgroundColor(Color.BLACK)
        root.addView(glView)
        root.addView(buildCalibDrawer())
        root.addView(buildToastBanner())
        root.addView(buildHudOverlay())
        setContentView(root)
        applyImmersiveInsets()
        refreshCalibText()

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
        if (it.hasExtra("dim_idx")) {
            dimIdx = it.getIntExtra("dim_idx", dimIdx).coerceIn(0, 2)
        }
        if (it.hasExtra("auto_hide_hud")) {
            autoHideHud = it.getBooleanExtra("auto_hide_hud", autoHideHud)
        }
        if (it.hasExtra("cas_strength")) {
            casStrength = it.getFloatExtra("cas_strength", casStrength).coerceIn(0f, 1f)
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
        casStrength = prefs.getFloat("cas_strength", 0.55f).coerceIn(0f, 1f)
        thermalGovEnabled = prefs.getBoolean("thermal_gov_enabled", true)
        breakReminderEnabled = prefs.getBoolean("break_reminder", true)
        renderer.casStrength = casStrength
        thermalGovernor.enabled = thermalGovEnabled
        thermalGovernor.breakReminderEnabled = breakReminderEnabled
        autoHideHud = !benchmarkMode
        dimIdx = prefs.getInt("dim_idx", 0).coerceIn(0, 2)
    }

    private fun saveCalibration() {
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
            .putFloat("cas_strength", casStrength)
            .putBoolean("thermal_gov_enabled", thermalGovEnabled)
            .putBoolean("break_reminder", breakReminderEnabled)
            .putInt("dim_idx", dimIdx)
            .apply()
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

            saveCalibration()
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

    private fun buildToastBanner(): View {
        toastText = TextView(this).apply {
            setTextColor(0xFF99EEFF.toInt())
            setBackgroundColor(0xBB000000.toInt())
            textSize = 10f
            setPadding(18, 6, 18, 6)
            visibility = View.GONE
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
        row1.addView(makeToggleButton("IPD -") { adjustIpd(-0.5f) })
        row1.addView(makeToggleButton("IPD +") { adjustIpd(+0.5f) })
        row1.addView(makeToggleButton("ZOOM -") { adjustZoom(-0.02f) })
        row1.addView(makeToggleButton("ZOOM +") { adjustZoom(+0.02f) })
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
            showCalibToast(
                if (govForce60Hz && !use60Hz) "Thermal Gov holding 60Hz" else if (use60Hz) "60Hz Cool Mode" else "120Hz Smooth Mode",
            )
        }
        row2.addView(btnRefresh)
        row2.addView(makeToggleButton("RESET") {
            renderer.screenIpdMm = 71.5f
            renderer.zoom = 0.87f
            renderer.k1 = 0.55f
            renderer.k2 = -0.04f
            renderer.caOffset = 0.012f
            casStrength = 0.55f
            renderer.casStrength = casStrength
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
            saveCalibration()
            refreshCalibText()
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
            showCalibToast(if (thermalGovEnabled) "Thermal Governor AUTO" else "Thermal Governor OFF")
        }
        btnBreak = makeToggleButton(if (breakReminderEnabled) "BRK:20M" else "BRK:OFF") {
            breakReminderEnabled = !breakReminderEnabled
            thermalGovernor.breakReminderEnabled = breakReminderEnabled
            btnBreak.text = if (breakReminderEnabled) "BRK:20M" else "BRK:OFF"
            saveCalibration()
            showCalibToast(if (breakReminderEnabled) "20m Break Reminder ON" else "Break Reminder OFF")
        }
        row3.addView(btnCas)
        row3.addView(btnGov)
        row3.addView(btnBreak)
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
        saveCalibration()
        refreshCalibText()
    }

    private fun adjustZoom(delta: Float) {
        renderer.zoom = (round((renderer.zoom + delta) * 100f) / 100f).coerceIn(0.55f, 1.30f)
        saveCalibration()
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

    private fun showManualIpDialog() {
        val input = EditText(this).apply {
            hint = "e.g. 10.123.251.125 or 192.168.137.1"
            setText(wifiHost)
            inputType = InputType.TYPE_CLASS_TEXT
            setSingleLine(true)
        }
        AlertDialog.Builder(this)
            .setTitle("PC Wi-Fi IP Address")
            .setMessage("Start server.py --wifi on your PC and enter its Wi-Fi/Hotspot IP:")
            .setView(input)
            .setPositiveButton("Connect Wi-Fi") { _, _ ->
                val ip = input.text.toString().trim()
                if (ip.isNotEmpty()) {
                    wifiMode = true
                    wifiHost = ip
                    if (::btnLink.isInitialized) btnLink.text = "WIFI"
                    saveCalibration()
                    netClient.setTargetHost(ip)
                    refreshCalibText()
                    showCalibToast("Connecting Wi-Fi: $ip")
                }
            }
            .setNeutralButton("Scan") { _, _ -> triggerWifiDiscovery(showPromptIfMissing = true) }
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
        btnRecenter.visibility = vis
        if (!hudVisible) {
            calibVisible = false
            calibDrawer.visibility = View.GONE
        }
        btnHide.text = if (hudVisible) "HIDE" else "HUD"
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
            dimIdx = (dimIdx + 1) % 3
            applyEffectiveBrightness()
            btnBright.text = dimLevelLabel(dimIdx)
            saveCalibration()
        }
        btnLink = makeToggleButton(if (wifiMode) "WIFI" else "USB") {
            wifiMode = !wifiMode
            btnLink.text = if (wifiMode) "WIFI" else "USB"
            saveCalibration()
            if (wifiMode) {
                if (wifiHost.isNotBlank()) {
                    netClient.setTargetHost(wifiHost)
                    showCalibToast("Wi-Fi: $wifiHost")
                }
                triggerWifiDiscovery(showPromptIfMissing = wifiHost.isBlank())
            } else {
                netClient.setTargetHost(Protocol.DEFAULT_HOST)
                showCalibToast("USB Mode")
            }
            refreshCalibText()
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
        }
        btnRecenter = makeToggleButton("CENTER") {
            imuTracker.recenterYaw()
            netClient.sendInputAction(Protocol.INPUT_ACTION_RECENTER)
        }
        btnHide = makeToggleButton("HIDE") {
            uiHandler.removeCallbacks(autoHideHudRunnable)
            setHudVisible(!hudVisible)
        }

        listOf(btnBright, btnLink, btnCalib, btnRecenter, btnHide).forEach { hudPanel.addView(it) }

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

    private fun makeToggleButton(label: String, onClick: (View) -> Unit): Button {
        return Button(this).apply {
            text = label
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

    private fun configureWindowParams() {
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        val lp = window.attributes
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
            lp.layoutInDisplayCutoutMode = WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES
        }
        lp.screenBrightness = dimLevelValue(dimIdx)
        window.attributes = lp
        applyEffectiveRefreshRate()
        currentDisplay()?.let { imuTrackerOrNull()?.displayRotation = it.rotation }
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
            max(dimLevelValue(dimIdx), govMinPanel)
        } else {
            dimLevelValue(dimIdx)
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

        val dec = thermalGovernor.evaluate(
            nowMs = nowMs,
            headroom = cachedHeadroom,
            thermalStatus = thStatus,
            batTempC = batTempC,
            connected = poseConnected && videoConnected,
            forcedStage = forcedGovStage,
        )

        if (dec.stageChanged || abs(renderer.softDim - dec.softDim) > 0.02f) {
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
                if (!benchmarkMode) {
                    showCalibToast("Thermal Gov: ${dec.label}")
                }
            }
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
        if (dec.breakMinutesDue > 0 && !benchmarkMode) {
            showCalibToast("${dec.breakMinutesDue}m VR session — take a brief eye break")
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
                currentDisplay()?.let { imuTracker.displayRotation = it.rotation }
            }
        }
        displayListener = listener
        dm.registerDisplayListener(listener, uiHandler)
    }

    private fun updateHud() {
        val battIntent = registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
        val tempTenths = battIntent?.getIntExtra(BatteryManager.EXTRA_TEMPERATURE, 0) ?: 0
        val tempC = tempTenths / 10f
        if ((hudTickCount % 4) == 0) {
            evaluateThermalGovernor(tempC)
        }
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

    override fun dispatchKeyEvent(event: KeyEvent): Boolean {
        if (coolIdle || calibVisible) return super.dispatchKeyEvent(event)
        val code = event.keyCode
        if (event.action == KeyEvent.ACTION_DOWN) {
            when (code) {
                KeyEvent.KEYCODE_BUTTON_A, KeyEvent.KEYCODE_DPAD_CENTER, KeyEvent.KEYCODE_ENTER -> {
                    if (event.repeatCount == 0) {
                        netClient.sendInputAction(
                            Protocol.INPUT_ACTION_CLICK,
                            flags = Protocol.INPUT_BTN_TRIGGER or Protocol.INPUT_BTN_A,
                        )
                    }
                    return true
                }
                KeyEvent.KEYCODE_BUTTON_B -> {
                    if (event.repeatCount == 0) {
                        netClient.sendInputAction(Protocol.INPUT_ACTION_RIGHT_CLICK, flags = Protocol.INPUT_BTN_GRIP)
                    }
                    return true
                }
                KeyEvent.KEYCODE_BUTTON_X, KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE -> {
                    if (event.repeatCount == 0) {
                        netClient.sendInputAction(Protocol.INPUT_ACTION_DOUBLE_CLICK)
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
                        netClient.sendInputAction(Protocol.INPUT_ACTION_MENU, arg0 = 1f, flags = Protocol.INPUT_BTN_SYSTEM)
                    }
                    return true
                }
                KeyEvent.KEYCODE_DPAD_UP, KeyEvent.KEYCODE_DPAD_DOWN -> {
                    netClient.sendInputAction(
                        Protocol.INPUT_ACTION_SCROLL,
                        arg0 = if (code == KeyEvent.KEYCODE_DPAD_UP) 1.0f else -1.0f,
                    )
                    return true
                }
                KeyEvent.KEYCODE_DPAD_LEFT, KeyEvent.KEYCODE_DPAD_RIGHT -> {
                    if (event.repeatCount == 0) {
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
        currentDisplay()?.let { imuTracker.displayRotation = it.rotation }
        glView.onResume()
        imuTracker.start()
        decoder?.let {
            it.start()
            netClient.start()
        }
        uiHandler.post(telemetryTicker)
    }

    override fun onPause() {
        if (coolIdle) {
            super.onPause()
            return
        }
        isResumed = false
        uiHandler.removeCallbacks(telemetryTicker)
        netClient.stop()
        imuTracker.stop()
        decoder?.stop()
        glView.onPause()
        super.onPause()
    }

    override fun onDestroy() {
        if (!coolIdle) {
            val dm = getSystemService(DISPLAY_SERVICE) as DisplayManager
            displayListener?.let { dm.unregisterDisplayListener(it) }
        }
        super.onDestroy()
    }
}
