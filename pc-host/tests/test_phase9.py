"""Tests for Phase 9: Outside-In Webcam ArUco 6DoF, <2mm Jitter, >55deg Fallback, Peek, and Boundary."""

from __future__ import annotations

import math
import socket
import struct
import sys
import threading
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gaze_input import GazeMouseController  # noqa: E402
from opentrack_bridge import OPENTRACK_STRUCT, OpenTrackSender  # noqa: E402
from protocol import INPUT_ACTION_PEEK, InputPacket, quat_forward_angle_deg  # noqa: E402
from server import ContentState, apply_projection_layout, handle_input_packet  # noqa: E402
from steamvr_bridge import POSE_SHM_STRUCT, SteamVRBridge  # noqa: E402
from stereo_renderer import StereoTestRenderer  # noqa: E402
from webcam_6dof import (  # noqa: E402
    Aruco6DoFSolver,
    WebcamIntrinsics,
    compute_boundary_warn,
    default_pinhole_intrinsics,
    generate_aruco_board_png,
    generate_chessboard_png,
    load_camera_intrinsics,
    save_camera_intrinsics,
)


def _render_projected_board_frame(
    intr: WebcamIntrinsics,
    solver: Aruco6DoFSolver,
    tx_m: float,
    ty_m: float,
    tz_m: float,
    rng: np.random.Generator,
    pixel_noise_std: float = 0.0,
) -> np.ndarray:
    """Synthesize a crisp 640x480 webcam view of the 2x2 ArUco board at `(tx_m, ty_m, tz_m)`."""
    w, h = intr.width, intr.height
    board_px = 400
    board_gray = solver.board.generateImage((board_px, board_px), marginSize=0)
    board_m = solver.marker_len_m * 2.0 + solver.marker_sep_m
    half_b = board_m * 0.5

    # Local planar board corners in OpenCV camera frame (+X right, +Y down)
    obj_corners = np.array(
        [
            [-half_b, -half_b, 0.0],
            [half_b, -half_b, 0.0],
            [half_b, half_b, 0.0],
            [-half_b, half_b, 0.0],
        ],
        dtype=np.float64,
    )
    rvec = np.zeros((3, 1), dtype=np.float64)
    tvec = np.array([[tx_m], [ty_m], [tz_m]], dtype=np.float64)
    img_pts, _ = cv2.projectPoints(obj_corners, rvec, tvec, intr.camera_matrix, intr.dist_coeffs)
    dst_quad = img_pts.reshape(4, 2).astype(np.float32)
    if pixel_noise_std > 0.0:
        dst_quad += rng.normal(0.0, pixel_noise_std, size=dst_quad.shape).astype(np.float32)

    src_quad = np.array(
        [
            [0.0, 0.0],
            [float(board_px - 1), 0.0],
            [float(board_px - 1), float(board_px - 1)],
            [0.0, float(board_px - 1)],
        ],
        dtype=np.float32,
    )
    H = cv2.getPerspectiveTransform(src_quad, dst_quad)
    warped = cv2.warpPerspective(board_gray, H, (w, h), borderValue=245)
    return cv2.cvtColor(warped, cv2.COLOR_GRAY2BGR)


def test_webcam_aruco_6dof_idle_jitter_under_2mm_and_tracking() -> None:
    intr = default_pinhole_intrinsics(640, 480)
    solver = Aruco6DoFSolver(intrinsics=intr, marker_len_m=0.036, marker_sep_m=0.008)
    rng = np.random.default_rng(42)

    # Neutral seated pose at 50 cm distance
    base_frame = _render_projected_board_frame(intr, solver, 0.0, 0.0, 0.50, rng, 0.0)
    st0 = solver.solve_frame(base_frame, 1.0, (1.0, 0.0, 0.0, 0.0))
    assert st0.tracking is True and st0.visible_markers == 4

    # Measure 45 idle noisy frames (+/- 0.25 px corner jitter at 50cm): RMS must stay < 2.0 mm
    xs, ys, zs = [], [], []
    for i in range(45):
        fr = _render_projected_board_frame(intr, solver, 0.0, 0.0, 0.50, rng, pixel_noise_std=0.25)
        st = solver.solve_frame(fr, 1.0 + (i + 1) / 30.0, (1.0, 0.0, 0.0, 0.0))
        assert st.tracking is True
        xs.append(st.px)
        ys.append(st.py)
        zs.append(st.pz)

    rms_x_mm = float(np.std(xs)) * 1000.0
    rms_y_mm = float(np.std(ys)) * 1000.0
    rms_z_mm = float(np.std(zs)) * 1000.0
    print(f"\n[6dof-jitter] idle@50cm RMS mm: x={rms_x_mm:.3f} y={rms_y_mm:.3f} z={rms_z_mm:.3f}")
    assert rms_x_mm < 2.0 and rms_y_mm < 2.0 and rms_z_mm < 2.0

    # Lean RIGHT (+0.10m VR -> camera sees -0.10m X) & FORWARD (-0.12m VR -> camera sees 0.38m Z)
    for k in range(35):
        fr = _render_projected_board_frame(intr, solver, -0.10, 0.0, 0.38, rng, pixel_noise_std=0.15)
        st = solver.solve_frame(fr, 3.0 + k / 30.0, (1.0, 0.0, 0.0, 0.0))
    assert st.px > 0.075
    assert st.pz < -0.09


