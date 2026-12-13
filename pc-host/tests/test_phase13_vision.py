"""Phase 13 M2B unit tests: Hand-Pinch Ray & Phone VIO 6DoF."""

from __future__ import annotations

import math
import struct
import sys
import threading
from pathlib import Path

import cv2
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from hand_pinch import (  # noqa: E402
    HandPinchTracker,
    HandPinchWorker,
    MediaPipeHandDetector,
    OneEuroFilter,
    decode_camera_uplink_rgb,
)
from phone_vio_6dof import (  # noqa: E402
    OpenVinsAdapter,
    PhoneVio6DoF,
    PoseHistoryRing,
    _C_CAM_HEAD,
    _quat_to_rot_np,
    apply_yaw_bias_to_quat,
    decode_camera_uplink_gray,
)
from protocol import (  # noqa: E402
    UPLINK_KIND_CAM_GRAY8,
    UPLINK_KIND_CAM_JPEG,
    UPLINK_MAX_PAYLOAD_BYTES,
)
from webcam_6dof import compute_boundary_warn, default_pinhole_intrinsics  # noqa: E402
from window_capture import quat_to_yaw_pitch_deg  # noqa: E402


def _make_hand_landmarks(
    wrist: tuple[float, float] = (0.50, 0.80),
    middle_mcp: tuple[float, float] = (0.50, 0.60),
    thumb_tip: tuple[float, float] = (0.45, 0.50),
    index_tip: tuple[float, float] = (0.55, 0.50),
) -> list[tuple[float, float, float]]:
    lms = [(0.5, 0.5, 0.0)] * 21
    lms[0] = (wrist[0], wrist[1], 0.0)
    lms[4] = (thumb_tip[0], thumb_tip[1], 0.0)
    lms[8] = (index_tip[0], index_tip[1], 0.0)
    lms[9] = (middle_mcp[0], middle_mcp[1], 0.0)
    return lms


def _make_textured_wall(seed: int = 123, size: int = 512) -> np.ndarray:
    rng = np.random.default_rng(seed)
    tex = np.full((size, size), 128, dtype=np.uint8)
    for _ in range(180):
        x = int(rng.integers(12, size - 12))
        y = int(rng.integers(12, size - 12))
        r = int(rng.integers(4, 16))
        col = int(rng.choice([30, 60, 210, 245]))
        cv2.circle(tex, (x, y), r, col, -1)
    for _ in range(60):
        x0, y0 = int(rng.integers(0, size)), int(rng.integers(0, size))
        x1, y1 = int(rng.integers(0, size)), int(rng.integers(0, size))
        col = int(rng.choice([40, 235]))
        cv2.line(tex, (x0, y0), (x1, y1), col, 2)
    return tex


def _render_room_wall_view(
    tex: np.ndarray,
    K: np.ndarray,
    quat: tuple[float, float, float, float],
    head_pos_world: tuple[float, float, float] = (0.0, 0.0, 0.0),
    wall_z_world: float = -1.8,
    wall_half_extent_m: float = 2.5,
    out_w: int = 160,
    out_h: int = 120,
) -> np.ndarray:
    """Render a planar textured wall at `z = wall_z_world` seen from `(head_pos_world, quat)`."""
    R_head = _quat_to_rot_np(*quat)
    pos = np.asarray(head_pos_world, dtype=np.float64)
    tsize = tex.shape[0]

    # Four corners of wall in world space (OpenGL: +X right, +Y up, -Z forward)
    wall_world = np.array(
        [
            [-wall_half_extent_m, +wall_half_extent_m, wall_z_world],
            [+wall_half_extent_m, +wall_half_extent_m, wall_z_world],
            [+wall_half_extent_m, -wall_half_extent_m, wall_z_world],
            [-wall_half_extent_m, -wall_half_extent_m, wall_z_world],
        ],
        dtype=np.float64,
    )
    src_pts = np.array(
        [[0.0, 0.0], [tsize - 1.0, 0.0], [tsize - 1.0, tsize - 1.0], [0.0, tsize - 1.0]],
        dtype=np.float32,
    )
    dst_pts = np.zeros((4, 2), dtype=np.float32)
    for i in range(4):
        p_head = R_head.T @ (wall_world[i] - pos)
        p_cam = _C_CAM_HEAD @ p_head
        uvw = K @ p_cam
        dst_pts[i, 0] = uvw[0] / uvw[2]
        dst_pts[i, 1] = uvw[1] / uvw[2]

    H = cv2.getPerspectiveTransform(src_pts, dst_pts)
    return cv2.warpPerspective(tex, H, (out_w, out_h), flags=cv2.INTER_LINEAR, borderValue=120)


