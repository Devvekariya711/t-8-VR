package com.t8vr.client

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.os.Handler
import android.text.InputType
import android.util.TypedValue
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.ScrollView
import android.widget.TextView
import java.util.Locale

/**
 * Apple-styled out-of-headset flat mobile lobby for setup, Wi-Fi PIN, optics,
 * accessibility toggles, and clean 3-second JioDive insertion countdown.
 */
class PhoneSetupSheet(
    private val context: Context,
    private val uiHandler: Handler,
    private val callbacks: Callbacks,
) {
    interface Callbacks {
        fun onSelectLink(wifi: Boolean)
        fun onScanWifi()
        fun onApplyWifi(ip: String, pin: String)
        fun onToggleRefresh()
        fun onCycleCas()
        fun onCycleDim()
        fun onToggleRecline()
        fun onToggleSolidGlass()
        fun onToggleReduceMotion()
        fun onEnterVrImmediate()
    }

    val rootView: FrameLayout
    private lateinit var statusPill: TextView
    private lateinit var btnUsb: Button
    private lateinit var btnWifi: Button
    private lateinit var wifiBox: LinearLayout
    private lateinit var ipInput: EditText
    private lateinit var pinInput: EditText
    private lateinit var btnHz: Button
    private lateinit var btnCas: Button
    private lateinit var btnDim: Button
    private lateinit var btnRecline: Button
    private lateinit var btnSolid: Button
    private lateinit var btnMotion: Button
    private lateinit var btnEnterVr: Button
    private lateinit var btnEnterNow: Button
    private lateinit var countdownBar: ProgressBar
    private lateinit var countdownLabel: TextView

    private var countdownActive = false
    private var countdownSec = 3
    private val countdownTick = object : Runnable {
        override fun run() {
            if (!countdownActive) return
            if (countdownSec <= 0) {
                countdownActive = false
                callbacks.onEnterVrImmediate()
                return
            }
            countdownLabel.text = "Slide phone into JioDive — entering VR in ${countdownSec}s..."
            countdownBar.progress = ((3 - countdownSec) * 33).coerceIn(10, 100)
            countdownSec -= 1
            uiHandler.postDelayed(this, 1000L)
        }
    }

    init {
        rootView = buildUi()
    }

    private fun dp(v: Int): Int =
        TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v.toFloat(), context.resources.displayMetrics).toInt()

    private fun roundBg(fill: Int, stroke: Int, radiusDp: Int): GradientDrawable =
        GradientDrawable().apply {
            setColor(fill)
            cornerRadius = dp(radiusDp).toFloat()
            setStroke(dp(1), stroke)
        }

    @SuppressLint("ClickableViewAccessibility")
    private fun attachSpringPress(view: View) {
        view.setOnTouchListener { v, ev ->
            when (ev.actionMasked) {
                MotionEvent.ACTION_DOWN ->
                    v.animate().scaleX(0.97f).scaleY(0.97f).setDuration(85L).start()
                MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL ->
                    v.animate().scaleX(1.0f).scaleY(1.0f).setDuration(140L).start()
            }
            false
        }
    }

    private fun makePillButton(text: String, bgColor: Int = 0xFF1D2D40.toInt(), onClick: () -> Unit): Button {
        return Button(context).apply {
            this.text = text
            isAllCaps = false
            setTextColor(Color.WHITE)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 14f)
            typeface = SpatialTokens.typeBold
            background = roundBg(bgColor, 0x42FFFFFF, 16)
            setPadding(dp(14), dp(7), dp(14), dp(7))
            minHeight = dp(40)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f)
            attachSpringPress(this)
            setOnClickListener { onClick() }
        }
    }

    private fun buildUi(): FrameLayout {
        val overlay = FrameLayout(context).apply {
            setBackgroundColor(0xFF0A111A.toInt())
            setPadding(dp(16), dp(8), dp(16), dp(8))
        }

        val card = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            background = roundBg(0xFF131F2E.toInt(), 0x40FFFFFF, 22)
            setPadding(dp(18), dp(12), dp(18), dp(12))
        }

        val scroll = ScrollView(context).apply {
            isVerticalScrollBarEnabled = false
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f).apply {
                topMargin = dp(4)
            }
        }
        val scrollBody = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
        }

        // Header (pinned above scrollable setup controls)
        val hdr = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        val titleCol = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        }
        titleCol.addView(
            TextView(context).apply {
                text = "t-8-VR Setup"
                setTextColor(Color.WHITE)
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 20f)
                typeface = SpatialTokens.typeBold
            },
        )
        titleCol.addView(
            TextView(context).apply {
                text = "Galaxy A35 + JioDive · Prepare before inserting"
                setTextColor(0xB3FFFFFF.toInt())
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 11.5f)
            },
        )
        statusPill = TextView(context).apply {
            text = "USB Ready"
            setTextColor(Color.WHITE)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
            typeface = SpatialTokens.typeBold
            background = roundBg(0xFF1F6F50.toInt(), 0x40FFFFFF, 99)
            setPadding(dp(12), dp(6), dp(12), dp(6))
        }
        hdr.addView(titleCol)
        hdr.addView(statusPill)
        card.addView(hdr)

        // Connection Mode Row
        scrollBody.addView(sectionTitle("Connection"))
        val linkRow = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
        }
        btnUsb = makePillButton("USB Cable (Fastest)") { callbacks.onSelectLink(false) }.apply {
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply { rightMargin = dp(8) }
        }
        btnWifi = makePillButton("5 GHz Wi-Fi") { callbacks.onSelectLink(true) }.apply {
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        }
        linkRow.addView(btnUsb)
        linkRow.addView(btnWifi)
        scrollBody.addView(linkRow)

        // Inline Wi-Fi IP + Pair Code Box
        wifiBox = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            background = roundBg(0xFF0C1520.toInt(), 0x2FFFFFFF, 18)
            setPadding(dp(14), dp(12), dp(14), dp(12))
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
                topMargin = dp(10)
            }
        }
        val fieldsRow = LinearLayout(context).apply { orientation = LinearLayout.HORIZONTAL }
        ipInput = EditText(context).apply {
            hint = "PC IP (e.g. 192.168.137.1)"
            setHintTextColor(0x70FFFFFF)
            setTextColor(Color.WHITE)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 14f)
            setSingleLine(true)
            background = roundBg(0xFF162436.toInt(), 0x33FFFFFF, 12)
            setPadding(dp(12), dp(8), dp(12), dp(8))
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1.2f).apply { rightMargin = dp(8) }
        }
        pinInput = EditText(context).apply {
            hint = "Pair PIN"
            setHintTextColor(0x70FFFFFF)
            setTextColor(Color.WHITE)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 14f)
            setSingleLine(true)
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_CAP_CHARACTERS
            background = roundBg(0xFF162436.toInt(), 0x33FFFFFF, 12)
            setPadding(dp(12), dp(8), dp(12), dp(8))
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        }
        fieldsRow.addView(ipInput)
        fieldsRow.addView(pinInput)
        wifiBox.addView(fieldsRow)

        val wifiBtns = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
                topMargin = dp(10)
            }
        }
        wifiBtns.addView(
            makePillButton("Auto-Scan 5 GHz", 0xFF1B4F72.toInt()) { callbacks.onScanWifi() }.apply {
                layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply { rightMargin = dp(8) }
            },
        )
        wifiBtns.addView(
            makePillButton("Apply IP & PIN", 0xFF1F6F50.toInt()) {
                callbacks.onApplyWifi(ipInput.text.toString().trim(), pinInput.text.toString().trim())
            }.apply {
                layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
            },
        )
        wifiBox.addView(wifiBtns)
        scrollBody.addView(wifiBox)

        // Display & Accessibility Grid
        scrollBody.addView(sectionTitle("Display & Comfort"))
        val row1 = LinearLayout(context).apply { orientation = LinearLayout.HORIZONTAL }
        btnHz = makePillButton("60Hz Cool") { callbacks.onToggleRefresh() }.apply {
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply { rightMargin = dp(8) }
        }
        btnCas = makePillButton("CAS: MED") { callbacks.onCycleCas() }.apply {
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply { rightMargin = dp(8) }
        }
        btnDim = makePillButton("Bright: 35%") { callbacks.onCycleDim() }.apply {
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        }
        row1.addView(btnHz)
        row1.addView(btnCas)
        row1.addView(btnDim)
        scrollBody.addView(row1)

        val row2 = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
                topMargin = dp(6)
            }
        }
        btnRecline = makePillButton("Recline: OFF") { callbacks.onToggleRecline() }.apply {
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply { rightMargin = dp(8) }
        }
        btnSolid = makePillButton("Solid Glass: OFF") { callbacks.onToggleSolidGlass() }.apply {
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply { rightMargin = dp(8) }
        }
        btnMotion = makePillButton("Reduce Motion: OFF") { callbacks.onToggleReduceMotion() }.apply {
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        }
        row2.addView(btnRecline)
        row2.addView(btnSolid)
        row2.addView(btnMotion)
        scrollBody.addView(row2)
        scroll.addView(scrollBody)
        card.addView(scroll)

        // Pinned Enter VR Countdown & Actions (always visible even when 5 GHz Wi-Fi expands)
        countdownLabel = TextView(context).apply {
            text = ""
            setTextColor(0xFF7BE8FF.toInt())
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f)
            typeface = SpatialTokens.typeBold
            gravity = Gravity.CENTER
            visibility = View.GONE
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
                topMargin = dp(8)
            }
        }
        countdownBar = ProgressBar(context, null, android.R.attr.progressBarStyleHorizontal).apply {
            max = 100
            visibility = View.GONE
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(8)).apply {
                topMargin = dp(6)
            }
        }
        card.addView(countdownLabel)
        card.addView(countdownBar)

        val ctaRow = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
                topMargin = dp(10)
            }
        }
        btnEnterVr = makePillButton("Insert Phone (3s) -> Enter VR", 0xFF1572A1.toInt()) {
            toggleCountdown()
        }.apply {
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1.3f).apply { rightMargin = dp(8) }
        }
        btnEnterNow = makePillButton("Enter VR Now", 0xFF23865F.toInt()) {
            cancelCountdown()
            callbacks.onEnterVrImmediate()
        }.apply {
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        }
        ctaRow.addView(btnEnterVr)
        ctaRow.addView(btnEnterNow)
        card.addView(ctaRow)

        overlay.addView(
            card,
            FrameLayout.LayoutParams(dp(580), ViewGroup.LayoutParams.MATCH_PARENT, Gravity.CENTER_HORIZONTAL),
        )
        return overlay
    }

    private fun sectionTitle(title: String): TextView = TextView(context).apply {
        text = title
        setTextColor(0x88FFFFFF.toInt())
        setTextSize(TypedValue.COMPLEX_UNIT_SP, 11.5f)
        typeface = SpatialTokens.typeBold
        layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
            topMargin = dp(8)
            bottomMargin = dp(4)
        }
    }

    private fun toggleCountdown() {
        if (countdownActive) {
            cancelCountdown()
            return
        }
        countdownActive = true
        countdownSec = 3
        countdownLabel.visibility = View.VISIBLE
        countdownBar.visibility = View.VISIBLE
        btnEnterVr.text = "Cancel Countdown"
        uiHandler.removeCallbacks(countdownTick)
        uiHandler.post(countdownTick)
    }

    fun cancelCountdown() {
        countdownActive = false
        uiHandler.removeCallbacks(countdownTick)
        if (::countdownLabel.isInitialized) countdownLabel.visibility = View.GONE
        if (::countdownBar.isInitialized) countdownBar.visibility = View.GONE
        if (::btnEnterVr.isInitialized) btnEnterVr.text = "Insert Phone (3s) -> Enter VR"
    }

    fun syncState(
        wifiMode: Boolean,
        wifiHost: String,
        wifiPin: String,
        use60Hz: Boolean,
        casStrength: Float,
        dimIdx: Int,
        recline: Boolean,
        solidGlass: Boolean,
        reduceMotion: Boolean,
        linkOk: Boolean,
        tempC: Float,
    ) {
        statusPill.text = String.format(Locale.US, "%s · %.1f°C", if (linkOk) "PC Connected" else if (wifiMode) "Wi-Fi Waiting" else "USB Ready", tempC)
        statusPill.background = roundBg(if (linkOk) 0xFF1F7A54.toInt() else 0xFF7D5417.toInt(), 0x40FFFFFF, 99)

        btnUsb.background = roundBg(if (!wifiMode) 0xFF1572A1.toInt() else 0xFF1D2D40.toInt(), 0x42FFFFFF, 16)
        btnWifi.background = roundBg(if (wifiMode) 0xFF1572A1.toInt() else 0xFF1D2D40.toInt(), 0x42FFFFFF, 16)
        wifiBox.visibility = if (wifiMode) View.VISIBLE else View.GONE
        if (wifiHost.isNotEmpty() && !ipInput.isFocused) ipInput.setText(wifiHost)
        if (wifiPin.isNotEmpty() && !pinInput.isFocused) pinInput.setText(wifiPin)

        btnHz.text = if (use60Hz) "60Hz Cool" else "120Hz Warm"
        btnCas.text = when {
            casStrength >= 0.75f -> "CAS: HIGH"
            casStrength >= 0.25f -> "CAS: MED"
            else -> "CAS: OFF"
        }
        btnDim.text = when (dimIdx) {
            1 -> "Bright: 15%"
            2 -> "Bright: 70%"
            else -> "Bright: 35%"
        }
        btnRecline.text = if (recline) "Recline: ON" else "Recline: OFF"
        btnSolid.text = if (solidGlass) "Solid Glass: ON" else "Solid Glass: OFF"
        btnMotion.text = if (reduceMotion) "Reduce Motion: ON" else "Reduce Motion: OFF"
    }
}
