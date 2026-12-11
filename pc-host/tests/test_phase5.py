"""Tests for Phase 5: SteamVR DirectMode C++ driver bridge, Gaze Mouse/JioDive clicker, and Launcher."""

from __future__ import annotations

import json
import math
import struct
import subprocess
import sys
import threading
from pathlib import Path

import av
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gaze_input import GazeMouseController, compute_curved_panel_gaze  # noqa: E402
from nvenc_encoder import NvencZeroLatencyEncoder  # noqa: E402
from protocol import (  # noqa: E402
    INPUT_ACTION_CLICK,
    INPUT_ACTION_DOUBLE_CLICK,
    INPUT_ACTION_MEDIA_SEEK,
    INPUT_ACTION_MENU,
    INPUT_ACTION_RIGHT_CLICK,
    INPUT_ACTION_SCROLL,
    INPUT_ACTION_THERMAL_HINT,
    INPUT_STRUCT,
    InputPacket,
)
from server import (  # noqa: E402
    ContentState,
    PoseState,
    _pose_accept_loop,
    _video_accept_loop,
    apply_projection_layout,
    handle_input_packet,
)
from steamvr_bridge import (  # noqa: E402
    DEFAULT_DRIVER_DIR,
    SV_BTN_A,
    SV_BTN_GRIP,
    SV_BTN_SYSTEM,
    SV_BTN_TRIGGER,
    SteamVRBridge,
    check_steamvr_setup,
    register_steamvr_driver,
)
from stereo_renderer import StereoTestRenderer  # noqa: E402
from thermal_profile import parse_nvidia_smi  # noqa: E402


class _MockInputBackend:
    def __init__(self, w: int = 1920, h: int = 1080) -> None:
        self.w = w
        self.h = h
        self.cursor = (0, 0)
        self.events: list[tuple] = []

    def get_screen_size(self) -> tuple[int, int]:
        return (self.w, self.h)

    def get_cursor_pos(self) -> tuple[int, int]:
        return self.cursor

    def move_cursor(self, x: int, y: int) -> None:
        self.cursor = (x, y)
        self.events.append(("move", x, y))

    def left_click(self, x: int, y: int) -> None:
        self.cursor = (x, y)
        self.events.append(("left", x, y))

    def right_click(self, x: int, y: int) -> None:
        self.cursor = (x, y)
        self.events.append(("right", x, y))

    def double_click(self, x: int, y: int) -> None:
        self.cursor = (x, y)
        self.events.append(("double", x, y))

    def scroll(self, delta_ticks: float) -> None:
        self.events.append(("scroll", delta_ticks))

    def tap_vk(self, vk_code: int) -> None:
        self.events.append(("vk", vk_code))


def test_input_packet_and_dispatch() -> None:
    pkt = InputPacket(seq_id=7, action=INPUT_ACTION_CLICK, client_ts_ns=999_000_111, arg0=1.5, arg1=-0.5, flags=SV_BTN_A)
    raw = pkt.pack()
    assert len(raw) == 32 == INPUT_STRUCT.size
    dec = InputPacket.unpack(raw)
    assert dec.seq_id == 7
    assert dec.action == INPUT_ACTION_CLICK
    assert dec.client_ts_ns == 999_000_111
    assert dec.flags == SV_BTN_A

    backend = _MockInputBackend()
    gaze = GazeMouseController(backend=backend, enabled=True)
    gaze.update_gaze((1.0, 0.0, 0.0, 0.0), 105.0, 1.9, 16.0 / 9.0, 0, follow_cursor=False)
    lock = threading.Lock()
    content = ContentState(mode="desktop")

    handle_input_packet(InputPacket(1, INPUT_ACTION_CLICK, 1), lock, content, gaze)
    handle_input_packet(InputPacket(2, INPUT_ACTION_RIGHT_CLICK, 2), lock, content, gaze)
    handle_input_packet(InputPacket(3, INPUT_ACTION_DOUBLE_CLICK, 3), lock, content, gaze)
    handle_input_packet(InputPacket(4, INPUT_ACTION_SCROLL, 4, arg0=1.0), lock, content, gaze)
    assert backend.events[0] == ("left", 960, 540)
    assert backend.events[1] == ("right", 960, 540)
    assert backend.events[2] == ("double", 960, 540)
    assert backend.events[3] == ("scroll", 2.0)

    # Media mode toggles pause & seek cleanly
    content.mode = "media"
    handle_input_packet(InputPacket(5, INPUT_ACTION_CLICK, 5), lock, content, gaze)
    assert content.toggle_pause_req is True
    handle_input_packet(InputPacket(6, INPUT_ACTION_MEDIA_SEEK, 6, arg0=-10.0), lock, content, gaze)
    assert content.seek_delta_sec == -10.0

    # SteamVR mode sets virtual controller trigger/grip/system flags
    content.mode = "steamvr"
    handle_input_packet(InputPacket(7, INPUT_ACTION_CLICK, 7), lock, content, gaze)
    assert content.sv_buttons == (SV_BTN_TRIGGER | SV_BTN_A)
    handle_input_packet(InputPacket(8, INPUT_ACTION_RIGHT_CLICK, 8), lock, content, gaze)
    assert content.sv_buttons == SV_BTN_GRIP
    handle_input_packet(InputPacket(9, INPUT_ACTION_MENU, 9), lock, content, gaze)
    assert content.sv_buttons == SV_BTN_SYSTEM


