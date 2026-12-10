"""Tests for Phase 3 modes: Desktop Cinema, Media VR180/360/SBS Player, and OpenTrack bridge."""

from __future__ import annotations

import math
import socket
import struct
import sys
import time
from pathlib import Path

import av
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from desktop_capture import DesktopCapturer  # noqa: E402
from media_player import MediaPlayer, detect_media_layout  # noqa: E402
from nvenc_encoder import NvencZeroLatencyEncoder  # noqa: E402
from opentrack_bridge import OPENTRACK_STRUCT, OpenTrackSender, quat_to_opentrack_euler_deg  # noqa: E402
from server import _bind_tcp_listener, apply_projection_layout, resolve_cli_mode_and_input  # noqa: E402
from stereo_renderer import StereoTestRenderer  # noqa: E402


def test_desktop_capturer_synthetic_and_worker_lifecycle() -> None:
    cap_syn = DesktopCapturer(fps=60, max_width=1280, synthetic=True)
    seq1, w1, h1, data1 = cap_syn.get_latest_frame()
    assert seq1 >= 1
    assert w1 == 1280 and h1 == 720
    assert len(data1) == w1 * h1 * 4
    arr = np.frombuffer(data1, dtype=np.uint8)
    assert float(arr.mean()) > 5.0

    # Also test live worker process isolation & shared memory heartbeat (must stay alive and write seq >= 1)
    with DesktopCapturer(fps=30, max_width=960, synthetic=False) as cap_live:
        deadline = time.perf_counter() + 2.0
        seql = 0
        wl = hl = 0
        datal = b""
        while time.perf_counter() < deadline:
            assert cap_live._proc is not None and cap_live._proc.poll() is None, "Desktop worker crashed!"
            seql, wl, hl, datal = cap_live.get_latest_frame()
            if seql >= 1:
                break
            time.sleep(0.05)
        assert seql >= 1, "Worker stayed silent and failed to publish even one shm frame"
        assert wl > 0 and hl > 0 and len(datal) == wl * hl * 4


def test_opentrack_euler_and_udp_loopback() -> None:
    # Identity
    y, p, r = quat_to_opentrack_euler_deg(1.0, 0.0, 0.0, 0.0)
    assert math.isclose(y, 0.0, abs_tol=1e-4)
    assert math.isclose(p, 0.0, abs_tol=1e-4)
    assert math.isclose(r, 0.0, abs_tol=1e-4)

    # Looking right (-90 deg around +Y)
    ang = math.radians(-45.0)
    y_r, _, _ = quat_to_opentrack_euler_deg(math.cos(ang), 0.0, math.sin(ang), 0.0)
    assert math.isclose(y_r, 90.0, abs_tol=1e-3)

    # Looking up (+45 deg around +X)
    ang_p = math.radians(22.5)
    _, p_u, _ = quat_to_opentrack_euler_deg(math.cos(ang_p), math.sin(ang_p), 0.0, 0.0)
    assert math.isclose(p_u, 45.0, abs_tol=1e-3)

    # UDP loopback verification
    rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    rx.bind(("127.0.0.1", 0))
    rx.settimeout(1.0)
    port = rx.getsockname()[1]
    tx = OpenTrackSender(host="127.0.0.1", port=port, enabled=True)
    try:
        tx.send_quat(math.cos(ang), 0.0, math.sin(ang), 0.0)
        raw, _ = rx.recvfrom(128)
        assert len(raw) == 48 == OPENTRACK_STRUCT.size
        vals = struct.unpack("<6d", raw)
        assert math.isclose(vals[3], 90.0, abs_tol=1e-3)
    finally:
        tx.close()
        rx.close()


def test_media_layout_detection_and_yuv_player(tmp_path: Path) -> None:
    assert detect_media_layout("sample_180_sbs.mp4", 3840, 1920) == "vr180"
    assert detect_media_layout("earth_360.mp4", 3840, 1920) == "vr360"
    assert detect_media_layout("earth_360_tb.mp4", 2048, 2048) == "vr360_tb"
    assert detect_media_layout("movie_3d_sbs.mkv", 1920, 1080) == "sbs"
    assert detect_media_layout("clip_ou.mp4", 1920, 1080) == "ou"
    assert detect_media_layout("regular_cinema.mp4", 1920, 1080) == "flat"

    vid_path = tmp_path / "test_clip_sbs.mp4"
    with av.open(str(vid_path), mode="w") as out_c:
        stream = out_c.add_stream("mpeg4", rate=30)
        stream.width = 640
        stream.height = 360
        stream.pix_fmt = "yuv420p"
        for i in range(6):
            rgb = np.zeros((360, 640, 3), dtype=np.uint8)
            rgb[:, :320, 1] = 200
            rgb[:, 320:, 0] = 200
            rgb[:, (i * 40) % 600 : (i * 40) % 600 + 30, 2] = 255
            vf = av.VideoFrame.from_ndarray(rgb, format="rgb24")
            for pkt in stream.encode(vf):
                out_c.mux(pkt)
        for pkt in stream.encode():
            out_c.mux(pkt)

    player = MediaPlayer(vid_path, layout="auto", loop=True)
    try:
        assert player.layout == "sbs"
        f0 = player.get_frame()
        assert f0.is_yuv is True
        assert f0.width == 640 and f0.height == 360
        assert len(f0.y_bytes) == 640 * 360
        assert len(f0.u_bytes) == 320 * 180
        assert len(f0.v_bytes) == 320 * 180
        assert player.toggle_pause() is True
        assert player.cycle_layout() == "ou"
        player.seek(-1.0)
    finally:
        player.close()


