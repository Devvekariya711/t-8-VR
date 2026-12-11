"""Outside-in PC webcam 6DoF ArUco tracker, intrinsics calibrator, Kalman filter, and Peek feed."""

from __future__ import annotations

import argparse
import json
import math
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from protocol import quat_forward_angle_deg

DEFAULT_WEBCAM_CALIB_PATH = Path(__file__).resolve().with_name("webcam_calib.json")
ROOT_DIR = Path(__file__).resolve().parents[1]


@dataclass(slots=True)
class WebcamIntrinsics:
    width: int
    height: int
    camera_matrix: np.ndarray
    dist_coeffs: np.ndarray
    reproj_error_px: float = 0.0
    calibrated: bool = False

    def scaled_for(self, target_w: int, target_h: int) -> WebcamIntrinsics:
        if target_w == self.width and target_h == self.height:
            return self
        sx = target_w / float(max(1, self.width))
        sy = target_h / float(max(1, self.height))
        K = self.camera_matrix.copy()
        K[0, 0] *= sx
        K[0, 2] *= sx
        K[1, 1] *= sy
        K[1, 2] *= sy
        return WebcamIntrinsics(
            width=target_w,
            height=target_h,
            camera_matrix=K,
            dist_coeffs=self.dist_coeffs.copy(),
            reproj_error_px=self.reproj_error_px,
            calibrated=self.calibrated,
        )


def default_pinhole_intrinsics(width: int = 640, height: int = 480) -> WebcamIntrinsics:
    """Reasonable fallback pinhole intrinsics when `webcam_calib.json` is not recorded yet."""
    f = 0.90 * float(max(width, height))
    K = np.array(
        [
            [f, 0.0, width * 0.5],
            [0.0, f, height * 0.5],
            [0.0, 0.0, 1.0],
        ],
        dtype=np.float64,
    )
    return WebcamIntrinsics(
        width=width,
        height=height,
        camera_matrix=K,
        dist_coeffs=np.zeros((5, 1), dtype=np.float64),
        reproj_error_px=0.0,
        calibrated=False,
    )


def load_camera_intrinsics(
    path: Path = DEFAULT_WEBCAM_CALIB_PATH,
    width: int = 640,
    height: int = 480,
) -> WebcamIntrinsics:
    """Load saved chessboard intrinsics from `webcam_calib.json` or fall back safely."""
    if not path.is_file():
        return default_pinhole_intrinsics(width, height)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        intr = WebcamIntrinsics(
            width=int(raw["width"]),
            height=int(raw["height"]),
            camera_matrix=np.array(raw["camera_matrix"], dtype=np.float64).reshape(3, 3),
            dist_coeffs=np.array(raw["dist_coeffs"], dtype=np.float64).reshape(-1, 1),
            reproj_error_px=float(raw.get("reproj_error_px", 0.0)),
            calibrated=True,
        )
        return intr.scaled_for(width, height)
    except Exception:
        return default_pinhole_intrinsics(width, height)


def save_camera_intrinsics(intr: WebcamIntrinsics, path: Path = DEFAULT_WEBCAM_CALIB_PATH) -> None:
    payload = {
        "width": int(intr.width),
        "height": int(intr.height),
        "camera_matrix": intr.camera_matrix.tolist(),
        "dist_coeffs": intr.dist_coeffs.flatten().tolist(),
        "reproj_error_px": round(float(intr.reproj_error_px), 4),
    }
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def compute_boundary_warn(
    px: float,
    py: float,
    pz: float,
    safe_radius_m: float = 0.30,
    max_radius_m: float = 0.46,
) -> float:
    """Return `[0.0..1.0]` soft seated-boundary warning tint strength."""
    horiz = math.hypot(px, pz)
    vert_ratio = abs(py) / max(0.08, safe_radius_m * 0.72)
    r_eff = max(horiz, vert_ratio * safe_radius_m)
    if r_eff <= safe_radius_m:
        return 0.0
    span = max(0.02, max_radius_m - safe_radius_m)
    return max(0.0, min(1.0, (r_eff - safe_radius_m) / span))


