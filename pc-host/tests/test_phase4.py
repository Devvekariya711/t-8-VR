"""Tests for Phase 4: Wi-Fi UDP discovery beacon, dynamic NVENC bitrate, and thermal profiler parsers."""

from __future__ import annotations

import socket
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nvenc_encoder import NvencZeroLatencyEncoder  # noqa: E402
from protocol import DISCOVERY_BEACON_PREFIX, DISCOVERY_PROBE  # noqa: E402
from thermal_profile import (  # noqa: E402
    TelemetrySample,
    build_matrix_configs,
    compute_matrix_timings,
    parse_battery_dump,
    parse_t8vr_log_line,
    parse_thermal_dump,
    summarize_combo,
    summarize_samples,
)
from wifi_discovery import WifiDiscoveryBeacon  # noqa: E402


def test_wifi_discovery_beacon_responds_to_probe() -> None:
    # Pick a free UDP port for deterministic unit test
    probe_srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    probe_srv.bind(("127.0.0.1", 0))
    free_port = probe_srv.getsockname()[1]
    probe_srv.close()

    beacon = WifiDiscoveryBeacon(pose_port=9944, video_port=9945, discovery_port=free_port)
    beacon.start()
    client = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    client.settimeout(2.0)
    try:
        client.sendto(DISCOVERY_PROBE, ("127.0.0.1", free_port))
        data, _ = client.recvfrom(256)
        parts = data.decode("utf-8").split("|")
        assert parts[0] == DISCOVERY_BEACON_PREFIX
        assert parts[1] == "9944"
        assert parts[2] == "9945"
    finally:
        client.close()
        beacon.stop()


def test_nvenc_dynamic_bitrate_adaptation() -> None:
    enc = NvencZeroLatencyEncoder(width=1280, height=720, fps=60, bitrate_mbps=24.0, codec="hevc", preset="p1")
    try:
        payload1, key1 = enc.encode_staging(force_idr=True)
        assert key1 and len(payload1) > 0
        assert enc.set_bitrate_mbps(8.5) == 8.5
        assert enc.set_bitrate_mbps(1.0) == 4.0
        assert enc.set_bitrate_mbps(100.0) == 60.0
        payload2, _ = enc.encode_staging(force_idr=False)
        assert len(payload2) > 0
    finally:
        enc.close()


def test_thermal_profiler_parsers_and_summary() -> None:
    bat_sample = """
    status: 4
    level: 85
    temperature: 365
    current_avg:-2, ps:false
    """
    th_sample = """
    Thermal Status: 1
    Temperature{mValue=41.2, mType=0, mName=AP, mStatus=0}
    Temperature{mValue=37.4, mType=3, mName=SKIN, mStatus=1}
    Temperature{mValue=34.8, mType=4, mName=USB, mStatus=0}
    """
    log_sample = (
        "12-10 12:40:01.100 1000 1000 I T8VR    : "
        "WIFI OK | IMU 487Hz | Disp 60 | Vid 60 | Echo 38.4ms | Jit 1.2ms | Dec 9.1ms | Draw 6.00ms | 36.5°C"
    )

    assert parse_battery_dump(bat_sample) == (85, 4, 36.5, -2)
    assert parse_thermal_dump(th_sample) == (1, 41.2, 37.4, 34.8)
    assert parse_t8vr_log_line(log_sample) == (60.0, 60.0, 38.4, 9.1, 6.0, 1.2)

    s0 = TelemetrySample(elapsed_s=0.0, label="test", bat_c=35.0, skin_c=34.0, ap_c=37.0, echo_ms=36.0, dec_ms=9.0, draw_ms=6.0)
    s1 = TelemetrySample(elapsed_s=60.0, label="test", bat_c=36.2, skin_c=35.5, ap_c=39.0, thermal_status=0, echo_ms=40.0, dec_ms=10.0, draw_ms=6.0)
    summary = summarize_samples([s0, s1])
    assert "BAT 35.0->36.2C (+1.2C)" in summary
    assert "avg Echo=38.0ms" in summary


