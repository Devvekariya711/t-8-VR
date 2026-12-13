"""Phase 12 comprehensive test suite: binaural HRTF, WASAPI loopback, freeform windows,
ultrawide projection, PTP clock sync, measured lens LUT, clipboard sync, clip recorder, and profiles.
"""

from __future__ import annotations

import json
import math
import queue
import sys
import threading
import time
from pathlib import Path

import av
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from adaptive_quality import AdaptiveQuality  # noqa: E402
from clipboard_sync import MAX_CLIP_BYTES, ClipboardSyncService  # noqa: E402
from clip_recorder import ClipRecorder  # noqa: E402
from clock_sync import ClockSyncEstimator  # noqa: E402
from device_profiles import resolve_device_profile  # noqa: E402
from encoder_probe import probe_encoders, select_best_encoder  # noqa: E402
from lens_lut import (  # noqa: E402
    build_distortion_lut_mesh,
    get_lens_preset,
    load_distortion_lut,
    sample_lut_bilinear,
    save_distortion_lut,
)
from menu_protocol import COMMAND, HELLO, TELEMETRY, MessageReader, pack_message  # noqa: E402
from menu_service import MenuService  # noqa: E402
from nvenc_encoder import NvencZeroLatencyEncoder  # noqa: E402
from protocol import (  # noqa: E402
    AUDIO_CODEC_IMA_ADPCM,
    AUDIO_MAGIC,
    CALIB_MAGIC,
    POSE_MAGIC,
    SYNC_MAGIC,
    AudioFrameHeader,
    ClockSyncPacket,
    PosePacket,
)
from server import CalibState, ContentState, apply_projection_layout  # noqa: E402
from spatial_audio import (  # noqa: E402
    BLOCK_FRAMES,
    SAMPLE_RATE,
    BinauralAudioMixer,
    BinauralSpatializer,
    compute_binaural_params,
    decode_ima_adpcm_stereo,
    encode_ima_adpcm_stereo,
    world_dir_to_head_dir,
    yaw_pitch_to_world_dir,
)
from stereo_renderer import StereoTestRenderer  # noqa: E402
from wasapi_capture import WasapiAudioTap  # noqa: E402
from window_capture import (  # noqa: E402
    WindowManager,
    _slot_is_visible_in_fov,
    quat_to_yaw_pitch_deg,
    slot_hit,
)


class _DummyGaze:
    def __init__(self) -> None:
        self.woken = 0

    def wake(self) -> None:
        self.woken += 1


class _DummyOpenTrack:
    enabled = False


class _DummyChannel:
    def __init__(self) -> None:
        self.closed = False
        self.sent: list[tuple[int, dict]] = []

    def message(self, kind: int, value: dict, low: bool = False) -> bool:
        self.sent.append((kind, value))
        return True


def _quat_yaw(deg: float) -> tuple[float, float, float, float]:
    r = math.radians(deg) * 0.5
    return (math.cos(r), 0.0, math.sin(r), 0.0)


