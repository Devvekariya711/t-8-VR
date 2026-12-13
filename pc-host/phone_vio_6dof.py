"""Phase 13.4: Lightweight Seated Phone-Cam Optical Flow / OpenVINS 6DoF & Guardian Boundary."""

from __future__ import annotations

import importlib.util
import math
import os
import struct
import threading
import time
from bisect import bisect_right
from collections import deque
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np

from protocol import (
    UPLINK_KIND_CAM_GRAY8,
    UPLINK_KIND_CAM_JPEG,
    UPLINK_MAX_PAYLOAD_BYTES,
    quat_normalize,
    quat_to_rot_mat3,
)
from webcam_6dof import (
    HeadPosKalmanFilter,
    WebcamIntrinsics,
    compute_boundary_warn,
    default_pinhole_intrinsics,
)

VIO_FRAME_W = 160
VIO_FRAME_H = 120
MAX_DECODED_WIDTH = 1920
MAX_DECODED_HEIGHT = 1080

SEATED_MAX_XZ_M = 0.42
SEATED_MAX_Y_M = 0.28
SAFE_RADIUS_M = 0.30
MAX_RADIUS_M = 0.46

DARK_LUMA_THRESHOLD = 0.14
LOW_FEATURE_MIN_INLIERS = 8
LOW_FEATURE_TIMEOUT_S = 0.5
FALLBACK_TAU_POS_S = 0.55

LOCK_MAX_DEROT_FLOW_PX = 0.35
LOCK_MAX_GYRO_RAD_S = 0.02
LOCK_MIN_INLIERS = 12

# OpenCV camera (+X right, +Y down, +Z forward) <-> OpenGL head (+X right, +Y up, -Z forward)
_C_CAM_HEAD = np.diag([1.0, -1.0, -1.0]).astype(np.float64)


def _quat_to_rot_np(qw: float, qx: float, qy: float, qz: float) -> np.ndarray:
    """Return 3x3 row-major rotation matrix R (head -> world) from unit quaternion (w, x, y, z)."""
    col_major = quat_to_rot_mat3(qw, qx, qy, qz)
    return np.array(col_major, dtype=np.float64).reshape((3, 3)).T


def _quat_slerp(
    q0: tuple[float, float, float, float],
    q1: tuple[float, float, float, float],
    alpha: float,
) -> tuple[float, float, float, float]:
    w0, x0, y0, z0 = quat_normalize(*q0)
    w1, x1, y1, z1 = quat_normalize(*q1)
    t = max(0.0, min(1.0, float(alpha)))

    dot = w0 * w1 + x0 * x1 + y0 * y1 + z0 * z1
    if dot < 0.0:
        w1, x1, y1, z1 = -w1, -x1, -y1, -z1
        dot = -dot

    if dot > 0.9995:
        return quat_normalize(
            w0 + t * (w1 - w0),
            x0 + t * (x1 - x0),
            y0 + t * (y1 - y0),
            z0 + t * (z1 - z0),
        )

    theta_0 = math.acos(max(-1.0, min(1.0, dot)))
    sin_theta_0 = math.sin(theta_0)
    if sin_theta_0 < 1e-8:
        return (w0, x0, y0, z0)
    theta = theta_0 * t
    s0 = math.cos(theta) - dot * math.sin(theta) / sin_theta_0
    s1 = math.sin(theta) / sin_theta_0
    return quat_normalize(
        s0 * w0 + s1 * w1,
        s0 * x0 + s1 * x1,
        s0 * y0 + s1 * y1,
        s0 * z0 + s1 * z1,
    )


def _quat_angular_distance_rad(
    q0: tuple[float, float, float, float],
    q1: tuple[float, float, float, float],
) -> float:
    w0, x0, y0, z0 = quat_normalize(*q0)
    w1, x1, y1, z1 = quat_normalize(*q1)
    dot = abs(w0 * w1 + x0 * x1 + y0 * y1 + z0 * z1)
    return 2.0 * math.acos(max(0.0, min(1.0, dot)))


