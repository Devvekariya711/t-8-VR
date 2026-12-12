"""Phase 12 Head-Tracked Binaural Spatial Audio (Woodworth ITD + ILD/Pinna Shadow + IMA-ADPCM)."""

from __future__ import annotations

import ctypes
import math
import struct
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from protocol import quat_to_rot_mat3

SAMPLE_RATE = 48000
CHANNELS = 2
BLOCK_FRAMES = 960  # 20 ms at 48 kHz
HEAD_RADIUS_M = 0.0875
SPEED_OF_SOUND_MPS = 343.0

_IMA_INDEX_TABLE = (-1, -1, -1, -1, 2, 4, 6, 8, -1, -1, -1, -1, 2, 4, 6, 8)
_IMA_STEP_TABLE = (
    7, 8, 9, 10, 11, 12, 13, 14, 16, 17,
    19, 21, 23, 25, 28, 31, 34, 37, 41, 45,
    50, 55, 60, 66, 73, 80, 88, 97, 107, 118,
    130, 143, 157, 173, 190, 209, 230, 253, 279, 307,
    337, 371, 408, 449, 494, 544, 598, 658, 724, 796,
    876, 963, 1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066,
    2272, 2499, 2749, 3024, 3327, 3660, 4026, 4428, 4871, 5358,
    5894, 6484, 7132, 7845, 8630, 9493, 10442, 11487, 12635, 13899,
    15289, 16818, 18500, 20350, 22385, 24623, 27086, 29794, 32767,
)

_ADPCM_DLL: Any = None


def _try_load_adpcm_dll() -> Any:
    global _ADPCM_DLL
    if _ADPCM_DLL is not None:
        return _ADPCM_DLL
    dll_path = Path(__file__).resolve().parent / "native" / "t8vr_audio.dll"
    if not dll_path.is_file():
        return None
    try:
        lib = ctypes.CDLL(str(dll_path))
        lib.t8_adpcm_encode_stereo.argtypes = [
            ctypes.POINTER(ctypes.c_int16),
            ctypes.c_int32,
            ctypes.POINTER(ctypes.c_uint8),
        ]
        lib.t8_adpcm_encode_stereo.restype = ctypes.c_int32
        _ADPCM_DLL = lib
        return lib
    except Exception:
        return None


def yaw_pitch_to_world_dir(yaw_deg: float, pitch_deg: float = 0.0) -> tuple[float, float, float]:
    """Convert display yaw/pitch (deg) to world unit vector (right=+X, up=+Y, forward=-Z)."""
    yr = math.radians(yaw_deg)
    pr = math.radians(pitch_deg)
    cp = math.cos(pr)
    return (math.sin(yr) * cp, math.sin(pr), -math.cos(yr) * cp)


def world_dir_to_head_dir(
    world_dir: tuple[float, float, float],
    pose_quat: tuple[float, float, float, float],
) -> tuple[float, float, float]:
    """Transform a world direction vector into listener head space (R^T @ d_world)."""
    r00, r10, r20, r01, r11, r21, r02, r12, r22 = quat_to_rot_mat3(*pose_quat)
    wx, wy, wz = world_dir
    hx = r00 * wx + r10 * wy + r20 * wz
    hy = r01 * wx + r11 * wy + r21 * wz
    hz = r02 * wx + r12 * wy + r22 * wz
    norm = math.sqrt(hx * hx + hy * hy + hz * hz)
    if norm < 1e-8:
        return (0.0, 0.0, -1.0)
    inv = 1.0 / norm
    return (hx * inv, hy * inv, hz * inv)