class HeadPosKalmanFilter:
    """6-state `[x, y, z, vx, vy, vz]` constant-velocity Kalman filter with stationary deadband."""

    def __init__(self, q_accel: float = 0.18, deadband_m: float = 0.0012) -> None:
        self.q_accel = float(q_accel)
        self.deadband_m = float(deadband_m)
        self.x = np.zeros(6, dtype=np.float64)
        self.P = np.eye(6, dtype=np.float64) * 1e-3
        self._rest_pos = np.zeros(3, dtype=np.float64)
        self._outlier_streak = 0

    def reset(self) -> None:
        self.x.fill(0.0)
        self.P = np.eye(6, dtype=np.float64) * 1e-3
        self._rest_pos.fill(0.0)
        self._outlier_streak = 0

    def predict(self, dt: float) -> None:
        dt = max(0.001, min(0.25, float(dt)))
        F = np.eye(6, dtype=np.float64)
        F[0, 3] = dt
        F[1, 4] = dt
        F[2, 5] = dt
        self.x = F @ self.x

        dt2 = dt * dt
        dt3 = dt2 * dt * 0.5
        dt4 = dt2 * dt2 * 0.25
        q = self.q_accel
        Q = np.zeros((6, 6), dtype=np.float64)
        for i in range(3):
            Q[i, i] = dt4 * q
            Q[i, i + 3] = dt3 * q
            Q[i + 3, i] = dt3 * q
            Q[i + 3, i + 3] = dt2 * q
        self.P = F @ self.P @ F.T + Q

    def update(self, meas_xyz: np.ndarray, r_var_m2: float = 5e-6) -> tuple[float, float, float]:
        z = np.asarray(meas_xyz, dtype=np.float64).reshape(3)
        jump = float(np.linalg.norm(z - self.x[:3]))
        if jump > 0.28 and self._outlier_streak < 2:
            # Reject transient 1-frame planar PnP flip or motion-blur outlier
            self._outlier_streak += 1
            return self.output_pos()
        self._outlier_streak = 0

        H = np.zeros((3, 6), dtype=np.float64)
        H[:3, :3] = np.eye(3)
        r_xy = max(1e-8, float(r_var_m2))
        # Monocular PnP depth variance scales ~ (Z/board_width)^2 relative to lateral X/Y
        R = np.diag([r_xy, r_xy, r_xy * 8.0])

        y = z - self.x[:3]
        S = self.P[:3, :3] + R
        K = self.P[:, :3] @ np.linalg.inv(S)
        self.x = self.x + K @ y
        I_KH = np.eye(6) - K @ H
        self.P = I_KH @ self.P @ I_KH.T + K @ R @ K.T
        return self.output_pos()

    def decay_to_center(self, dt: float, tau_pos_s: float = 0.55) -> tuple[float, float, float]:
        """Gracefully return head translation toward neutral `(0, 0, 0)` when off-camera."""
        dt = max(0.001, min(0.25, float(dt)))
        k_p = math.exp(-dt / max(0.05, tau_pos_s))
        k_v = math.exp(-dt / 0.12)
        self.x[:3] *= k_p
        self.x[3:] *= k_v
        self._rest_pos[:] = self.x[:3]
        return (float(self.x[0]), float(self.x[1]), float(self.x[2]))

    def output_pos(self) -> tuple[float, float, float]:
        pos = self.x[:3]
        speed = float(np.linalg.norm(self.x[3:]))
        # Micro-hysteresis suppresses sub-millimeter webcam noise while seated still
        if speed < 0.015 and float(np.linalg.norm(pos - self._rest_pos)) < self.deadband_m:
            return (float(self._rest_pos[0]), float(self._rest_pos[1]), float(self._rest_pos[2]))
        self._rest_pos[:] = pos
        return (float(pos[0]), float(pos[1]), float(pos[2]))


