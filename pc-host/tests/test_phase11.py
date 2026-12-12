"""Phase 11 black-box acceptance, regression & GPU benchmark tests (R1–R5, F7, F8, F9)."""
from __future__ import annotations

import io
import json
import math
from pathlib import Path
import struct
import sys
import threading
import time
import zipfile
import zlib

import cv2
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from adaptive_quality import AdaptiveQuality
from depth_card import DepthCardGenerator
from gaze_input import GazeMouseController
from media_player import MediaPlayer, detect_media_layout
from media_session import MediaSession
import menu_library
from menu_library import IMAGE_EXTENSIONS, MenuLibrary
from menu_protocol import COMMAND, MAX_PAYLOAD, RESULT, STATE, pack_message
from menu_service import MenuService
from opentrack_bridge import OpenTrackSender
import server
from server import (
    CalibState,
    ContentState,
    QUALITY_PRESETS,
    _stdin_control_loop,
    find_adb,
    main as server_main,
)
from skybox_env import SkyboxLoader, load_or_generate_skybox
from stereo_renderer import StereoTestRenderer

REPO_ROOT = Path(__file__).resolve().parents[2]
REAL_RENDERS_ZIP = Path(r"A:\devve\Downloads\VR_360_Stereoscopic_3D_Renders_1.zip")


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


def _make_menu_service(tmp_path: Path, lib: MenuLibrary | None = None):
    content_lock = threading.Lock()
    content = ContentState()
    calib_lock = threading.Lock()
    calib = CalibState()
    stop_ev = threading.Event()
    gaze = GazeMouseController(enabled=True)
    opentrack = OpenTrackSender(enabled=False)
    quality = AdaptiveQuality(base=30.0, wifi=False)
    library = lib or MenuLibrary(config_path=tmp_path / "menu.json", cache=tmp_path / ".cache")
    svc = MenuService(
        content, content_lock, calib, calib_lock, lambda _c: None,
        gaze, opentrack, stop_ev, quality, library=library,
    )
    return svc, content, content_lock, stop_ev


def _write_png_with_itxt(path: Path, bgr: np.ndarray, keyword: str, text: str) -> None:
    """Write a valid PNG with an injected iTXt XMP chunk before IDAT."""
    ok, encoded = cv2.imencode(".png", bgr)
    assert ok
    raw = encoded.tobytes()
    assert raw[:8] == b"\x89PNG\r\n\x1a\n"
    payload = keyword.encode("latin-1") + b"\x00\x00\x00\x00\x00" + text.encode("utf-8")
    crc = zlib.crc32(b"iTXt" + payload) & 0xFFFFFFFF
    chunk = struct.pack(">I", len(payload)) + b"iTXt" + payload + struct.pack(">I", crc)
    idat_idx = raw.find(b"IDAT") - 4
    assert idat_idx > 8
    path.write_bytes(raw[:idat_idx] + chunk + raw[idat_idx:])


def _make_stereo_equirect_image(w: int, h: int, top_bottom: bool) -> np.ndarray:
    """Create a synthetic stereo panorama with strong L/R eye correlation (no filename hints)."""
    img = np.zeros((h, w, 3), dtype=np.uint8)
    if top_bottom:
        eh = h // 2
        xs = np.linspace(0, 6 * math.pi, w, dtype=np.float32)
        ys = np.linspace(0, 3 * math.pi, eh, dtype=np.float32)[:, None]
        eye = np.zeros((eh, w, 3), dtype=np.uint8)
        eye[:, :, 0] = np.clip(120 + 90 * np.sin(xs + ys), 0, 255).astype(np.uint8)
        eye[:, :, 1] = np.clip(110 + 80 * np.cos(xs * 0.5 - ys), 0, 255).astype(np.uint8)
        eye[:, :, 2] = np.clip(90 + 100 * np.sin(ys * 1.5), 0, 255).astype(np.uint8)
        img[:eh] = eye
        img[eh:] = np.roll(eye, shift=8, axis=1)
    else:
        ew = w // 2
        xs = np.linspace(0, 5 * math.pi, ew, dtype=np.float32)
        ys = np.linspace(0, 3 * math.pi, h, dtype=np.float32)[:, None]
        eye = np.zeros((h, ew, 3), dtype=np.uint8)
        eye[:, :, 0] = np.clip(120 + 90 * np.sin(xs + ys), 0, 255).astype(np.uint8)
        eye[:, :, 1] = np.clip(100 + 85 * np.cos(xs - ys * 0.7), 0, 255).astype(np.uint8)
        eye[:, :, 2] = np.clip(115 + 75 * np.sin(ys * 1.2), 0, 255).astype(np.uint8)
        img[:, :ew] = eye
        img[:, ew:] = np.roll(eye, shift=6, axis=1)
    return img