def apply_yaw_bias_to_quat(
    quat: tuple[float, float, float, float],
    yaw_bias_deg: float,
) -> tuple[float, float, float, float]:
    """Cancel measured IMU yaw drift (`yaw_bias_deg` in right-positive `+Y` gaze convention).

    `PhoneVio6DoF` and `window_capture.quat_to_yaw_pitch_deg` measure yaw as right-positive
    (`-angle_about_+Y`). Subtracting `yaw_bias_deg` therefore left-multiplies by a world `+Y`
    rotation of `+math.radians(yaw_bias_deg)` and returns a normalized `(w, x, y, z)` quaternion.
    """
    qw, qx, qy, qz = quat_normalize(float(quat[0]), float(quat[1]), float(quat[2]), float(quat[3]))
    bias = float(yaw_bias_deg)
    if not math.isfinite(bias) or abs(bias) <= 1e-9:
        return (qw, qx, qy, qz)
    half = 0.5 * math.radians(bias)
    cy = math.cos(half)
    sy = math.sin(half)
    return quat_normalize(
        cy * qw - sy * qy,
        cy * qx + sy * qz,
        cy * qy + sy * qw,
        cy * qz - sy * qx,
    )


class PoseHistoryRing:
    """Timestamped IMU quaternion ring buffer supporting client_ts_ns SLERP lookup."""

    def __init__(self, maxlen: int = 1024) -> None:
        self._ring: deque[tuple[int, tuple[float, float, float, float]]] = deque(maxlen=max(16, int(maxlen)))

    def __len__(self) -> int:
        return len(self._ring)

    def clear(self) -> None:
        self._ring.clear()

    def push(self, qw: float, qx: float, qy: float, qz: float, ts_ns: int) -> None:
        ts = int(ts_ns)
        q = quat_normalize(qw, qx, qy, qz)
        if not self._ring or ts > self._ring[-1][0]:
            self._ring.append((ts, q))
            return
        if ts == self._ring[-1][0]:
            self._ring[-1] = (ts, q)
            return
        if ts < self._ring[0][0]:
            if len(self._ring) == self._ring.maxlen:
                return
            self._ring.appendleft((ts, q))
            return
        # Rare slightly out-of-order sample: insert in timestamp order
        items = list(self._ring)
        times = [it[0] for it in items]
        idx = bisect_right(times, ts)
        if idx > 0 and items[idx - 1][0] == ts:
            items[idx - 1] = (ts, q)
        else:
            items.insert(idx, (ts, q))
        self._ring.clear()
        self._ring.extend(items[-(self._ring.maxlen or len(items)) :])

    def lookup_quat(self, ts_ns: int) -> tuple[float, float, float, float] | None:
        if not self._ring:
            return None
        ts = int(ts_ns)
        if ts <= self._ring[0][0]:
            return self._ring[0][1]
        if ts >= self._ring[-1][0]:
            return self._ring[-1][1]

        # Camera frames arrive near the tail of the 500 Hz IMU ring: reverse scan first.
        n = len(self._ring)
        if ts >= self._ring[max(0, n - 16)][0]:
            for i in range(n - 2, -1, -1):
                t0, q0 = self._ring[i]
                t1, q1 = self._ring[i + 1]
                if t0 <= ts <= t1:
                    if t1 == t0:
                        return q1
                    return _quat_slerp(q0, q1, (ts - t0) / float(t1 - t0))

        times = [it[0] for it in self._ring]
        idx = bisect_right(times, ts)
        t0, q0 = self._ring[max(0, idx - 1)]
        t1, q1 = self._ring[min(n - 1, idx)]
        if t1 <= t0:
            return q1
        return _quat_slerp(q0, q1, (ts - t0) / float(t1 - t0))

    def estimate_angular_rate(self, ts_prev_ns: int, ts_curr_ns: int) -> float:
        if len(self._ring) < 2:
            return 0.0
        if ts_curr_ns <= ts_prev_ns:
            t0, q0 = self._ring[-2]
            t1, q1 = self._ring[-1]
            dt_s = (t1 - t0) * 1e-9
            if dt_s <= 1e-5:
                return 0.0
            return _quat_angular_distance_rad(q0, q1) / dt_s

        q_prev = self.lookup_quat(ts_prev_ns)
        q_curr = self.lookup_quat(ts_curr_ns)
        if q_prev is None or q_curr is None:
            return 0.0
        dt_s = max(1e-4, (ts_curr_ns - ts_prev_ns) * 1e-9)
        return _quat_angular_distance_rad(q_prev, q_curr) / dt_s