@dataclass(slots=True)
class Pose6DoFState:
    px: float = 0.0
    py: float = 0.0
    pz: float = 0.0
    tracking: bool = False
    visible_markers: int = 0
    off_angle_deg: float = 0.0
    boundary_warn: float = 0.0
    fps: float = 0.0


class Aruco6DoFSolver:
    """Detects a 2x2 ArUco `DICT_4X4_50` JioDive front board and fuses 6DoF translation."""

    def __init__(
        self,
        intrinsics: WebcamIntrinsics,
        marker_len_m: float = 0.036,
        marker_sep_m: float = 0.008,
        pos_gain: float = 1.0,
        max_angle_deg: float = 55.0,
        safe_radius_m: float = 0.30,
    ) -> None:
        self.intrinsics = intrinsics
        self.marker_len_m = float(marker_len_m)
        self.marker_sep_m = float(marker_sep_m)
        self.pos_gain = float(pos_gain)
        self.max_angle_deg = float(max_angle_deg)
        self.safe_radius_m = float(safe_radius_m)

        self.dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
        params = cv2.aruco.DetectorParameters()
        params.cornerRefinementMethod = cv2.aruco.CORNER_REFINE_SUBPIX
        self.detector = cv2.aruco.ArucoDetector(self.dictionary, params)
        self.board = cv2.aruco.GridBoard((2, 2), self.marker_len_m, self.marker_sep_m, self.dictionary)

        self.kf = HeadPosKalmanFilter()
        self.ref_tvec: np.ndarray | None = None
        self.last_raw_tvec: np.ndarray | None = None
        self._last_seen_s = -1.0
        self._last_step_s = -1.0

    def recenter(self) -> None:
        """Bind neutral `(0, 0, 0)` seated center to the latest detected board position."""
        if self.last_raw_tvec is not None:
            self.ref_tvec = self.last_raw_tvec.copy()
        else:
            self.ref_tvec = None
        self.kf.reset()

    def solve_frame(
        self,
        frame_bgr: np.ndarray,
        now_s: float,
        imu_quat: tuple[float, float, float, float] = (1.0, 0.0, 0.0, 0.0),
    ) -> Pose6DoFState:
        dt = 1.0 / 30.0 if self._last_step_s < 0 else max(0.001, min(0.25, now_s - self._last_step_s))
        self._last_step_s = now_s

        off_angle = quat_forward_angle_deg(*imu_quat)
        if off_angle > self.max_angle_deg:
            # Looking > 55° off-camera: ignore noisy grazing edges & damp gracefully to 3DoF center
            px, py, pz = self.kf.decay_to_center(dt)
            return Pose6DoFState(
                px=px,
                py=py,
                pz=pz,
                tracking=False,
                visible_markers=0,
                off_angle_deg=off_angle,
                boundary_warn=compute_boundary_warn(px, py, pz, self.safe_radius_m),
            )

        gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY) if frame_bgr.ndim == 3 else frame_bgr
        corners, ids, _ = self.detector.detectMarkers(gray)
        visible = 0
        raw_t: np.ndarray | None = None

        if ids is not None and len(ids) > 0:
            # Restrict to board marker IDs 0..3 so stray background squares don't corrupt PnP
            keep = [(c, id_val) for c, id_val in zip(corners, ids.flatten()) if 0 <= int(id_val) < 4]
            visible = len(keep)
            if visible > 0:
                filt_corners = [item[0] for item in keep]
                filt_ids = np.array([[item[1]] for item in keep], dtype=np.int32)
                obj_pts, img_pts = self.board.matchImagePoints(filt_corners, filt_ids)
                if obj_pts is not None and len(obj_pts) >= 4:
                    ok, _rvec, tvec = cv2.solvePnP(
                        obj_pts,
                        img_pts,
                        self.intrinsics.camera_matrix,
                        self.intrinsics.dist_coeffs,
                        flags=cv2.SOLVEPNP_SQPNP,
                    )
                    if ok:
                        tv = tvec.reshape(3).astype(np.float64)
                        if 0.15 <= tv[2] <= 2.50:
                            raw_t = tv

        if raw_t is not None:
            self.last_raw_tvec = raw_t
            self._last_seen_s = now_s
            if self.ref_tvec is None:
                self.ref_tvec = raw_t.copy()

            # Camera faces user: marker moving left in image (-X_cam) means user leaned right (+X_vr);
            # marker moving up (-Y_cam) means user moved up (+Y_vr); closer marker (-Z_cam) leans forward (-Z_vr).
            dx = -(raw_t[0] - self.ref_tvec[0]) * self.pos_gain
            dy = -(raw_t[1] - self.ref_tvec[1]) * self.pos_gain
            dz = +(raw_t[2] - self.ref_tvec[2]) * self.pos_gain

            meas = np.array(
                [
                    max(-0.42, min(0.42, dx)),
                    max(-0.28, min(0.28, dy)),
                    max(-0.42, min(0.42, dz)),
                ],
                dtype=np.float64,
            )
            self.kf.predict(dt)
            r_var = 2.5e-6 if visible >= 3 else (5.0e-6 if visible == 2 else 1.2e-5)
            px, py, pz = self.kf.update(meas, r_var_m2=r_var)
            return Pose6DoFState(
                px=px,
                py=py,
                pz=pz,
                tracking=True,
                visible_markers=visible,
                off_angle_deg=off_angle,
                boundary_warn=compute_boundary_warn(px, py, pz, self.safe_radius_m),
            )

        # No marker currently detected -> hold briefly or smoothly center-damp to 3DoF
        if self._last_seen_s < 0.0 or (now_s - self._last_seen_s) > 0.25:
            px, py, pz = self.kf.decay_to_center(dt)
        else:
            self.kf.predict(dt)
            px, py, pz = self.kf.output_pos()
        return Pose6DoFState(
            px=px,
            py=py,
            pz=pz,
            tracking=False,
            visible_markers=0,
            off_angle_deg=off_angle,
            boundary_warn=compute_boundary_warn(px, py, pz, self.safe_radius_m),
        )