def test_phase10_launch_commands_and_cli_contract(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bat = REPO_ROOT / "t-8-VR.bat"
    assert bat.is_file()
    bat_text = bat.read_text(encoding="utf-8")
    assert "launcher.py" in bat_text
    assert "pythonw.exe" in bat_text

    launcher_src = (REPO_ROOT / "pc-host" / "launcher.py").read_text(encoding="utf-8")
    assert "server.py" in launcher_src
    assert "--quality" in launcher_src
    assert "--wifi" in launcher_src
    assert "16 Mbps" in launcher_src

    server_src = (REPO_ROOT / "pc-host" / "server.py").read_text(encoding="utf-8")
    assert "--bitrate" in server_src

    captured: list[dict] = []
    monkeypatch.setattr("server.run_server", lambda **kw: captured.append(kw))

    monkeypatch.setattr(sys, "argv", ["server.py"])
    server_main()
    assert captured[-1]["width"] == 3840
    assert captured[-1]["height"] == 1776
    assert captured[-1]["fps"] == 60
    assert captured[-1]["bitrate_mbps"] == pytest.approx(30.0)
    assert captured[-1]["codec"] == "hevc"
    assert captured[-1]["content_mode"] == "desktop"
    assert captured[-1]["use_adb"] is True

    monkeypatch.setattr(sys, "argv", ["server.py", "--wifi", "--bitrate", "16"])
    server_main()
    assert captured[-1]["bind_host"] == "0.0.0.0"
    assert captured[-1]["bitrate_mbps"] == pytest.approx(16.0)
    assert captured[-1]["use_adb"] is False

    monkeypatch.setattr(sys, "argv", ["server.py", "--quality", "2k"])
    server_main()
    assert (captured[-1]["width"], captured[-1]["height"]) == QUALITY_PRESETS["2k"]

    sample_img = tmp_path / "photo_vr180.png"
    sample_img.write_bytes(b"stub")
    monkeypatch.setattr(sys, "argv", ["server.py", str(sample_img)])
    server_main()
    assert captured[-1]["content_mode"] == "media"
    assert captured[-1]["media_input"] == str(sample_img)

    assert callable(find_adb)


def test_skybox_environments_immersion_and_no_lounge_cubes(tmp_path: Path) -> None:
    # Procedural skyboxes generate 2048x1024 seamless equirectangular maps and cache on disk
    w_s, h_s, raw_s = load_or_generate_skybox("studio", cache_dir=tmp_path)
    w_l, h_l, raw_l = load_or_generate_skybox("lounge", cache_dir=tmp_path)
    assert (w_s, h_s) == (2048, 1024) and len(raw_s) == w_s * h_s * 4
    assert (w_l, h_l) == (2048, 1024) and len(raw_l) == w_l * h_l * 4
    assert (tmp_path / "skybox_studio_v1.png").is_file()
    assert (tmp_path / "skybox_lounge_v1.png").is_file()

    arr_l = np.frombuffer(raw_l, dtype=np.uint8).reshape(h_l, w_l, 4)
    seam_diff = float(np.abs(arr_l[:, 0, :3].astype(np.int16) - arr_l[:, -1, :3].astype(np.int16)).mean())
    assert seam_diff < 12.0, f"Expected seamless 360 horizontal wrap, got seam diff {seam_diff:.2f}"

    # Async SkyboxLoader downscales oversized custom skyboxes off the render loop to <= 4096
    big_custom = tmp_path / "oversized_pano.png"
    grad = np.zeros((2400, 4800, 3), dtype=np.uint8)
    grad[:1200, :, 1] = 210  # Upper hemisphere green
    grad[1200:, :, 0] = 210  # Lower hemisphere blue
    cv2.imwrite(str(big_custom), grad)

    loader = SkyboxLoader(max_edge=4096)
    try:
        loader.request(str(big_custom))
        loaded = None
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            loaded = loader.poll()
            if loaded is not None and loaded[1] == str(big_custom):
                break
            time.sleep(0.02)
        assert loaded is not None
        seq, path, cw, ch, cbytes = loaded
        assert seq >= 1 and path == str(big_custom)
        assert max(cw, ch) <= 4096 and len(cbytes) == cw * ch * 4
    finally:
        loader.close()

    # GPU StereoTestRenderer checks: head-rotation variation, smooth immersion dim, no static lounge cubes
    rw, rh = 640, 320
    renderer = StereoTestRenderer(width=rw, height=rh, fov_y_deg=110.0)
    try:
        y_buf = bytearray(rw * rh)
        uv_buf = bytearray(rw * rh // 2)
        q_fwd = (1.0, 0.0, 0.0, 0.0)
        q_right90 = (math.cos(math.radians(-45.0)), 0.0, math.sin(math.radians(-45.0)), 0.0)
        q_up = (math.cos(math.radians(22.5)), math.sin(math.radians(22.5)), 0.0, 0.0)

        for env in ("studio", "lounge"):
            renderer.content_mode = "scene"
            renderer.environment = env
            renderer.theater_mode = False
            renderer.immersion = 0.0

            renderer.render_nv12(q_fwd, 0.1, y_buf, uv_buf)
            sky_fwd = np.frombuffer(y_buf, dtype=np.uint8).reshape(rh, rw)[: rh // 3, : rw // 2].copy()
            renderer.render_nv12(q_right90, 0.1, y_buf, uv_buf)
            sky_right = np.frombuffer(y_buf, dtype=np.uint8).reshape(rh, rw)[: rh // 3, : rw // 2].copy()
            assert float(np.abs(sky_fwd.astype(np.int16) - sky_right.astype(np.int16)).mean()) > 0.8

        # Custom skybox orientation (upper green vs lower blue) + smooth immersion 0.0 -> 0.5 -> 1.0
        renderer.upload_skybox_bgra(cw, ch, cbytes)
        renderer.environment = "custom"
        renderer.content_mode = "cinema"
        renderer.theater_mode = False
        black_screen = np.full((64, 128, 4), (0, 0, 0, 255), dtype=np.uint8)
        renderer.upload_bgra(128, 64, black_screen.tobytes())

        # Look away (180 deg) from the screen so only skybox + floor contribute
        q_back_up = (0.0, 0.0, math.cos(math.radians(15.0)), math.sin(math.radians(15.0)))
        sky_means = []
        for imm in (0.0, 0.5, 1.0):
            renderer.immersion = imm
            renderer.render_nv12(q_back_up, 0.1, y_buf, uv_buf)
            arr_y = np.frombuffer(y_buf, dtype=np.uint8).reshape(rh, rw)
            sky_means.append(float(arr_y.mean()))
            if imm == 1.0:
                assert int(arr_y.max()) <= 19
        assert sky_means[0] > sky_means[1] > sky_means[2]

        # Verify "lounge" no longer draws the 3 old static cubes at (-3, -1), (3, -1), (0, 2.8)
        # Look straight back (yaw 180) at horizon in lounge with pure black floor (theater=False, dark ambient)
        renderer.environment = "lounge"
        renderer.immersion = 0.0
        renderer.render_nv12((0.0, 0.0, 1.0, 0.0), 0.1, y_buf, uv_buf)
        lounge_back = np.frombuffer(y_buf, dtype=np.uint8).reshape(rh, rw)[:, : rw // 2].copy()
        # With skybox dimmed to 0.99 (almost black skybox, no cubes), horizon band must have zero bright static cube edges
        renderer.immersion = 0.999
        renderer.render_nv12((0.0, 0.0, 1.0, 0.0), 0.1, y_buf, uv_buf)
        lounge_dim = np.frombuffer(y_buf, dtype=np.uint8).reshape(rh, rw)[:, : rw // 2]
        assert int(lounge_dim.max()) <= 19
        assert float(lounge_back.mean()) > 16.5
    finally:
        renderer.close()


def test_menu_service_phase11_commands_and_state_budget(tmp_path: Path) -> None:
    pics = tmp_path / "Pictures"
    pics.mkdir()
    sky_img = pics / "aurora_pano.png"
    cv2.imwrite(str(sky_img), np.full((64, 128, 3), 140, dtype=np.uint8))
    vid_file = tmp_path / "clip.mp4"
    vid_file.write_bytes(b"")

    lib = MenuLibrary(config_path=tmp_path / "menu.json", cache=tmp_path / ".cache")
    lib.media["img_1"] = {"id": "img_1", "title": "aurora_pano", "path": str(sky_img), "format": "vr360", "kind": "image"}
    lib.media["vid_1"] = {"id": "vid_1", "title": "clip", "path": str(vid_file), "format": "flat", "kind": "video"}

    svc, content, content_lock, stop_ev = _make_menu_service(tmp_path, lib=lib)
    ch = _FakeChannel()
    try:
        svc.attach(ch)
        ch.wait_for_count(STATE, 1, timeout=1.5)

        # Environment -> cinema -> immersion < 1.0 restores prev_environment
        svc.receive(ch, COMMAND, {"id": 1, "action": "environment", "value": "lounge"})
        states = ch.wait_for_count(STATE, 2, timeout=0.6)
        assert states[-1]["environment"] == "lounge"

        svc.receive(ch, COMMAND, {"id": 2, "action": "environment", "value": "cinema"})
        states = ch.wait_for_count(STATE, 3, timeout=0.6)
        assert states[-1]["environment"] == "cinema"
        assert states[-1]["theater"] is True
        assert states[-1]["immersion"] == pytest.approx(1.0)

        svc.receive(ch, COMMAND, {"id": 3, "action": "immersion", "value": 0.4})
        states = ch.wait_for_count(STATE, 4, timeout=0.6)
        assert states[-1]["theater"] is False
        assert states[-1]["environment"] == "lounge"
        assert states[-1]["immersion"] == pytest.approx(0.4)

        # Invalid environment ("void") still rejected
        svc.receive(ch, COMMAND, {"id": 4, "action": "environment", "value": "void"})
        results = ch.wait_for_count(RESULT, 4, timeout=0.6)
        assert any(r["id"] == 4 and r["ok"] is False for r in results)

        # Custom skybox via catalog image ID + clear
        svc.receive(ch, COMMAND, {"id": 5, "action": "set_skybox", "value": "img_1"})
        results = ch.wait_for_count(RESULT, 5, timeout=0.6)
        assert any(r["id"] == 5 and r["ok"] is True for r in results)
        with content_lock:
            assert content.environment == "custom"
            assert content.custom_skybox_path == str(sky_img)

        svc.receive(ch, COMMAND, {"id": 6, "action": "set_skybox", "value": "vid_1"})
        results = ch.wait_for_count(RESULT, 6, timeout=0.6)
        assert any(r["id"] == 6 and r["ok"] is False for r in results)

        svc.receive(ch, COMMAND, {"id": 7, "action": "set_skybox", "value": ""})
        results = ch.wait_for_count(RESULT, 7, timeout=0.6)
        assert any(r["id"] == 7 and r["ok"] is True for r in results)
        with content_lock:
            assert content.environment == "studio"
            assert not content.custom_skybox_path

        # Ambient light + depth card + media_step
        svc.receive(ch, COMMAND, {"id": 8, "action": "ambient_light", "value": False})
        svc.receive(ch, COMMAND, {"id": 9, "action": "depth_card", "value": True})
        svc.receive(ch, COMMAND, {"id": 10, "action": "play_file", "value": "img_1"})
        ch.wait_for_count(RESULT, 10, timeout=0.8)

        snap = svc.snapshot()
        for key in ("immersion", "ambientLight", "hasCustomSkybox", "mediaKind", "depthCard"):
            assert key in snap
        assert snap["ambientLight"] is False
        assert snap["depthCard"] is True
        assert len(pack_message(STATE, snap)) - 8 <= MAX_PAYLOAD

        # Stdin control parity
        _stdin_control_loop(
            content_lock, content, threading.Lock(), CalibState(), stop_ev,
            stdin_stream=io.StringIO("ENV lounge\nIMMERSION 0.65\nAMBIENT 1\n"),
        )
        assert content.environment == "lounge"
        assert content.immersion == pytest.approx(0.65)
        assert content.ambient_lighting is True
    finally:
        stop_ev.set()
        svc.close()


def test_theater_dynamic_ambient_lighting_and_windows_mask() -> None:
    rw, rh = 1024, 512
    renderer = StereoTestRenderer(width=rw, height=rh, fov_y_deg=110.0)
    try:
        y_buf = bytearray(rw * rh)
        uv_buf = bytearray(rw * rh // 2)
        renderer.content_mode = "cinema"
        renderer.environment = "cinema"
        renderer.theater_mode = False
        renderer.immersion = 0.85

        # Look down at the floor directly in front of the cinema screen (pitch -28 deg, yaw 0)
        q_fwd_floor = (math.cos(math.radians(-14.0)), math.sin(math.radians(-14.0)), 0.0, 0.0)

        # 1) Red frame spills red onto floor; cyan frame spills cyan
        red_tex = np.full((64, 128, 4), (0, 0, 255, 255), dtype=np.uint8)
        renderer.upload_bgra(128, 64, red_tex.tobytes())
        renderer.ambient_lighting = False
        renderer.render_nv12(q_fwd_floor, 0.1, y_buf, uv_buf)
        off_rgba = np.frombuffer(renderer.color_tex.read(), dtype=np.uint8).reshape(rh, rw, 4)[::-1]
        floor_off_r = float(off_rgba[rh // 2 :, : rw // 2, 0].mean())

        renderer.ambient_lighting = True
        for t in range(12):
            renderer.render_nv12(q_fwd_floor, 0.2 + t * 0.02, y_buf, uv_buf)
        red_rgba = np.frombuffer(renderer.color_tex.read(), dtype=np.uint8).reshape(rh, rw, 4)[::-1]
        floor_red = red_rgba[rh // 2 :, : rw // 2, :3].mean(axis=(0, 1))
        assert floor_red[0] > floor_off_r + 2.0
        assert floor_red[0] > floor_red[1] + 2.0 and floor_red[0] > floor_red[2] + 2.0

        cyan_tex = np.full((64, 128, 4), (255, 255, 0, 255), dtype=np.uint8)
        renderer.upload_bgra(128, 64, cyan_tex.tobytes())
        for t in range(18):
            renderer.render_nv12(q_fwd_floor, 0.5 + t * 0.02, y_buf, uv_buf)
        cyan_rgba = np.frombuffer(renderer.color_tex.read(), dtype=np.uint8).reshape(rh, rw, 4)[::-1]
        floor_cyan = cyan_rgba[rh // 2 :, : rw // 2, :3].mean(axis=(0, 1))
        assert floor_cyan[1] > floor_cyan[0] + 2.0 and floor_cyan[2] > floor_cyan[0] + 2.0

        # 2) Dark-frame gate preserves test_cinema_ergonomics theater_floor_max <= 19
        dark_tex = np.full((64, 128, 4), (20, 20, 20, 255), dtype=np.uint8)
        renderer.upload_bgra(128, 64, dark_tex.tobytes())
        renderer.theater_mode = True
        q_back_floor = (0.0, 0.0, math.cos(-0.25), -math.sin(-0.25))
        for t in range(25):
            renderer.render_nv12(q_back_floor, 1.0 + t * 0.03, y_buf, uv_buf)
        assert int(np.frombuffer(y_buf, dtype=np.uint8).max()) <= 19

        # 3) "windows" mode masks unassigned atlas quadrants
        atlas = np.zeros((256, 256, 4), dtype=np.uint8)
        atlas[:, :] = (255, 0, 0, 255)      # Quadrants 1/2/3 pure blue (BGRA)
        atlas[:128, :128] = (0, 0, 255, 255) # Quadrant 0 pure red (BGRA)
        renderer.upload_bgra(256, 256, atlas.tobytes())
        renderer.content_mode = "windows"
        renderer.theater_mode = False
        renderer.immersion = 0.9
        renderer.window_sizes = (128, 128, 0, 0, 0, 0)
        renderer.window_slots = [
            {"slot": 0, "id": "w0", "title": "Red", "scale": 1.0, "curved": True},
            {"slot": 1, "id": "", "title": "", "scale": 1.0, "curved": True},
            {"slot": 2, "id": "", "title": "", "scale": 1.0, "curved": True},
        ]
        for t in range(25):
            renderer.render_nv12(q_fwd_floor, 2.0 + t * 0.02, y_buf, uv_buf)
        win_rgba = np.frombuffer(renderer.color_tex.read(), dtype=np.uint8).reshape(rh, rw, 4)[::-1]
        win_floor = win_rgba[rh // 2 :, : rw // 2, :3].mean(axis=(0, 1))
        assert win_floor[0] > win_floor[2] + 1.5
    finally:
        renderer.close()

    # 4) Full 3840x1776 GPU ambient overhead benchmark (< 0.5 ms gate)
    bench = StereoTestRenderer(width=3840, height=1776, fov_y_deg=110.0)
    try:
        assert "NVIDIA" in bench.gl_renderer.upper()
        sample = np.full((1080, 1920, 4), (40, 180, 220, 255), dtype=np.uint8)
        bench.upload_bgra(1920, 1080, sample.tobytes())
        bench.content_mode = "cinema"
        bench.theater_mode = True
        y_3840 = bytearray(3840 * 1776)
        uv_3840 = bytearray(3840 * 1776 // 2)

        for i in range(10):
            bench.render_nv12((1.0, 0.0, 0.0, 0.0), i * 0.016, y_3840, uv_3840)

        bench.ambient_lighting = False
        t0 = time.perf_counter()
        for i in range(60):
            bench.render_nv12((1.0, 0.0, 0.0, 0.0), i * 0.016, y_3840, uv_3840)
        off_ms = (time.perf_counter() - t0) * 1000.0 / 60.0

        bench.ambient_lighting = True
        t1 = time.perf_counter()
        for i in range(60):
            bench.render_nv12((1.0, 0.0, 0.0, 0.0), i * 0.016, y_3840, uv_3840)
        on_ms = (time.perf_counter() - t1) * 1000.0 / 60.0

        delta_ms = on_ms - off_ms
        print(f"\n[bench] 3840x1776 ambient off={off_ms:.3f}ms on={on_ms:.3f}ms delta={delta_ms:+.3f}ms")
        assert delta_ms < 0.5, f"Ambient glow exceeded 0.5 ms GPU budget: {delta_ms:.3f} ms"
    finally:
        bench.close()


def test_menu_library_gallery_privacy_and_filters(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pics = tmp_path / "Pictures"
    vids = tmp_path / "Videos"
    dls = tmp_path / "Downloads"
    custom = tmp_path / "GalleryExtra"
    for d in (pics, vids, dls, custom):
        d.mkdir()

    cv2.imwrite(str(pics / "sunset.jpg"), np.full((120, 160, 3), 120, dtype=np.uint8))
    cv2.imwrite(str(custom / "room.webp"), np.full((120, 160, 3), 90, dtype=np.uint8))
    cv2.imwrite(str(dls / "secret_download.png"), np.full((64, 64, 3), 200, dtype=np.uint8))
    (vids / "movie.mp4").write_bytes(b"")

    monkeypatch.setattr(menu_library, "pictures_folder", lambda: pics)
    monkeypatch.setattr(menu_library, "videos_folder", lambda: vids)
    monkeypatch.setattr(menu_library.subprocess, "run", lambda *a, **kw: type("P", (), {"returncode": 0, "stdout": b"[]"})())

    cfg = tmp_path / "menu.json"
    cfg.write_text(json.dumps({"galleryFolders": [str(custom), str(pics)]}), encoding="utf-8")
    lib = MenuLibrary(config_path=cfg, cache=tmp_path / ".cache")
    try:
        lib.refresh()
        assert lib.ready.wait(timeout=10.0)

        titles = {r["title"] for r in lib.media.values()}
        assert "secret_download" not in titles
        assert titles == {"sunset", "room", "movie"}
        # Duplicate Pictures root in galleryFolders must not duplicate sunset
        assert sum(1 for r in lib.media.values() if r["title"] == "sunset") == 1

        imgs = lib.page("media", 0, count=10, media_filter="image")
        vids_page = lib.page("media", 0, count=10, media_filter="video")
        assert imgs["total"] == 2 and all(it["kind"] == "image" for it in imgs["items"])
        assert vids_page["total"] == 1 and vids_page["items"][0]["kind"] == "video"

        first_id = imgs["items"][0]["id"]
        nxt = lib.next_prev(first_id, +1, kind_filter="image")
        assert nxt is not None and nxt["id"] != first_id
        wrapped = lib.next_prev(nxt["id"], +1, kind_filter="image")
        assert wrapped is not None and wrapped["id"] == first_id
    finally:
        lib.close()


def test_still_layout_autodetect_4k_16k_and_real_renders(tmp_path: Path) -> None:
    assert set(IMAGE_EXTENSIONS) >= {".png", ".jpg", ".jpeg", ".webp"}

    # 1) Synthetic 4K 1:1 stereo TB without filename tokens
    img_tb = _make_stereo_equirect_image(4096, 4096, top_bottom=True)
    p_tb = tmp_path / "arch_render_4k.png"
    cv2.imwrite(str(p_tb), img_tb)
    assert detect_media_layout(p_tb) == "vr360_tb"

    # 2) Synthetic 4K 2:1 SBS VR180 without filename tokens vs uncorrelated 2:1 VR360
    img_180 = _make_stereo_equirect_image(4096, 2048, top_bottom=False)
    p_180 = tmp_path / "hallway_pair.png"
    cv2.imwrite(str(p_180), img_180)
    assert detect_media_layout(p_180) == "vr180"

    rng = np.random.default_rng(7)
    img_mono360 = np.zeros((2048, 4096, 3), dtype=np.uint8)
    img_mono360[:, :2048] = rng.integers(0, 120, size=(2048, 2048, 3), dtype=np.uint8)
    img_mono360[:, 2048:] = rng.integers(140, 255, size=(2048, 2048, 3), dtype=np.uint8)
    p_360 = tmp_path / "panorama_2to1.png"
    cv2.imwrite(str(p_360), img_mono360)
    assert detect_media_layout(p_360) == "vr360"

    # 3) Flat 16:9 photo + XMP GPano metadata override
    p_flat = tmp_path / "snapshot.png"
    cv2.imwrite(str(p_flat), np.full((720, 1280, 3), 100, dtype=np.uint8))
    assert detect_media_layout(p_flat) == "flat"

    p_xmp = tmp_path / "xmp_sq.png"
    _write_png_with_itxt(
        p_xmp,
        np.full((512, 512, 3), 80, dtype=np.uint8),
        "XML:com.adobe.xmp",
        '<x:xmpmeta><GPano:ProjectionType>equirectangular</GPano:ProjectionType></x:xmpmeta>',
    )
    assert detect_media_layout(p_xmp) == "vr360_tb"

    # 4) Synthetic 8K image opened via MediaPlayer(max_edge=4096)
    p_8k = tmp_path / "synth_8k.png"
    cv2.imwrite(str(p_8k), _make_stereo_equirect_image(8192, 8192, top_bottom=True))
    mp = MediaPlayer(p_8k, layout="auto", max_edge=4096)
    try:
        assert mp.is_image is True
        assert mp.has_audio is False
        assert mp.duration_sec == 0.0
        assert mp.layout == "vr360_tb"
        f = mp.get_frame()
        assert (f.width, f.height) == (4096, 4096)
        assert f.is_yuv is False and len(f.bgra_bytes) == 4096 * 4096 * 4
    finally:
        mp.close()

    # 5) Real 16384x16384 renders from VR_360_Stereoscopic_3D_Renders_1.zip (skip gracefully if absent)
    if not REAL_RENDERS_ZIP.is_file():
        pytest.skip(f"Real 16K test archive not found: {REAL_RENDERS_ZIP}")

    with zipfile.ZipFile(REAL_RENDERS_ZIP) as zf:
        for member in ("VR_360_Stereoscopic_3D_Renders_1/Interior3-16K.png", "VR_360_Stereoscopic_3D_Renders_1/Interior5-16K.png"):
            out = tmp_path / Path(member).name
            out.write_bytes(zf.read(member))
            assert detect_media_layout(out) == "vr360_tb"
            real_mp = MediaPlayer(out, layout="auto", max_edge=4096)
            try:
                rf = real_mp.get_frame()
                assert real_mp.is_image is True
                assert real_mp.layout == "vr360_tb"
                assert (rf.width, rf.height) == (4096, 4096)
            finally:
                real_mp.close()


def test_still_media_session_60fps_throughput_and_yuv_bgra_transitions(tmp_path: Path) -> None:
    p_4k = tmp_path / "still_4k_tb.png"
    cv2.imwrite(str(p_4k), _make_stereo_equirect_image(4096, 4096, top_bottom=True))

    sess = MediaSession()
    renderer = StereoTestRenderer(width=3840, height=1776, fov_y_deg=110.0)
    try:
        sess.command("load", (str(p_4k), "auto"))
        deadline = time.monotonic() + 8.0
        frame = None
        while time.monotonic() < deadline:
            snap = sess.snapshot()
            frame = sess.get_frame()
            if frame is not None and not snap["loading"]:
                break
            time.sleep(0.02)
        assert frame is not None
        snap = sess.snapshot()
        assert snap["mediaKind"] == "image"
        assert all(not isinstance(v, (bytes, bytearray)) for v in snap.values())
        json.dumps(snap)

        # Static image upload_seq must NOT re-bump over time or when cycling layout
        base_upload_seq = frame.upload_seq
        time.sleep(0.20)
        assert sess.get_frame().upload_seq == base_upload_seq
        sess.command("cycle")
        time.sleep(0.06)
        cycled = sess.get_frame()
        assert cycled.layout != frame.layout
        assert cycled.upload_seq == base_upload_seq

        # Benchmark 60 frames at 3840x1776 (no re-upload on renderer)
        renderer.upload_bgra(frame.width, frame.height, frame.bgra_bytes)
        renderer.content_mode = "sphere"
        renderer.sphere_mode = 2
        y_3840 = bytearray(3840 * 1776)
        uv_3840 = bytearray(3840 * 1776 // 2)
        t0 = time.perf_counter()
        for i in range(60):
            renderer.render_nv12((1.0, 0.0, 0.0, 0.0), i * 0.016, y_3840, uv_3840)
        avg_ms = (time.perf_counter() - t0) * 1000.0 / 60.0
        print(f"\n[bench] 4K->3840x1776 still sphere avg_render={avg_ms:.3f}ms ({1000.0/avg_ms:.1f} fps)")
        assert avg_ms < 16.6

        # YUV -> BGRA -> YUV dimension transition guard
        y1 = np.full((360, 640), 160, dtype=np.uint8)
        u1 = np.full((180, 320), 90, dtype=np.uint8)
        v1 = np.full((180, 320), 160, dtype=np.uint8)
        renderer.upload_yuv420p(640, 360, y1.tobytes(), u1.tobytes(), v1.tobytes())
        renderer.render_nv12((1.0, 0.0, 0.0, 0.0), 0.1, y_3840, uv_3840)
        renderer.upload_bgra(frame.width, frame.height, frame.bgra_bytes)
        renderer.render_nv12((1.0, 0.0, 0.0, 0.0), 0.2, y_3840, uv_3840)
        y2 = np.full((720, 1280), 190, dtype=np.uint8)
        u2 = np.full((360, 640), 120, dtype=np.uint8)
        v2 = np.full((360, 640), 140, dtype=np.uint8)
        renderer.upload_yuv420p(1280, 720, y2.tobytes(), u2.tobytes(), v2.tobytes())
        renderer.render_nv12((1.0, 0.0, 0.0, 0.0), 0.3, y_3840, uv_3840)
    finally:
        sess.close()
        renderer.close()


def test_depth_card_generator_and_25d_stereo_parallax(tmp_path: Path) -> None:
    photo = np.full((720, 1280, 3), 30, dtype=np.uint8)
    photo[180:540, 440:840] = (40, 220, 240)
    p_flat = tmp_path / "flat_scene.png"
    cv2.imwrite(str(p_flat), photo)

    gen = DepthCardGenerator(cache_dir=tmp_path / ".cache")
    dw, dh, depth_bytes = gen.generate(p_flat, photo)
    assert dw == 256 and dh == 144 and len(depth_bytes) == dw * dh
    cached_files = list((tmp_path / ".cache").glob("depth_*.png"))
    assert len(cached_files) == 1

    # StereoTestRenderer: 2.5D depth parallax active only on flat cinema mode
    rw, rh = 1024, 512
    renderer = StereoTestRenderer(width=rw, height=rh, fov_y_deg=110.0)
    try:
        bgra = cv2.cvtColor(photo, cv2.COLOR_BGR2BGRA)
        renderer.upload_bgra(1280, 720, bgra.tobytes())
        renderer.upload_depth_gray(dw, dh, depth_bytes)
        renderer.content_mode = "cinema"
        renderer.cinema_stereo = 0
        renderer.theater_mode = True
        renderer.ambient_lighting = False

        y_buf = bytearray(rw * rh)
        uv_buf = bytearray(rw * rh // 2)

        renderer.depth_card_active = True
        renderer.render_nv12((1.0, 0.0, 0.0, 0.0), 0.1, y_buf, uv_buf)
        eye_arr = np.frombuffer(y_buf, dtype=np.uint8).reshape(rh, rw)
        eye_diff = float(np.abs(eye_arr[:, : rw // 2].astype(np.int16) - eye_arr[:, rw // 2 :].astype(np.int16)).mean())
        assert eye_diff > 0.5, f"Expected 2.5D stereo eye parallax, got {eye_diff:.3f}"
    finally:
        renderer.close()


def test_set_skybox_active_and_clear_custom_skybox_fallback(tmp_path: Path) -> None:
    # 1) MenuService "set_skybox" "__active__" promotes active image or rejects empty/video
    img_path = tmp_path / "active_pano.png"
    cv2.imwrite(str(img_path), np.full((64, 128, 3), 220, dtype=np.uint8))
    vid_path = tmp_path / "active_vid.mp4"
    vid_path.write_bytes(b"")

    svc, content, content_lock, stop_ev = _make_menu_service(tmp_path)
    ch = _FakeChannel()
    try:
        svc.attach(ch)
        # Empty media_path rejected
        svc.receive(ch, COMMAND, {"id": 1, "action": "set_skybox", "value": "__active__"})
        r1 = ch.wait_for_count(RESULT, 1, timeout=1.5)
        assert r1[-1]["id"] == 1 and r1[-1]["ok"] is False

        # Video media_path rejected
        with content_lock:
            content.media_path = str(vid_path)
        svc.receive(ch, COMMAND, {"id": 2, "action": "set_skybox", "value": "__active__"})
        r2 = ch.wait_for_count(RESULT, 2, timeout=1.5)
        assert r2[-1]["id"] == 2 and r2[-1]["ok"] is False

        # Valid image media_path promoted to custom skybox
        with content_lock:
            content.media_path = str(img_path)
            content.theater_mode = True
            content.immersion = 1.0
        svc.receive(ch, COMMAND, {"id": 3, "action": "set_skybox", "value": "__active__"})
        r3 = ch.wait_for_count(RESULT, 3, timeout=1.5)
        assert r3[-1]["id"] == 3 and r3[-1]["ok"] is True
        with content_lock:
            assert content.environment == "custom"
            assert content.custom_skybox_path == str(img_path.resolve())
            assert content.theater_mode is False
            assert content.immersion == pytest.approx(0.0)
    finally:
        stop_ev.set()
        svc.close()

    # 2) StereoTestRenderer.clear_custom_skybox() releases custom texture and restores lounge fallback
    rw, rh = 256, 128
    renderer = StereoTestRenderer(width=rw, height=rh, fov_y_deg=110.0)
    try:
        y_buf = bytearray(rw * rh)
        uv_buf = bytearray(rw * rh // 2)
        renderer.content_mode = "cinema"
        renderer.environment = "custom"
        renderer.theater_mode = False
        renderer.immersion = 0.0
        renderer.ambient_lighting = False
        black_scr = np.full((32, 64, 4), (0, 0, 0, 255), dtype=np.uint8)
        renderer.upload_bgra(64, 32, black_scr.tobytes())

        q_back = (0.0, 0.0, 1.0, 0.0)
        bright_sky = np.full((64, 128, 4), (240, 240, 240, 255), dtype=np.uint8)
        renderer.upload_skybox_bgra(128, 64, bright_sky.tobytes())
        assert renderer._custom_skybox_tex is not None
        renderer.render_nv12(q_back, 0.1, y_buf, uv_buf)
        custom_sky_mean = float(np.frombuffer(y_buf, dtype=np.uint8).reshape(rh, rw)[: rh // 3, :].mean())
        assert custom_sky_mean > 180.0

        renderer.clear_custom_skybox()
        assert renderer._custom_skybox_tex is None
        assert (renderer._custom_skybox_w, renderer._custom_skybox_h) == (0, 0)
        renderer.render_nv12(q_back, 0.2, y_buf, uv_buf)
        fallback_sky_mean = float(np.frombuffer(y_buf, dtype=np.uint8).reshape(rh, rw)[: rh // 3, :].mean())
        assert renderer.ctx.error == "GL_NO_ERROR"
        assert fallback_sky_mean < 60.0
    finally:
        renderer.close()
