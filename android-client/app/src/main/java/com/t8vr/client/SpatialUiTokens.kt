package com.t8vr.client

import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.RectF
import android.graphics.Typeface
import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioTrack
import kotlin.math.PI
import kotlin.math.exp
import kotlin.math.sin
import kotlin.math.sqrt

/**
 * VisionOS-inspired design tokens, critically damped springs, glass drawing helpers, and UI audio cues.
 */
object SpatialTokens {
    const val CANVAS_W = 1280
    const val CANVAS_H = 720

    // Angular layout at ~2 m virtual viewing distance (~55 deg wide)
    const val PANEL_HALF_W = 0.5206f // tan(27.5 deg)
    const val PANEL_HALF_H = 0.2928f // 16:9 aspect
    const val PANEL_CENTER_Y = 0.03f

    const val WINDOW_RADIUS = 32f
    const val CARD_RADIUS = 22f
    const val PILL_RADIUS = 999f
    const val MIN_TARGET_PT = 72f
    const val GAP_PT = 18f

    const val TYPE_LARGE_TITLE = 44f
    const val TYPE_TITLE = 34f
    const val TYPE_HEADLINE = 26f
    const val TYPE_BODY = 23f
    const val TYPE_CAPTION = 20f

    // Layer hierarchy (translucent vs Solid Glass accessibility)
    const val CHROME_GLASS = 0xDC0C1521.toInt()
    const val CHROME_SOLID = 0xF50A121C.toInt()
    const val PANEL_GLASS = 0xC4162538.toInt()
    const val PANEL_SOLID = 0xF2142233.toInt()
    const val CARD_DARK = 0xD9101B29.toInt()

    const val BTN_IDLE = 0xD423364C.toInt()
    const val BTN_HOVER = 0xE62E587E.toInt()
    const val BTN_PRESS = 0xF53B73A4.toInt()
    const val BTN_SELECTED_BG = 0xF5F4F8FC.toInt()
    const val BTN_SELECTED_FG = 0xFF0C1521.toInt()

    const val RIM_LIGHT = 0x42FFFFFF
    const val RIM_HOVER = 0xFF5CE1FF.toInt()
    const val RIM_ACTIVE = 0xFF9DF0FF.toInt()

    const val TEXT_PRIMARY = 0xFFFFFFFF.toInt()
    const val TEXT_SECONDARY = 0xB8FFFFFF.toInt()
    const val TEXT_TERTIARY = 0x7AFFFFFF.toInt()

    const val ACCENT_CYAN = 0xFF2599C4.toInt()
    const val STATUS_GREEN = 0xFF1F8F5F.toInt()
    const val STATUS_AMBER = 0xFFC27A18.toInt()
    const val STATUS_RED = 0xFFB83238.toInt()

    val typeBold: Typeface = Typeface.create("sans-serif-medium", Typeface.BOLD)
    val typeMedium: Typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)

    fun blendArgb(fromColor: Int, toColor: Int, tRaw: Float): Int {
        val t = tRaw.coerceIn(0f, 1f)
        val a = (Color.alpha(fromColor) + (Color.alpha(toColor) - Color.alpha(fromColor)) * t).toInt()
        val r = (Color.red(fromColor) + (Color.red(toColor) - Color.red(fromColor)) * t).toInt()
        val g = (Color.green(fromColor) + (Color.green(toColor) - Color.green(fromColor)) * t).toInt()
        val b = (Color.blue(fromColor) + (Color.blue(toColor) - Color.blue(fromColor)) * t).toInt()
        return Color.argb(a, r, g, b)
    }

    fun drawGlassSurface(
        canvas: Canvas,
        rect: RectF,
        radius: Float,
        fillColor: Int,
        rimColor: Int,
        rimWidth: Float,
        fillPaint: Paint,
        strokePaint: Paint,
        shadowPaint: Paint? = null,
    ) {
        if (shadowPaint != null) {
            val sRect = RectF(rect.left + 3f, rect.top + 8f, rect.right + 3f, rect.bottom + 14f)
            shadowPaint.color = 0x52000000
            canvas.drawRoundRect(sRect, radius, radius, shadowPaint)
        }
        fillPaint.color = fillColor
        canvas.drawRoundRect(rect, radius, radius, fillPaint)
        if (rimWidth > 0f) {
            strokePaint.color = rimColor
            strokePaint.strokeWidth = rimWidth
            canvas.drawRoundRect(rect, radius, radius, strokePaint)
        }
    }

    fun drawCenteredText(canvas: Canvas, text: String, cx: Float, cy: Float, paint: Paint) {
        val ty = cy - (paint.descent() + paint.ascent()) * 0.5f
        canvas.drawText(text, cx, ty, paint)
    }
}

/**
 * Interruptible Apple-style physics spring preserving position & velocity on retarget.
 */
