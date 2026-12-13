"""Phase 13 M3 integration tests: MenuService wiring, VRU1 dispatch, cam_backdrop, pinch arbitration, and telemetry."""

from __future__ import annotations

import math
import socket
import struct
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from adaptive_quality import AdaptiveQuality  # noqa: E402
from gaze_input import GazeMouseController  # noqa: E402
from hand_pinch import HandPinchWorker, PinchState  # noqa: E402
from menu_library import MenuLibrary  # noqa: E402
from menu_protocol import (  # noqa: E402
    COMMAND,
    INPUT_ACTION_MENU_HELLO,
    MAX_PAYLOAD,
    RESULT,
    STATE,
    TELEMETRY,
    pack_message,
)
from menu_service import MUTATING_ACTIONS, MenuService  # noqa: E402
from opentrack_bridge import OpenTrackSender, quat_to_opentrack_euler_deg  # noqa: E402
from phone_vio_6dof import PhoneVio6DoF, apply_yaw_bias_to_quat  # noqa: E402
from protocol import (  # noqa: E402
    INPUT_ACTION_PEEK,
    UPLINK_FLAG_END,
    UPLINK_FLAG_PTT,
    UPLINK_KIND_CAM_GRAY8,
    UPLINK_KIND_CAM_JPEG,
    UPLINK_KIND_MIC_ADPCM,
    InputPacket,
    PosePacket,
    pack_uplink_frame,
)
from server import (  # noqa: E402
    CalibState,
    ContentState,
    PhoneVioWorker,
    PoseState,
    VoiceUplinkWorker,
    _serve_pose_connection,
    apply_hand_pinch_to_gaze,
    handle_input_packet,
)
from steamvr_bridge import SteamVRBridge  # noqa: E402
from stereo_renderer import StereoTestRenderer  # noqa: E402
from voice_whisper import VoiceUplinkSession, WhisperCppEngine, encode_ima_adpcm_mono  # noqa: E402


class _FakeChannel:
    def __init__(self) -> None:
        self.closed = False
        self.sent: list[tuple[int, dict, bool]] = []
        self._cond = threading.Condition()

    def message(self, kind: int, value: dict, low: bool = False) -> bool:
        with self._cond:
            self.sent.append((kind, value, low))
            self._cond.notify_all()
        return True

    def wait_for_count(self, kind: int, target_count: int, timeout: float = 1.0) -> list[dict]:
        deadline = time.monotonic() + timeout
        with self._cond:
            while True:
                matches = [m[1] for m in self.sent if m[0] == kind]
                if len(matches) >= target_count:
                    return matches
                rem = deadline - time.monotonic()
                if rem <= 0:
                    return matches
                self._cond.wait(timeout=rem)


class _RecordingBackend:
    def __init__(self) -> None:
        self.moves: list[tuple[int, int]] = []
        self.left_clicks: list[tuple[int, int]] = []
        self.typed: list[str] = []
        self.cursor = (0, 0)

    def get_screen_size(self) -> tuple[int, int]:
        return (1920, 1080)

    def get_cursor_pos(self) -> tuple[int, int]:
        return self.cursor

    def move_cursor(self, x: int, y: int) -> None:
        self.cursor = (x, y)
        self.moves.append((x, y))

    def left_click(self, x: int, y: int) -> None:
        self.left_clicks.append((x, y))

    def right_click(self, x: int, y: int) -> None:
        pass

    def double_click(self, x: int, y: int) -> None:
        pass

    def scroll(self, delta_ticks: float) -> None:
        pass

    def tap_vk(self, vk_code: int) -> None:
        pass

    def send_unicode_text(self, text: str) -> None:
        self.typed.append(text)

    def tap_hotkey(self, *vk_codes: int) -> None:
        pass


class _StubWindows:
    def __init__(self, slots: list[dict] | None = None) -> None:
        self.available = True
        self._slots = slots or [{"slot": i, "id": "", "title": "", "scale": 1.0, "curved": True} for i in range(3)]

    def catalog(self) -> list[dict]:
        return []

    def command(self, _cmd: dict) -> None:
        pass

    def snapshot(self) -> list[dict]:
        return [dict(s) for s in self._slots]

    def close(self) -> None:
        pass