# ---------------------------------------------------------------------------
# Hand-Pinch Tests
# ---------------------------------------------------------------------------


def test_mediapipe_missing_fallback_clean(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import importlib

    orig_import = importlib.import_module

    def _fail_import(name: str, *args, **kwargs):
        if name == "mediapipe":
            raise ModuleNotFoundError("No module named 'mediapipe'")
        return orig_import(name, *args, **kwargs)

    monkeypatch.setattr(importlib, "import_module", _fail_import)
    det = MediaPipeHandDetector()
    assert det.available is False
    dummy_rgb = np.zeros((120, 160, 3), dtype=np.uint8)
    assert det.detect(dummy_rgb) is None

    tracker = HandPinchTracker(detector=det)
    assert tracker.available is False
    st = tracker.process_frame(dummy_rgb, now_s=1.0)
    assert st.detected is False
    assert st.pinched is False

    worker = HandPinchWorker(detector=det)
    assert worker.available is False
    assert worker.start() is False
    assert worker.submit_frame(dummy_rgb) is False
    worker.stop()

    # Verify MediaPipeHandDetector extracts normalized landmarks when mediapipe is present
    class _FakeLandmark:
        def __init__(self, x: float, y: float, z: float = 0.0) -> None:
            self.x, self.y, self.z = x, y, z

    class _FakeHands:
        def process(self, _rgb):
            hand = type("Hand", (), {"landmark": [_FakeLandmark(0.5, 0.5)] * 21})()
            return type("Res", (), {"multi_hand_landmarks": [hand]})()

        def close(self) -> None:
            pass

    fake_mp = type(
        "FakeMP",
        (),
        {"solutions": type("Solutions", (), {"hands": type("HandsMod", (), {"Hands": lambda **_kw: _FakeHands()})})},
    )()
    monkeypatch.setattr(
        importlib,
        "import_module",
        lambda name, *a, **kw: fake_mp if name == "mediapipe" else orig_import(name, *a, **kw),
    )
    det_ok = MediaPipeHandDetector()
    assert det_ok.available is True
    lms = det_ok.detect(dummy_rgb)
    assert lms is not None and len(lms) == 21
    det_ok.close()
    assert det_ok.available is False

    # Verify MediaPipe Tasks HandLandmarker backend works when `solutions` is absent
    task_file = tmp_path / "hand_landmarker.task"
    task_file.write_bytes(b"task")

    class _FakeTasksLandmarker:
        def detect(self, _mp_img):
            return type("Res", (), {"hand_landmarks": [[_FakeLandmark(0.4, 0.6)] * 21]})()

        def close(self) -> None:
            pass

    fake_tasks_mp = type(
        "FakeTasksMP",
        (),
        {
            "Image": staticmethod(lambda **_kw: object()),
            "ImageFormat": type("ImgFmt", (), {"SRGB": 1}),
            "tasks": type(
                "Tasks",
                (),
                {
                    "BaseOptions": staticmethod(lambda **_kw: object()),
                    "vision": type(
                        "Vision",
                        (),
                        {
                            "RunningMode": type("RM", (), {"IMAGE": 1}),
                            "HandLandmarkerOptions": staticmethod(lambda **_kw: object()),
                            "HandLandmarker": type(
                                "HL", (), {"create_from_options": staticmethod(lambda _o: _FakeTasksLandmarker())}
                            ),
                        },
                    ),
                },
            ),
        },
    )()
    monkeypatch.setattr(
        importlib,
        "import_module",
        lambda name, *a, **kw: fake_tasks_mp if name == "mediapipe" else orig_import(name, *a, **kw),
    )
    det_tasks = MediaPipeHandDetector(model_path=task_file)
    assert det_tasks.available is True
    assert det_tasks.backend == "tasks"
    lms_tasks = det_tasks.detect(dummy_rgb)
    assert lms_tasks is not None and len(lms_tasks) == 21
    det_tasks.close()
    assert det_tasks.available is False


def test_camera_uplink_decode_valid_and_corrupt_drop() -> None:
    # Valid GRAY8
    w, h = 16, 12
    gray_pixels = bytes(range(w * h))
    gray8_payload = struct.pack("<HH", w, h) + gray_pixels
    rgb = decode_camera_uplink_rgb(UPLINK_KIND_CAM_GRAY8, gray8_payload)
    assert rgb is not None and rgb.shape == (h, w, 3)

    vio_gray = decode_camera_uplink_gray(UPLINK_KIND_CAM_GRAY8, gray8_payload, 160, 120)
    assert vio_gray is not None and vio_gray.shape == (120, 160)

    # Valid JPEG
    src_bgr = np.full((60, 80, 3), 140, dtype=np.uint8)
    ok, enc = cv2.imencode(".jpg", src_bgr)
    assert ok
    jpeg_bytes = enc.tobytes()
    rgb_jpg = decode_camera_uplink_rgb(UPLINK_KIND_CAM_JPEG, jpeg_bytes)
    assert rgb_jpg is not None and rgb_jpg.shape == (60, 80, 3)
    gray_jpg = decode_camera_uplink_gray(UPLINK_KIND_CAM_JPEG, jpeg_bytes, 160, 120)
    assert gray_jpg is not None and gray_jpg.shape == (120, 160)

    # Corrupt / truncated / oversized / unknown kind -> return None without raising
    bad_cases = [
        (UPLINK_KIND_CAM_JPEG, b""),
        (UPLINK_KIND_CAM_JPEG, b"\xff\xd8\x00\x01corrupt_jpeg"),
        (UPLINK_KIND_CAM_JPEG, b"\xff" * (UPLINK_MAX_PAYLOAD_BYTES + 1)),
        (UPLINK_KIND_CAM_GRAY8, b"\x10\x00"),
        (UPLINK_KIND_CAM_GRAY8, struct.pack("<HH", 0, 10)),
        (UPLINK_KIND_CAM_GRAY8, struct.pack("<HH", 20, 20) + b"\x00" * 100),
        (999, jpeg_bytes),
    ]
    tracker = HandPinchTracker(detector=lambda _f: None)
    vio = PhoneVio6DoF()
    assert vio.process_uplink(UPLINK_KIND_CAM_JPEG, 0, 1, 1_000_000_000, jpeg_bytes) is not None
    for kind, payload in bad_cases:
        assert decode_camera_uplink_rgb(kind, payload) is None
        assert decode_camera_uplink_gray(kind, payload) is None
        assert tracker.process_uplink(kind, 0, 1, 1_000_000, payload) is None
        assert vio.process_uplink(kind, 0, 1, 1_000_000, payload) is None


def test_hand_pinch_hysteresis_and_absence_release() -> None:
    # hand_scale = 0.20 (wrist (0.5, 0.8) to middle_mcp (0.5, 0.6))
    tracker = HandPinchTracker(detector=lambda _f: None)

    # Frame 1: ratio = 0.30 (<= 0.34), only 1 frame -> must NOT engage yet
    lm_close = _make_hand_landmarks(thumb_tip=(0.47, 0.50), index_tip=(0.53, 0.50))  # dist=0.06 -> 0.30
    st1 = tracker.process_landmarks(lm_close, now_s=1.00)
    assert st1.detected is True
    assert math.isclose(st1.pinch_ratio, 0.30, abs_tol=1e-6)
    assert st1.pinched is False and st1.just_pressed is False

    # If a single-frame dip is interrupted by >0.34, streak resets
    lm_mid = _make_hand_landmarks(thumb_tip=(0.46, 0.50), index_tip=(0.54, 0.50))  # dist=0.08 -> 0.40
    st_mid = tracker.process_landmarks(lm_mid, now_s=1.05)
    assert st_mid.pinched is False

    # Two consecutive frames <= 0.34 -> engage on second frame
    st2a = tracker.process_landmarks(lm_close, now_s=1.10)
    assert st2a.pinched is False and st2a.just_pressed is False
    st2b = tracker.process_landmarks(lm_close, now_s=1.15)
    assert st2b.pinched is True and st2b.just_pressed is True and st2b.just_released is False

    # Hold band (0.34 < 0.42 < 0.48) -> stays pinched without re-triggering just_pressed
    lm_hold = _make_hand_landmarks(thumb_tip=(0.458, 0.50), index_tip=(0.542, 0.50))  # dist=0.084 -> 0.42
    st_hold = tracker.process_landmarks(lm_hold, now_s=1.20)
    assert st_hold.pinched is True and st_hold.just_pressed is False and st_hold.just_released is False

    # Release at >= 0.48 -> just_released=True once
    lm_open = _make_hand_landmarks(thumb_tip=(0.45, 0.50), index_tip=(0.55, 0.50))  # dist=0.10 -> 0.50
    st_rel = tracker.process_landmarks(lm_open, now_s=1.25)
    assert st_rel.pinched is False and st_rel.just_released is True
    st_after = tracker.process_landmarks(lm_open, now_s=1.30)
    assert st_after.pinched is False and st_after.just_released is False

    # Re-engage then test hand absence timeout (> 0.25 s)
    tracker.process_landmarks(lm_close, now_s=2.00)
    st_on = tracker.process_landmarks(lm_close, now_s=2.05)
    assert st_on.pinched is True

    # Brief absence <= 0.25 s holds pinch
    st_brief = tracker.process_landmarks(None, now_s=2.25)
    assert st_brief.detected is False and st_brief.pinched is True and st_brief.just_released is False

    # Absence > 0.25 s releases pinch cleanly
    st_gone = tracker.process_landmarks(None, now_s=2.31)
    assert st_gone.detected is False and st_gone.pinched is False and st_gone.just_released is True
    st_gone2 = tracker.process_landmarks(None, now_s=2.40)
    assert st_gone2.pinched is False and st_gone2.just_released is False

    # Degenerate hand scale (wrist == middle_mcp) clamped to min 0.05 without ZeroDivisionError
    lm_tiny = _make_hand_landmarks(
        wrist=(0.5, 0.5), middle_mcp=(0.5, 0.5), thumb_tip=(0.49, 0.5), index_tip=(0.51, 0.5)
    )
    st_tiny = tracker.process_landmarks(lm_tiny, now_s=3.00)
    assert math.isclose(st_tiny.pinch_ratio, 0.02 / 0.05, abs_tol=1e-6)


def test_one_euro_ray_smoothing_attenuates_jitter_and_tracks_step() -> None:
    f = OneEuroFilter(min_cutoff=1.5, beta=0.04)
    raw = []
    smoothed = []
    # High-frequency +/- 0.025 jitter at 20 Hz around 0.5
    for i in range(40):
        val = 0.5 + (0.025 if i % 2 == 0 else -0.025)
        raw.append(val)
        smoothed.append(f.filter(val, i * 0.05))
    assert float(np.std(smoothed[5:])) < float(np.std(raw[5:])) * 0.45

    # Tracker maps midpoint (nx, ny) through One-Euro(1.5, 0.04)
    tracker = HandPinchTracker(detector=lambda _f: None, min_cutoff=1.5, beta=0.04)
    st0 = tracker.process_landmarks(
        _make_hand_landmarks(thumb_tip=(0.50, 0.50), index_tip=(0.50, 0.50)), now_s=0.0
    )
    assert math.isclose(st0.u, 0.5, abs_tol=1e-6) and math.isclose(st0.v, 0.5, abs_tol=1e-6)

    for i in range(1, 20):
        st = tracker.process_landmarks(
            _make_hand_landmarks(thumb_tip=(0.78, 0.28), index_tip=(0.82, 0.32)),
            now_s=i * 0.05,
        )
    assert st.u > 0.72 and st.v < 0.36


def test_hand_pinch_worker_one_slot_mailbox_drops_stale_frames() -> None:
    first_started = threading.Event()
    release_first = threading.Event()
    seen_seqs: list[int] = []

    class _BlockingDetector:
        available = True

        def detect(self, rgb_frame: np.ndarray):
            # Encode sequence id in pixel [0, 0, 0]
            seq_id = int(rgb_frame[0, 0, 0])
            seen_seqs.append(seq_id)
            if seq_id == 1:
                first_started.set()
                release_first.wait(timeout=2.0)
            return _make_hand_landmarks(thumb_tip=(0.48, 0.50), index_tip=(0.52, 0.50))

    worker = HandPinchWorker(detector=_BlockingDetector())
    assert worker.start() is True
    try:
        def _gray8_with_tag(tag: int) -> bytes:
            px = np.full((12, 16), tag, dtype=np.uint8).tobytes()
            return struct.pack("<HH", 16, 12) + px

        # Frame 1 enters worker and blocks in detect()
        assert worker.submit_uplink(UPLINK_KIND_CAM_GRAY8, 0, 1, 100_000_000, _gray8_with_tag(1))
        assert first_started.wait(timeout=1.5)

        # Submit frames 2, 3, 4, 5 while worker is blocked on frame 1 -> 2,3,4 must be dropped
        for tag in (2, 3, 4, 5):
            assert worker.submit_uplink(UPLINK_KIND_CAM_GRAY8, 0, tag, tag * 50_000_000, _gray8_with_tag(tag))

        release_first.set()

        # Wait until frame 5 is processed
        deadline = threading.Event()
        for _ in range(100):
            st = worker.get_state()
            if st.frames_processed >= 2:
                break
            deadline.wait(0.01)

        st = worker.poll_state()
        assert seen_seqs == [1, 5]
        assert worker.dropped_frames == 3
        assert worker.processed_frames == 2
        assert st.pinched is True
        assert st.just_pressed is True
        # Subsequent poll_state() must have consumed the edge latch
        assert worker.poll_state().just_pressed is False
    finally:
        release_first.set()
        worker.stop()


# ---------------------------------------------------------------------------
# Phone VIO 6DoF Tests
# ---------------------------------------------------------------------------


def test_pose_history_ring_timestamp_matching_and_slerp() -> None:
    ring = PoseHistoryRing(maxlen=64)
    # 0 deg at t=100ms, 20 deg yaw at t=200ms, 40 deg yaw at t=300ms
    def _yaw_q(deg: float) -> tuple[float, float, float, float]:
        h = math.radians(deg) * 0.5
        return (math.cos(h), 0.0, math.sin(h), 0.0)

    ring.push(*_yaw_q(0.0), ts_ns=100_000_000)
    ring.push(*_yaw_q(20.0), ts_ns=200_000_000)
    ring.push(*_yaw_q(40.0), ts_ns=300_000_000)

    # Query timestamp halfway between 100ms and 200ms AFTER 300ms has already arrived
    q_mid = ring.lookup_quat(150_000_000)
    assert q_mid is not None
    expected = _yaw_q(10.0)
    dot = abs(sum(a * b for a, b in zip(q_mid, expected)))
    assert dot > 0.9999

    # Angular rate between 100ms and 200ms: 20 deg in 0.1s = 200 deg/s
    rate = ring.estimate_angular_rate(100_000_000, 200_000_000)
    assert math.isclose(rate, math.radians(200.0), rel_tol=1e-3)


def test_phone_vio_pure_rotation_rejection_with_delayed_frame_timestamp() -> None:
    intr = default_pinhole_intrinsics(160, 120)
    vio = PhoneVio6DoF(intrinsics=intr, assumed_depth_m=1.8)
    tex = _make_textured_wall(seed=77)

    # Rotate head through yaw (-10..+10 deg) & pitch (-5..+5 deg) with zero translation
    # AND deliver IMU samples ahead of the camera frames to verify ts_ns matching.
    n_frames = 25
    frame_period_ns = 50_000_000  # 20 fps

    def _pose_at(t_ns: int) -> tuple[float, float, float, float]:
        t = (t_ns - 1_000_000_000) * 1e-9
        yaw = math.radians(10.0) * math.sin(t * 2.5)
        pitch = math.radians(5.0) * math.cos(t * 2.0)
        cy, sy = math.cos(yaw * 0.5), math.sin(yaw * 0.5)
        cp, sp = math.cos(pitch * 0.5), math.sin(pitch * 0.5)
        # q = q_yaw * q_pitch
        return (cy * cp, cy * sp, sy * cp, -sy * sp)

    # Populate 500 Hz IMU ring covering entire interval + future samples
    total_ns = n_frames * frame_period_ns + 100_000_000
    for k in range(0, total_ns // 2_000_000 + 1):
        ts = 1_000_000_000 + k * 2_000_000
        vio.update_imu_quat(*_pose_at(ts), ts_ns=ts)

    max_err_m = 0.0
    max_med_flow = 0.0
    for i in range(n_frames):
        ts_cam = 1_000_000_000 + i * frame_period_ns
        q_true = _pose_at(ts_cam)
        gray = _render_room_wall_view(tex, intr.camera_matrix, q_true, head_pos_world=(0.0, 0.0, 0.0))
        st = vio.process_frame(gray, ts_ns=ts_cam, now_s=ts_cam * 1e-9)
        assert st.tracking is True
        if i > 0:
            max_med_flow = max(max_med_flow, st.median_derot_flow_px)
            max_err_m = max(max_err_m, math.sqrt(st.px * st.px + st.py * st.py + st.pz * st.pz))

    assert max_med_flow < 0.65
    assert max_err_m < 0.025


def test_phone_vio_lateral_vertical_and_forward_translation() -> None:
    intr = default_pinhole_intrinsics(160, 120)
    vio = PhoneVio6DoF(intrinsics=intr, assumed_depth_m=1.8)
    tex = _make_textured_wall(seed=99)
    q_id = (1.0, 0.0, 0.0, 0.0)

    def _run_motion(positions: list[tuple[float, float, float]], t0_ns: int = 1_000_000_000):
        st = None
        for idx, pos in enumerate(positions):
            ts = t0_ns + idx * 50_000_000
            vio.update_imu_quat(*q_id, ts_ns=ts)
            gray = _render_room_wall_view(tex, intr.camera_matrix, q_id, head_pos_world=pos)
            st = vio.process_frame(gray, ts_ns=ts, now_s=ts * 1e-9)
        assert st is not None
        return st

    # Lean RIGHT (+0.16 m)
    right_steps = [(0.16 * i / 15.0, 0.0, 0.0) for i in range(16)]
    st_r = _run_motion(right_steps)
    assert st_r.tracking is True
    assert st_r.px > 0.09
    assert abs(st_r.py) < 0.03

    # Recenter then rise UP (+0.12 m)
    vio.recenter()
    assert vio.get_pose_state().px == 0.0
    up_steps = [(0.0, 0.12 * i / 15.0, 0.0) for i in range(16)]
    st_u = _run_motion(up_steps, t0_ns=3_000_000_000)
    assert st_u.py > 0.06
    assert abs(st_u.px) < 0.03

    # Recenter then lean FORWARD (-0.18 m Z)
    vio.recenter()
    fwd_steps = [(0.0, 0.0, -0.18 * i / 18.0) for i in range(19)]
    st_f = _run_motion(fwd_steps, t0_ns=5_000_000_000)
    assert st_f.pz < -0.08


def test_phone_vio_stationary_lock_yaw_bias_and_seated_clamps() -> None:
    intr = default_pinhole_intrinsics(160, 120)
    vio = PhoneVio6DoF(intrinsics=intr, assumed_depth_m=1.8)
    tex = _make_textured_wall(seed=17)

    # Static visual scene while IMU has a tiny constant yaw drift < 0.02 rad/s
    static_gray = _render_room_wall_view(tex, intr.camera_matrix, (1.0, 0.0, 0.0, 0.0))
    for i in range(12):
        ts = 1_000_000_000 + i * 50_000_000
        # 0.01 rad/s yaw drift (< 0.02 rad/s)
        yaw = 0.01 * (i * 0.05)
        q = (math.cos(yaw * 0.5), 0.0, math.sin(yaw * 0.5), 0.0)
        vio.update_imu_quat(*q, ts_ns=ts)
        st = vio.process_frame(static_gray, ts_ns=ts, now_s=ts * 1e-9)

    assert st.tracking is True
    assert st.inliers >= 12
    assert st.stationary_lock is True
    assert abs(st.yaw_bias_deg) > 0.0

    # Seated bounds check: huge sustained motion must clamp within |px|,|pz|<=0.42, |py|<=0.28
    vio.recenter()
    q_id = (1.0, 0.0, 0.0, 0.0)
    for i in range(40):
        ts = 3_000_000_000 + i * 50_000_000
        vio.update_imu_quat(*q_id, ts_ns=ts)
        # Keep moving camera right across a wide wall
        gray = _render_room_wall_view(
            tex, intr.camera_matrix, q_id, head_pos_world=(0.025 * i, 0.02 * i, 0.0), wall_half_extent_m=4.0
        )
        st_clamp = vio.process_frame(gray, ts_ns=ts, now_s=ts * 1e-9)
    assert abs(st_clamp.px) <= 0.42 + 1e-6
    assert abs(st_clamp.py) <= 0.28 + 1e-6
    assert abs(st_clamp.pz) <= 0.42 + 1e-6


def test_phone_vio_dark_thermal_low_features_3dof_fallback_and_boundary() -> None:
    intr = default_pinhole_intrinsics(160, 120)
    vio = PhoneVio6DoF(intrinsics=intr, assumed_depth_m=1.8)
    tex = _make_textured_wall(seed=55)
    q_id = (1.0, 0.0, 0.0, 0.0)

    def _build_offset(t0_ns: int = 1_000_000_000):
        for i in range(18):
            ts = t0_ns + i * 50_000_000
            vio.update_imu_quat(*q_id, ts_ns=ts)
            gray = _render_room_wall_view(tex, intr.camera_matrix, q_id, head_pos_world=(0.24 * i / 17.0, 0.0, 0.0))
            st = vio.process_frame(gray, ts_ns=ts, now_s=ts * 1e-9)
        assert st.tracking is True and st.px > 0.12
        return st

    # 1. Dark room fallback (luma01 < 0.14 -> reason="dark", decay_to_center tau=0.55)
    st_off = _build_offset(1_000_000_000)
    dark_frame = np.full((120, 160), 18, dtype=np.uint8)  # 18/255 = 0.0706 < 0.14
    for j in range(12):
        ts = 2_000_000_000 + j * 50_000_000  # 0.60 s total
        st_dark = vio.process_frame(dark_frame, ts_ns=ts, now_s=ts * 1e-9)
        assert st_dark.tracking is False
        assert st_dark.fallback_reason == "dark"
    assert abs(st_dark.px) < abs(st_off.px) * 0.50

    # 2. Low-features fallback (bright blank wall, inliers < 8 for > 0.5 s -> "low_features")
    vio.recenter()
    st_off2 = _build_offset(3_000_000_000)
    blank_wall = np.full((120, 160), 180, dtype=np.uint8)  # bright but 0 features
    for j in range(25):
        ts = 4_000_000_000 + j * 50_000_000  # up to 1.25 s
        st_lf = vio.process_frame(blank_wall, ts_ns=ts, now_s=ts * 1e-9)
    assert st_lf.tracking is False
    assert st_lf.fallback_reason == "low_features"
    assert abs(st_lf.px) < abs(st_off2.px) * 0.50

    # 3. Thermal fallback (thermal_disable_6dof -> "thermal")
    vio.recenter()
    st_off3 = _build_offset(6_000_000_000)
    vio.set_thermal_disable(True)
    bright_frame = _render_room_wall_view(tex, intr.camera_matrix, q_id, head_pos_world=(0.24, 0.0, 0.0))
    for j in range(12):
        ts = 7_000_000_000 + j * 50_000_000
        st_th = vio.process_frame(bright_frame, ts_ns=ts, now_s=ts * 1e-9)
        assert st_th.tracking is False
        assert st_th.fallback_reason == "thermal"
    assert abs(st_th.px) < abs(st_off3.px) * 0.50

    # OpenVINS adapter falls back transparently when unavailable
    ov = OpenVinsAdapter(pipe_path="")
    assert ov.available is False
    assert ov.push_camera(bright_frame, 1_000_000) is None
    assert st_off.backend == "lk_imu"

    # Guardian boundary warning
    assert compute_boundary_warn(0.10, 0.0, -0.10, safe_radius_m=0.30, max_radius_m=0.46) == 0.0
    bw_mid = compute_boundary_warn(0.38, 0.0, 0.0, safe_radius_m=0.30, max_radius_m=0.46)
    assert 0.45 < bw_mid < 0.55
    assert compute_boundary_warn(0.50, 0.0, 0.0, safe_radius_m=0.30, max_radius_m=0.46) == 1.0


def test_apply_yaw_bias_to_quat_sign_identity_and_norm() -> None:
    # Identity at 0 / tiny / non-finite and normalizes unnormalized input
    assert apply_yaw_bias_to_quat((2.0, 0.0, 0.0, 0.0), 0.0) == pytest.approx((1.0, 0.0, 0.0, 0.0), abs=1e-7)
    assert apply_yaw_bias_to_quat((1.0, 0.0, 0.0, 0.0), 1e-12) == pytest.approx((1.0, 0.0, 0.0, 0.0), abs=1e-7)
    assert apply_yaw_bias_to_quat((1.0, 0.0, 0.0, 0.0), float("nan")) == pytest.approx((1.0, 0.0, 0.0, 0.0), abs=1e-7)

    # Right-positive yaw convention matching window_capture & opentrack:
    # Looking RIGHT +12 deg is -12 deg around +Y -> qy = sin(-6 deg) < 0.
    half_right = math.radians(-12.0) * 0.5
    q_drift_right = (math.cos(half_right), 0.0, math.sin(half_right), 0.0)
    assert quat_to_yaw_pitch_deg(q_drift_right)[0] == pytest.approx(12.0, abs=1e-3)
    q_corr_right = apply_yaw_bias_to_quat(q_drift_right, 12.0)
    assert math.isclose(math.sqrt(sum(c * c for c in q_corr_right)), 1.0, abs_tol=1e-7)
    assert quat_to_yaw_pitch_deg(q_corr_right)[0] == pytest.approx(0.0, abs=1e-3)

    # Looking LEFT -12 deg is +12 deg around +Y -> qy = sin(+6 deg) > 0.
    half_left = math.radians(12.0) * 0.5
    q_drift_left = (math.cos(half_left), 0.0, math.sin(half_left), 0.0)
    assert quat_to_yaw_pitch_deg(q_drift_left)[0] == pytest.approx(-12.0, abs=1e-3)
    q_corr_left = apply_yaw_bias_to_quat(q_drift_left, -12.0)
    assert quat_to_yaw_pitch_deg(q_corr_left)[0] == pytest.approx(0.0, abs=1e-3)

    # Left-multiplication preserves pitch without introducing roll when drifted around world +Y
    half_p = math.radians(22.0) * 0.5
    q_pitch = (math.cos(half_p), math.sin(half_p), 0.0, 0.0)
    cy, sy = math.cos(half_right), math.sin(half_right)
    cp, sp = q_pitch[0], q_pitch[1]
    q_pitched_drifted = (cy * cp, cy * sp, sy * cp, -sy * sp)
    q_unbiased = apply_yaw_bias_to_quat(q_pitched_drifted, 12.0)
    assert math.isclose(math.sqrt(sum(c * c for c in q_unbiased)), 1.0, abs_tol=1e-7)
    yaw_u, pitch_u = quat_to_yaw_pitch_deg(q_unbiased)
    assert yaw_u == pytest.approx(0.0, abs=1e-3)
    assert pitch_u == pytest.approx(22.0, abs=1e-3)

    # End-to-end sign match with PhoneVio6DoF stationary lock under right & left IMU drift
    intr = default_pinhole_intrinsics(160, 120)
    tex = _make_textured_wall(seed=31)
    static_gray = _render_room_wall_view(tex, intr.camera_matrix, (1.0, 0.0, 0.0, 0.0))
    for sign in (+1.0, -1.0):
        vio = PhoneVio6DoF(intrinsics=intr, assumed_depth_m=1.8)
        q_last = (1.0, 0.0, 0.0, 0.0)
        for i in range(15):
            ts = 1_000_000_000 + i * 50_000_000
            ang = sign * 0.01 * (i * 0.05)
            q_last = (math.cos(ang * 0.5), 0.0, math.sin(ang * 0.5), 0.0)
            vio.update_imu_quat(*q_last, ts_ns=ts)
            st = vio.process_frame(static_gray, ts_ns=ts, now_s=ts * 1e-9)
        assert st.stationary_lock is True
        raw_yaw = quat_to_yaw_pitch_deg(q_last)[0]
        corr_yaw = quat_to_yaw_pitch_deg(apply_yaw_bias_to_quat(q_last, st.yaw_bias_deg))[0]
        assert abs(corr_yaw) < abs(raw_yaw)


def test_phone_vio_yaw_bias_smooth_decay_in_3dof_fallback() -> None:
    intr = default_pinhole_intrinsics(160, 120)
    vio = PhoneVio6DoF(intrinsics=intr, assumed_depth_m=1.8, tau_pos_s=0.55)
    tex = _make_textured_wall(seed=41)
    static_gray = _render_room_wall_view(tex, intr.camera_matrix, (1.0, 0.0, 0.0, 0.0))

    for i in range(18):
        ts = 1_000_000_000 + i * 50_000_000
        yaw = -0.012 * (i * 0.05)
        q = (math.cos(yaw * 0.5), 0.0, math.sin(yaw * 0.5), 0.0)
        vio.update_imu_quat(*q, ts_ns=ts)
        st = vio.process_frame(static_gray, ts_ns=ts, now_s=ts * 1e-9)

    initial_bias = st.yaw_bias_deg
    assert abs(initial_bias) > 0.02

    # Dark-room 3DoF fallback decays yaw_bias_deg smoothly by exp(-dt / tau_pos_s) without snapping
    dark_frame = np.full((120, 160), 15, dtype=np.uint8)
    ts_d1 = 1_000_000_000 + 18 * 50_000_000
    st1 = vio.process_frame(dark_frame, ts_ns=ts_d1, now_s=ts_d1 * 1e-9)
    assert st1.tracking is False and st1.fallback_reason == "dark"
    expected_1 = initial_bias * math.exp(-0.05 / 0.55)
    assert st1.yaw_bias_deg == pytest.approx(expected_1, rel=1e-4)
    assert abs(st1.yaw_bias_deg) > abs(initial_bias) * 0.8

    # Thermal tick_decay continues smooth decay toward 0.0
    vio.set_thermal_disable(True)
    prev_abs = abs(st1.yaw_bias_deg)
    for k in range(1, 30):
        st_k = vio.tick_decay(ts_d1 * 1e-9 + k * 0.05)
        assert st_k.fallback_reason == "thermal"
        assert abs(st_k.yaw_bias_deg) < prev_abs
        prev_abs = abs(st_k.yaw_bias_deg)
    assert abs(st_k.yaw_bias_deg) < abs(initial_bias) * 0.12
