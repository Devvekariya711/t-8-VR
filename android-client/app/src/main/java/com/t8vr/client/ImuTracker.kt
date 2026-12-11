package com.t8vr.client

import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.os.Handler
import android.os.HandlerThread
import android.view.Surface
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.acos
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.sin
import kotlin.math.sqrt

/**
 * 500 Hz ICM42632M gyroscope + accelerometer AHRS with One-Euro anti-shake filtering.
 * Uses factory-calibrated TYPE_GYROSCOPE (500 Hz on A35) instead of 100 Hz Game Rotation Vector.
 */
class ImuTracker(
    private val sensorManager: SensorManager,
    private val onPoseSample: (seqId: Int, tsNs: Long, qw: Float, qx: Float, qy: Float, qz: Float) -> Unit,
) : SensorEventListener {

    private var sensorThread: HandlerThread? = null
    private var gyroSensor: Sensor? = null
    private var accelSensor: Sensor? = null

    @Volatile var displayRotation: Int = Surface.ROTATION_90
    @Volatile var measuredHz: Float = 0f
    @Volatile var smoothEnabled: Boolean = true

    // Internal world->head state quaternion (raw world frame)
    private var qw = 1f
    private var qx = 0f
    private var qy = 0f
    private var qz = 0f

    @Volatile var reclineEnabled: Boolean = false

    // Yaw (plus optional Recline pitch) recenter offset quaternion (applied as offsetQ * q)
    private var yw = 1f
    private var yx = 0f
    private var yy = 0f
    private var yz = 0f

    // Filtered output pose + smoothed angular velocity for short-horizon ATW scanout prediction
    @Volatile private var outW = 1f
    @Volatile private var outX = 0f
    @Volatile private var outY = 0f
    @Volatile private var outZ = 0f
    @Volatile private var filtWx = 0f
    @Volatile private var filtWy = 0f
    @Volatile private var filtWz = 0f
    @Volatile private var outTsNs = 0L
    private var filtInitialized = false

    private var biasX = 0f
    private var biasY = 0f
    private var biasZ = 0f
    private var accelInitialized = false
    private var lastGyroTsNs = 0L
    private var seqId = 0

    private var lastAccX = 0f
    private var lastAccY = 9.81f
    private var lastAccZ = 0f

    private var hzWindowStartNs = 0L
    private var hzSamples = 0

    private val lock = Any()

    fun start() {
        stop()
        val thread = HandlerThread("Imu500HzThread", Thread.MAX_PRIORITY).apply { start() }
        sensorThread = thread
        val handler = Handler(thread.looper)

        // Prefer factory-calibrated 500 Hz TYPE_GYROSCOPE to eliminate uncalibrated drift/jitter
        gyroSensor = sensorManager.getDefaultSensor(Sensor.TYPE_GYROSCOPE)
            ?: sensorManager.getDefaultSensor(Sensor.TYPE_GYROSCOPE_UNCALIBRATED)
        accelSensor = sensorManager.getDefaultSensor(Sensor.TYPE_ACCELEROMETER)

        gyroSensor?.let {
            sensorManager.registerListener(this, it, SensorManager.SENSOR_DELAY_FASTEST, handler)
        }
        accelSensor?.let {
            sensorManager.registerListener(this, it, SensorManager.SENSOR_DELAY_FASTEST, handler)
        }
    }

    fun stop() {
        sensorManager.unregisterListener(this)
        sensorThread?.quitSafely()
        sensorThread = null
        lastGyroTsNs = 0L
        filtInitialized = false
    }

    fun getLatestPose(out: FloatArray) {
        out[0] = outW
        out[1] = outX
        out[2] = outY
        out[3] = outZ
    }

    /** Predict pose forward by `extraPredictSec` (+ age since last IMU sample), clamped safely. */
    fun getPredictedPose(extraPredictSec: Float, out: FloatArray) {
        val w = outW; val x = outX; val y = outY; val z = outZ
        val ageSec = if (outTsNs > 0L) ((System.nanoTime() - outTsNs) * 1e-9f).coerceIn(0f, 0.015f) else 0f
        val predSec = (ageSec + extraPredictSec).coerceIn(0f, 0.015f)
        val wx = filtWx; val wy = filtWy; val wz = filtWz
        val wMag = sqrt(wx * wx + wy * wy + wz * wz)
        if (predSec <= 0f || wMag < 0.02f) {
            out[0] = w; out[1] = x; out[2] = y; out[3] = z
            return
        }
        val angle = (wMag * predSec).coerceAtMost(0.06f)
        val half = 0.5f * angle
        val scale = sin(half) / wMag
        val dw = cos(half)
        val dx = wx * scale
        val dy = wy * scale
        val dz = wz * scale
        // out = q * dq
        val pw = w * dw - x * dx - y * dy - z * dz
        val px = w * dx + x * dw + y * dz - z * dy
        val py = w * dy - x * dz + y * dw + z * dx
        val pz = w * dz + x * dy - y * dx + z * dw
        val n = sqrt(pw * pw + px * px + py * py + pz * pz)
        if (n > 1e-6f) {
            val inv = 1f / n
            out[0] = pw * inv; out[1] = px * inv; out[2] = py * inv; out[3] = pz * inv
        } else {
            out[0] = w; out[1] = x; out[2] = y; out[3] = z
        }
    }

    fun recenterYaw() = recenterView(includePitch = reclineEnabled)

    fun recenterView(includePitch: Boolean = false) {
        synchronized(lock) {
            val offset = computeRecenterOffset(qw, qx, qy, qz, includePitch)
            yw = offset[0]
            yx = offset[1]
            yy = offset[2]
            yz = offset[3]
            filtInitialized = false
            publishOutputLocked(0.002f)
        }
    }

    private fun remapToHead(rx: Float, ry: Float, rz: Float): Triple<Float, Float, Float> {
        return when (displayRotation) {
            Surface.ROTATION_270 -> Triple(ry, -rx, rz)
            Surface.ROTATION_0 -> Triple(rx, ry, rz)
            Surface.ROTATION_180 -> Triple(-rx, -ry, rz)
            else -> Triple(-ry, rx, rz) // Surface.ROTATION_90
        }
    }

    override fun onAccuracyChanged(sensor: Sensor?, accuracy: Int) = Unit

    override fun onSensorChanged(event: SensorEvent) {
        when (event.sensor.type) {
            Sensor.TYPE_ACCELEROMETER -> handleAccel(event)
            Sensor.TYPE_GYROSCOPE, Sensor.TYPE_GYROSCOPE_UNCALIBRATED -> handleGyro(event)
        }
    }

    private fun handleAccel(event: SensorEvent) {
        val (ax, ay, az) = remapToHead(event.values[0], event.values[1], event.values[2])
        val norm = sqrt(ax * ax + ay * ay + az * az)
        if (norm < 7.8f || norm > 11.8f) return
        val nx = ax / norm
        val ny = ay / norm
        val nz = az / norm

        synchronized(lock) {
            lastAccX = ax
            lastAccY = ay
            lastAccZ = az

            if (!accelInitialized) {
                val dot = ny.coerceIn(-1f, 1f)
                if (dot < -0.9995f) {
                    qw = 0f; qx = 0f; qy = 0f; qz = 1f
                } else {
                    val cx = nz
                    val cz = -nx
                    val s = sqrt((1f + dot) * 2f)
                    val invS = 1f / s
                    qw = s * 0.5f
                    qx = cx * invS
                    qy = 0f
                    qz = cz * invS
                    normalizeInternalLocked()
                }
                accelInitialized = true
                filtInitialized = false
                publishOutputLocked(0.002f)
                return
            }

            // World up vector predicted by q: u = R(q) * (nx, ny, nz)
            val ux = (1f - 2f * (qy * qy + qz * qz)) * nx + 2f * (qx * qy - qw * qz) * ny + 2f * (qx * qz + qw * qy) * nz
            val uz = (2f * (qx * qz - qw * qy)) * nx + 2f * (qy * qz + qw * qx) * ny + (1f - 2f * (qx * qx + qy * qy)) * nz

            // Gentle gravity horizon pull (tau ~ 1.3s @ 500 Hz) avoids injecting accel tremor into pitch/roll
            val ex = -uz
            val ez = ux
            val alpha = 0.0015f
            val h = 0.5f * alpha
            val cx = h * ex
            val cz = h * ez
            val nw = qw - cx * qx - cz * qz
            val nqx = qx + cx * qw - cz * qy
            val nqy = qy + cx * qz + cz * qx
            val nqz = qz - cx * qy + cz * qw
            qw = nw; qx = nqx; qy = nqy; qz = nqz
            normalizeInternalLocked()
        }
    }

    private fun handleGyro(event: SensorEvent) {
        val (gxRaw, gyRaw, gzRaw) = remapToHead(event.values[0], event.values[1], event.values[2])
        val ts = event.timestamp

        if (hzWindowStartNs == 0L) hzWindowStartNs = ts
        hzSamples++
        val windowNs = ts - hzWindowStartNs
        if (windowNs >= 1_000_000_000L) {
            measuredHz = hzSamples * 1_000_000_000f / windowNs
            hzSamples = 0
            hzWindowStartNs = ts
        }

        val prev = lastGyroTsNs
        lastGyroTsNs = ts
        if (prev == 0L) return
        val dt = ((ts - prev) * 1e-9f).coerceIn(0.0005f, 0.05f)

        var pubW: Float
        var pubX: Float
        var pubY: Float
        var pubZ: Float
        var curSeq: Int

        synchronized(lock) {
            val accMag = sqrt(lastAccX * lastAccX + lastAccY * lastAccY + lastAccZ * lastAccZ)
            val gyroMag = sqrt(gxRaw * gxRaw + gyRaw * gyRaw + gzRaw * gzRaw)
            if (gyroMag < 0.025f && abs(accMag - 9.81f) < 0.35f) {
                val beta = 0.002f
                biasX += beta * (gxRaw - biasX)
                biasY += beta * (gyRaw - biasY)
                biasZ += beta * (gzRaw - biasZ)
            }

            val gx = gxRaw - biasX
            val gy = gyRaw - biasY
            val gz = gzRaw - biasZ

            val halfDt = 0.5f * dt
            val dx = gx * halfDt
            val dy = gy * halfDt
            val dz = gz * halfDt

            val nw = qw - qx * dx - qy * dy - qz * dz
            val nqx = qw * dx + qx + qy * dz - qz * dy
            val nqy = qw * dy - qx * dz + qy + qz * dx
            val nqz = qw * dz + qx * dy - qy * dx + qz
            qw = nw; qx = nqx; qy = nqy; qz = nqz
            normalizeInternalLocked()
            val wAlpha = 0.25f
            filtWx += wAlpha * (gx - filtWx)
            filtWy += wAlpha * (gy - filtWy)
            filtWz += wAlpha * (gz - filtWz)
            outTsNs = System.nanoTime()
            publishOutputLocked(dt)

            pubW = outW
            pubX = outX
            pubY = outY
            pubZ = outZ
            curSeq = ++seqId
        }

        // Integrate full 500 Hz IMU internally for ATW, while sending ~250 Hz over USB TCP (4x PC 60fps).
        if ((curSeq and 1) == 0) {
            onPoseSample(curSeq, System.nanoTime(), pubW, pubX, pubY, pubZ)
        }
    }

    private fun normalizeInternalLocked() {
        val n = sqrt(qw * qw + qx * qx + qy * qy + qz * qz)
        if (n > 1e-6f) {
            val inv = 1f / n
            qw *= inv; qx *= inv; qy *= inv; qz *= inv
        } else {
            qw = 1f; qx = 0f; qy = 0f; qz = 0f
        }
    }

    private fun publishOutputLocked(dt: Float) {
        var rw = yw * qw - yx * qx - yy * qy - yz * qz
        var rx = yw * qx + yx * qw + yy * qz - yz * qy
        var ry = yw * qy - yx * qz + yy * qw + yz * qx
        var rz = yw * qz + yx * qy - yy * qx + yz * qw

        if (!smoothEnabled || !filtInitialized) {
            outW = rw; outX = rx; outY = ry; outZ = rz
            filtInitialized = true
            return
        }

        // One-Euro adaptive filter on unit quaternion: locks out MEMS tremor when still, <2ms lag when turning
        var dot = outW * rw + outX * rx + outY * ry + outZ * rz
        if (dot < 0f) {
            rw = -rw; rx = -rx; ry = -ry; rz = -rz
            dot = -dot
        }
        val angle = 2f * acos(dot.coerceIn(0f, 1f))
        val omega = angle / dt
        val minCutoff = 6.0f
        val beta = 35.0f
        val cutoff = minCutoff + beta * omega
        val tau = 1f / (2f * PI.toFloat() * cutoff)
        val alpha = (dt / (dt + tau)).coerceIn(0.02f, 1f)

        val fw = outW + alpha * (rw - outW)
        val fx = outX + alpha * (rx - outX)
        val fy = outY + alpha * (ry - outY)
        val fz = outZ + alpha * (rz - outZ)
        val fn = sqrt(fw * fw + fx * fx + fy * fy + fz * fz)
        if (fn > 1e-6f) {
            val inv = 1f / fn
            outW = fw * inv; outX = fx * inv; outY = fy * inv; outZ = fz * inv
        }
    }

    companion object {
        /** Compute unit quaternion offset centering yaw, and optionally pitch for reclined viewing. */
        fun computeRecenterOffset(
            qw: Float,
            qx: Float,
            qy: Float,
            qz: Float,
            includePitch: Boolean,
        ): FloatArray {
            val fwdX = 2f * (qx * qz + qw * qy)
            val fwdZ = 1f - 2f * (qx * qx + qy * qy)
            val yaw = atan2(fwdX, fwdZ)
            val halfY = -yaw * 0.5f
            val cy = cos(halfY)
            val sy = sin(halfY)
            if (!includePitch) {
                return floatArrayOf(cy, 0f, sy, 0f)
            }
            // Rotate q by qYaw = (cy, 0, sy, 0) first, then cancel pitch around +X while preserving horizon roll.
            val w1 = cy * qw - sy * qy
            val x1 = cy * qx + sy * qz
            val y1 = cy * qy + sy * qw
            val z1 = cy * qz - sy * qx
            val pitchY = -2f * (y1 * z1 - w1 * x1)
            val pitchZ = 1f - 2f * (x1 * x1 + y1 * y1)
            val pitch = atan2(pitchY, pitchZ)
            val halfP = -pitch * 0.5f
            val cp = cos(halfP)
            val sp = sin(halfP)
            val ow = cp * cy
            val ox = sp * cy
            val oy = cp * sy
            val oz = sp * sy
            val norm = sqrt(ow * ow + ox * ox + oy * oy + oz * oz).coerceAtLeast(1e-6f)
            return floatArrayOf(ow / norm, ox / norm, oy / norm, oz / norm)
        }
    }
}