def _make_menu(tmp_path: Path, windows=None, voice_session: VoiceUplinkSession | None = None):
    content_lock = threading.Lock()
    content = ContentState()
    calib_lock = threading.Lock()
    calib = CalibState()
    stop_ev = threading.Event()
    backend = _RecordingBackend()
    gaze = GazeMouseController(backend=backend, enabled=True)
    opentrack = OpenTrackSender(enabled=False)
    quality = AdaptiveQuality(base=30.0, wifi=False)
    lib = MenuLibrary(config_path=tmp_path / "menu.json", cache=tmp_path / ".cache")
    sess = voice_session or VoiceUplinkSession(engine=WhisperCppEngine(base_dir=tmp_path))
    svc = MenuService(
        content,
        content_lock,
        calib,
        calib_lock,
        lambda _c: None,
        gaze,
        opentrack,
        stop_ev,
        quality,
        windows=windows,
        library=lib,
        voice_session=sess,
    )
    return svc, content, content_lock, gaze, backend, stop_ev


def test_phase13_mutating_actions_and_peek_isolation(tmp_path: Path) -> None:
    expected = {"voice_mode", "voice_inject", "peek", "cam_mix", "cam_backdrop", "hand_pinch", "cam_6dof"}
    assert expected.issubset(MUTATING_ACTIONS)

    svc, content, content_lock, gaze, _backend, stop_ev = _make_menu(tmp_path)
    ch = _FakeChannel()
    try:
        svc.attach(ch)
        states = ch.wait_for_count(STATE, 1, timeout=1.5)
        assert len(states) >= 1
        idle = svc.snapshot()
        assert idle["voiceMode"] == "off"
        assert idle["peek"] is False
        assert idle["camMix"] == pytest.approx(0.0)
        assert idle["camBackdrop"] is False
        assert idle["handPinch"] is False
        assert idle["cam6dof"] is False
        assert "lastVoiceText" not in idle
        assert "voiceSeq" not in idle
        assert "voiceUiAction" not in idle
        assert "voiceSearchQuery" not in idle
        assert "cam6dofFallback" not in idle

        # Phone peek updates content.phone_peek WITHOUT touching content.peek_enabled
        n = len(states)
        svc.receive(ch, COMMAND, {"id": 1, "action": "peek", "value": True})
        states = ch.wait_for_count(STATE, n + 1, timeout=0.5)
        assert len(states) >= n + 1
        assert states[-1]["peek"] is True
        with content_lock:
            assert content.phone_peek is True
            assert content.peek_enabled is False

        # Legacy INPUT_ACTION_PEEK updates content.peek_enabled WITHOUT touching content.phone_peek
        handle_input_packet(InputPacket(seq_id=1, action=INPUT_ACTION_PEEK, client_ts_ns=100, flags=1), content_lock, content, gaze)
        with content_lock:
            assert content.peek_enabled is True
            assert content.phone_peek is True

        # Remaining Phase 13 toggles mutate state & trigger immediate STATE push
        cmds = [
            (2, "voice_mode", "ptt"),
            (3, "cam_mix", 0.65),
            (4, "cam_backdrop", True),
            (5, "hand_pinch", True),
            (6, "cam_6dof", True),
        ]
        for cid, act, val in cmds:
            prev_n = len(ch.wait_for_count(STATE, 1, timeout=0.1))
            svc.receive(ch, COMMAND, {"id": cid, "action": act, "value": val})
            states = ch.wait_for_count(STATE, prev_n + 1, timeout=0.5)
            assert len(states) >= prev_n + 1
        latest = states[-1]
        assert latest["voiceMode"] == "ptt"
        assert latest["camMix"] == pytest.approx(0.65)
        assert latest["camBackdrop"] is True
        assert latest["handPinch"] is True
        assert latest["cam6dof"] is True

        # Validation failures
        bad_cmds = [
            (10, "voice_mode", "invalid"),
            (11, "peek", "yes"),
            (12, "cam_mix", 1.5),
            (13, "cam_mix", True),
            (14, "cam_backdrop", 1),
            (15, "hand_pinch", "true"),
            (16, "cam_6dof", None),
            (17, "voice_inject", "x" * 241),
        ]
        for cid, act, val in bad_cmds:
            svc.receive(ch, COMMAND, {"id": cid, "action": act, "value": val})
        results = ch.wait_for_count(RESULT, len(cmds) + 1 + len(bad_cmds), timeout=0.8)
        for cid, _act, _val in bad_cmds:
            assert any(r["id"] == cid and r["ok"] is False for r in results)
    finally:
        stop_ev.set()
        svc.close()