class WebcamService:
    """Single shared laptop webcam reader feeding both 6DoF ArUco tracking and Peek passthrough."""

    def __init__(
        self,
        cam_index: int = 0,
        track_6dof: bool = False,
        peek_enabled: bool = False,
        pos_gain: float = 1.0,
        marker_len_m: float = 0.036,
        marker_sep_m: float = 0.008,
        calib_path: Path = DEFAULT_WEBCAM_CALIB_PATH,
    ) -> None:
        self.cam_index = int(cam_index)
        self.track_6dof = bool(track_6dof)
        self.peek_enabled = bool(peek_enabled)
        self.calib_path = calib_path
        self.pos_gain = float(pos_gain)
        self.marker_len_m = float(marker_len_m)
        self.marker_sep_m = float(marker_sep_m)

        self._lock = threading.Lock()
        self._imu_quat: tuple[float, float, float, float] = (1.0, 0.0, 0.0, 0.0)
        self._state = Pose6DoFState()
        self._peek_seq = 0
        self._peek_w = 0
        self._peek_h = 0
        self._peek_rgb = b""
        self._recenter_req = False

        self._stop_ev = threading.Event()
        self._thread: threading.Thread | None = None
        self.camera_ok = False
        self.solver: Aruco6DoFSolver | None = None

    def set_modes(self, track_6dof: bool | None = None, peek_enabled: bool | None = None) -> None:
        need_start = False
        need_stop = False
        with self._lock:
            if track_6dof is not None:
                self.track_6dof = bool(track_6dof)
                if not self.track_6dof:
                    self._state = Pose6DoFState()
            if peek_enabled is not None:
                self.peek_enabled = bool(peek_enabled)
            active = self.track_6dof or self.peek_enabled
            running = self._thread is not None and self._thread.is_alive()
            if active and not running:
                need_start = True
            elif not active and running:
                need_stop = True
        if need_start:
            self.start()
        elif need_stop:
            self.stop()

    def start(self) -> bool:
        if self._thread is not None and self._thread.is_alive():
            return self.camera_ok
        if not (self.track_6dof or self.peek_enabled):
            return False
        self._stop_ev.clear()
        ready = threading.Event()
        self._thread = threading.Thread(target=self._run_loop, args=(ready,), name="Webcam6DoF", daemon=True)
        self._thread.start()
        ready.wait(timeout=3.0)
        return self.camera_ok

    def stop(self) -> None:
        self._stop_ev.set()
        t = self._thread
        if t is not None and t.is_alive():
            t.join(timeout=2.0)
        self._thread = None
        self.camera_ok = False
        with self._lock:
            self._state = Pose6DoFState()

    def update_imu_quat(self, qw: float, qx: float, qy: float, qz: float) -> None:
        with self._lock:
            self._imu_quat = (qw, qx, qy, qz)

    def recenter(self) -> None:
        with self._lock:
            self._recenter_req = True

    def get_pose_state(self) -> Pose6DoFState:
        with self._lock:
            s = self._state
            return Pose6DoFState(
                px=s.px,
                py=s.py,
                pz=s.pz,
                tracking=s.tracking,
                visible_markers=s.visible_markers,
                off_angle_deg=s.off_angle_deg,
                boundary_warn=s.boundary_warn,
                fps=s.fps,
            )

    def get_latest_peek_rgb(self) -> tuple[int, int, int, bytes] | None:
        with self._lock:
            if not self.peek_enabled or self._peek_seq == 0 or not self._peek_rgb:
                return None
            return (self._peek_seq, self._peek_w, self._peek_h, self._peek_rgb)

    def _run_loop(self, ready: threading.Event) -> None:
        backend = cv2.CAP_DSHOW if os.name == "nt" else cv2.CAP_ANY
        cap = cv2.VideoCapture(self.cam_index, backend)
        if cap.isOpened():
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
            cap.set(cv2.CAP_PROP_FPS, 30)
            self.camera_ok = True
        else:
            self.camera_ok = False
        ready.set()
        if not self.camera_ok:
            print("[webcam] WARNING: could not open PC webcam (index 0)")
            return

        actual_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 640)
        actual_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 480)
        intr = load_camera_intrinsics(self.calib_path, actual_w, actual_h)
        solver = Aruco6DoFSolver(
            intrinsics=intr,
            marker_len_m=self.marker_len_m,
            marker_sep_m=self.marker_sep_m,
            pos_gain=self.pos_gain,
        )
        self.solver = solver
        print(
            f"[webcam] active {actual_w}x{actual_h} "
            f"({'calibrated' if intr.calibrated else 'pinhole fallback'} | marker={self.marker_len_m*1000:.0f}mm)"
        )

        fps_t0 = time.perf_counter()
        fps_n = 0
        fps_val = 0.0
        try:
            while not self._stop_ev.is_set():
                ok, frame_bgr = cap.read()
                if not ok or frame_bgr is None:
                    time.sleep(0.01)
                    continue
                now_s = time.perf_counter()
                fps_n += 1
                if (now_s - fps_t0) >= 1.0:
                    fps_val = fps_n / (now_s - fps_t0)
                    fps_n = 0
                    fps_t0 = now_s

                with self._lock:
                    q = self._imu_quat
                    do_6dof = self.track_6dof
                    do_peek = self.peek_enabled
                    want_rec = self._recenter_req
                    self._recenter_req = False

                if want_rec:
                    solver.recenter()

                st = solver.solve_frame(frame_bgr, now_s, q) if do_6dof else Pose6DoFState()
                st.fps = fps_val

                peek_data: bytes | None = None
                ph, pw = frame_bgr.shape[:2]
                if do_peek:
                    # Horizontal mirror flip so right-side desk items appear on right side of Peek window
                    rgb = cv2.cvtColor(cv2.flip(frame_bgr, 1), cv2.COLOR_BGR2RGB)
                    peek_data = rgb.tobytes()

                with self._lock:
                    self._state = st
                    if peek_data is not None:
                        self._peek_seq += 1
                        self._peek_w = pw
                        self._peek_h = ph
                        self._peek_rgb = peek_data
        finally:
            cap.release()