def compute_binaural_params(
    head_dir: tuple[float, float, float],
    sample_rate: int = SAMPLE_RATE,
    strength: float = 1.0,
) -> tuple[float, float, float, float, float, float]:
    """Return `(delay_l_samp, delay_r_samp, gain_l, gain_r, shadow_l, shadow_r)` for a direction in head space."""
    s = max(0.0, min(1.0, float(strength)))
    hx, _hy, hz = head_dir
    sin_az = max(-1.0, min(1.0, hx))
    az_abs = math.asin(abs(sin_az))
    itd_sec = (HEAD_RADIUS_M / SPEED_OF_SOUND_MPS) * (az_abs + abs(sin_az)) * s
    itd_samp = itd_sec * sample_rate

    base_delay = 24.0
    if sin_az >= 0.0:
        # Source is on listener's right: right ear closer, left ear delayed
        delay_l = base_delay + 0.5 * itd_samp
        delay_r = base_delay - 0.5 * itd_samp
        gain_r = 1.0 + 0.14 * abs(sin_az) * s
        gain_l = 1.0 - 0.42 * abs(sin_az) * s
        shadow_r = 0.0
        shadow_l = 0.72 * abs(sin_az) * s
    else:
        delay_l = base_delay - 0.5 * itd_samp
        delay_r = base_delay + 0.5 * itd_samp
        gain_l = 1.0 + 0.14 * abs(sin_az) * s
        gain_r = 1.0 - 0.42 * abs(sin_az) * s
        shadow_l = 0.0
        shadow_r = 0.72 * abs(sin_az) * s

    # Subtle front-vs-back pinna warm shadow & gentle attenuation when source is behind head (hz > 0)
    rear = max(0.0, min(1.0, (hz + 0.15) / 1.15)) * s
    rear_gain = 1.0 - 0.18 * rear
    shadow_l = min(0.95, shadow_l + 0.35 * rear)
    shadow_r = min(0.95, shadow_r + 0.35 * rear)
    return (delay_l, delay_r, gain_l * rear_gain, gain_r * rear_gain, shadow_l, shadow_r)


class _MonoSpatialChannel:
    """History delay line + head-shadow FIR for one mono signal emitted from 3D world direction."""

    def __init__(self, max_delay: int = 128) -> None:
        self._max_delay = max_delay
        self._hist = np.zeros(max_delay + 4, dtype=np.float32)
        self._prev_delay_l = 24.0
        self._prev_delay_r = 24.0
        self._prev_gain_l = 1.0
        self._prev_gain_r = 1.0
        self._prev_shadow_l = 0.0
        self._prev_shadow_r = 0.0

    def render(
        self,
        mono: np.ndarray,
        params: tuple[float, float, float, float, float, float],
    ) -> tuple[np.ndarray, np.ndarray]:
        n = int(mono.shape[0])
        if n <= 0:
            z = np.zeros(0, dtype=np.float32)
            return z, z

        dl_t, dr_t, gl_t, gr_t, sl_t, sr_t = params
        buf = np.concatenate((self._hist, mono))
        h = self._hist.shape[0]
        base_idx = np.arange(h, h + n, dtype=np.float32)

        dl_ramp = np.linspace(self._prev_delay_l, dl_t, n, dtype=np.float32)
        dr_ramp = np.linspace(self._prev_delay_r, dr_t, n, dtype=np.float32)

        out_l = self._sample_frac(buf, base_idx - dl_ramp)
        out_r = self._sample_frac(buf, base_idx - dr_ramp)

        # 3-tap symmetric head-shadow smoothing (linear-phase, preserves ITD)
        s_l = 0.5 * (self._prev_shadow_l + sl_t)
        s_r = 0.5 * (self._prev_shadow_r + sr_t)
        if s_l > 0.01:
            out_l = self._apply_shadow(out_l, s_l)
        if s_r > 0.01:
            out_r = self._apply_shadow(out_r, s_r)

        gl_ramp = np.linspace(self._prev_gain_l, gl_t, n, dtype=np.float32)
        gr_ramp = np.linspace(self._prev_gain_r, gr_t, n, dtype=np.float32)
        out_l *= gl_ramp
        out_r *= gr_ramp

        self._hist = buf[-h:].copy()
        self._prev_delay_l = dl_t
        self._prev_delay_r = dr_t
        self._prev_gain_l = gl_t
        self._prev_gain_r = gr_t
        self._prev_shadow_l = sl_t
        self._prev_shadow_r = sr_t
        return out_l, out_r

    @staticmethod
    def _sample_frac(buf: np.ndarray, pos: np.ndarray) -> np.ndarray:
        pos = np.clip(pos, 0.0, float(buf.shape[0] - 2))
        i0 = np.floor(pos).astype(np.int32)
        frac = pos - i0
        return buf[i0] * (1.0 - frac) + buf[i0 + 1] * frac

    @staticmethod
    def _apply_shadow(sig: np.ndarray, shadow: float) -> np.ndarray:
        k = 0.24 * max(0.0, min(1.0, shadow))
        c = 1.0 - 2.0 * k
        padded = np.empty(sig.shape[0] + 2, dtype=np.float32)
        padded[0] = sig[0]
        padded[1:-1] = sig
        padded[-1] = sig[-1]
        return padded[:-2] * k + padded[1:-1] * c + padded[2:] * k