def test_phase13_state_snapshot_1016b_budget_under_worst_case(tmp_path: Path) -> None:
    stub_win = _StubWindows(
        slots=[
            {"slot": 0, "id": "id_" + "a" * 160, "title": "🎬" * 12 + "日本語タイトル", "scale": 1.1, "curved": True, "yaw": -45.0, "pitch": 12.0, "distance": 2.1},
            {"slot": 1, "id": "id_" + "b" * 160, "title": "äöü" * 16, "scale": 1.0, "curved": False, "yaw": 0.0, "pitch": 0.0, "distance": 2.2},
            {"slot": 2, "id": "id_" + "c" * 160, "title": "🚀" * 16, "scale": 0.9, "curved": True, "yaw": 45.0, "pitch": -8.0, "distance": 2.4},
        ]
    )
    svc, content, content_lock, _gaze, _backend, stop_ev = _make_menu(tmp_path, windows=stub_win)
    try:
        svc.quality.reason = "Very long adaptive reason " * 30
        svc.frame_state["error"] = "Very long frame error " * 30
        with content_lock:
            content.voice_mode = "vad"
            content.voice_seq = 99
            content.last_voice_text = "open example dot com slash very long spoken query"
            content.voice_ui_action = "search"
            content.voice_search_query = "ultrawide space documentary 4k vr180 " * 3
            content.phone_peek = True
            content.cam_mix = 0.75
            content.cam_backdrop = True
            content.hand_pinch = True
            content.cam_6dof = True
            content.cam_6dof_tracking = False
            content.cam_6dof_fallback = "low_features"
            content.cam_fps = 15
            content.skin_c = 38.7
            content.dim_room = True

        snap = svc.snapshot()
        packed = pack_message(STATE, snap)
        assert len(packed) - 8 <= MAX_PAYLOAD
    finally:
        stop_ev.set()
        svc.close()


def test_voice_inject_routing_and_integrity_gating(tmp_path: Path) -> None:
    svc, content, content_lock, _gaze, backend, stop_ev = _make_menu(tmp_path)
    ch = _FakeChannel()
    try:
        svc.attach(ch)

        # 1) Shell commands: open media, open apps, open windows, recenter, mode, theater, play, peek, click
        svc.receive(ch, COMMAND, {"id": 1, "action": "voice_inject", "value": "open media"})
        svc.receive(ch, COMMAND, {"id": 2, "action": "voice_inject", "value": "recenter"})
        svc.receive(ch, COMMAND, {"id": 3, "action": "voice_inject", "value": "theater on"})
        svc.receive(ch, COMMAND, {"id": 4, "action": "voice_inject", "value": "play"})
        svc.receive(ch, COMMAND, {"id": 5, "action": "voice_inject", "value": "peek on"})
        svc.receive(ch, COMMAND, {"id": 6, "action": "voice_inject", "value": "open desktop"})
        svc.receive(ch, COMMAND, {"id": 7, "action": "voice_inject", "value": "search ambient synth"})
        svc.receive(ch, COMMAND, {"id": 8, "action": "voice_inject", "value": "open example dot com"})
        svc.receive(ch, COMMAND, {"id": 9, "action": "voice_inject", "value": "type Hello VR"})

        results = ch.wait_for_count(RESULT, 9, timeout=1.0)
        by_id = {r["id"]: r for r in results}
        assert by_id[1]["voiceUiAction"] == "open_media"
        assert by_id[1]["voiceSeq"] == 1
        assert by_id[2]["voiceUiAction"] == "recenter"
        assert by_id[5]["voiceUiAction"] == "peek_on"
        assert by_id[7]["voiceUiAction"] == "search"
        assert by_id[7]["voiceSearchQuery"] == "ambient synth"
        assert backend.typed == ["https://example.com", "Hello VR"]

        with content_lock:
            assert content.recenter_6dof_req is True
            assert content.theater_mode is True
            assert content.toggle_pause_req is True
            assert content.phone_peek is True
            assert content.mode == "desktop"
            assert content.voice_seq == 9

        # Click works when not integrity-blocked
        svc.gaze.last_hit = SimpleNamespace(hit=True, u=0.5, v=0.5)  # type: ignore[assignment]
        svc.receive(ch, COMMAND, {"id": 10, "action": "voice_inject", "value": "click"})
        ch.wait_for_count(RESULT, 10, timeout=0.5)
        assert len(backend.left_clicks) == 1

        # Strict input_integrity_blocked gating for dictation, url, and click
        with content_lock:
            content.input_integrity_blocked = True
        svc.receive(ch, COMMAND, {"id": 11, "action": "voice_inject", "value": "type blocked text"})
        svc.receive(ch, COMMAND, {"id": 12, "action": "voice_inject", "value": "open blocked dot com"})
        svc.receive(ch, COMMAND, {"id": 13, "action": "voice_inject", "value": "click"})
        ch.wait_for_count(RESULT, 13, timeout=0.5)
        assert backend.typed == ["https://example.com", "Hello VR"]
        assert len(backend.left_clicks) == 1
    finally:
        stop_ev.set()
        svc.close()