def test_binaural_spatializer_itd_ild_and_head_tracking() -> None:
    # Looking straight ahead (0, 0, -1); source at +60 deg right
    q_front = (1.0, 0.0, 0.0, 0.0)
    d_right = world_dir_to_head_dir(yaw_pitch_to_world_dir(60.0, 0.0), q_front)
    dl, dr, gl, gr, sl, sr = compute_binaural_params(d_right)
    assert dl > dr, "Right-side source must delay left ear relative to right ear"
    assert gr > gl, "Right-side source must be louder in right ear"
    assert sl > sr, "Head shadow attenuation must be stronger on far left ear"

    # Turn head -60 deg? Wait: CCW yaw rotation +Y right-hand rule turns head LEFT (+yaw) vs RIGHT (-yaw)
    # Check both opposite yaws: turning head toward source brings |d_head.x| near 0 and equalizes ears
    t = np.linspace(0.0, BLOCK_FRAMES / SAMPLE_RATE, BLOCK_FRAMES, endpoint=False)
    tone = (np.sin(2.0 * np.pi * 660.0 * t) * 14000.0).astype(np.int16)
    mono_stereo = np.column_stack((tone, tone)).astype(np.int16).tobytes()

    sp_right = BinauralSpatializer(spread_deg=0.0)
    sp_right.process(mono_stereo, pose_quat=q_front, yaw_deg=60.0, pitch_deg=0.0)
    out_facing_front = sp_right.process(mono_stereo, pose_quat=q_front, yaw_deg=60.0, pitch_deg=0.0)
    rms_l = float(np.sqrt(np.mean(out_facing_front[:, 0] ** 2)))
    rms_r = float(np.sqrt(np.mean(out_facing_front[:, 1] ** 2)))
    assert rms_r > rms_l * 1.35

    # Find which yaw sign rotates forward (0,0,-1) to (sin 60, 0, -cos 60): -60 deg around +Y
    sp_turned = BinauralSpatializer(spread_deg=0.0)
    out_turned_toward = sp_turned.process(mono_stereo, pose_quat=_quat_yaw(-60.0), yaw_deg=60.0, pitch_deg=0.0)
    rms_lt = float(np.sqrt(np.mean(out_turned_toward[:, 0] ** 2)))
    rms_rt = float(np.sqrt(np.mean(out_turned_toward[:, 1] ** 2)))
    assert abs(rms_lt - rms_rt) < 0.03 * max(rms_lt, rms_rt)


def test_binaural_mixer_and_adpcm_roundtrip() -> None:
    mixer = BinauralAudioMixer()
    t = np.linspace(0.0, BLOCK_FRAMES / SAMPLE_RATE, BLOCK_FRAMES, endpoint=False)
    s1 = (np.sin(2.0 * np.pi * 440.0 * t) * 10000.0).astype(np.int16)
    s2 = (np.sin(2.0 * np.pi * 880.0 * t) * 8000.0).astype(np.int16)
    pcm1 = np.column_stack((s1, s1)).astype(np.int16).tobytes()
    pcm2 = np.column_stack((s2, s2)).astype(np.int16).tobytes()

    mixer.push_source("slot_0", pcm1, yaw_deg=-60.0)
    mixer.push_source("slot_2", pcm2, yaw_deg=+60.0)
    mixed = mixer.pop_mixed_block(pose_quat=(1.0, 0.0, 0.0, 0.0), block_frames=BLOCK_FRAMES)
    assert mixed is not None
    pcm_mix, rms = mixed
    assert len(pcm_mix) == BLOCK_FRAMES * 4
    assert 0.05 < rms < 0.9

    adpcm = encode_ima_adpcm_stereo(pcm_mix)
    assert len(adpcm) == 8 + BLOCK_FRAMES
    decoded = decode_ima_adpcm_stereo(adpcm)
    assert len(decoded) == BLOCK_FRAMES * 4
    orig_arr = np.frombuffer(pcm_mix, dtype=np.int16).astype(np.float32)
    dec_arr = np.frombuffer(decoded, dtype=np.int16).astype(np.float32)
    mean_err = float(np.mean(np.abs(orig_arr - dec_arr)))
    assert mean_err < 160.0


def test_wasapi_default_loopback_opens_cleanly() -> None:
    tap = WasapiAudioTap(target_pid=0, allow_fallback=True)
    try:
        assert tap.active is True
        pcm = tap.read(BLOCK_FRAMES)
        assert isinstance(pcm, bytes)
        assert len(pcm) % 4 == 0
    finally:
        tap.close()