def test_curved_panel_gaze_raycast_and_physical_mouse_yield() -> None:
    c = compute_curved_panel_gaze((1.0, 0.0, 0.0, 0.0), arc_deg=100.0, distance_m=2.0, aspect=16.0 / 9.0)
    assert c.hit is True
    assert math.isclose(c.u, 0.5, abs_tol=1e-4)
    assert math.isclose(c.v, 0.5, abs_tol=1e-4)

    # Look right by 20 deg (-10 deg half-angle around +Y)
    ang_y = math.radians(-10.0)
    r_hit = compute_curved_panel_gaze((math.cos(ang_y), 0.0, math.sin(ang_y), 0.0), arc_deg=100.0)
    assert r_hit.hit is True and math.isclose(r_hit.u, 0.7, abs_tol=1e-3)

    # Look up by 12 deg -> v moves toward top (< 0.5)
    ang_x = math.radians(6.0)
    u_hit = compute_curved_panel_gaze((math.cos(ang_x), math.sin(ang_x), 0.0, 0.0), arc_deg=100.0)
    assert u_hit.hit is True and u_hit.v < 0.45

    # Turn 180 deg behind -> outside panel bounds
    back = compute_curved_panel_gaze((0.0, 0.0, 1.0, 0.0), arc_deg=100.0)
    assert back.hit is False

    # Physical mouse override yields gaze movement when physical cursor moved away
    backend = _MockInputBackend(1920, 1080)
    gaze = GazeMouseController(backend=backend, enabled=True)
    gaze.update_gaze((1.0, 0.0, 0.0, 0.0), 100.0, 2.0, 16.0 / 9.0, 0, follow_cursor=True)
    assert backend.cursor == (960, 540)
    backend.cursor = (100, 100)  # Simulate user moving physical mouse
    gaze.update_gaze((math.cos(ang_y), 0.0, math.sin(ang_y), 0.0), 100.0, 2.0, 16.0 / 9.0, 0, follow_cursor=True)
    assert backend.cursor == (100, 100)


