"""Unit tests for binary protocol framing and quaternion view transforms."""

from __future__ import annotations

import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from protocol import (  # noqa: E402
    CALIB_ACTION_RECENTER,
    CALIB_FLAG_SYNC_STATES,
    CALIB_STATE_ATW_ON,
    CALIB_STATE_GRID_ON,
    CALIB_STATE_PREDICT_ON,
    CALIB_STATE_WARP_ON,
    CALIB_STRUCT,
    FLAG_CODEC_HEVC,
    FLAG_KEYFRAME,
    FRAME_HDR_STRUCT,
    POSE_STRUCT,
    CalibrationPacket,
    PosePacket,
    VideoFrameHeader,
    quat_normalize,
    quat_to_view_mat4,
)
from server import CalibState, load_calib, save_calib  # noqa: E402


def test_pose_packet_roundtrip() -> None:
    pkt = PosePacket(
        seq_id=42,
        client_ts_ns=123_456_789_012_345,
        qw=0.7071,
        qx=0.0,
        qy=0.7071,
        qz=0.0,
    )
    raw = pkt.pack()
    assert len(raw) == 32 == POSE_STRUCT.size
    decoded = PosePacket.unpack(raw)
    assert decoded.seq_id == 42
    assert decoded.client_ts_ns == 123_456_789_012_345
    assert math.isclose(decoded.qw, 0.7071, rel_tol=1e-5)
    assert math.isclose(decoded.qy, 0.7071, rel_tol=1e-5)


def test_pose_packet_rejects_bad_magic_and_size() -> None:
    with pytest.raises(ValueError):
        PosePacket.unpack(b"\x00" * 16)
    with pytest.raises(ValueError):
        PosePacket.unpack(b"\x00" * POSE_STRUCT.size)


def test_video_header_roundtrip() -> None:
    hdr = VideoFrameHeader(
        frame_id=999,
        echo_seq_id=88,
        flags=FLAG_KEYFRAME | FLAG_CODEC_HEVC,
        echo_client_ts_ns=987_654_321_000,
        pose_qw=0.9,
        pose_qx=0.1,
        pose_qy=-0.2,
        pose_qz=0.3,
        payload_len=65536,
    )
    raw = hdr.pack()
    assert len(raw) == 44 == FRAME_HDR_STRUCT.size
    decoded = VideoFrameHeader.unpack(raw)
    assert decoded.frame_id == 999
    assert decoded.echo_seq_id == 88
    assert decoded.flags == (FLAG_KEYFRAME | FLAG_CODEC_HEVC)
    assert decoded.echo_client_ts_ns == 987_654_321_000
    assert decoded.payload_len == 65536
    assert math.isclose(decoded.pose_qx, 0.1, abs_tol=1e-6)


def test_calibration_packet_roundtrip() -> None:
    pkt = CalibrationPacket(
        seq=7,
        screen_ipd_mm=74.0,
        zoom=1.11,
        k1=0.25,
        k2=0.06,
        cam_ipd_mm=65.5,
        render_fov_deg=110.0,
        view_fov_deg=96.0,
        ca_offset=0.01,
        action_flags=CALIB_ACTION_RECENTER | CALIB_STATE_PREDICT_ON,
    )
    raw = pkt.pack()
    assert len(raw) == 44 == CALIB_STRUCT.size
    decoded = CalibrationPacket.unpack(raw)
    assert decoded.seq == 7
    assert math.isclose(decoded.screen_ipd_mm, 74.0, abs_tol=1e-5)
    assert math.isclose(decoded.render_fov_deg, 110.0, abs_tol=1e-5)
    assert math.isclose(decoded.ca_offset, 0.01, abs_tol=1e-6)
    assert decoded.action_flags == (CALIB_ACTION_RECENTER | CALIB_STATE_PREDICT_ON)


def test_calib_persistence_roundtrip(tmp_path: Path) -> None:
    cfg = tmp_path / "calib.json"
    st = CalibState(
        screen_ipd_mm=74.0,
        zoom=1.11,
        k1=0.25,
        k2=0.06,
        cam_ipd_mm=65.5,
        render_fov_deg=110.0,
        view_fov_deg=96.0,
        ca_offset=0.012,
        atw_enabled=True,
        warp_enabled=False,
        predict_enabled=True,
        show_grid=True,
    )
    save_calib(st, cfg)
    loaded = load_calib(cfg)
    assert math.isclose(loaded.screen_ipd_mm, 74.0)
    assert math.isclose(loaded.zoom, 1.11)
    assert math.isclose(loaded.k1, 0.25)
    assert math.isclose(loaded.ca_offset, 0.012)
    assert loaded.atw_enabled is True
    assert loaded.warp_enabled is False
    assert loaded.predict_enabled is True
    assert loaded.show_grid is False
    flags = loaded.build_action_flags(0)
    assert (flags & CALIB_FLAG_SYNC_STATES) != 0
    assert (flags & CALIB_STATE_ATW_ON) != 0
    assert (flags & CALIB_STATE_WARP_ON) == 0
    assert (flags & CALIB_STATE_PREDICT_ON) != 0
    assert (flags & CALIB_STATE_GRID_ON) == 0
    st_flags = st.build_action_flags(CALIB_ACTION_RECENTER)
    assert (st_flags & CALIB_STATE_GRID_ON) != 0
    assert (st_flags & CALIB_ACTION_RECENTER) != 0


def test_quat_normalize_handles_zero_and_nan() -> None:
    assert quat_normalize(0.0, 0.0, 0.0, 0.0) == (1.0, 0.0, 0.0, 0.0)
    assert quat_normalize(float("nan"), 1.0, 0.0, 0.0) == (1.0, 0.0, 0.0, 0.0)
    w, x, y, z = quat_normalize(2.0, 0.0, 0.0, 0.0)
    assert (w, x, y, z) == (1.0, 0.0, 0.0, 0.0)


def test_view_matrix_identity_and_yaw90() -> None:
    # Identity rotation, center eye at y=1.65 -> translation is (0, -1.65, 0)
    v_id = quat_to_view_mat4(1.0, 0.0, 0.0, 0.0, eye_offset_x=0.0, eye_height_y=1.65)
    assert math.isclose(v_id[12], 0.0, abs_tol=1e-6)
    assert math.isclose(v_id[13], -1.65, abs_tol=1e-6)
    assert math.isclose(v_id[14], 0.0, abs_tol=1e-6)

    # Yaw +90 deg around +Y (looking left toward -X): world point (-5, 1.65, 0) maps to (0, 0, -5) in view space.
    s = math.sin(math.pi / 4.0)
    c = math.cos(math.pi / 4.0)
    v_yaw = quat_to_view_mat4(c, 0.0, s, 0.0, eye_offset_x=0.0, eye_height_y=1.65)
    # Column-major multiply V * (-5, 1.65, 0, 1)
    px, py, pz = -5.0, 1.65, 0.0
    vx = v_yaw[0] * px + v_yaw[4] * py + v_yaw[8] * pz + v_yaw[12]
    vy = v_yaw[1] * px + v_yaw[5] * py + v_yaw[9] * pz + v_yaw[13]
    vz = v_yaw[2] * px + v_yaw[6] * py + v_yaw[10] * pz + v_yaw[14]
    assert math.isclose(vx, 0.0, abs_tol=1e-5)
    assert math.isclose(vy, 0.0, abs_tol=1e-5)
    assert math.isclose(vz, -5.0, abs_tol=1e-5)
