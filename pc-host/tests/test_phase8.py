"""Tests for Phase 8: Spectator Mirror, In-VR Gaze Keyboard / Win+H, .srt Subtitles, and Launcher."""

from __future__ import annotations

import math
import sys
import threading
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gaze_input import GazeMouseController, VK_LWIN, VK_H, VK_RETURN  # noqa: E402
from protocol import (  # noqa: E402
    INPUT_ACTION_CLICK,
    INPUT_ACTION_DICTATE,
    INPUT_ACTION_KB_ACTIVE,
    INPUT_ACTION_KEY_UNICODE,
    INPUT_ACTION_KEY_VK,
    InputPacket,
)
from server import ContentState, apply_projection_layout, handle_input_packet  # noqa: E402
from spectator_mirror import SpectatorMirror  # noqa: E402
from stereo_renderer import StereoTestRenderer  # noqa: E402
from subtitles import (  # noqa: E402
    SrtSubtitleTrack,
    SubtitleOverlayRasterizer,
    find_adjacent_srt,
    parse_srt,
)


class _MockKeyboardBackend:
    def __init__(self, w: int = 1920, h: int = 1080) -> None:
        self.w = w
        self.h = h
        self.cursor = (0, 0)
        self.typed_chars: list[str] = []
        self.events: list[tuple] = []

    def get_screen_size(self) -> tuple[int, int]:
        return (self.w, self.h)

    def get_cursor_pos(self) -> tuple[int, int]:
        return self.cursor

    def move_cursor(self, x: int, y: int) -> None:
        self.cursor = (x, y)
        self.events.append(("move", x, y))

    def left_click(self, x: int, y: int) -> None:
        self.events.append(("left", x, y))

    def right_click(self, x: int, y: int) -> None:
        self.events.append(("right", x, y))

    def double_click(self, x: int, y: int) -> None:
        self.events.append(("double", x, y))

    def scroll(self, delta_ticks: float) -> None:
        self.events.append(("scroll", delta_ticks))

    def tap_vk(self, vk_code: int) -> None:
        self.events.append(("vk", vk_code))

    def send_unicode_text(self, text: str) -> None:
        self.typed_chars.append(text)
        self.events.append(("unicode", text))

    def tap_hotkey(self, *vk_codes: int) -> None:
        self.events.append(("hotkey", vk_codes))


def test_phase8_unicode_keyboard_vk_dictation_and_gaze_pause() -> None:
    backend = _MockKeyboardBackend()
    gaze = GazeMouseController(backend=backend, enabled=True)
    lock = threading.Lock()
    content = ContentState(mode="desktop")

    # Open in-VR keyboard -> pauses desktop clicks while user turns head across keys
    handle_input_packet(InputPacket(1, INPUT_ACTION_KB_ACTIVE, 1, flags=1), lock, content, gaze)
    assert content.kb_active is True

    gaze.update_gaze((1.0, 0.0, 0.0, 0.0), 105.0, 1.9, 16.0 / 9.0, 0, follow_cursor=False)
    handle_input_packet(InputPacket(2, INPUT_ACTION_CLICK, 2), lock, content, gaze)
    assert not any(ev[0] == "left" for ev in backend.events)

    # Type a 5-word search query via UTF-16 InputPacket + Return + Win+H dictation
    query = "how to bake crisp pizza"
    for i, ch in enumerate(query, start=3):
        pkt = InputPacket(i, INPUT_ACTION_KEY_UNICODE, i * 1000, flags=ord(ch))
        dec = InputPacket.unpack(pkt.pack())
        handle_input_packet(dec, lock, content, gaze)

    handle_input_packet(InputPacket(99, INPUT_ACTION_KEY_VK, 99, flags=VK_RETURN), lock, content, gaze)
    handle_input_packet(InputPacket(100, INPUT_ACTION_DICTATE, 100), lock, content, gaze)

    assert "".join(backend.typed_chars) == query
    assert ("vk", VK_RETURN) in backend.events
    assert ("hotkey", (VK_LWIN, VK_H)) in backend.events

    # Close keyboard -> mouse clicks resume normally
    handle_input_packet(InputPacket(101, INPUT_ACTION_KB_ACTIVE, 101, flags=0), lock, content, gaze)
    assert content.kb_active is False
    handle_input_packet(InputPacket(102, INPUT_ACTION_CLICK, 102), lock, content, gaze)
    assert ("left", 960, 540) in backend.events