def test_wire_audio_and_clock_sync_roundtrip() -> None:
    ahdr = AudioFrameHeader(seq=42, codec_flags=AUDIO_CODEC_IMA_ADPCM, payload_len=968)
    raw_a = ahdr.pack()
    assert len(raw_a) == 16
    assert AudioFrameHeader.unpack(raw_a) == ahdr

    spkt = ClockSyncPacket(seq=7, t1_client_ns=1000, t2_host_ns=2050, t3_host_ns=2100)
    raw_s = spkt.pack()
    assert len(raw_s) == 32
    assert ClockSyncPacket.unpack(raw_s) == spkt

    mr = MessageReader(from_phone=True)
    menu_pkt = pack_message(COMMAND, {"id": 9, "action": "record", "value": True})
    pose_pkt = PosePacket(seq_id=1, client_ts_ns=50, qw=1.0, qx=0.0, qy=0.0, qz=0.0).pack()
    stream = menu_pkt + raw_s[:12] + raw_s[12:] + pose_pkt + menu_pkt + pose_pkt + raw_s
    # Feed byte chunks of irregular sizes to verify SYNC_MAGIC size=32 across boundaries
    parsed: list[int] = []
    for off in range(0, len(stream), 19):
        for m, _p in mr.feed(stream[off : off + 19]):
            parsed.append(m)
    assert parsed == [COMMAND, SYNC_MAGIC, POSE_MAGIC, COMMAND, POSE_MAGIC, SYNC_MAGIC]


def test_clock_sync_estimator_prediction_lead() -> None:
    est = ClockSyncEstimator(base_lead_ms=12.0)
    # Uninitialized client telemetry report (0.0 ms) must be a non-blocking no-op
    ignored = est.update_from_client_report(0.0, 0)
    assert ignored.samples == 0

    # 4 ms RTT (4,000,000 ns) with +1,000,000,000 ns host offset
    stats = est.record_exchange(
        t1_client_ns=10_000_000,
        t2_host_ns=1_012_000_000,
        t3_host_ns=1_012_100_000,
        t4_client_ns=14_100_000,
    )
    assert stats.samples == 1
    assert abs(stats.rtt_ms - 4.0) < 0.05
    assert abs(stats.clock_offset_ns - 1_000_000_000) < 200_000
    assert 0.006 <= est.recommended_lead_sec(encode_ms=10.0) <= 0.045

    # Updating from client report must not deadlock while holding _lock
    rep = est.update_from_client_report(6.4, 987_654)
    assert rep.samples == 2
    assert abs(rep.rtt_ms - 6.4) < 0.05
    assert rep.clock_offset_ns == 987_654