def test_gpu_curved_cinema_and_vr180_pipeline() -> None:
    renderer = StereoTestRenderer(width=1280, height=720, fov_y_deg=110.0)
    encoder = NvencZeroLatencyEncoder(width=1280, height=720, fps=60, bitrate_mbps=16.0, codec="hevc", preset="p1")
    decoder = av.CodecContext.create("hevc", "r")
    try:
        # 1) Curved Desktop Cinema Mode (BGRA mipmapped texture)
        cap = DesktopCapturer(fps=60, max_width=1280, synthetic=True)
        _, cw, ch, cbytes = cap.get_latest_frame()
        renderer.upload_bgra(cw, ch, cbytes)
        apply_projection_layout(renderer, "desktop", "flat")
        renderer.render_nv12((1.0, 0.0, 0.0, 0.0), 0.0, encoder.y_staging, encoder.uv_staging)
        payload, is_key = encoder.encode_staging(force_idr=True)
        assert is_key and len(payload) > 0
        imgs = [f.to_ndarray(format="rgb24") for f in decoder.decode(av.Packet(payload))]
        assert len(imgs) == 1
        cinema_img = imgs[0]
        # Curved monitor in center should be noticeably brighter than upper corner sky
        center_bright = float(np.mean(cinema_img[220:500, 180:460, :]))
        corner_dark = float(np.mean(cinema_img[:60, :100, :]))
        assert center_bright > corner_dark + 3.0

        # 2) VR180 Stereo Sphere Mode with YUV420p GPU conversion
        player = MediaPlayer(source=None, layout="vr180")
        mf = player.get_frame()
        renderer.upload_bgra(mf.width, mf.height, mf.bgra_bytes)
        apply_projection_layout(renderer, "media", "vr180")
        renderer.render_nv12((1.0, 0.0, 0.0, 0.0), 0.1, encoder.y_staging, encoder.uv_staging)
        payload2, _ = encoder.encode_staging(force_idr=True)
        img_vr = decoder.decode(av.Packet(payload2))[0].to_ndarray(format="rgb24")
        eye_diff = float(np.mean(np.abs(img_vr[:, :640, :].astype(np.int16) - img_vr[:, 640:, :].astype(np.int16))))
        assert eye_diff > 1.5, f"Expected VR180 L/R eye color & parallax diff, got {eye_diff:.2f}"

        # Also check YUV420p GPU texture upload path renders cleanly
        y = np.full((360, 640), 180, dtype=np.uint8)
        u = np.full((180, 320), 64, dtype=np.uint8)
        v = np.full((180, 320), 192, dtype=np.uint8)
        renderer.upload_yuv420p(640, 360, y.tobytes(), u.tobytes(), v.tobytes())
        apply_projection_layout(renderer, "media", "vr360_tb")
        renderer.render_nv12((1.0, 0.0, 0.0, 0.0), 0.2, encoder.y_staging, encoder.uv_staging)
        payload3, _ = encoder.encode_staging(force_idr=True)
        img_yuv = decoder.decode(av.Packet(payload3))[0].to_ndarray(format="rgb24")
        assert float(np.mean(img_yuv)) > 20.0
    finally:
        encoder.close()
        renderer.close()


def test_cli_mode_and_input_resolution() -> None:
    assert resolve_cli_mode_and_input(None, None, None) == ("desktop", None)
    assert resolve_cli_mode_and_input("desktop", None, None) == ("desktop", None)
    assert resolve_cli_mode_and_input(None, ["A:\\devve\\Screen", "Recording.mp4"], None) == (
        "media",
        "A:\\devve\\Screen Recording.mp4",
    )
    assert resolve_cli_mode_and_input("media", None, ['"A:\\devve\\My', 'Video.mp4"']) == (
        "media",
        "A:\\devve\\My Video.mp4",
    )


def test_exclusive_tcp_listener_rejects_duplicate_bind() -> None:
    import pytest

    srv = _bind_tcp_listener("127.0.0.1", 0)
    try:
        port = srv.getsockname()[1]
        with pytest.raises(SystemExit):
            _bind_tcp_listener("127.0.0.1", port)
    finally:
        srv.close()
