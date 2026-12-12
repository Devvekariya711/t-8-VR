package com.t8vr.client.menu.tokens

import android.content.Context
import org.json.JSONObject

data class DegTokens(
    val hitMin: Float = 4.4f,
    val gap: Float = 1.6f,
    val textBody: Float = 2.15f,
    val textSmall: Float = 1.75f,
    val textTitle: Float = 2.95f,
    val textLarge: Float = 3.85f,
    val iconStroke: Float = 0.45f,
    val panelW: Float = 68.0f,
    val panelH: Float = 42.0f,
    val panelRadius: Float = 3.2f,
    val panelPitch: Float = -4.0f,
    val panelPadding: Float = 2.6f,
    val iconControl: Float = 3.1f,
    val iconTile: Float = 3.8f,
    val dwellRadius: Float = 1.85f,
    val dwellStroke: Float = 0.5f,
    val cursorIdle: Float = 0.65f,
    val cursorHover: Float = 1.15f,
)

data class ColorTokens(
    val glassBase: FloatArray = floatArrayOf(0.09f, 0.11f, 0.14f, 0.72f),
    val glassToast: FloatArray = floatArrayOf(0.09f, 0.11f, 0.14f, 0.72f),
    val glassRim: FloatArray = floatArrayOf(1.0f, 1.0f, 1.0f, 0.30f),
    val controlTint: FloatArray = floatArrayOf(0.22f, 0.24f, 0.29f, 0.76f),
    val text1: Float = 1.0f,
    val text2: Float = 0.70f,
    val text3: Float = 0.45f,
    val accent: FloatArray = floatArrayOf(0.36f, 0.88f, 1.0f, 1.0f),
    val ok: FloatArray = floatArrayOf(0.18f, 0.80f, 0.50f, 1.0f),
    val warn: FloatArray = floatArrayOf(0.95f, 0.65f, 0.16f, 1.0f),
    val err: FloatArray = floatArrayOf(0.92f, 0.28f, 0.30f, 1.0f),
)

data class SpringSpec(val response: Float, val zeta: Float)

data class MotionTokens(
    val hover: SpringSpec = SpringSpec(0.15f, 1.0f),
    val press: SpringSpec = SpringSpec(0.12f, 0.9f),
    val selected: SpringSpec = SpringSpec(0.18f, 1.0f),
    val toggle: SpringSpec = SpringSpec(0.25f, 0.8f),
    val slider: SpringSpec = SpringSpec(0.10f, 1.0f),
    val open: SpringSpec = SpringSpec(0.30f, 0.85f),
    val close: SpringSpec = SpringSpec(0.22f, 1.0f),
    val toast: SpringSpec = SpringSpec(0.28f, 0.9f),
    val dialog: SpringSpec = SpringSpec(0.30f, 0.9f),
    val scroll: SpringSpec = SpringSpec(0.35f, 1.0f),
    val magnet: SpringSpec = SpringSpec(0.12f, 1.0f),
)