def test_webcam_6dof_off_angle_55_deg_fallback_and_boundary() -> None:
    intr = default_pinhole_intrinsics(640, 480)
    solver = Aruco6DoFSolver(intrinsics=intr, max_angle_deg=55.0, safe_radius_m=0.30)
    rng = np.random.default_rng(7)

    # First converge to a real offset (0.14m right)
    f0 = _render_projected_board_frame(intr, solver, 0.0, 0.0, 0.50, rng)
    solver.solve_frame(f0, 0.0)
    for i in range(25):
        f1 = _render_projected_board_frame(intr, solver, -0.14, 0.0, 0.50, rng)
        st_in = solver.solve_frame(f1, (i + 1) / 30.0, (1.0, 0.0, 0.0, 0.0))
    assert st_in.px > 0.10 and st_in.tracking is True

    # Rotate head yaw > 55 deg (65 deg around +Y) -> must disable camera updates and center-damp smoothly to 3DoF
    ang = math.radians(65.0) * 0.5
    q_65 = (math.cos(ang), 0.0, math.sin(ang), 0.0)
    assert quat_forward_angle_deg(*q_65) > 55.0

    for j in range(30):
        st_off = solver.solve_frame(f1, 1.0 + j / 30.0, q_65)
        assert st_off.tracking is False
    assert abs(st_off.px) < abs(st_in.px) * 0.35

    # Boundary warning score
    assert compute_boundary_warn(0.10, 0.0, -0.15, safe_radius_m=0.30) == 0.0
    assert compute_boundary_warn(0.38, 0.0, 0.0, safe_radius_m=0.30, max_radius_m=0.46) > 0.45
    assert compute_boundary_warn(0.55, 0.0, 0.0, safe_radius_m=0.30, max_radius_m=0.46) == 1.0


def test_stereo_renderer_6dof_parallax_peek_and_boundary() -> None:
    renderer = StereoTestRenderer(width=1280, height=720, fov_y_deg=110.0)
    try:
        apply_projection_layout(renderer, "scene", "flat")
        y0 = np.empty((720, 1280), dtype=np.uint8)
        uv0 = np.empty((360, 1280), dtype=np.uint8)
        y1 = np.empty((720, 1280), dtype=np.uint8)
        uv1 = np.empty((360, 1280), dtype=np.uint8)
        y2 = np.empty((720, 1280), dtype=np.uint8)
        uv2 = np.empty((360, 1280), dtype=np.uint8)

        renderer.render_nv12((1.0, 0.0, 0.0, 0.0), 0.0, y0, uv0, pos_xyz=(0.0, 0.0, 0.0))
        renderer.render_nv12((1.0, 0.0, 0.0, 0.0), 0.0, y1, uv1, pos_xyz=(0.25, 0.0, -0.35))
        assert float(np.abs(y1.astype(np.int32) - y0.astype(np.int32)).mean()) > 4.0

        # Upload bright Webcam Peek frame + seated boundary tint -> must alter center & edge pixels cleanly
        peek_rgb = np.full((240, 320, 3), (40, 210, 190), dtype=np.uint8)
        renderer.upload_peek_rgb(320, 240, peek_rgb.tobytes())
        renderer.boundary_warn = 0.85
        renderer.render_nv12((1.0, 0.0, 0.0, 0.0), 0.0, y2, uv2, pos_xyz=(0.0, 0.0, 0.0))
        diff_ov = np.abs(y2.astype(np.int32) - y0.astype(np.int32))
        assert int(diff_ov[320:400, 280:360].mean()) > 40  # Peek center window active
        assert int(diff_ov[5:20, 5:20].max()) > 10        # Peripheral boundary tint / dimming active
    finally:
        renderer.close()