def generate_aruco_board_png(
    out_path: Path = ROOT_DIR / "aruco_jiodive_board.png",
    marker_mm: float = 36.0,
    sep_mm: float = 8.0,
    dpi: int = 300,
) -> Path:
    """Render an exact-scale 300 DPI printable 2x2 ArUco `DICT_4X4_50` board + scale bar."""
    px_per_mm = dpi / 25.4
    board_mm = marker_mm * 2.0 + sep_mm
    board_px = int(round(board_mm * px_per_mm))
    margin_px = int(round(12.0 * px_per_mm))

    d = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
    gb = cv2.aruco.GridBoard((2, 2), marker_mm * 0.001, sep_mm * 0.001, d)
    board_img = gb.generateImage((board_px, board_px), marginSize=0)

    canvas_h = board_px + margin_px * 2 + int(round(22.0 * px_per_mm))
    canvas_w = board_px + margin_px * 2
    canvas = np.full((canvas_h, canvas_w, 3), 255, dtype=np.uint8)
    canvas[margin_px : margin_px + board_px, margin_px : margin_px + board_px] = cv2.cvtColor(
        board_img, cv2.COLOR_GRAY2BGR
    )

    # Scale check bar matching exact board_mm width so printing at 100% scale is easily verifiable
    bar_y = margin_px + board_px + int(round(9.0 * px_per_mm))
    cv2.line(canvas, (margin_px, bar_y), (margin_px + board_px, bar_y), (0, 0, 0), 3)
    cv2.line(canvas, (margin_px, bar_y - 12), (margin_px, bar_y + 12), (0, 0, 0), 3)
    cv2.line(canvas, (margin_px + board_px, bar_y - 12), (margin_px + board_px, bar_y + 12), (0, 0, 0), 3)
    cv2.putText(
        canvas,
        f"t-8-VR JioDive ArUco 4x4 (0..3) | Measure bar = {board_mm:.0f} mm ({marker_mm:.0f}mm markers)",
        (margin_px, bar_y + 34),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.55,
        (0, 0, 0),
        2,
        cv2.LINE_AA,
    )
    cv2.imwrite(str(out_path), canvas)
    return out_path