def decode_camera_uplink_gray(
    stream_kind: int,
    payload: bytes,
    target_w: int = VIO_FRAME_W,
    target_h: int = VIO_FRAME_H,
) -> np.ndarray | None:
    """Safely decode `UPLINK_KIND_CAM_GRAY8` or `UPLINK_KIND_CAM_JPEG` into `target_h x target_w` uint8 gray."""
    if not isinstance(payload, (bytes, bytearray, memoryview)):
        return None
    raw = memoryview(payload)
    nbytes = len(raw)
    if nbytes == 0 or nbytes > UPLINK_MAX_PAYLOAD_BYTES:
        return None

    gray: np.ndarray | None = None
    if stream_kind == UPLINK_KIND_CAM_GRAY8:
        if nbytes < 4:
            return None
        w, h = struct.unpack_from("<HH", raw, 0)
        if w <= 0 or h <= 0 or w > MAX_DECODED_WIDTH or h > MAX_DECODED_HEIGHT:
            return None
        if nbytes != 4 + (w * h):
            return None
        gray = np.frombuffer(raw[4:], dtype=np.uint8).reshape((h, w)).copy()
    elif stream_kind == UPLINK_KIND_CAM_JPEG:
        try:
            arr = np.frombuffer(raw, dtype=np.uint8)
            img = cv2.imdecode(arr, cv2.IMREAD_GRAYSCALE)
        except Exception:
            return None
        if img is None or not isinstance(img, np.ndarray) or img.ndim != 2 or img.size == 0:
            return None
        h, w = img.shape[:2]
        if w <= 0 or h <= 0 or w > MAX_DECODED_WIDTH or h > MAX_DECODED_HEIGHT:
            return None
        gray = img
    else:
        return None

    if gray.shape != (target_h, target_w):
        gray = cv2.resize(gray, (target_w, target_h), interpolation=cv2.INTER_AREA)
    return gray


@dataclass(slots=True)
class VioPoseState:
    """Current 6DoF VIO estimate and diagnostic / fallback state."""

    px: float = 0.0
    py: float = 0.0
    pz: float = 0.0
    tracking: bool = False
    fallback_reason: str = ""
    inliers: int = 0
    luma01: float = 0.0
    median_derot_flow_px: float = 0.0
    gyro_rate_rad_s: float = 0.0
    stationary_lock: bool = False
    yaw_bias_deg: float = 0.0
    boundary_warn: float = 0.0
    backend: str = "lk_imu"
    ts_ns: int = 0
    fps: float = 0.0


class OpenVinsAdapter:
    """Optional external OpenVINS (`ov_msckf` / `T8VR_OPENVINS_PIPE`) bridge with clean fallback."""

    def __init__(self, pipe_path: str | None = None) -> None:
        env_pipe = os.environ.get("T8VR_OPENVINS_PIPE", "").strip()
        self.pipe_path = pipe_path if pipe_path is not None else env_pipe
        self.has_ov_msckf = importlib.util.find_spec("ov_msckf") is not None
        self.available = False
        self._bridge: Any = None
        if self.pipe_path:
            # Only mark available if an actual endpoint exists (never crash if absent)
            if os.path.exists(self.pipe_path):
                self.available = True
        elif self.has_ov_msckf:
            try:
                mod = importlib.import_module("ov_msckf")
                if hasattr(mod, "VioManager"):
                    self._bridge = mod
                    self.available = True
            except Exception:
                self.available = False

    def push_imu(self, qw: float, qx: float, qy: float, qz: float, ts_ns: int) -> bool:
        del qw, qx, qy, qz, ts_ns
        return self.available

    def push_camera(self, gray: np.ndarray, ts_ns: int) -> VioPoseState | None:
        del gray, ts_ns
        if not self.available:
            return None
        return None

    def recenter(self) -> None:
        pass

    def close(self) -> None:
        self._bridge = None
        self.available = False