def test_freeform_windows_visibility_and_ultrawide_renderer(tmp_path: Path) -> None:
    layout_path = tmp_path / "window-layout.json"
    wm = WindowManager(layout_path=layout_path)
    try:
        wm.entries = {
            "w0": {"id": "w0", "title": "Editor", "hwnd": 1001, "pid": 111},
            "w1": {"id": "w1", "title": "Browser", "hwnd": 1002, "pid": 222},
        }
        wm.command({"slot": 0, "op": "assign", "value": "w0"})
        wm.command({"slot": 1, "op": "assign", "value": "w1"})
        wm.command({"slot": 1, "op": "set_pose", "value": {"yaw": 30.0, "pitch": 15.0, "distance": 1.8}})
        snap = wm.snapshot()
        assert snap[1]["yaw"] == 30.0
        assert snap[1]["pitch"] == 15.0
        assert snap[1]["distance"] == 1.8

        # Ray aimed straight ahead vs aimed at (yaw=30, pitch=15)
        hit_off, _, _ = slot_hit((1.0, 0.0, 0.0, 0.0), snap[1], aspect=16.0 / 9.0)
        assert not hit_off

        # Quaternion pitching up +15 deg and turning right (-30 deg yaw around Y)
        cy, sy = math.cos(math.radians(-30.0) * 0.5), math.sin(math.radians(-30.0) * 0.5)
        cp, sp = math.cos(math.radians(15.0) * 0.5), math.sin(math.radians(15.0) * 0.5)
        qy = (cy, 0.0, sy, 0.0)
        qp = (cp, sp, 0.0, 0.0)
        # q = qy * qp
        q_target = (
            qy[0] * qp[0] - qy[2] * qp[1],
            qy[0] * qp[1] + qy[2] * qp[0] * 0.0 + qy[1] * qp[0],
            qy[2] * qp[0],
            -qy[2] * qp[1],
        )
        # Compute normalized qy * qp explicitly:
        w = qy[0] * qp[0] - qy[1] * qp[1] - qy[2] * qp[2] - qy[3] * qp[3]
        x = qy[0] * qp[1] + qy[1] * qp[0] + qy[2] * qp[3] - qy[3] * qp[2]
        y = qy[0] * qp[2] - qy[1] * qp[3] + qy[2] * qp[0] + qy[3] * qp[1]
        z = qy[0] * qp[3] + qy[1] * qp[2] - qy[2] * qp[1] + qy[3] * qp[0]
        hit_on, u, v = slot_hit((w, x, y, z), snap[1], aspect=16.0 / 9.0)
        assert hit_on and abs(u - 0.5) < 0.03 and abs(v - 0.5) < 0.03

        gy, gp = quat_to_yaw_pitch_deg((w, x, y, z))
        assert abs(gy - 30.0) < 0.5 and abs(gp - 15.0) < 0.5

        assert _slot_is_visible_in_fov((w, x, y, z), snap[1], max_angle_deg=74.0)
        assert not _slot_is_visible_in_fov((1.0, 0.0, 0.0, 0.0), {"slot": 0, "yaw": -120.0, "pitch": 0.0})

        wm.command({"slot": 0, "op": "preset_panorama"})
        pan = wm.snapshot()
        assert [s["yaw"] for s in pan] == [-48.0, 0.0, 48.0]

        wm.command({"slot": 0, "op": "reset_layout"})
        rst = wm.snapshot()
        assert [s["yaw"] for s in rst] == [-60.0, 0.0, 60.0]
    finally:
        wm.close()

    # GPU render verification of freeform windows and ultrawide mode
    renderer = StereoTestRenderer(width=2560, height=1200, fov_y_deg=110.0)
    try:
        y_buf = bytearray(2560 * 1200)
        uv_buf = bytearray(2560 * 600)
        apply_projection_layout(renderer, "desktop", "ultrawide")
        assert renderer.ultrawide_desktop is True
        assert renderer.content_mode == "cinema"
        bgra = np.full((1080, 1920, 4), 180, dtype=np.uint8).tobytes()
        renderer.upload_bgra(1920, 1080, bgra)
        renderer.render_nv12((1.0, 0.0, 0.0, 0.0), 0.1, y_buf, uv_buf)
        assert max(y_buf) > 100

        # Freeform window pass
        renderer.content_mode = "windows"
        renderer.window_slots = [
            {"slot": 0, "id": "w0", "title": "Code", "scale": 1.0, "curved": True, "yaw": -35.0, "pitch": 12.0, "distance": 1.9},
            {"slot": 1, "id": "", "title": "", "scale": 1.0, "curved": True, "yaw": 0.0, "pitch": 0.0, "distance": 2.2},
            {"slot": 2, "id": "", "title": "", "scale": 1.0, "curved": True, "yaw": 60.0, "pitch": 0.0, "distance": 2.2},
        ]
        renderer.window_sizes = (1280, 720, 0, 0, 0, 0)
        renderer.render_nv12((1.0, 0.0, 0.0, 0.0), 0.2, y_buf, uv_buf)
        assert len(y_buf) == 2560 * 1200
    finally:
        renderer.close()


