"""Regression tests covering security pairing, idle pose reconnect, SteamVR keyboard, audio, and exact seek."""

from __future__ import annotations

import fractions
import math
import socket
import sys
import threading
import time
from pathlib import Path

import av
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gaze_input import GazeMouseController  # noqa: E402
from media_player import MediaPlayer  # noqa: E402
from opentrack_bridge import OpenTrackSender  # noqa: E402
from protocol import (  # noqa: E402
    CALIB_STRUCT,
    INPUT_ACTION_DICTATE,
    INPUT_ACTION_KEY_UNICODE,
    INPUT_ACTION_KEY_VK,
    CalibrationPacket,
    InputPacket,
    PosePacket,
)
from server import (  # noqa: E402
    CalibState,
    ContentState,
    PoseState,
    _pose_accept_loop,
    _video_accept_loop,
    handle_input_packet,
)
from steamvr_bridge import SteamVRBridge  # noqa: E402
from wifi_auth import (  # noqa: E402
    AUTH_ROLE_POSE,
    AUTH_ROLE_VIDEO,
    AuthRateLimiter,
    authenticate_client_conn,
    derive_auth_key,
    format_pair_code,
    load_or_create_pair_code,
)
from wifi_discovery import build_beacon_payload  # noqa: E402


class _MockInputBackend:
    def __init__(self) -> None:
        self.typed: list[str] = []
        self.vks: list[int] = []
        self.hotkeys: list[tuple[int, ...]] = []

    def get_screen_size(self) -> tuple[int, int]:
        return (1920, 1080)

    def get_cursor_pos(self) -> tuple[int, int]:
        return (960, 540)

    def move_cursor(self, x: int, y: int) -> None:
        pass

    def left_click(self, x: int, y: int) -> None:
        pass

    def right_click(self, x: int, y: int) -> None:
        pass

    def double_click(self, x: int, y: int) -> None:
        pass

    def scroll(self, delta_ticks: float) -> None:
        pass

    def tap_vk(self, vk_code: int) -> None:
        self.vks.append(vk_code)

    def send_unicode_text(self, text: str) -> None:
        self.typed.append(text)

    def tap_hotkey(self, *vk_codes: int) -> None:
        self.hotkeys.append(vk_codes)