def test_matrix_configs_and_30min_budget() -> None:
    configs = build_matrix_configs()
    assert len(configs) == 12
    assert {(c.link, c.hz, c.dim_pct) for c in configs} == {
        (link, hz, dim)
        for link in ("usb", "wifi")
        for hz in (60, 120)
        for dim in (15, 35, 70)
    }
    run_s, cool_s = compute_matrix_timings(total_minutes=30.0, cooldown_sec=30, n_combos=len(configs))
    total_s = len(configs) * run_s + (len(configs) - 1) * cool_s
    assert total_s <= 1800
    assert run_s >= 120

    s0 = TelemetrySample(elapsed_s=0.0, label=configs[0].label, bat_c=31.0, skin_c=33.0, ap_c=37.0, disp_fps=60.0, vid_fps=60.0, echo_ms=26.0, dec_ms=9.0, draw_ms=4.0, jitter_ms=1.0)
    s1 = TelemetrySample(elapsed_s=120.0, label=configs[0].label, bat_c=31.5, skin_c=34.0, ap_c=39.5, thermal_status=0, disp_fps=60.0, vid_fps=60.0, echo_ms=28.0, dec_ms=10.0, draw_ms=4.5, jitter_ms=1.2)
    res = summarize_combo(configs[0], [s0, s1])
    assert res.bat_delta_c == 0.5
    assert res.skin_delta_c == 1.0
    assert res.avg_echo_ms == 27.0

    # 3+ samples exclude t=0s codec startup spike from steady-state latency averages
    s_spike = TelemetrySample(elapsed_s=0.0, label=configs[0].label, bat_c=31.0, skin_c=33.0, ap_c=37.0, disp_fps=60.0, vid_fps=60.0, echo_ms=42.0, dec_ms=656.0, draw_ms=14.0, jitter_ms=8.0)
    s_steady1 = TelemetrySample(elapsed_s=3.0, label=configs[0].label, bat_c=31.2, skin_c=33.4, ap_c=38.0, disp_fps=60.0, vid_fps=60.0, echo_ms=36.0, dec_ms=10.0, draw_ms=5.0, jitter_ms=1.5)
    s_steady2 = TelemetrySample(elapsed_s=6.0, label=configs[0].label, bat_c=31.5, skin_c=34.0, ap_c=39.0, disp_fps=60.0, vid_fps=60.0, echo_ms=38.0, dec_ms=12.0, draw_ms=6.0, jitter_ms=2.5)
    res_steady = summarize_combo(configs[0], [s_spike, s_steady1, s_steady2])
    assert res_steady.bat_delta_c == 0.5
    assert res_steady.skin_delta_c == 1.0
    assert res_steady.avg_dec_ms == 11.0
    assert res_steady.avg_echo_ms == 37.0


def test_wrapup_2k_defaults_spatial_aq_and_anisotropy() -> None:
    import inspect
    import server
    from stereo_renderer import StereoTestRenderer

    sig = inspect.signature(server.run_server)
    assert sig.parameters["width"].default == 3840
    assert sig.parameters["height"].default == 1776
    assert sig.parameters["fps"].default == 60
    assert sig.parameters["bitrate_mbps"].default == 30.0
    assert sig.parameters["capture_max_width"].default == 1920
    assert server.QUALITY_PRESETS["2k"] == (3840, 1776)
    assert server.QUALITY_PRESETS["balanced"] == (3520, 1620)
    assert server.QUALITY_PRESETS["native"] == (2340, 1080)

    # Default ULL 3840x1776 @ 30 Mbps HEVC + explicit Spatial AQ option must open & encode cleanly
    enc = NvencZeroLatencyEncoder(width=3840, height=1776, fps=60, bitrate_mbps=30.0, codec="hevc", preset="p1")
    enc_aq = NvencZeroLatencyEncoder(width=1280, height=720, fps=60, bitrate_mbps=30.0, codec="hevc", preset="p1", spatial_aq=True)
    try:
        payload, is_key = enc.encode_staging(force_idr=True)
        assert is_key and len(payload) > 0
        payload_aq, is_key_aq = enc_aq.encode_staging(force_idr=True)
        assert is_key_aq and len(payload_aq) > 0
    finally:
        enc.close()
        enc_aq.close()

    # Anisotropic mipmap texture upload on StereoTestRenderer
    renderer = StereoTestRenderer(width=1280, height=720)
    try:
        frame = b"\x80" * (320 * 180 * 4)
        renderer.upload_bgra(320, 180, frame)
        assert renderer.media_bgra_tex is not None
        assert float(renderer.media_bgra_tex.anisotropy) >= 1.0
    finally:
        renderer.close()