def test_lens_lut_presets_profiles_clipboard_probe_and_recorder(tmp_path: Path) -> None:
    preset = get_lens_preset("aspheric_42mm")
    assert preset.k1 < 0.55 and preset.view_fov_deg > 96.0

    mesh = build_distortion_lut_mesh(grid_n=17, k1=preset.k1, k2=preset.k2, zoom=preset.zoom)
    out_lut = save_distortion_lut(mesh, tmp_path / "lens_lut.json")
    loaded = load_distortion_lut(out_lut)
    assert loaded is not None and loaded["gridN"] == 17
    cu, cv = sample_lut_bilinear(loaded, "left", 0.5, 0.5)
    assert abs(cu - 0.5) < 0.02 and abs(cv - 0.5) < 0.02

    a35 = resolve_device_profile(model="SM-A356E", manufacturer="samsung")
    assert a35["preferredHz"] == 60
    assert a35["recommendedWidth"] == 3840 and a35["recommendedHeight"] == 1776
    fallback = resolve_device_profile(model="Pixel 99", manufacturer="Google")
    assert fallback["id"] == "generic_cardboard"

    store = {"text": "pc-initial"}
    clip = ClipboardSyncService(
        reader=lambda: store["text"],
        writer=lambda s: store.__setitem__("text", s) or True,
    )
    assert clip.poll_pc_changed() == ("pc-initial", clip.pull_pc_clipboard()[1])
    assert clip.poll_pc_changed() is None
    clip.accept_from_phone("hello from android")
    assert store["text"] == "hello from android"
    assert clip.poll_pc_changed() is None

    encoders = probe_encoders(active_verify=True)
    assert any(e.usable for e in encoders)
    best = select_best_encoder("hevc", active_verify=True)
    assert "hevc" in best or best == "libx264"

    # Encode a short real NVENC clip and verify ClipRecorder writes valid .mp4
    enc = NvencZeroLatencyEncoder(width=640, height=360, fps=60, bitrate_mbps=6.0, codec="hevc")
    rec = ClipRecorder(output_dir=tmp_path / "captures")
    try:
        y = np.full(640 * 360, 128, dtype=np.uint8)
        uv = np.full(640 * 180, 128, dtype=np.uint8)
        rec.start(codec="hevc", width=640, height=360, fps=60)
        for i in range(15):
            payload, is_key = enc.encode_buffers(y, uv, force_idr=(i == 0))
            if payload:
                rec.submit_packet(payload, is_key)
        mp4_path = Path(rec.stop())
        assert mp4_path.is_file() and mp4_path.suffix == ".mp4"
        assert mp4_path.stat().st_size > 200
        with av.open(str(mp4_path), "r") as container:
            assert len(container.streams.video) == 1
    finally:
        enc.close()
        rec.stop()


def test_menu_service_phase12_commands_and_state_budget(tmp_path: Path) -> None:
    content = ContentState()
    lock = threading.Lock()
    calib = CalibState()
    calib_lock = threading.Lock()
    stop = threading.Event()
    wm = WindowManager(layout_path=tmp_path / "win.json")
    clip = ClipboardSyncService(reader=lambda: "host-clip-text", writer=lambda s: True)
    clock = ClockSyncEstimator()
    clock.record_exchange(1_000_000, 1_100_000, 1_150_000, 3_500_000)

    svc = MenuService(
        content=content,
        content_lock=lock,
        calib=calib,
        calib_lock=calib_lock,
        save_calib=lambda _c: None,
        gaze=_DummyGaze(),
        opentrack=_DummyOpenTrack(),
        stop=stop,
        quality=AdaptiveQuality(30.0, 80.0),
        windows=wm,
        clipboard=clip,
        device_resolver=resolve_device_profile,
        clock_sync=clock,
    )
    ch = _DummyChannel()
    try:
        svc.attach(ch)
        svc.receive(ch, TELEMETRY, {"maxMbps": 80, "clockRttMs": 0.0, "clockOffsetNs": 0})
        svc.receive(ch, TELEMETRY, {"maxMbps": 80, "clockRttMs": 4.2, "clockOffsetNs": 555_000})
        for cid, act, val in (
            (1, "spatial_audio", False),
            (2, "audio_output", "phone"),
            (3, "lens_preset", "aspheric_42mm"),
            (4, "clipboard_pull", None),
            (5, "format", "ultrawide"),
            (6, "device_info", {"model": "SM-A356E", "manufacturer": "samsung"}),
        ):
            svc._last_cmd_extra = None
            svc._execute(ch, {"id": cid, "action": act, "value": val})
            svc._result(ch, cid, True, extra=svc._last_cmd_extra)

        snap = svc.snapshot()
        raw = json.dumps(snap, separators=(",", ":")).encode("utf-8")
        assert len(raw) <= 1012
        assert snap["spatialAudio"] is False
        assert snap["audioOutput"] == "phone"
        assert snap["lensPreset"] == "aspheric_42mm"
        assert snap["format"] == "ultrawide"
        assert snap["clockRttMs"] > 0.0
        assert calib.k1 < 0.55

        pull_res = [msg for kind, msg in ch.sent if msg.get("id") == 4][-1]
        assert pull_res["clipText"] == "host-clip-text"
    finally:
        stop.set()
        svc.thread.join(timeout=1.5)
        wm.close()