class UiSpring(
    initial: Float = 0f,
    var dampingRatio: Float = 1.0f,
    var responseSec: Float = 0.30f,
) {
    var value: Float = initial
        private set
    var velocity: Float = 0f
        private set
    var target: Float = initial
        private set

    fun setTarget(newTarget: Float, immediate: Boolean = false) {
        target = newTarget
        if (immediate) {
            value = newTarget
            velocity = 0f
        }
    }

    fun snap(v: Float) {
        value = v
        target = v
        velocity = 0f
    }

    fun isSettled(eps: Float = 0.002f): Boolean =
        kotlin.math.abs(target - value) < eps && kotlin.math.abs(velocity) < eps * 4f

    fun step(dtRaw: Float, reduceMotion: Boolean = false): Float {
        if (reduceMotion) {
            // Short 180 ms ease cross-fade without spatial scale overshoot
            val dt = dtRaw.coerceIn(0f, 0.05f)
            val alpha = 1f - exp(-dt / 0.06f)
            value += (target - value) * alpha
            velocity = 0f
            if (kotlin.math.abs(target - value) < 0.003f) value = target
            return value
        }

        val dtTotal = dtRaw.coerceIn(0f, 0.05f)
        if (dtTotal <= 0f) return value
        val r = responseSec.coerceAtLeast(0.08f)
        val omega = (2f * PI.toFloat()) / r
        val stiffness = omega * omega
        val damping = 2f * dampingRatio.coerceIn(0.4f, 1.5f) * omega

        val subSteps = 2
        val dt = dtTotal / subSteps
        for (i in 0 until subSteps) {
            val force = -stiffness * (value - target) - damping * velocity
            velocity += force * dt
            value += velocity * dt
        }
        if (isSettled()) {
            value = target
            velocity = 0f
        }
        return value
    }
}

/**
 * Quiet, zero-asset procedural UI tones matching state transitions (press, open, close, connect, alert).
 */
class UiSoundEngine {
    enum class Cue { CLICK, OPEN, CLOSE, CONNECT, ALERT }

    @Volatile var enabled: Boolean = true

    private val sampleRate = 24000
    private val pcmCache = HashMap<Cue, ShortArray>()

    init {
        pcmCache[Cue.CLICK] = synthTone(freqStart = 1150f, freqEnd = 820f, ms = 22, amp = 0.08f)
        pcmCache[Cue.OPEN] = synthTone(freqStart = 420f, freqEnd = 680f, ms = 55, amp = 0.07f)
        pcmCache[Cue.CLOSE] = synthTone(freqStart = 580f, freqEnd = 340f, ms = 50, amp = 0.06f)
        pcmCache[Cue.CONNECT] = synthChime(523.25f, 659.25f, msEach = 55, amp = 0.07f)
        pcmCache[Cue.ALERT] = synthTone(freqStart = 290f, freqEnd = 220f, ms = 85, amp = 0.08f)
    }

    fun play(cue: Cue) {
        if (!enabled) return
        val samples = pcmCache[cue] ?: return
        Thread({
            var track: AudioTrack? = null
            try {
                val byteLen = samples.size * 2
                track = AudioTrack.Builder()
                    .setAudioAttributes(
                        AudioAttributes.Builder()
                            .setUsage(AudioAttributes.USAGE_ASSISTANCE_SONIFICATION)
                            .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                            .build(),
                    )
                    .setAudioFormat(
                        AudioFormat.Builder()
                            .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                            .setSampleRate(sampleRate)
                            .setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
                            .build(),
                    )
                    .setTransferMode(AudioTrack.MODE_STATIC)
                    .setBufferSizeInBytes(byteLen)
                    .build()
                track.write(samples, 0, samples.size)
                track.play()
                Thread.sleep((samples.size * 1000L / sampleRate) + 25L)
            } catch (_: Exception) {
            } finally {
                try {
                    track?.stop()
                    track?.release()
                } catch (_: Exception) {
                }
            }
        }, "UiCueThread").start()
    }

    private fun synthTone(freqStart: Float, freqEnd: Float, ms: Int, amp: Float): ShortArray {
        val count = (sampleRate * ms) / 1000
        val out = ShortArray(count)
        var phase = 0f
        for (i in 0 until count) {
            val t = i.toFloat() / count.coerceAtLeast(1)
            val env = sin(PI.toFloat() * t) * (1f - t * 0.35f)
            val freq = freqStart + (freqEnd - freqStart) * t
            phase += (2f * PI.toFloat() * freq) / sampleRate
            out[i] = (sin(phase) * env * amp * Short.MAX_VALUE).toInt().toShort()
        }
        return out
    }

    private fun synthChime(f1: Float, f2: Float, msEach: Int, amp: Float): ShortArray {
        val a = synthTone(f1, f1 * 1.01f, msEach, amp)
        val b = synthTone(f2, f2 * 1.02f, msEach + 20, amp)
        return a + b
    }
}