data class UiTokens(
    val deg: DegTokens = DegTokens(),
    val color: ColorTokens = ColorTokens(),
    val motion: MotionTokens = MotionTokens(),
    val pxPerDeg: Float = 9.0f,
) {
    fun degToPx(degrees: Float): Float = degrees * pxPerDeg

    fun withPxPerDeg(newPxPerDeg: Float): UiTokens =
        copy(pxPerDeg = newPxPerDeg.coerceIn(6f, 18f))

    companion object {
        fun defaults(): UiTokens = UiTokens()

        fun fromJson(rawJson: String): UiTokens {
            val root = JSONObject(rawJson)
            val d = root.optJSONObject("deg")
            val c = root.optJSONObject("color")
            val m = root.optJSONObject("motion")
            val deg = if (d == null) DegTokens() else DegTokens(
                hitMin = d.optDouble("hitMin", 3.5).toFloat(),
                gap = d.optDouble("gap", 1.2).toFloat(),
                textBody = d.optDouble("textBody", 1.6).toFloat(),
                textSmall = d.optDouble("textSmall", 1.3).toFloat(),
                textTitle = d.optDouble("textTitle", 2.2).toFloat(),
                textLarge = d.optDouble("textLarge", 3.0).toFloat(),
                iconStroke = d.optDouble("iconStroke", 0.4).toFloat(),
                panelW = d.optDouble("panelW", 50.0).toFloat(),
                panelH = d.optDouble("panelH", 30.0).toFloat(),
                panelRadius = d.optDouble("panelRadius", 2.5).toFloat(),
                panelPitch = d.optDouble("panelPitch", -7.0).toFloat(),
                panelPadding = d.optDouble("panelPadding", 2.0).toFloat(),
                iconControl = d.optDouble("iconControl", 2.4).toFloat(),
                iconTile = d.optDouble("iconTile", 3.0).toFloat(),
                dwellRadius = d.optDouble("dwellRadius", 1.4).toFloat(),
                dwellStroke = d.optDouble("dwellStroke", 0.4).toFloat(),
                cursorIdle = d.optDouble("cursorIdle", 0.5).toFloat(),
                cursorHover = d.optDouble("cursorHover", 0.9).toFloat(),
            )
            fun rgba(name: String, def: FloatArray): FloatArray {
                val arr = c?.optJSONArray(name) ?: return def
                if (arr.length() < 4) return def
                return floatArrayOf(
                    arr.optDouble(0, def[0].toDouble()).toFloat(),
                    arr.optDouble(1, def[1].toDouble()).toFloat(),
                    arr.optDouble(2, def[2].toDouble()).toFloat(),
                    arr.optDouble(3, def[3].toDouble()).toFloat(),
                )
            }
            val color = if (c == null) ColorTokens() else ColorTokens(
                glassBase = rgba("glassBase", ColorTokens().glassBase),
                glassToast = rgba("glassToast", ColorTokens().glassToast),
                glassRim = rgba("glassRim", ColorTokens().glassRim),
                controlTint = rgba("controlTint", ColorTokens().controlTint),
                text1 = c.optDouble("text1", 1.0).toFloat(),
                text2 = c.optDouble("text2", 0.70).toFloat(),
                text3 = c.optDouble("text3", 0.45).toFloat(),
                accent = rgba("accent", ColorTokens().accent),
                ok = rgba("ok", ColorTokens().ok),
                warn = rgba("warn", ColorTokens().warn),
                err = rgba("err", ColorTokens().err),
            )
            fun spec(name: String, def: SpringSpec): SpringSpec {
                val arr = m?.optJSONArray(name) ?: return def
                if (arr.length() < 2) return def
                return SpringSpec(
                    response = arr.optDouble(0, def.response.toDouble()).toFloat(),
                    zeta = arr.optDouble(1, def.zeta.toDouble()).toFloat(),
                )
            }
            val motion = if (m == null) MotionTokens() else MotionTokens(
                hover = spec("hover", MotionTokens().hover),
                press = spec("press", MotionTokens().press),
                selected = spec("selected", MotionTokens().selected),
                toggle = spec("toggle", MotionTokens().toggle),
                slider = spec("slider", MotionTokens().slider),
                open = spec("open", MotionTokens().open),
                close = spec("close", MotionTokens().close),
                toast = spec("toast", MotionTokens().toast),
                dialog = spec("dialog", MotionTokens().dialog),
                scroll = spec("scroll", MotionTokens().scroll),
                magnet = spec("magnet", MotionTokens().magnet),
            )
            return UiTokens(
                deg = deg,
                color = color,
                motion = motion,
                pxPerDeg = root.optDouble("pxPerDeg", 11.0).toFloat(),
            )
        }

        fun load(context: Context): UiTokens {
            return try {
                val json = context.assets.open("ui/tokens.json").bufferedReader().use { it.readText() }
                fromJson(json)
            } catch (_: Exception) {
                defaults()
            }
        }
    }
}