def test_telemetry_phase13_fields_and_validation(tmp_path: Path) -> None:
    svc, content, content_lock, _gaze, _backend, stop_ev = _make_menu(tmp_path)
    ch = _FakeChannel()
    try:
        svc.attach(ch)
        svc.receive(
            ch,
            TELEMETRY,
            {"maxMbps": 68, "batteryC": 34.0, "skinC": 38.4, "camFps": 15, "dimRoom": 1},
        )
        snap = svc.snapshot()
        assert snap["skinTempC"] == pytest.approx(38.4)
        assert snap["camFps"] == 15
        assert snap["dimRoom"] is True
        with content_lock:
            assert content.cam_fps_received is True
            assert content.skin_c == pytest.approx(38.4)

        for bad in ({"skinC": 90.0}, {"camFps": 45}, {"dimRoom": "maybe"}):
            with pytest.raises(ValueError):
                svc.receive(ch, TELEMETRY, bad)
    finally:
        stop_ev.set()
        svc.close()


def test_vru1_end_to_end_pose_connection_and_zero_idle_threads(tmp_path: Path) -> None:
    # Verify zero worker threads exist before Phase 13 toggles are enabled
    sess = VoiceUplinkSession(
        engine=WhisperCppEngine(base_dir=tmp_path),
        transcriber=lambda pcm: "open apps" if len(pcm) > 0 else "",
    )
    pinch_hits: list[int] = []

    class _FakeHandDetector:
        available = True

        def detect(self, _rgb: np.ndarray):
            pinch_hits.append(1)
            lms = [(0.5, 0.5, 0.0)] * 21
            lms[0] = (0.5, 0.8, 0.0)
            lms[9] = (0.5, 0.6, 0.0)
            lms[4] = (0.48, 0.5, 0.0)
            lms[8] = (0.52, 0.5, 0.0)
            return lms

    hand_worker = HandPinchWorker(detector=_FakeHandDetector())
    phone_vio = PhoneVio6DoF()
    vio_worker = PhoneVioWorker(phone_vio)

    assert hand_worker.running is False
    assert vio_worker.running is False

    svc, content, content_lock, gaze, backend, stop_ev = _make_menu(tmp_path, voice_session=sess)
    voice_worker = VoiceUplinkWorker(sess, svc)
    assert voice_worker.running is False

    pose_lock = threading.Lock()
    pose = PoseState()
    pose_holder: dict[str, socket.socket | None] = {"sock": None}
    calib_lock = threading.Lock()
    calib = CalibState()
    steamvr = SteamVRBridge()
    opentrack = OpenTrackSender(enabled=False)

    srv_sock, cli_sock = socket.socketpair()
    srv_thread = threading.Thread(
        target=_serve_pose_connection,
        args=(
            srv_sock,
            ("127.0.0.1", 0),
            pose_lock,
            pose,
            pose_holder,
            calib_lock,
            calib,
            content_lock,
            content,
            gaze,
            steamvr,
            opentrack,
            stop_ev,
            5.0,
            svc,
            hand_worker,
            phone_vio,
            vio_worker,
            sess,
            voice_worker,
        ),
        daemon=True,
    )
    srv_thread.start()
    try:
        # Drain initial CalibrationPacket (44B)
        cli_sock.settimeout(2.0)
        init_calib = b""
        while len(init_calib) < 44:
            init_calib += cli_sock.recv(44 - len(init_calib))

        # Enable Phase 13 features on content and start workers explicitly
        with content_lock:
            content.voice_mode = "ptt"
            content.hand_pinch = True
            content.cam_6dof = True
        assert hand_worker.start() is True
        vio_worker.start()

        # Send VRU1 mic ADPCM + VRP1 pose + VRU1 camera JPEG BEFORE MENU_HELLO
        pcm = (np.sin(np.linspace(0, 8 * math.pi, 640)) * 12000).astype("<i2").tobytes()
        adpcm = encode_ima_adpcm_mono(pcm)
        ok_jpg, enc_jpg = cv2.imencode(".jpg", np.full((60, 80, 3), 180, dtype=np.uint8))
        assert ok_jpg
        cam_gray8 = struct.pack("<HH", 160, 120) + np.full((120, 160), 175, dtype=np.uint8).tobytes()

        wire = (
            PosePacket(seq_id=10, client_ts_ns=1_000_000_000, qw=1.0, qx=0.0, qy=0.0, qz=0.0).pack()
            + pack_uplink_frame(UPLINK_KIND_MIC_ADPCM, UPLINK_FLAG_PTT | UPLINK_FLAG_END, seq=1, ts_ns=1_000_000_000, payload=adpcm)
            + pack_uplink_frame(UPLINK_KIND_CAM_JPEG, 0, seq=2, ts_ns=1_050_000_000, payload=enc_jpg.tobytes())
            + pack_uplink_frame(UPLINK_KIND_CAM_GRAY8, 0, seq=3, ts_ns=1_100_000_000, payload=cam_gray8)
        )
        cli_sock.sendall(wire)

        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            with content_lock:
                v_seq = content.voice_seq
                v_ui = content.voice_ui_action
            if v_seq >= 1 and len(pinch_hits) >= 1 and len(phone_vio.pose_ring) >= 1:
                break
            time.sleep(0.02)

        with content_lock:
            assert content.voice_seq == 1
            assert content.voice_ui_action == "open_apps"
        assert len(pinch_hits) >= 1
        assert len(phone_vio.pose_ring) >= 1
        assert len(backend.left_clicks) == 0  # not yet polled in render loop
    finally:
        stop_ev.set()
        try:
            cli_sock.close()
        except OSError:
            pass
        srv_thread.join(timeout=1.5)
        voice_worker.stop()
        hand_worker.stop()
        vio_worker.stop()
        svc.close()