def test_wifi_auth_rejects_unauthenticated_and_allows_paired_clients(tmp_path: Path) -> None:
    pair_file = tmp_path / "wifi_pair.json"
    code = load_or_create_pair_code(path=pair_file)
    assert len(code.replace("-", "")) == 8
    assert load_or_create_pair_code(path=pair_file) == code
    assert format_pair_code("abcd1234") == "ABCD-1234"

    beacon = build_beacon_payload(9944, 9945, hostname="TestPC", auth_required=True).decode("utf-8")
    assert beacon.endswith("|1")
    assert code.replace("-", "") not in beacon

    auth_key = derive_auth_key(code)
    wrong_key = derive_auth_key("ZZZZ-9999")
    limiter = AuthRateLimiter(max_failures=3, window_sec=30.0, block_sec=10.0)

    backend = _MockInputBackend()
    gaze = GazeMouseController(backend=backend, enabled=True)
    pose_state = PoseState()
    pose_holder: dict[str, socket.socket | None] = {"sock": None}
    vid_holder: dict[str, socket.socket | None] = {"sock": None}
    stop_ev = threading.Event()

    pose_srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    vid_srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    pose_srv.bind(("127.0.0.1", 0))
    vid_srv.bind(("127.0.0.1", 0))
    pose_srv.listen(4)
    vid_srv.listen(4)
    p_port = pose_srv.getsockname()[1]
    v_port = vid_srv.getsockname()[1]

    tp = threading.Thread(
        target=_pose_accept_loop,
        args=(
            pose_srv,
            threading.Lock(),
            pose_state,
            pose_holder,
            threading.Lock(),
            CalibState(),
            threading.Lock(),
            ContentState(),
            gaze,
            SteamVRBridge(),
            OpenTrackSender(enabled=False),
            stop_ev,
            auth_key,
            limiter,
        ),
        daemon=True,
    )
    tv = threading.Thread(
        target=_video_accept_loop,
        args=(vid_srv, threading.Lock(), vid_holder, threading.Event(), stop_ev, True, auth_key, limiter),
        daemon=True,
    )
    tp.start()
    tv.start()

    try:
        # 1) Unauthenticated client sends garbage/InputPacket on pose port -> rejected, no keys typed
        with socket.create_connection(("127.0.0.1", p_port), timeout=2.0) as bad_p:
            bad_p.sendall(InputPacket(1, INPUT_ACTION_KEY_UNICODE, 100, flags=ord("X")).pack())
            assert authenticate_client_conn(bad_p, wrong_key, AUTH_ROLE_POSE) is False
        time.sleep(0.05)
        assert backend.typed == []

        # 2) Unauthenticated video client rejected
        with socket.create_connection(("127.0.0.1", v_port), timeout=2.0) as bad_v:
            assert authenticate_client_conn(bad_v, wrong_key, AUTH_ROLE_VIDEO) is False
        assert vid_holder["sock"] is None

        # 3) Authenticated paired clients succeed on BOTH ports (reset limiter first via non-blocked IP simulation)
        limiter2 = AuthRateLimiter(max_failures=2, window_sec=30.0, block_sec=10.0)
        limiter._blocked_until.clear()
        limiter._fails.clear()
        assert not limiter2.is_blocked("10.0.0.5")
        limiter2.record_failure("10.0.0.5")
        limiter2.record_failure("10.0.0.5")
        assert limiter2.is_blocked("10.0.0.5") is True

        with socket.create_connection(("127.0.0.1", p_port), timeout=2.0) as ok_p:
            assert authenticate_client_conn(ok_p, auth_key, AUTH_ROLE_POSE) is True
            calib_raw = ok_p.recv(CALIB_STRUCT.size)
            assert CalibrationPacket.unpack(calib_raw).seq >= 1
            ok_p.sendall(InputPacket(2, INPUT_ACTION_KEY_UNICODE, 200, flags=ord("K")).pack())
            deadline = time.perf_counter() + 1.0
            while not backend.typed and time.perf_counter() < deadline:
                time.sleep(0.02)
            assert backend.typed == ["K"]

        with socket.create_connection(("127.0.0.1", v_port), timeout=2.0) as ok_v:
            assert authenticate_client_conn(ok_v, auth_key, AUTH_ROLE_VIDEO) is True
            deadline = time.perf_counter() + 1.0
            while vid_holder["sock"] is None and time.perf_counter() < deadline:
                time.sleep(0.02)
            assert vid_holder["sock"] is not None
    finally:
        stop_ev.set()
        tp.join(timeout=2.0)
        tv.join(timeout=2.0)
        pose_srv.close()
        vid_srv.close()


def test_idle_pose_connection_does_not_block_replacement() -> None:
    pose_state = PoseState()
    pose_holder: dict[str, socket.socket | None] = {"sock": None}
    stop_ev = threading.Event()
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    srv.listen(4)
    port = srv.getsockname()[1]

    t = threading.Thread(
        target=_pose_accept_loop,
        args=(
            srv,
            threading.Lock(),
            pose_state,
            pose_holder,
            threading.Lock(),
            CalibState(),
            threading.Lock(),
            ContentState(),
            GazeMouseController(enabled=False),
            SteamVRBridge(),
            OpenTrackSender(enabled=False),
            stop_ev,
            None,
            None,
            2.0,
        ),
        daemon=True,
    )
    t.start()
    try:
        # Hold socket #1 open and completely idle (never closes, sends no packets)
        idle_s = socket.create_connection(("127.0.0.1", port), timeout=2.0)
        try:
            _ = idle_s.recv(CALIB_STRUCT.size)
            # Replacement client #2 must connect immediately without waiting for #1
            t0 = time.perf_counter()
            with socket.create_connection(("127.0.0.1", port), timeout=2.0) as new_s:
                calib = CalibrationPacket.unpack(new_s.recv(CALIB_STRUCT.size))
                assert calib.seq >= 1
                new_s.sendall(PosePacket(seq_id=777, client_ts_ns=12345, qw=1.0, qx=0.0, qy=0.0, qz=0.0).pack())
                deadline = time.perf_counter() + 1.0
                while pose_state.seq_id != 777 and time.perf_counter() < deadline:
                    time.sleep(0.02)
            elapsed = time.perf_counter() - t0
            assert pose_state.seq_id == 777
            assert elapsed < 1.0
        finally:
            idle_s.close()
    finally:
        stop_ev.set()
        t.join(timeout=2.0)
        srv.close()