def test_steamvr_driver_registration_and_bridge_nvenc_pipeline(tmp_path: Path) -> None:
    vrpath = tmp_path / "openvrpaths.vrpath"
    ok, _msg = register_steamvr_driver(driver_dir=DEFAULT_DRIVER_DIR, vrpath_file=vrpath)
    assert ok is True and vrpath.is_file()
    data = json.loads(vrpath.read_text(encoding="utf-8"))
    assert len(data["external_drivers"]) == 1
    # Calling again must not duplicate entry
    ok2, _ = register_steamvr_driver(driver_dir=DEFAULT_DRIVER_DIR, vrpath_file=vrpath)
    assert ok2 is True
    assert len(json.loads(vrpath.read_text(encoding="utf-8"))["external_drivers"]) == 1

    # End-to-end verify compiled C++ driver DLL -> D3D11 SwapSet Present -> SharedMem -> RTX 4060 NVENC
    harness_exe = DEFAULT_DRIVER_DIR.parent / "build" / "test_driver_harness.exe"
    assert harness_exe.is_file()
    bridge = SteamVRBridge()
    bridge.open()
    try:
        res = subprocess.run(
            [str(harness_exe)],
            cwd=str(DEFAULT_DRIVER_DIR.parent),
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert res.returncode == 0, res.stderr or res.stdout
        assert "[PASS] driver_t8vr DX11 SwapSet" in res.stdout

        frame = bridge.read_latest_frame()
        assert frame is not None
        seq, w, h, fmt_code, raw = frame
        assert seq >= 1 and w == 2340 and h == 1080 and len(raw) == w * h * 4

        renderer = StereoTestRenderer(width=1280, height=720, fov_y_deg=110.0)
        enc = NvencZeroLatencyEncoder(width=1280, height=720, fps=60, bitrate_mbps=16.0, codec="hevc", preset="p1")
        dec = av.CodecContext.create("hevc", "r")
        try:
            renderer.upload_bgra(w, h, raw, pixel_format="BGRA" if fmt_code == 0 else "RGBA")
            apply_projection_layout(renderer, "steamvr", "sbs_immersive")
            renderer.render_nv12((1.0, 0.0, 0.0, 0.0), 0.0, enc.y_staging, enc.uv_staging)
            payload, key = enc.encode_staging(force_idr=True)
            assert key and len(payload) > 0
            rgb = dec.decode(av.Packet(payload))[0].to_ndarray(format="rgb24")
            # Left eye Cyan (B > R) vs Right eye Amber (R > B)
            left_mean = rgb[300:420, 260:380, :].mean(axis=(0, 1))
            right_mean = rgb[300:420, 900:1020, :].mean(axis=(0, 1))
            assert left_mean[2] > left_mean[0] + 40
            assert right_mean[0] > right_mean[2] + 40
        finally:
            enc.close()
            renderer.close()
    finally:
        bridge.close()


def test_launcher_gui_constructs_cleanly(monkeypatch) -> None:
    import tkinter as tk
    import launcher

    monkeypatch.setattr(launcher.LauncherApp, "start_stream", lambda self: None)
    root = tk.Tk()
    root.withdraw()
    try:
        app = launcher.LauncherApp(root)
        root.update_idletasks()
        assert app.mode_var.get() == "desktop"
        assert app.link_var.get() == "usb"
        assert app.profile_var.get() == "cool60"
        assert app.quality_var.get() == "2k"
        assert app.gaze_var.get() is True
        app.profile_var.set("smooth120")
        app.quality_var.set("balanced")
        app.mode_var.set("mtp")
        assert app.profile_var.get() == "smooth120"
        assert app.quality_var.get() == "balanced"
        assert app.mode_var.get() == "mtp"
        assert app.sharpen_var.get() is False
        app.on_close()
    finally:
        try:
            root.destroy()
        except Exception:
            pass


def test_mtp_mode_render_and_parity_toggle() -> None:
    renderer = StereoTestRenderer(width=1280, height=720, fov_y_deg=110.0)
    try:
        apply_projection_layout(renderer, "mtp", "flat")
        assert renderer.content_mode == "mtp"
        y0 = np.empty((720, 1280), dtype=np.uint8)
        uv0 = np.empty((360, 1280), dtype=np.uint8)
        y1 = np.empty((720, 1280), dtype=np.uint8)
        uv1 = np.empty((360, 1280), dtype=np.uint8)
        y_rot = np.empty((720, 1280), dtype=np.uint8)
        uv_rot = np.empty((360, 1280), dtype=np.uint8)

        renderer.render_nv12((1.0, 0.0, 0.0, 0.0), 0.0, y0, uv0)
        renderer.render_nv12((1.0, 0.0, 0.0, 0.0), 0.0, y1, uv1)
        # Yaw 35 degrees left -> world-locked center bar shifts off eye center
        ang = math.radians(35.0) * 0.5
        renderer.render_nv12((math.cos(ang), 0.0, math.sin(ang), 0.0), 0.0, y_rot, uv_rot)

        assert int(y0.max()) > 200 and int(y0.min()) < 30
        assert int(np.abs(y0.astype(np.int32) - y1.astype(np.int32)).max()) >= 75
        assert int(np.abs(uv0.astype(np.int32) - uv1.astype(np.int32)).max()) >= 80
        assert int(np.abs(y1.astype(np.int32) - y_rot.astype(np.int32)).mean()) > 1
    finally:
        renderer.close()


def test_nvidia_smi_parsing_and_steamvr_preflight(tmp_path: Path, monkeypatch) -> None:
    import steamvr_bridge

    assert parse_nvidia_smi("56, 14.85, 2370\n") == (56.0, 14.85, 2370.0)
    assert parse_nvidia_smi("") == (0.0, 0.0, 0.0)
    assert parse_nvidia_smi("Failed to initialize NVML") == (0.0, 0.0, 0.0)

    vrpath = tmp_path / "openvrpaths.vrpath"
    register_steamvr_driver(driver_dir=DEFAULT_DRIVER_DIR, vrpath_file=vrpath)

    monkeypatch.setattr(steamvr_bridge, "find_steamvr_runtime", lambda: None)
    st_missing = check_steamvr_setup(driver_dir=DEFAULT_DRIVER_DIR, vrpath_file=vrpath)
    assert st_missing["dll_exists"] is True
    assert st_missing["openvr_registered"] is True
    assert st_missing["steamvr_installed"] is False
    assert st_missing["ready"] is False

    fake_rt = tmp_path / "SteamVR"
    (fake_rt / "bin" / "win64").mkdir(parents=True)
    (fake_rt / "bin" / "win64" / "vrserver.exe").write_bytes(b"")
    (fake_rt / "bin" / "win64" / "vrstartup.exe").write_bytes(b"")
    monkeypatch.setattr(steamvr_bridge, "find_steamvr_runtime", lambda: fake_rt)
    st_ready = check_steamvr_setup(driver_dir=DEFAULT_DRIVER_DIR, vrpath_file=vrpath)
    assert st_ready["steamvr_installed"] is True
    assert st_ready["vrstartup_path"] is not None
    assert st_ready["ready"] is True


def test_accept_loops_idle_without_nameerror() -> None:
    import socket
    from server import CalibState
    from opentrack_bridge import OpenTrackSender

    stop_ev = threading.Event()
    pose_srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    video_srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    pose_srv.bind(("127.0.0.1", 0))
    video_srv.bind(("127.0.0.1", 0))
    pose_srv.listen(1)
    video_srv.listen(1)

    t1 = threading.Thread(
        target=_pose_accept_loop,
        args=(
            pose_srv,
            threading.Lock(),
            PoseState(),
            {"sock": None},
            threading.Lock(),
            CalibState(),
            threading.Lock(),
            ContentState(),
            GazeMouseController(enabled=False),
            SteamVRBridge(),
            OpenTrackSender(enabled=False),
            stop_ev,
        ),
        daemon=True,
    )
    t2 = threading.Thread(
        target=_video_accept_loop,
        args=(video_srv, threading.Lock(), {"sock": None}, threading.Event(), stop_ev, True),
        daemon=True,
    )
    try:
        t1.start()
        t2.start()
        assert t1.is_alive() and t2.is_alive()
        stop_ev.set()
        t1.join(timeout=2.0)
        t2.join(timeout=2.0)
        assert not t1.is_alive() and not t2.is_alive()
    finally:
        stop_ev.set()
        pose_srv.close()
        video_srv.close()


def test_phase7_thermal_hint_and_pc_sharpen_pipeline() -> None:
    content = ContentState(mode="desktop")
    gaze = GazeMouseController(enabled=False)
    lock = threading.Lock()
    pkt = InputPacket(seq_id=7, action=INPUT_ACTION_THERMAL_HINT, client_ts_ns=1234, arg0=0.80, arg1=36.6, flags=60)
    handle_input_packet(pkt, lock, content, gaze)
    assert content.thermal_fps_cap == 60

    renderer = StereoTestRenderer(width=1280, height=720, fov_y_deg=110.0)
    try:
        img = np.zeros((360, 640, 4), dtype=np.uint8)
        img[:, :, 3] = 255
        img[100:260, 200:440, :3] = 160
        img[140:220, 240:400, :3] = 90
        renderer.upload_bgra(640, 360, img.tobytes())
        apply_projection_layout(renderer, "desktop", "flat")

        y_off = np.empty((720, 1280), dtype=np.uint8)
        uv_off = np.empty((360, 1280), dtype=np.uint8)
        y_on = np.empty((720, 1280), dtype=np.uint8)
        uv_on = np.empty((360, 1280), dtype=np.uint8)

        renderer.pc_sharpen = 0.0
        renderer.render_nv12((1.0, 0.0, 0.0, 0.0), 0.0, y_off, uv_off)
        renderer.pc_sharpen = 0.45
        renderer.render_nv12((1.0, 0.0, 0.0, 0.0), 0.0, y_on, uv_on)

        # Edge regions sharpen without shifting flat regions
        diff = np.abs(y_on.astype(np.int32) - y_off.astype(np.int32))
        assert int(diff.max()) > 2
        assert float(diff.mean()) < 5.0
    finally:
        renderer.close()
