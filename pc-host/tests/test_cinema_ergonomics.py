"""Tests for Phase 1 cinema ergonomics: head-stillness cursor auto-hide, theater mode, and control wiring."""

from __future__ import annotations

import io
import math
import sys
import threading
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gaze_input import GazeMouseController  # noqa: E402
from opentrack_bridge import OpenTrackSender  # noqa: E402
from protocol import (  # noqa: E402
    INPUT_ACTION_GAZE_AUTOHIDE,
    INPUT_ACTION_THEATER_MODE,
    InputPacket,
)
from server import CalibState, ContentState, _stdin_control_loop, handle_input_packet  # noqa: E402
from steamvr_bridge import SteamVRBridge  # noqa: E402
from stereo_renderer import StereoTestRenderer  # noqa: E402


class _MockMouseBackend:
    def __init__(self) -> None:
        self.moves: list[tuple[int, int]] = []
        self.clicks: list[tuple[str, int, int]] = []
        self.cursor = (500, 500)

    def get_screen_size(self) -> tuple[int, int]:
        return (1920, 1080)

    def get_cursor_pos(self) -> tuple[int, int]:
        return self.cursor

    def move_cursor(self, x: int, y: int) -> None:
        self.cursor = (x, y)
        self.moves.append((x, y))

    def left_click(self, x: int, y: int) -> None:
        self.clicks.append(("left", x, y))

    def right_click(self, x: int, y: int) -> None:
        self.clicks.append(("right", x, y))

    def double_click(self, x: int, y: int) -> None:
        self.clicks.append(("double", x, y))

    def scroll(self, delta_ticks: float) -> None:
        pass

    def tap_vk(self, vk_code: int) -> None:
        pass

    def send_unicode_text(self, text: str) -> None:
        pass

    def tap_hotkey(self, *vk_codes: int) -> None:
        pass


def test_gaze_cursor_fades_when_head_still_and_wakes_on_motion_or_tap() -> None:
    now = [10.0]
    backend = _MockMouseBackend()
    gaze = GazeMouseController(
        backend=backend,
        enabled=True,
        auto_hide_enabled=True,
        idle_hide_sec=2.0,
        clock=lambda: now[0],
    )

    q_fwd = (1.0, 0.0, 0.0, 0.0)
    gaze.update_gaze(q_fwd, 105.0, 1.9, 16.0 / 9.0, 0)
    assert gaze.cursor_alpha == 1.0
    moves_before = len(backend.moves)

    # Stay completely still for 2.6s (stepped in realistic 0.1s frames)
    for _ in range(26):
        now[0] += 0.1
        gaze.update_gaze(q_fwd, 105.0, 1.9, 16.0 / 9.0, 0)

    assert gaze.cursor_alpha == 0.0
    moves_while_hidden = len(backend.moves)

    # Slight jitter inside deadzone shouldn't wake Windows cursor moves
    ang = math.radians(0.3)
    q_micro = (math.cos(ang * 0.5), 0.0, math.sin(ang * 0.5), 0.0)
    now[0] += 0.1
    gaze.update_gaze(q_micro, 105.0, 1.9, 16.0 / 9.0, 0)
    assert gaze.cursor_alpha == 0.0
    assert len(backend.moves) == moves_while_hidden

    # Deliberate head turn > 1.5 deg wakes reticle immediately
    ang_big = math.radians(4.0)
    q_turn = (math.cos(ang_big * 0.5), 0.0, math.sin(ang_big * 0.5), 0.0)
    now[0] += 0.1
    gaze.update_gaze(q_turn, 105.0, 1.9, 16.0 / 9.0, 0)
    assert gaze.cursor_alpha > 0.3

    # Theater mode shortens idle hide to 1.0s; clicking wakes reticle back to 1.0
    gaze.theater_mode = True
    for _ in range(16):
        now[0] += 0.1
        gaze.update_gaze(q_turn, 105.0, 1.9, 16.0 / 9.0, 0)
    assert gaze.cursor_alpha == 0.0
    assert gaze.perform_click("left")
    assert gaze.cursor_alpha == 1.0
    assert moves_before >= 1


def test_stereo_renderer_theater_void_and_fractional_gaze_alpha() -> None:
    r = StereoTestRenderer(1280, 720, fov_y_deg=110.0, ipd_m=0.064)
    try:
        r.content_mode = "cinema"
        frame = np.full((360, 640, 4), 20, dtype=np.uint8)
        frame[:, :, 3] = 255
        r.upload_bgra(640, 360, frame.tobytes())

        y_buf = np.empty(1280 * 720, dtype=np.uint8)
        uv_buf = np.empty(1280 * 720 // 2, dtype=np.uint8)

        # Theater ON blacks out floor grid (rotate 180 deg away from curved screen & pitch down toward floor)
        c_p, s_p = math.cos(-0.25), math.sin(-0.25)
        # q = qYaw(180) * qPitch(-28deg) = (0, 0, c_p, -s_p)
        q_floor = (0.0, 0.0, c_p, -s_p)
        r.theater_mode = False
        r.render_nv12(q_floor, 0.0, y_buf, uv_buf)
        dim_floor_mean = float(y_buf.mean())

        r.theater_mode = True
        r.render_nv12(q_floor, 0.0, y_buf, uv_buf)
        theater_floor_mean = float(y_buf.mean())
        theater_floor_max = int(y_buf.max())

        assert dim_floor_mean > theater_floor_mean + 0.3
        assert theater_floor_max <= 19  # Sky clear floor only, zero grid lines

        # Fractional gaze_active alpha renders cleanly with zero error
        r.gaze_active = 0.4
        r.render_nv12((1.0, 0.0, 0.0, 0.0), 0.0, y_buf, uv_buf)
    finally:
        r.close()


def test_input_packet_and_stdin_control_theater_and_autohide() -> None:
    content_lock = threading.Lock()
    calib_lock = threading.Lock()
    content = ContentState()
    calib = CalibState()
    gaze = GazeMouseController(backend=_MockMouseBackend())
    stop_ev = threading.Event()

    handle_input_packet(
        InputPacket(seq_id=1, action=INPUT_ACTION_THEATER_MODE, client_ts_ns=1, arg0=0.0, arg1=0.0, flags=1),
        content_lock, content, gaze,
    )
    assert content.theater_mode is True

    handle_input_packet(
        InputPacket(seq_id=2, action=INPUT_ACTION_GAZE_AUTOHIDE, client_ts_ns=2, arg0=0.0, arg1=0.0, flags=2),
        content_lock, content, gaze,
    )
    assert content.auto_hide_gaze is False

    pipe = io.StringIO("THEATER 0\nAUTOHIDE 1\n")
    _stdin_control_loop(content_lock, content, calib_lock, calib, stop_ev, stdin_stream=pipe)
    assert content.theater_mode is False
    assert content.auto_hide_gaze is True