class BinauralSpatializer:
    """Spatializes a stereo audio stream using virtual L/R speakers placed around a world yaw/pitch."""

    def __init__(self, sample_rate: int = SAMPLE_RATE, spread_deg: float = 20.0) -> None:
        self.sample_rate = sample_rate
        self.spread_deg = spread_deg
        self._ch_l = _MonoSpatialChannel()
        self._ch_r = _MonoSpatialChannel()

    def process(
        self,
        pcm_s16: bytes | np.ndarray,
        pose_quat: tuple[float, float, float, float],
        yaw_deg: float = 0.0,
        pitch_deg: float = 0.0,
        gain: float = 1.0,
        strength: float = 1.0,
    ) -> np.ndarray:
        """Process interleaved S16LE stereo PCM into spatialized float32 `(N, 2)` array."""
        arr = (
            np.frombuffer(pcm_s16, dtype=np.int16)
            if isinstance(pcm_s16, (bytes, bytearray, memoryview))
            else np.asarray(pcm_s16, dtype=np.int16)
        )
        if arr.size < 2:
            return np.zeros((0, 2), dtype=np.float32)
        frames = arr.size // 2
        stereo_f = arr[: frames * 2].reshape(frames, 2).astype(np.float32) * (1.0 / 32768.0)

        s = max(0.0, min(1.0, float(strength)))
        if s <= 0.001:
            return stereo_f * float(gain)

        spread = self.spread_deg * s
        dir_l = yaw_pitch_to_world_dir(yaw_deg - spread, pitch_deg)
        dir_r = yaw_pitch_to_world_dir(yaw_deg + spread, pitch_deg)

        p_l = compute_binaural_params(
            world_dir_to_head_dir(dir_l, pose_quat),
            sample_rate=self.sample_rate,
            strength=s,
        )
        p_r = compute_binaural_params(
            world_dir_to_head_dir(dir_r, pose_quat),
            sample_rate=self.sample_rate,
            strength=s,
        )

        ll, lr = self._ch_l.render(stereo_f[:, 0], p_l)
        rl, rr = self._ch_r.render(stereo_f[:, 1], p_r)

        out = np.empty((frames, 2), dtype=np.float32)
        out[:, 0] = (ll + rl) * (0.72 * float(gain))
        out[:, 1] = (lr + rr) * (0.72 * float(gain))
        return out


@dataclass
class _AudioSourceQueue:
    name: str
    yaw_deg: float = 0.0
    pitch_deg: float = 0.0
    gain: float = 1.0
    active: bool = True
    spatializer: BinauralSpatializer = field(default_factory=BinauralSpatializer)
    buf: bytearray = field(default_factory=bytearray)
    last_push_time: float = 0.0