class PhoneVio6DoF:
    """Lightweight seated 6DoF tracker using IMU-derotated Lucas-Kanade optical flow + Kalman filter."""

    def __init__(
        self,
        intrinsics: WebcamIntrinsics | None = None,
        assumed_depth_m: float = 1.8,
        safe_radius_m: float = SAFE_RADIUS_M,
        max_radius_m: float = MAX_RADIUS_M,
        openvins: OpenVinsAdapter | None = None,
        dark_luma_threshold: float = DARK_LUMA_THRESHOLD,
        low_feature_min_inliers: int = LOW_FEATURE_MIN_INLIERS,
        low_feature_timeout_s: float = LOW_FEATURE_TIMEOUT_S,
        tau_pos_s: float = FALLBACK_TAU_POS_S,
    ) -> None:
        base_intr = intrinsics if intrinsics is not None else default_pinhole_intrinsics(VIO_FRAME_W, VIO_FRAME_H)
        self.intrinsics = base_intr.scaled_for(VIO_FRAME_W, VIO_FRAME_H)
        self.K = self.intrinsics.camera_matrix.astype(np.float64)
        self.K_inv = np.linalg.inv(self.K)

        self.assumed_depth_m = max(0.3, float(assumed_depth_m))
        self.safe_radius_m = float(safe_radius_m)
        self.max_radius_m = float(max_radius_m)
        self.dark_luma_threshold = float(dark_luma_threshold)
        self.low_feature_min_inliers = max(4, int(low_feature_min_inliers))
        self.low_feature_timeout_s = max(0.05, float(low_feature_timeout_s))
        self.tau_pos_s = max(0.05, float(tau_pos_s))

        self.openvins = openvins if openvins is not None else OpenVinsAdapter()
        self.pose_ring = PoseHistoryRing(maxlen=1024)
        self.kf = HeadPosKalmanFilter(q_accel=0.20, deadband_m=0.0010)

        self._lock = threading.RLock()
        self.thermal_disable_6dof = False
        self._raw_pos = np.zeros(3, dtype=np.float64)
        self._prev_gray: np.ndarray | None = None
        self._prev_pts: np.ndarray | None = None
        self._prev_ts_ns: int = 0
        self._prev_quat: tuple[float, float, float, float] | None = None
        self._last_step_s: float | None = None
        self._low_feature_since_s: float | None = None
        self._yaw_bias_deg: float = 0.0
        self._fps_ema: float = 0.0
        self._state = VioPoseState()

    def set_thermal_disable(self, disabled: bool) -> None:
        with self._lock:
            self.thermal_disable_6dof = bool(disabled)

    def update_imu_quat(
        self,
        qw: float,
        qx: float,
        qy: float,
        qz: float,
        ts_ns: int,
    ) -> None:
        with self._lock:
            self.pose_ring.push(qw, qx, qy, qz, ts_ns)
            if self.openvins.available:
                self.openvins.push_imu(qw, qx, qy, qz, ts_ns)

    def recenter(self) -> None:
        with self._lock:
            self.kf.reset()
            self._raw_pos.fill(0.0)
            self._prev_gray = None
            self._prev_pts = None
            self._prev_ts_ns = 0
            self._prev_quat = None
            self._low_feature_since_s = None
            self._yaw_bias_deg = 0.0
            self._state = VioPoseState(backend=self._state.backend)
            if self.openvins.available:
                self.openvins.recenter()

    def get_pose_state(self) -> VioPoseState:
        with self._lock:
            s = self._state
            return VioPoseState(
                px=s.px,
                py=s.py,
                pz=s.pz,
                tracking=s.tracking,
                fallback_reason=s.fallback_reason,
                inliers=s.inliers,
                luma01=s.luma01,
                median_derot_flow_px=s.median_derot_flow_px,
                gyro_rate_rad_s=s.gyro_rate_rad_s,
                stationary_lock=s.stationary_lock,
                yaw_bias_deg=s.yaw_bias_deg,
                boundary_warn=s.boundary_warn,
                backend=s.backend,
                ts_ns=s.ts_ns,
                fps=s.fps,
            )

    @staticmethod
    def _clamp_seated(pos: np.ndarray) -> np.ndarray:
        return np.array(
            [
                max(-SEATED_MAX_XZ_M, min(SEATED_MAX_XZ_M, float(pos[0]))),
                max(-SEATED_MAX_Y_M, min(SEATED_MAX_Y_M, float(pos[1]))),
                max(-SEATED_MAX_XZ_M, min(SEATED_MAX_XZ_M, float(pos[2]))),
            ],
            dtype=np.float64,
        )

    @staticmethod
    def _detect_features(gray: np.ndarray) -> np.ndarray | None:
        pts = cv2.goodFeaturesToTrack(
            gray,
            maxCorners=80,
            qualityLevel=0.01,
            minDistance=8,
            blockSize=5,
        )
        if pts is None or len(pts) == 0:
            return None
        return pts.reshape(-1, 2).astype(np.float32)

    def _fit_similarity_flow(
        self,
        prev_pts: np.ndarray,
        flow: np.ndarray,
    ) -> tuple[float, float, float, int, float]:
        """Robustly estimate `(tx_px, ty_px, scale_s, inliers, median_flow_px)` via 2-pass IRLS."""
        n = len(prev_pts)
        if n < 4:
            med = float(np.median(np.linalg.norm(flow, axis=1))) if n > 0 else 0.0
            return (0.0, 0.0, 0.0, n, med)

        cx = float(self.K[0, 2])
        cy = float(self.K[1, 2])
        u = prev_pts[:, 0].astype(np.float64) - cx
        v = prev_pts[:, 1].astype(np.float64) - cy
        fx_v = flow[:, 0].astype(np.float64)
        fy_v = flow[:, 1].astype(np.float64)

        def _solve(mask: np.ndarray) -> tuple[float, float, float]:
            um = u[mask]
            vm = v[mask]
            fxm = fx_v[mask]
            fym = fy_v[mask]
            m = len(um)
            if m < 4:
                return (float(np.median(fxm)), float(np.median(fym)), 0.0)
            # Linear system for [tx, ty, s] where flow ≈ [tx, ty] + s * [u, v]
            # Ridge penalty on s avoids noise amplification when corners cluster near center
            a11 = float(m)
            a22 = float(m)
            a13 = float(np.sum(um))
            a23 = float(np.sum(vm))
            a33 = float(np.sum(um * um + vm * vm)) + 2500.0
            A = np.array(
                [
                    [a11, 0.0, a13],
                    [0.0, a22, a23],
                    [a13, a23, a33],
                ],
                dtype=np.float64,
            )
            b = np.array(
                [
                    float(np.sum(fxm)),
                    float(np.sum(fym)),
                    float(np.sum(um * fxm + vm * fym)),
                ],
                dtype=np.float64,
            )
            try:
                tx_s, ty_s, s_val = np.linalg.solve(A, b)
            except np.linalg.LinAlgError:
                return (float(np.median(fxm)), float(np.median(fym)), 0.0)
            s_val = max(-0.18, min(0.18, float(s_val)))
            return (float(tx_s), float(ty_s), s_val)

        mask = np.ones(n, dtype=bool)
        tx, ty, s = _solve(mask)
        for _ in range(2):
            pred_x = tx + s * u
            pred_y = ty + s * v
            res = np.hypot(fx_v - pred_x, fy_v - pred_y)
            med_res = float(np.median(res))
            thresh = max(1.5, 2.5 * med_res)
            new_mask = res <= thresh
            if int(np.sum(new_mask)) >= 4:
                mask = new_mask
                tx, ty, s = _solve(mask)

        inliers = int(np.sum(mask))
        inlier_flow = flow[mask] if inliers > 0 else flow
        median_flow_px = float(np.median(np.linalg.norm(inlier_flow, axis=1)))
        return (tx, ty, s, inliers, median_flow_px)

    def _enter_fallback_locked(
        self,
        reason: str,
        dt: float,
        luma01: float,
        inliers: int,
        gyro_rate: float,
        ts_ns: int,
        backend: str = "lk_imu",
    ) -> VioPoseState:
        px, py, pz = self.kf.decay_to_center(dt, tau_pos_s=self.tau_pos_s)
        self._raw_pos[:] = (px, py, pz)
        if dt > 0.0:
            self._yaw_bias_deg *= math.exp(-float(dt) / self.tau_pos_s)
            if abs(self._yaw_bias_deg) < 1e-6:
                self._yaw_bias_deg = 0.0
        bw = compute_boundary_warn(px, py, pz, self.safe_radius_m, self.max_radius_m)
        self._state = VioPoseState(
            px=px,
            py=py,
            pz=pz,
            tracking=False,
            fallback_reason=reason,
            inliers=inliers,
            luma01=luma01,
            median_derot_flow_px=0.0,
            gyro_rate_rad_s=gyro_rate,
            stationary_lock=False,
            yaw_bias_deg=self._yaw_bias_deg,
            boundary_warn=bw,
            backend=backend,
            ts_ns=ts_ns,
            fps=self._fps_ema,
        )
        return self._state

    def tick_decay(self, now_s: float) -> VioPoseState:
        """Advance smooth 3DoF center decay when thermal fallback is active without camera frames."""
        with self._lock:
            now_s = float(now_s)
            dt = 1.0 / 20.0 if self._last_step_s is None else max(0.001, min(0.25, now_s - self._last_step_s))
            self._last_step_s = now_s
            reason = "thermal" if self.thermal_disable_6dof else (self._state.fallback_reason or "off")
            return self._enter_fallback_locked(
                reason=reason,
                dt=dt,
                luma01=self._state.luma01,
                inliers=0,
                gyro_rate=0.0,
                ts_ns=self._state.ts_ns,
                backend=self._state.backend,
            )

    def process_frame(
        self,
        gray_frame: np.ndarray,
        ts_ns: int,
        flags: int = 0,
        now_s: float | None = None,
    ) -> VioPoseState:
        del flags
        with self._lock:
            if gray_frame is None or not isinstance(gray_frame, np.ndarray) or gray_frame.size == 0:
                return self.get_pose_state()
            if gray_frame.ndim == 3:
                gray = cv2.cvtColor(gray_frame, cv2.COLOR_BGR2GRAY)
            else:
                gray = gray_frame
            if gray.shape != (VIO_FRAME_H, VIO_FRAME_W):
                gray = cv2.resize(gray, (VIO_FRAME_W, VIO_FRAME_H), interpolation=cv2.INTER_AREA)
            if gray.dtype != np.uint8:
                gray = np.clip(gray, 0, 255).astype(np.uint8)

            ts_ns = int(ts_ns)
            t_s = float(now_s) if now_s is not None else (ts_ns * 1e-9 if ts_ns > 0 else time.monotonic())
            if self._last_step_s is None:
                dt = 1.0 / 20.0
            else:
                dt = max(0.001, min(0.25, t_s - self._last_step_s))
            self._last_step_s = t_s
            inst_fps = 1.0 / max(0.005, dt)
            self._fps_ema = inst_fps if self._fps_ema <= 0.0 else (0.85 * self._fps_ema + 0.15 * inst_fps)

            luma01 = float(np.mean(gray)) / 255.0

            # Priority 1: Thermal 6DoF shutdown
            if self.thermal_disable_6dof:
                self._prev_gray = gray
                self._prev_pts = self._detect_features(gray)
                self._prev_ts_ns = ts_ns
                self._prev_quat = self.pose_ring.lookup_quat(ts_ns)
                self._low_feature_since_s = None
                return self._enter_fallback_locked("thermal", dt, luma01, 0, 0.0, ts_ns)

            # Priority 2: Dark room automatic 3DoF fallback
            if luma01 < self.dark_luma_threshold:
                self._prev_gray = gray
                self._prev_pts = None
                self._prev_ts_ns = ts_ns
                self._prev_quat = self.pose_ring.lookup_quat(ts_ns)
                self._low_feature_since_s = None
                return self._enter_fallback_locked("dark", dt, luma01, 0, 0.0, ts_ns)

            # Optional external OpenVINS bridge
            if self.openvins.available:
                ov_state = self.openvins.push_camera(gray, ts_ns)
                if ov_state is not None:
                    clamped = self._clamp_seated(np.array([ov_state.px, ov_state.py, ov_state.pz]))
                    ov_state.px, ov_state.py, ov_state.pz = float(clamped[0]), float(clamped[1]), float(clamped[2])
                    ov_state.luma01 = luma01
                    ov_state.boundary_warn = compute_boundary_warn(
                        ov_state.px, ov_state.py, ov_state.pz, self.safe_radius_m, self.max_radius_m
                    )
                    ov_state.backend = "openvins"
                    ov_state.ts_ns = ts_ns
                    ov_state.fps = self._fps_ema
                    self._raw_pos[:] = (ov_state.px, ov_state.py, ov_state.pz)
                    self._state = ov_state
                    return self._state

            q_curr = self.pose_ring.lookup_quat(ts_ns)
            if q_curr is None:
                q_curr = (1.0, 0.0, 0.0, 0.0)
            gyro_rate = self.pose_ring.estimate_angular_rate(self._prev_ts_ns, ts_ns)

            # First frame or post-dark recovery: seed corners
            if self._prev_gray is None or self._prev_pts is None or len(self._prev_pts) < 4:
                pts = self._detect_features(gray)
                n_pts = 0 if pts is None else len(pts)
                self._prev_gray = gray
                self._prev_pts = pts
                self._prev_ts_ns = ts_ns
                self._prev_quat = q_curr
                if n_pts < self.low_feature_min_inliers:
                    if self._low_feature_since_s is None:
                        self._low_feature_since_s = t_s
                    if (t_s - self._low_feature_since_s) > self.low_feature_timeout_s:
                        return self._enter_fallback_locked("low_features", dt, luma01, n_pts, gyro_rate, ts_ns)
                else:
                    self._low_feature_since_s = None
                px, py, pz = self.kf.output_pos()
                self._state = VioPoseState(
                    px=px,
                    py=py,
                    pz=pz,
                    tracking=n_pts >= self.low_feature_min_inliers,
                    fallback_reason="",
                    inliers=n_pts,
                    luma01=luma01,
                    median_derot_flow_px=0.0,
                    gyro_rate_rad_s=gyro_rate,
                    stationary_lock=False,
                    yaw_bias_deg=self._yaw_bias_deg,
                    boundary_warn=compute_boundary_warn(px, py, pz, self.safe_radius_m, self.max_radius_m),
                    backend="lk_imu",
                    ts_ns=ts_ns,
                    fps=self._fps_ema,
                )
                return self._state

            # Sparse Lucas-Kanade optical flow
            p0 = self._prev_pts.reshape(-1, 1, 2)
            p1, status, err = cv2.calcOpticalFlowPyrLK(
                self._prev_gray,
                gray,
                p0,
                None,
                winSize=(15, 15),
                maxLevel=2,
                criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 20, 0.03),
            )

            valid_prev = np.empty((0, 2), dtype=np.float32)
            valid_curr = np.empty((0, 2), dtype=np.float32)
            if p1 is not None and status is not None:
                st_flat = status.reshape(-1) == 1
                err_flat = err.reshape(-1) < 20.0 if err is not None else np.ones(len(st_flat), dtype=bool)
                p1_2d = p1.reshape(-1, 2)
                in_bounds = (
                    np.isfinite(p1_2d[:, 0])
                    & np.isfinite(p1_2d[:, 1])
                    & (p1_2d[:, 0] >= 1.0)
                    & (p1_2d[:, 0] <= VIO_FRAME_W - 2.0)
                    & (p1_2d[:, 1] >= 1.0)
                    & (p1_2d[:, 1] <= VIO_FRAME_H - 2.0)
                )
                good = st_flat & err_flat & in_bounds
                valid_prev = self._prev_pts[good]
                valid_curr = p1_2d[good]

            # IMU rotation compensation: map curr_pts back into prev_gray orientation via K * (C * R_rel * C) * K^-1
            q_prev = self._prev_quat if self._prev_quat is not None else q_curr
            R_prev = _quat_to_rot_np(*q_prev)
            R_curr = _quat_to_rot_np(*q_curr)
            R_rel = R_prev.T @ R_curr
            R_cam_rel = _C_CAM_HEAD @ R_rel @ _C_CAM_HEAD
            H_derot = self.K @ R_cam_rel @ self.K_inv

            if len(valid_curr) > 0:
                curr_derot = cv2.perspectiveTransform(
                    valid_curr.reshape(-1, 1, 2).astype(np.float64), H_derot
                ).reshape(-1, 2)
                flow = curr_derot - valid_prev.astype(np.float64)
                tx_px, ty_px, scale_s, inliers, med_flow_px = self._fit_similarity_flow(valid_prev, flow)
            else:
                tx_px, ty_px, scale_s, inliers, med_flow_px = (0.0, 0.0, 0.0, 0, 0.0)

            # Refresh corners on current frame for next cycle
            next_pts = self._detect_features(gray)
            self._prev_gray = gray
            self._prev_pts = next_pts
            self._prev_ts_ns = ts_ns
            self._prev_quat = q_curr

            # Priority 3: Low-feature timeout -> smooth 3DoF decay
            if inliers < self.low_feature_min_inliers:
                if self._low_feature_since_s is None:
                    self._low_feature_since_s = t_s
                if (t_s - self._low_feature_since_s) > self.low_feature_timeout_s:
                    return self._enter_fallback_locked("low_features", dt, luma01, inliers, gyro_rate, ts_ns)
                # Hold briefly inside the 0.5 s grace window
                self.kf.predict(dt)
                px, py, pz = self.kf.output_pos()
                self._state = VioPoseState(
                    px=px,
                    py=py,
                    pz=pz,
                    tracking=True,
                    fallback_reason="",
                    inliers=inliers,
                    luma01=luma01,
                    median_derot_flow_px=med_flow_px,
                    gyro_rate_rad_s=gyro_rate,
                    stationary_lock=False,
                    yaw_bias_deg=self._yaw_bias_deg,
                    boundary_warn=compute_boundary_warn(px, py, pz, self.safe_radius_m, self.max_radius_m),
                    backend="lk_imu",
                    ts_ns=ts_ns,
                    fps=self._fps_ema,
                )
                return self._state

            self._low_feature_since_s = None

            # Stationary visual lock + slow yaw bias drift estimation
            # Exclude coherent radial expansion/contraction (forward/back lean has smaller px flow than lateral)
            stationary_lock = (
                med_flow_px < LOCK_MAX_DEROT_FLOW_PX
                and gyro_rate < LOCK_MAX_GYRO_RAD_S
                and inliers >= LOCK_MIN_INLIERS
                and abs(scale_s) < 0.004
            )
            fx = float(self.K[0, 0])
            fy = float(self.K[1, 1])

            if stationary_lock:
                raw_flow_x = float(np.median(valid_curr[:, 0] - valid_prev[:, 0]))
                visual_yaw_deg = -math.degrees(math.atan2(raw_flow_x, max(1.0, fx)))
                imu_yaw_deg = -math.degrees(math.atan2(R_rel[0, 2], max(1e-6, R_rel[2, 2])))
                err_deg = max(-0.5, min(0.5, imu_yaw_deg - visual_yaw_deg))
                self._yaw_bias_deg = max(-15.0, min(15.0, self._yaw_bias_deg + 0.08 * err_deg))
                d_world = np.zeros(3, dtype=np.float64)
            else:
                dx_head = -(tx_px / max(1.0, fx)) * self.assumed_depth_m
                dy_head = +(ty_px / max(1.0, fy)) * self.assumed_depth_m
                eff_s = scale_s if abs(scale_s) > 0.003 else 0.0
                dz_head = -self.assumed_depth_m * (eff_s / (1.0 + eff_s))

                d_head = np.array([dx_head, dy_head, dz_head], dtype=np.float64)
                max_step = max(0.015, min(0.12, 1.5 * dt))
                step_norm = float(np.linalg.norm(d_head))
                if step_norm > max_step:
                    d_head *= max_step / step_norm
                d_world = R_curr @ d_head

            self._raw_pos = self._clamp_seated(self._raw_pos + d_world)
            self.kf.predict(dt)
            r_var = 4.0e-6 if inliers >= 20 else 1.2e-5
            px, py, pz = self.kf.update(self._raw_pos, r_var_m2=r_var)
            px = max(-SEATED_MAX_XZ_M, min(SEATED_MAX_XZ_M, px))
            py = max(-SEATED_MAX_Y_M, min(SEATED_MAX_Y_M, py))
            pz = max(-SEATED_MAX_XZ_M, min(SEATED_MAX_XZ_M, pz))

            self._state = VioPoseState(
                px=px,
                py=py,
                pz=pz,
                tracking=True,
                fallback_reason="",
                inliers=inliers,
                luma01=luma01,
                median_derot_flow_px=med_flow_px,
                gyro_rate_rad_s=gyro_rate,
                stationary_lock=stationary_lock,
                yaw_bias_deg=self._yaw_bias_deg,
                boundary_warn=compute_boundary_warn(px, py, pz, self.safe_radius_m, self.max_radius_m),
                backend="lk_imu",
                ts_ns=ts_ns,
                fps=self._fps_ema,
            )
            return self._state

    def process_uplink(
        self,
        stream_kind: int,
        flags: int,
        seq: int,
        ts_ns: int,
        payload: bytes,
        now_s: float | None = None,
    ) -> VioPoseState | None:
        """Decode and process a `VRU1` camera packet; returns `None` if frame is corrupt/oversized."""
        del seq
        gray = decode_camera_uplink_gray(stream_kind, payload, VIO_FRAME_W, VIO_FRAME_H)
        if gray is None:
            return None
        return self.process_frame(gray, ts_ns=ts_ns, flags=flags, now_s=now_s)