def test_steamvr_shm_opentrack_and_input_peek_dispatch() -> None:
    bridge = SteamVRBridge()
    bridge.open()
    try:
        bridge.write_pose(1.0, 0.0, 0.0, 0.0, px=0.12, py=-0.05, pz=-0.18, has_6dof=True)
        assert bridge._pose_mm is not None
        bridge._pose_mm.seek(0)
        unpacked = POSE_SHM_STRUCT.unpack(bridge._pose_mm.read(POSE_SHM_STRUCT.size))
        px, py, pz, flags = unpacked[9], unpacked[10], unpacked[11], unpacked[12]
        assert math.isclose(px, 0.12, abs_tol=1e-5)
        assert math.isclose(py, -0.05, abs_tol=1e-5)
        assert math.isclose(pz, -0.18, abs_tol=1e-5)
        assert flags == 1
    finally:
        bridge.close()

    # OpenTrack 6DoF UDP packet in centimeters
    rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    rx.bind(("127.0.0.1", 0))
    port = rx.getsockname()[1]
    sender = OpenTrackSender(host="127.0.0.1", port=port, enabled=True)
    try:
        sender.send_quat(1.0, 0.0, 0.0, 0.0, pos_x_m=0.12, pos_y_m=-0.05, pos_z_m=-0.18)
        raw, _ = rx.recvfrom(64)
        x_cm, y_cm, z_cm, yaw, pitch, roll = OPENTRACK_STRUCT.unpack(raw)
        assert math.isclose(x_cm, 12.0, abs_tol=1e-5)
        assert math.isclose(y_cm, -5.0, abs_tol=1e-5)
        assert math.isclose(z_cm, -18.0, abs_tol=1e-5)
        assert abs(yaw) < 1e-4 and abs(pitch) < 1e-4 and abs(roll) < 1e-4
    finally:
        sender.close()
        rx.close()

    # INPUT_ACTION_PEEK toggles peek_enabled cleanly
    content = ContentState(mode="desktop")
    gaze = GazeMouseController(enabled=False)
    lock = threading.Lock()
    handle_input_packet(InputPacket(1, INPUT_ACTION_PEEK, 1, flags=0), lock, content, gaze)
    assert content.peek_enabled is True
    handle_input_packet(InputPacket(2, INPUT_ACTION_PEEK, 2, flags=0), lock, content, gaze)
    assert content.peek_enabled is False


def test_marker_generation_calibration_io_and_launcher(tmp_path: Path, monkeypatch) -> None:
    board_png = generate_aruco_board_png(tmp_path / "aruco.png")
    chess_png = generate_chessboard_png(tmp_path / "chess.png")
    assert board_png.is_file() and chess_png.is_file()

    # Verify printed ArUco board is reliably detected by OpenCV detector
    img = cv2.imread(str(board_png))
    d = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
    det = cv2.aruco.ArucoDetector(d, cv2.aruco.DetectorParameters())
    _, ids, _ = det.detectMarkers(img)
    assert ids is not None and set(ids.flatten().tolist()) == {0, 1, 2, 3}

    # Verify intrinsics save/load + resolution scaling
    calib_file = tmp_path / "webcam_calib.json"
    orig = default_pinhole_intrinsics(640, 480)
    orig.reproj_error_px = 0.42
    orig.calibrated = True
    save_camera_intrinsics(orig, calib_file)
    loaded = load_camera_intrinsics(calib_file, width=1280, height=960)
    assert loaded.calibrated is True
    assert math.isclose(loaded.camera_matrix[0, 0], orig.camera_matrix[0, 0] * 2.0, abs_tol=1e-4)

    # Verify Launcher constructs cleanly with Phase 9 controls
    import tkinter as tk
    import launcher

    monkeypatch.setattr(launcher.LauncherApp, "start_stream", lambda self: None)
    root = tk.Tk()
    root.withdraw()
    try:
        app = launcher.LauncherApp(root)
        root.update_idletasks()
        assert app.dof6_var.get() is False
        assert app.peek_var.get() is False
        app.dof6_var.set(True)
        app.peek_var.set(True)
        assert app.dof6_var.get() is True and app.peek_var.get() is True
        app.on_close()
    finally:
        try:
            root.destroy()
        except Exception:
            pass