class BinauralAudioMixer:
    """Thread-safe multi-source audio mixer that spatializes active sources into 20 ms blocks."""

    def __init__(self, sample_rate: int = SAMPLE_RATE) -> None:
        self.sample_rate = sample_rate
        self.spatial_enabled = True
        self.spatial_strength = 1.0
        self.master_gain = 1.0
        self._lock = threading.Lock()
        self._sources: dict[str, _AudioSourceQueue] = {}

    def push_source(
        self,
        name: str,
        pcm_s16: bytes,
        yaw_deg: float = 0.0,
        pitch_deg: float = 0.0,
        gain: float = 1.0,
        max_queue_bytes: int = SAMPLE_RATE * 4 // 4,  # cap backlog at 250 ms
    ) -> None:
        if not pcm_s16:
            return
        with self._lock:
            src = self._sources.get(name)
            if src is None:
                src = _AudioSourceQueue(name=name)
                self._sources[name] = src
            src.yaw_deg = float(yaw_deg)
            src.pitch_deg = float(pitch_deg)
            src.gain = float(gain)
            src.active = True
            src.last_push_time = time.monotonic()
            src.buf.extend(pcm_s16)
            if len(src.buf) > max_queue_bytes:
                drop = len(src.buf) - max_queue_bytes
                drop -= drop % 4
                if drop > 0:
                    del src.buf[:drop]

    def update_source_pose(self, name: str, yaw_deg: float, pitch_deg: float = 0.0, gain: float = 1.0) -> None:
        with self._lock:
            src = self._sources.get(name)
            if src is not None:
                src.yaw_deg = float(yaw_deg)
                src.pitch_deg = float(pitch_deg)
                src.gain = float(gain)

    def clear_source(self, name: str) -> None:
        with self._lock:
            self._sources.pop(name, None)

    def clear_all(self) -> None:
        with self._lock:
            self._sources.clear()

    def pop_mixed_block(
        self,
        pose_quat: tuple[float, float, float, float],
        block_frames: int = BLOCK_FRAMES,
        source_priority: tuple[str, ...] | None = None,
    ) -> tuple[bytes, float] | None:
        """Mix up to `block_frames` across active sources; return `(s16_bytes, peak_rms)` or None."""
        want_bytes = block_frames * 4
        picked: list[tuple[_AudioSourceQueue, bytes, float, float, float]] = []
        now = time.monotonic()
        with self._lock:
            # Drop stale idle queues older than 1.5s with empty buffer
            stale = [k for k, v in self._sources.items() if (now - v.last_push_time) > 1.5 and len(v.buf) < 4]
            for k in stale:
                del self._sources[k]

            names = list(self._sources.keys())
            if source_priority is not None:
                names = [n for n in source_priority if n in self._sources] + [
                    n for n in names if n not in source_priority
                ]
            for name in names:
                src = self._sources[name]
                if len(src.buf) < want_bytes:
                    continue
                chunk = bytes(src.buf[:want_bytes])
                del src.buf[:want_bytes]
                picked.append((src, chunk, src.yaw_deg, src.pitch_deg, src.gain))

        if not picked:
            return None

        acc = np.zeros((block_frames, 2), dtype=np.float32)
        strength = self.spatial_strength if self.spatial_enabled else 0.0
        for src, chunk, yaw_deg, pitch_deg, gain in picked:
            acc += src.spatializer.process(
                chunk,
                pose_quat=pose_quat,
                yaw_deg=yaw_deg,
                pitch_deg=pitch_deg,
                gain=gain,
                strength=strength,
            )

        if len(picked) > 1:
            acc *= 1.0 / math.sqrt(float(len(picked)))
        acc *= self.master_gain
        # Soft limiter to prevent harsh digital clipping
        acc = np.tanh(acc)
        rms = float(np.sqrt(np.mean(acc * acc)))
        out_s16 = np.clip(np.rint(acc * 32767.0), -32768, 32767).astype(np.int16)
        return (out_s16.tobytes(), rms)