def test_gaze_keyboard_and_dictation_work_in_steamvr_mode() -> None:
    backend = _MockInputBackend()
    gaze = GazeMouseController(backend=backend, enabled=True)
    content = ContentState(mode="steamvr", kb_active=True)
    lock = threading.Lock()

    handle_input_packet(InputPacket(1, INPUT_ACTION_KEY_UNICODE, 10, flags=ord("v")), lock, content, gaze)
    handle_input_packet(InputPacket(2, INPUT_ACTION_KEY_VK, 20, flags=0x0D), lock, content, gaze)
    handle_input_packet(InputPacket(3, INPUT_ACTION_DICTATE, 30, flags=0), lock, content, gaze)

    assert backend.typed == ["v"]
    assert backend.vks == [0x0D]
    assert backend.hotkeys == [(0x5B, 0x48)]


def test_media_player_audio_decode_and_accurate_5s_seek(tmp_path: Path) -> None:
    clip = tmp_path / "av_sparse_gop.mp4"
    fps = 24
    dur_s = 12
    sr = 48000

    with av.open(str(clip), mode="w") as out_c:
        vstream = out_c.add_stream("mpeg4", rate=fps)
        vstream.width = 320
        vstream.height = 180
        vstream.pix_fmt = "yuv420p"
        vstream.codec_context.gop_size = 240  # Keyframe only at t=0s and t=10.0s

        astream = out_c.add_stream("aac", rate=sr)
        astream.layout = "stereo"

        for i in range(dur_s * fps):
            rgb = np.full((180, 320, 3), int(min(240, 20 + i * 0.7)), dtype=np.uint8)
            vf = av.VideoFrame.from_ndarray(rgb, format="rgb24")
            for pkt in vstream.encode(vf):
                out_c.mux(pkt)

        # Generate 12 seconds of 440 Hz stereo audio chunks
        samples_per_chunk = 1024
        total_samples = dur_s * sr
        for start in range(0, total_samples, samples_per_chunk):
            count = min(samples_per_chunk, total_samples - start)
            t = (np.arange(start, start + count, dtype=np.float32)) / float(sr)
            sine = (np.sin(2.0 * math.pi * 440.0 * t) * 0.2).astype(np.float32)
            stereo = np.stack([sine, sine], axis=0)
            af = av.AudioFrame.from_ndarray(stereo, format="fltp", layout="stereo")
            af.sample_rate = sr
            af.pts = start
            af.time_base = fractions.Fraction(1, sr)
            for pkt in astream.encode(af):
                out_c.mux(pkt)

        for pkt in vstream.encode():
            out_c.mux(pkt)
        for pkt in astream.encode():
            out_c.mux(pkt)

    player = MediaPlayer(clip, layout="flat", loop=True, enable_audio=False)
    try:
        assert player.has_audio is True
        assert math.isclose(player.current_pts_sec, 0.0, abs_tol=0.1)

        # Advance slightly so audio packets get decoded
        time.sleep(0.08)
        _ = player.get_frame()
        assert player.decoded_audio_bytes > 0

        # Critical regression test: +5.0s seek with 10s GOP must land near ~5.0s, NOT jump to 10.0s keyframe
        player.current_pts_sec = 0.0
        player.seek(5.0)
        assert 4.85 <= player.current_pts_sec <= 5.25, f"Seek landed at {player.current_pts_sec:.3f}s instead of ~5.0s"

        # Backward seek -2.5s -> ~2.5s
        player.seek(-2.5)
        assert 2.35 <= player.current_pts_sec <= 2.75, f"Back seek landed at {player.current_pts_sec:.3f}s"
    finally:
        player.close()