def test_hand_pinch_gaze_arbitration_and_integrity_gate() -> None:
    backend = _RecordingBackend()
    gaze = GazeMouseController(backend=backend, enabled=True)
    fake_renderer = SimpleNamespace(gaze_uv=(0.5, 0.5), gaze_active=0.0)

    # Hand detected + just_pressed -> overrides gaze_uv/gaze_active and triggers click
    st_press = PinchState(detected=True, pinched=True, just_pressed=True, u=0.25, v=0.75)
    handled = apply_hand_pinch_to_gaze(
        st_press,
        gaze,  # type: ignore[arg-type]
        fake_renderer,  # type: ignore[arg-type]
        gaze_on=True,
        gaze_follow=True,
        kb_open=False,
        menu_active=False,
        input_integrity_blocked=False,
    )
    assert handled is True
    assert fake_renderer.gaze_uv == (0.25, 0.75)
    assert fake_renderer.gaze_active == pytest.approx(1.0)
    assert len(backend.moves) == 1
    assert len(backend.left_clicks) == 1

    # Blocked by menu_active or input_integrity_blocked -> moves ray, does NOT click
    st_blocked = PinchState(detected=True, pinched=True, just_pressed=True, u=0.60, v=0.40)
    assert apply_hand_pinch_to_gaze(
        st_blocked,
        gaze,  # type: ignore[arg-type]
        fake_renderer,  # type: ignore[arg-type]
        gaze_on=True,
        gaze_follow=True,
        kb_open=False,
        menu_active=True,
        input_integrity_blocked=False,
    )
    assert apply_hand_pinch_to_gaze(
        st_blocked,
        gaze,  # type: ignore[arg-type]
        fake_renderer,  # type: ignore[arg-type]
        gaze_on=True,
        gaze_follow=True,
        kb_open=False,
        menu_active=False,
        input_integrity_blocked=True,
    )
    assert len(backend.left_clicks) == 1

    # Hand absent -> returns False so head-gaze takes over cleanly
    assert not apply_hand_pinch_to_gaze(
        PinchState(detected=False),
        gaze,  # type: ignore[arg-type]
        fake_renderer,  # type: ignore[arg-type]
        gaze_on=True,
        gaze_follow=True,
        kb_open=False,
        menu_active=False,
        input_integrity_blocked=False,
    )