def encode_ima_adpcm_stereo(pcm_s16: bytes) -> bytes:
    """Encode interleaved stereo S16 PCM into compact 4:1 IMA-ADPCM packet (`8 + frames` bytes)."""
    num_frames = len(pcm_s16) // 4
    if num_frames <= 0:
        return b""
    lib = _try_load_adpcm_dll()
    if lib is not None:
        in_arr = (ctypes.c_int16 * (num_frames * 2)).from_buffer_copy(pcm_s16[: num_frames * 4])
        out_arr = (ctypes.c_uint8 * (8 + num_frames))()
        written = lib.t8_adpcm_encode_stereo(in_arr, ctypes.c_int32(num_frames), out_arr)
        if written > 0:
            return bytes(out_arr[:written])

    arr = np.frombuffer(pcm_s16[: num_frames * 4], dtype=np.int16).reshape(num_frames, 2)
    lp = int(arr[0, 0])
    rp = int(arr[0, 1])
    li = 0
    ri = 0
    if num_frames > 1:
        dl = abs(int(arr[1, 0]) - lp)
        dr = abs(int(arr[1, 1]) - rp)
        while li < 88 and _IMA_STEP_TABLE[li] < dl:
            li += 1
        while ri < 88 and _IMA_STEP_TABLE[ri] < dr:
            ri += 1

    out = bytearray(8 + num_frames)
    struct.pack_into("<hBBhBB", out, 0, lp, li, 0, rp, ri, 0)
    idx_tbl = _IMA_INDEX_TABLE
    step_tbl = _IMA_STEP_TABLE

    for i in range(num_frames):
        step_l = step_tbl[li]
        diff_l = int(arr[i, 0]) - lp
        nl = 0
        if diff_l < 0:
            nl = 8
            diff_l = -diff_l
        dlta = step_l >> 3
        if diff_l >= step_l:
            nl |= 4
            diff_l -= step_l
            dlta += step_l
        if diff_l >= (step_l >> 1):
            nl |= 2
            diff_l -= step_l >> 1
            dlta += step_l >> 1
        if diff_l >= (step_l >> 2):
            nl |= 1
            dlta += step_l >> 2
        lp = lp - dlta if (nl & 8) else lp + dlta
        if lp > 32767:
            lp = 32767
        elif lp < -32768:
            lp = -32768
        li = max(0, min(88, li + idx_tbl[nl]))

        step_r = step_tbl[ri]
        diff_r = int(arr[i, 1]) - rp
        nr = 0
        if diff_r < 0:
            nr = 8
            diff_r = -diff_r
        drta = step_r >> 3
        if diff_r >= step_r:
            nr |= 4
            diff_r -= step_r
            drta += step_r
        if diff_r >= (step_r >> 1):
            nr |= 2
            diff_r -= step_r >> 1
            drta += step_r >> 1
        if diff_r >= (step_r >> 2):
            nr |= 1
            drta += step_r >> 2
        rp = rp - drta if (nr & 8) else rp + drta
        if rp > 32767:
            rp = 32767
        elif rp < -32768:
            rp = -32768
        ri = max(0, min(88, ri + idx_tbl[nr]))

        out[8 + i] = (nl & 0xF) | ((nr & 0xF) << 4)
    return bytes(out)


def decode_ima_adpcm_stereo(payload: bytes) -> bytes:
    """Decode `encode_ima_adpcm_stereo` packet back into interleaved stereo S16 PCM."""
    if len(payload) < 9:
        return b""
    lp, li, _, rp, ri, _ = struct.unpack_from("<hBBhBB", payload, 0)
    li = max(0, min(88, li))
    ri = max(0, min(88, ri))
    num_frames = len(payload) - 8
    out = np.empty((num_frames, 2), dtype=np.int16)
    idx_tbl = _IMA_INDEX_TABLE
    step_tbl = _IMA_STEP_TABLE

    for i in range(num_frames):
        byte = payload[8 + i]
        nl = byte & 0xF
        nr = (byte >> 4) & 0xF

        step_l = step_tbl[li]
        dlta = step_l >> 3
        if nl & 4:
            dlta += step_l
        if nl & 2:
            dlta += step_l >> 1
        if nl & 1:
            dlta += step_l >> 2
        lp = lp - dlta if (nl & 8) else lp + dlta
        if lp > 32767:
            lp = 32767
        elif lp < -32768:
            lp = -32768
        li = max(0, min(88, li + idx_tbl[nl]))

        step_r = step_tbl[ri]
        drta = step_r >> 3
        if nr & 4:
            drta += step_r
        if nr & 2:
            drta += step_r >> 1
        if nr & 1:
            drta += step_r >> 2
        rp = rp - drta if (nr & 8) else rp + drta
        if rp > 32767:
            rp = 32767
        elif rp < -32768:
            rp = -32768
        ri = max(0, min(88, ri + idx_tbl[nr]))

        out[i, 0] = lp
        out[i, 1] = rp
    return out.tobytes()