def generate_chessboard_png(
    out_path: Path = ROOT_DIR / "aruco_chessboard_calib.png",
    cols: int = 9,
    rows: int = 6,
    square_mm: float = 22.0,
    dpi: int = 300,
) -> Path:
    """Render a printable 9x6 inner-corner (10x7 square) camera calibration chessboard."""
    px_per_mm = dpi / 25.4
    sq_px = int(round(square_mm * px_per_mm))
    w_sq, h_sq = cols + 1, rows + 1
    margin = int(round(10.0 * px_per_mm))
    img = np.full((h_sq * sq_px + 2 * margin, w_sq * sq_px + 2 * margin), 255, dtype=np.uint8)
    for r in range(h_sq):
        for c in range(w_sq):
            if (r + c) % 2 == 0:
                y0 = margin + r * sq_px
                x0 = margin + c * sq_px
                img[y0 : y0 + sq_px, x0 : x0 + sq_px] = 0
    cv2.imwrite(str(out_path), img)
    return out_path


def calibrate_webcam_interactive(
    cam_index: int = 0,
    out_path: Path = DEFAULT_WEBCAM_CALIB_PATH,
    board_cols: int = 9,
    board_rows: int = 6,
    square_mm: float = 22.0,
    target_samples: int = 14,
) -> WebcamIntrinsics | None:
    """Capture `target_samples` chessboard views from live webcam and save `webcam_calib.json`."""
    backend = cv2.CAP_DSHOW if os.name == "nt" else cv2.CAP_ANY
    cap = cv2.VideoCapture(cam_index, backend)
    if not cap.isOpened():
        print("[calib-cam] Error: could not open webcam.")
        return None
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)

    objp = np.zeros((board_cols * board_rows, 3), np.float32)
    objp[:, :2] = np.mgrid[0:board_cols, 0:board_rows].T.reshape(-1, 2) * (square_mm * 0.001)
    obj_pts: list[np.ndarray] = []
    img_pts: list[np.ndarray] = []
    criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 30, 0.001)

    print(f"[calib-cam] Hold 9x6 chessboard in front of webcam. Press SPACE to capture ({target_samples} poses), Q to finish/cancel.")
    img_size = (640, 480)
    try:
        while len(obj_pts) < target_samples:
            ok, frame = cap.read()
            if not ok:
                continue
            h, w = frame.shape[:2]
            img_size = (w, h)
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            found, corners = cv2.findChessboardCorners(gray, (board_cols, board_rows), None)
            vis = frame.copy()
            if found:
                refined = cv2.cornerSubPix(gray, corners, (11, 11), (-1, -1), criteria)
                cv2.drawChessboardCorners(vis, (board_cols, board_rows), refined, True)
            cv2.putText(
                vis,
                f"Samples: {len(obj_pts)}/{target_samples} | SPACE=capture | Q=quit",
                (14, 28),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.6,
                (0, 255, 255) if found else (180, 180, 255),
                2,
            )
            cv2.imshow("t-8-VR Webcam Intrinsics Calibration", vis)
            key = cv2.waitKey(20) & 0xFF
            if key == ord(" ") and found:
                obj_pts.append(objp)
                img_pts.append(refined)
                print(f"[calib-cam] captured sample {len(obj_pts)}/{target_samples}")
            elif key in (ord("q"), 27):
                break
    finally:
        cap.release()
        cv2.destroyAllWindows()

    if len(obj_pts) < 6:
        print("[calib-cam] Not enough samples (<6); calibration skipped.")
        return None

    rms, K, dist, _rvecs, _tvecs = cv2.calibrateCamera(obj_pts, img_pts, img_size, None, None)
    intr = WebcamIntrinsics(
        width=img_size[0],
        height=img_size[1],
        camera_matrix=K,
        dist_coeffs=dist,
        reproj_error_px=float(rms),
        calibrated=True,
    )
    save_camera_intrinsics(intr, out_path)
    print(f"[calib-cam] saved {out_path} (RMS reprojection error = {rms:.3f} px)")
    return intr


def main() -> int:
    parser = argparse.ArgumentParser(description="t-8-VR outside-in webcam ArUco target & calibration utilities")
    parser.add_argument("--print-markers", action="store_true", help="Generate printable JioDive ArUco & chessboard PNGs")
    parser.add_argument("--calibrate-cam", action="store_true", help="Run interactive webcam chessboard calibration")
    parser.add_argument("--cam-index", type=int, default=0, help="Webcam index (default: 0)")
    parser.add_argument("--marker-mm", type=float, default=36.0, help="Printed single ArUco square width in mm (default: 36)")
    args = parser.parse_args()

    if args.print_markers or not args.calibrate_cam:
        board_png = generate_aruco_board_png(marker_mm=args.marker_mm)
        chess_png = generate_chessboard_png()
        print(f"[webcam] Generated JioDive front-cover target: {board_png}")
        print(f"[webcam] Generated chessboard calibration target: {chess_png}")
        print(
            "[webcam] Tip (OpenTrack prototype first): OpenTrack ArUco tracker uses DICT_4X4_50, 80mm board/36mm markers -> "
            "or run `server.py --6dof` directly once printed at 100% scale."
        )
    if args.calibrate_cam:
        calibrate_webcam_interactive(cam_index=args.cam_index)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