def test_stereo_renderer_cam_backdrop_black_void_and_punch_through_guard() -> None:
    w, h = 640, 320
    renderer = StereoTestRenderer(width=w, height=h, fov_y_deg=110.0)
    try:
        assert renderer.cam_backdrop is False
        # Pure black cinema content (0, 0, 0, 255)
        black_tex = np.zeros((64, 128, 4), dtype=np.uint8)
        black_tex[:, :, 3] = 255
        renderer.upload_bgra(128, 64, black_tex.tobytes())
        renderer.content_mode = "cinema"
        renderer.screen_arc_deg = 70.0
        renderer.theater_mode = False
        renderer.environment = "studio"
        renderer.immersion = 0.0
        renderer.menu_blur = False

        y_base = bytearray(w * h)
        uv_base = bytearray(w * h // 2)
        renderer.render_nv12((1.0, 0.0, 0.0, 0.0), 0.1, y_base, uv_base)
        base_rgba = np.frombuffer(renderer.color_tex.read(), dtype=np.uint8).reshape(h, w, 4)[::-1, : w // 2, :]
        # Without cam_backdrop, studio skybox/floor makes corners non-black and center black screen is ~0
        assert base_rgba[h // 2, w // 4, :3].max() < 6

        renderer.cam_backdrop = True
        y_cam = bytearray(w * h)
        uv_cam = bytearray(w * h // 2)
        renderer.render_nv12((1.0, 0.0, 0.0, 0.0), 0.2, y_cam, uv_cam)
        cam_rgba = np.frombuffer(renderer.color_tex.read(), dtype=np.uint8).reshape(h, w, 4)[::-1, : w // 2, :]
        # Surroundings outside cinema screen are pure black (0, 0, 0)
        assert cam_rgba[8, 8, :3].max() == 0
        # Black cinema content is clamped >= 0.035 (~9/255) so it never punches through phone camera backdrop
        assert cam_rgba[h // 2, w // 4, :3].min() >= 8

        # Same punch-through guard in windows mode
        renderer.content_mode = "windows"
        renderer.window_sizes = (64, 64, 0, 0, 0, 0)
        renderer.window_slots = [
            {"slot": 0, "id": "w0", "title": "DarkApp", "scale": 1.0, "curved": False, "yaw": 0.0, "pitch": 0.0, "distance": 2.0},
            {"slot": 1, "id": "", "title": "", "scale": 1.0, "curved": True},
            {"slot": 2, "id": "", "title": "", "scale": 1.0, "curved": True},
        ]
        renderer.render_nv12((1.0, 0.0, 0.0, 0.0), 0.3, y_cam, uv_cam)
        win_rgba = np.frombuffer(renderer.color_tex.read(), dtype=np.uint8).reshape(h, w, 4)[::-1, : w // 2, :]
        assert win_rgba[8, 8, :3].max() == 0
        assert win_rgba[h // 2, w // 4, :3].min() >= 8
    finally:
        renderer.close()


def test_cam_6dof_enable_resets_stale_cam_fps_received(tmp_path: Path) -> None:
    svc, content, content_lock, _gaze, _backend, stop_ev = _make_menu(tmp_path)
    ch = _FakeChannel()
    try:
        svc.attach(ch)

        # Idle telemetry arrives prior to enabling cam_6dof with camFps=0
        svc.receive(ch, TELEMETRY, {"camFps": 0, "skinC": 35.0})
        with content_lock:
            assert content.cam_6dof is False
            assert content.cam_fps == 0
            assert content.cam_fps_received is True

        # Enabling cam_6dof must reset cam_fps_received=False so stale camFps=0 does not disable 6DoF
        svc.receive(ch, COMMAND, {"id": 1, "action": "cam_6dof", "value": True})
        results = ch.wait_for_count(RESULT, 1, timeout=0.5)
        assert len(results) >= 1 and results[-1]["ok"] is True
        with content_lock:
            assert content.cam_6dof is True
            assert content.cam_fps_received is False
            cam_thermal_disable = (content.skin_c >= 40.0) or (content.cam_fps_received and content.cam_fps == 0)
        assert cam_thermal_disable is False

        # Post-toggle telemetry with active camFps restores cam_fps_received=True cleanly
        svc.receive(ch, TELEMETRY, {"camFps": 20, "skinC": 35.2})
        with content_lock:
            assert content.cam_fps_received is True
            assert content.cam_fps == 20
            cam_thermal_disable = (content.skin_c >= 40.0) or (content.cam_fps_received and content.cam_fps == 0)
        assert cam_thermal_disable is False

        # Post-toggle camFps=0 telemetry now legitimately triggers cam_thermal_disable
        svc.receive(ch, TELEMETRY, {"camFps": 0, "skinC": 40.2})
        with content_lock:
            assert content.cam_fps_received is True
            assert content.cam_fps == 0
            cam_thermal_disable = (content.skin_c >= 40.0) or (content.cam_fps_received and content.cam_fps == 0)
        assert cam_thermal_disable is True
    finally:
        stop_ev.set()
        svc.close()


def test_pose_connection_applies_yaw_bias_to_opentrack_and_steamvr(tmp_path: Path) -> None:
    svc, content, content_lock, gaze, _backend, stop_ev = _make_menu(tmp_path)
    phone_vio = PhoneVio6DoF()
    with phone_vio._lock:
        phone_vio._yaw_bias_deg = 8.0
        phone_vio._state.yaw_bias_deg = 8.0

    pose_lock = threading.Lock()
    pose = PoseState()
    pose_holder: dict[str, socket.socket | None] = {"sock": None}
    calib_lock = threading.Lock()
    calib = CalibState()

    sent_opentrack: list[tuple[float, float, float, float]] = []
    sent_steamvr: list[tuple[float, float, float, float]] = []

    class _MockOpenTrack:
        def send_quat(self, qw: float, qx: float, qy: float, qz: float, **_kw) -> None:
            sent_opentrack.append((qw, qx, qy, qz))

    class _MockSteamVR:
        def write_pose(self, qw: float, qx: float, qy: float, qz: float, **_kw) -> None:
            sent_steamvr.append((qw, qx, qy, qz))

    srv_sock, cli_sock = socket.socketpair()
    srv_thread = threading.Thread(
        target=_serve_pose_connection,
        args=(
            srv_sock,
            ("127.0.0.1", 0),
            pose_lock,
            pose,
            pose_holder,
            calib_lock,
            calib,
            content_lock,
            content,
            gaze,
            _MockSteamVR(),
            _MockOpenTrack(),
            stop_ev,
            5.0,
            svc,
            None,
            phone_vio,
            None,
            None,
            None,
        ),
        daemon=True,
    )
    srv_thread.start()
    try:
        cli_sock.settimeout(2.0)
        init_calib = b""
        while len(init_calib) < 44:
            init_calib += cli_sock.recv(44 - len(init_calib))

        with content_lock:
            content.cam_6dof = True

        # IMU drifted +8 deg right (-8 deg around +Y)
        half = math.radians(-8.0) * 0.5
        q_raw = (math.cos(half), 0.0, math.sin(half), 0.0)
        cli_sock.sendall(PosePacket(seq_id=1, client_ts_ns=1_000_000_000, qw=q_raw[0], qx=q_raw[1], qy=q_raw[2], qz=q_raw[3]).pack())

        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and (not sent_opentrack or not sent_steamvr):
            time.sleep(0.01)

        assert len(sent_opentrack) >= 1
        assert len(sent_steamvr) >= 1
        expected = apply_yaw_bias_to_quat(q_raw, 8.0)
        assert sent_opentrack[-1] == pytest.approx(expected, abs=1e-5)
        assert sent_steamvr[-1] == pytest.approx(expected, abs=1e-5)
        assert quat_to_opentrack_euler_deg(*sent_opentrack[-1])[0] == pytest.approx(0.0, abs=1e-3)
    finally:
        stop_ev.set()
        try:
            cli_sock.close()
        except OSError:
            pass
        srv_thread.join(timeout=1.5)
        svc.close()


def test_adaptive_quality_ignores_cool_headroom_and_clamps_stages() -> None:
    q = AdaptiveQuality(base=30.0, wifi=False)
    now = 100.0
    # Galaxy A35 idle headroom >=0.80 while stage=0 and battery=34.6C must NOT trigger thermal cuts
    q.telemetry.update(
        {
            "maxMbps": 80,
            "stage": 0,
            "thermal": 0,
            "batteryC": 34.6,
            "headroom": 0.85,
            "queue": 0,
            "decodeMs": 9.0,
            "jitterMs": 1.5,
            "dropped": 0,
        },
        now=now,
    )
    for dt in (0.5, 2.5, 5.0):
        q.telemetry.received_at = now + dt
        rate = q.tick(now + dt, tx_ms=3.0, mode="desktop", fps=60.0)
        assert rate >= 30.0
        assert q.reason != "Phone thermal limit"

    # Stage 1 soft dim keeps USB baseline 30 Mbps without decaying down to 12 Mbps
    q.telemetry.update({"maxMbps": 80, "stage": 1, "batteryC": 35.2, "headroom": 0.86}, now=110.0)
    assert q.tick(110.5, tx_ms=3.0, mode="desktop", fps=60.0) == pytest.approx(30.0)
    q.telemetry.received_at = 113.0
    assert q.tick(113.0, tx_ms=3.0, mode="desktop", fps=60.0) == pytest.approx(30.0)

    # Stage 2 / moderate headroom caps cleanly at 20 Mbps and holds at 20 Mbps (not 12 Mbps)
    q.telemetry.update({"maxMbps": 80, "stage": 2, "batteryC": 38.0, "headroom": 0.93}, now=120.0)
    assert q.tick(120.5, tx_ms=3.0, mode="desktop", fps=60.0) == pytest.approx(20.0)
    assert q.limit == pytest.approx(20.0)
    assert q.reason == "Phone thermal limit"
    q.telemetry.received_at = 123.0
    assert q.tick(123.0, tx_ms=3.0, mode="desktop", fps=60.0) == pytest.approx(20.0)

    # Stage 3 forces 12 Mbps safety floor
    q.telemetry.update({"maxMbps": 80, "stage": 3, "batteryC": 41.5, "headroom": 1.02}, now=130.0)
    assert q.tick(130.5, tx_ms=3.0, mode="desktop", fps=60.0) == pytest.approx(12.0)
    assert q.limit == pytest.approx(12.0)

    # Single startup decoder_queue spike across multiple video frames (same telemetry sample) must NOT cut
    q2 = AdaptiveQuality(base=30.0, wifi=False)
    q2.telemetry.update({"maxMbps": 80, "stage": 0, "batteryC": 31.0, "headroom": 0.4, "queue": 3, "decodeMs": 12.0, "jitterMs": 2.0, "dropped": 0}, now=10.0)
    assert q2.tick(10.1, tx_ms=4.0, mode="desktop", fps=60.0) == pytest.approx(30.0)
    assert q2.tick(10.2, tx_ms=4.0, mode="desktop", fps=60.0) == pytest.approx(30.0)
    q2.telemetry.update({"maxMbps": 80, "stage": 0, "queue": 0, "decodeMs": 10.0}, now=11.0)
    assert q2.tick(11.5, tx_ms=8.0, mode="desktop", fps=60.0) == pytest.approx(30.0)
    assert q2._healthy_since is not None
