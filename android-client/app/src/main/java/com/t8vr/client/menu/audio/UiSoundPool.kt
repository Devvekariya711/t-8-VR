package com.t8vr.client.menu.audio

import android.content.Context
import android.media.AudioAttributes
import android.media.SoundPool
import android.os.Build
import android.os.VibrationEffect
import android.os.Vibrator
import android.os.VibratorManager
import com.t8vr.client.R

/**
 * Low-latency SoundPool UI sound cues (.ogg in res/raw) plus optional VibrationEffect.EFFECT_TICK haptics.
 */
class UiSoundPool(context: Context) {
    enum class Cue { CLICK, OPEN, CLOSE, WARN }

    @Volatile var soundsEnabled: Boolean = true
    @Volatile var hapticsEnabled: Boolean = true

    private val soundPool: SoundPool
    private val soundIds = HashMap<Cue, Int>()
    private val vibrator: Vibrator?

    init {
        val attrs = AudioAttributes.Builder()
            .setUsage(AudioAttributes.USAGE_ASSISTANCE_SONIFICATION)
            .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
            .build()
        soundPool = SoundPool.Builder()
            .setMaxStreams(4)
            .setAudioAttributes(attrs)
            .build()

        soundIds[Cue.CLICK] = soundPool.load(context, R.raw.ui_click, 1)
        soundIds[Cue.OPEN] = soundPool.load(context, R.raw.ui_open, 1)
        soundIds[Cue.CLOSE] = soundPool.load(context, R.raw.ui_close, 1)
        soundIds[Cue.WARN] = soundPool.load(context, R.raw.ui_warn, 1)

        vibrator = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            (context.getSystemService(Context.VIBRATOR_MANAGER_SERVICE) as? VibratorManager)?.defaultVibrator
        } else {
            @Suppress("DEPRECATION")
            context.getSystemService(Context.VIBRATOR_SERVICE) as? Vibrator
        }
    }

    fun play(cue: Cue, hapticOnClick: Boolean = (cue == Cue.CLICK)) {
        if (soundsEnabled) {
            val sid = soundIds[cue] ?: 0
            if (sid != 0) {
                soundPool.play(sid, 0.45f, 0.45f, 1, 0, 1.0f)
            }
        }
        if (hapticsEnabled && hapticOnClick) {
            try {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                    vibrator?.vibrate(VibrationEffect.createPredefined(VibrationEffect.EFFECT_TICK))
                }
            } catch (_: Exception) {
            }
        }
    }

    fun release() {
        soundPool.release()
    }
}