def test_srt_parser_discovery_and_stereo_overlay(tmp_path: Path) -> None:
    srt_content = (
        "\ufeff1\r\n"
        "00:00:01,000 --> 00:00:03,500\r\n"
        "<i>Hello</i> JioDive\r\n"
        "\r\n"
        "2\r\n"
        "00:00:04.000 --> 00:00:06.250\r\n"
        "Line one\r\nLine two\r\n"
    )
    vid = tmp_path / "demo_movie.mp4"
    vid.write_bytes(b"")
    srt_file = tmp_path / "demo_movie.en.srt"
    with open(srt_file, "w", encoding="utf-8", newline="") as f:
        f.write(srt_content)

    found = find_adjacent_srt(vid)
    assert found == srt_file

    cues = parse_srt(srt_content)
    assert len(cues) == 2
    assert cues[0].text == "Hello JioDive"

    track = SrtSubtitleTrack.from_file(srt_file)
    assert track.get_active(0.5) == (0, "")
    assert track.get_active(2.0) == (1, "Hello JioDive")
    assert track.get_active(5.0) == (2, "Line one\nLine two")

    raster = SubtitleOverlayRasterizer(1280, 180)
    try:
        rgba = raster.rasterize("Hello JioDive Subtitles")
        arr = np.frombuffer(rgba, dtype=np.uint8).reshape((180, 1280, 4))
        assert int(arr[:, :, 3].max()) >= 200
        assert int(arr[:, :, :3].max()) >= 240
        assert int(arr[0, 0, 3]) == 0

        renderer = StereoTestRenderer(width=1280, height=720, fov_y_deg=110.0)
        try:
            bg = np.full((360, 640, 4), 24, dtype=np.uint8)
            bg[:, :, 3] = 255
            renderer.upload_bgra(640, 360, bg.tobytes())
            y_no_sub = np.empty((720, 1280), dtype=np.uint8)
            uv_no_sub = np.empty((360, 1280), dtype=np.uint8)
            y_sub = np.empty((720, 1280), dtype=np.uint8)
            uv_sub = np.empty((360, 1280), dtype=np.uint8)

            # 1) Curved cinema screen overlay
            apply_projection_layout(renderer, "desktop", "flat")
            renderer.clear_subtitle()
            renderer.render_nv12((1.0, 0.0, 0.0, 0.0), 0.0, y_no_sub, uv_no_sub)
            renderer.set_subtitle_rgba(1280, 180, rgba)
            renderer.render_nv12((1.0, 0.0, 0.0, 0.0), 0.0, y_sub, uv_sub)
            diff_cinema = np.abs(y_sub.astype(np.int32) - y_no_sub.astype(np.int32))
            assert int(diff_cinema.max()) > 120

            # 2) Spherical VR180 overlay
            apply_projection_layout(renderer, "media", "vr180")
            renderer.clear_subtitle()
            renderer.render_nv12((1.0, 0.0, 0.0, 0.0), 0.0, y_no_sub, uv_no_sub)
            renderer.set_subtitle_rgba(1280, 180, rgba)
            renderer.render_nv12((1.0, 0.0, 0.0, 0.0), 0.0, y_sub, uv_sub)
            diff_sphere = np.abs(y_sub.astype(np.int32) - y_no_sub.astype(np.int32))
            assert int(diff_sphere.max()) > 120
        finally:
            renderer.close()
    finally:
        raster.close()


def test_spectator_mirror_left_eye_and_window_exclusion() -> None:
    renderer = StereoTestRenderer(width=2340, height=1080, fov_y_deg=110.0)
    mirror = SpectatorMirror(2340, 1080)
    try:
        assert mirror.start() is True
        assert mirror.capture_excluded is True

        y = bytearray(2340 * 1080)
        uv = bytearray(2340 * 540)
        apply_projection_layout(renderer, "scene", "flat")

        # Warmup GPU pipeline
        for i in range(5):
            renderer.render_nv12((1.0, 0.0, 0.0, 0.0), i * 0.016, y, uv)
            mirror.submit_nv12(y, uv, 2340, 1080, every_n=1, min_interval_s=0.0)

        arr = mirror.latest_bgra()
        assert arr is not None
        assert arr.shape == (540, 585, 4)
        assert int(arr[:, :, :3].max()) > 180
        assert int(arr[:, :, 3].min()) == 255

        # Measure median per-frame mirror overhead across 3 passes of 30 frames
        base_samples = []
        mir_samples = []
        for _ in range(3):
            t0 = time.perf_counter()
            for i in range(30):
                renderer.render_nv12((1.0, 0.0, 0.0, 0.0), i * 0.016, y, uv)
            base_samples.append((time.perf_counter() - t0) * 1000.0 / 30.0)

            t1 = time.perf_counter()
            for i in range(30):
                renderer.render_nv12((1.0, 0.0, 0.0, 0.0), i * 0.016, y, uv)
                mirror.submit_nv12(y, uv, 2340, 1080, every_n=2, min_interval_s=0.030)
            mir_samples.append((time.perf_counter() - t1) * 1000.0 / 30.0)
        base_ms = float(np.median(base_samples))
        with_mirror_ms = float(np.median(mir_samples))
        overhead_ms = max(0.0, with_mirror_ms - base_ms)
        print(f"\n[mirror-bench] base={base_ms:.3f}ms with_mirror={with_mirror_ms:.3f}ms overhead={overhead_ms:.3f}ms")
        assert overhead_ms < 0.30
    finally:
        mirror.stop()
        renderer.close()


def test_launcher_phase8_options(monkeypatch) -> None:
    import tkinter as tk
    import launcher

    monkeypatch.setattr(launcher.LauncherApp, "start_stream", lambda self: None)
    root = tk.Tk()
    root.withdraw()
    try:
        app = launcher.LauncherApp(root)
        root.update_idletasks()
        assert app.mirror_var.get() is False
        assert app.srt_path is None
        app.mirror_var.set(True)
        assert app.mirror_var.get() is True
        app.on_close()
    finally:
        try:
            root.destroy()
        except Exception:
            pass
