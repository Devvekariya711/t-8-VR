"""Phase 10 black-box acceptance & integration tests (F1, F3, F4, F8 prep, preserved baseline)."""
from __future__ import annotations

import json
import math
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace

import moderngl
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from adaptive_quality import AdaptiveQuality
from gaze_input import GazeMouseController
from menu_library import MenuLibrary
from menu_protocol import CAPTURE, COMMAND, MAX_PAYLOAD, RESULT, STATE, pack_message
from menu_service import MenuService
from opentrack_bridge import OpenTrackSender
from server import CalibState, ContentState, QUALITY_PRESETS, main as server_main, sample_y_luma_01, sync_media_subtitles
from stereo_renderer import StereoTestRenderer, sample_luma_01
import window_capture
from window_capture import WindowManager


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

    def wait_for_count(self, kind: int, target_count: int, timeout: float = 0.8) -> list[dict]:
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


class _StubWindows:
    def __init__(self, rows: list[dict] | None = None, slots: list[dict] | None = None) -> None:
        self.available = True
        self._rows = rows or []
        self._slots = slots or [{"slot": i, "id": "", "title": "", "scale": 1.0, "curved": True} for i in range(3)]
        self.cmds: list[dict] = []

    def catalog(self) -> list[dict]:
        return list(self._rows)

    def command(self, cmd: dict) -> None:
        self.cmds.append(dict(cmd))

    def snapshot(self) -> list[dict]:
        return [dict(s) for s in self._slots]

    def close(self) -> None:
        pass


def _make_menu_service(tmp_path: Path, windows=None):
    content_lock = threading.Lock()
    content = ContentState()
    calib_lock = threading.Lock()
    calib = CalibState()
    stop_ev = threading.Event()
    gaze = GazeMouseController(enabled=True)
    opentrack = OpenTrackSender(enabled=False)
    quality = AdaptiveQuality(base=30.0, wifi=False)
    lib = MenuLibrary(config_path=tmp_path / "menu.json", cache=tmp_path / ".cache")
    svc = MenuService(
        content, content_lock, calib, calib_lock, lambda _c: None,
        gaze, opentrack, stop_ev, quality, windows=windows, library=lib,
    )
    return svc, content, content_lock, quality, stop_ev


def test_sample_luma_01_and_y_luma_mapping() -> None:
    assert sample_luma_01(None) == 0.0
    assert sample_luma_01(b"") == 0.0
    assert sample_luma_01(np.empty(0, dtype=np.uint8)) == 0.0
    assert sample_luma_01(bytes([16] * 10000)) == pytest.approx(0.0, abs=1e-6)
    assert sample_luma_01(bytes([0] * 10000)) == pytest.approx(0.0, abs=1e-6)
    assert sample_luma_01(bytes([235] * 10000)) == pytest.approx(1.0, abs=1e-6)
    assert sample_luma_01(bytes([255] * 10000)) == pytest.approx(1.0, abs=1e-6)
    mid = sample_luma_01(np.full((64, 128), 125, dtype=np.uint8))
    assert 0.49 <= mid <= 0.51

    assert sample_y_luma_01(b"") == pytest.approx(0.15, abs=1e-6)
    assert sample_y_luma_01(bytes([16] * 5000)) == pytest.approx(0.0, abs=1e-6)
    assert sample_y_luma_01(bytes([235] * 5000)) == pytest.approx(1.0, abs=1e-6)


def test_f4_dynamic_blur_mask_shifts_and_resizes() -> None:
    w, h = 640, 320
    renderer = StereoTestRenderer(width=w, height=h, fov_y_deg=110.0)
    try:
        # Uniform white cinema panel covering central +/-70 deg horizontally
        tex = np.full((64, 128, 4), 255, dtype=np.uint8)
        renderer.upload_bgra(128, 64, tex.tobytes())
        renderer.content_mode = "cinema"
        renderer.screen_arc_deg = 150.0
        renderer.theater_mode = False
        renderer.menu_anchor = (1.0, 0.0, 0.0, 0.0)

        y_raw = bytearray(w * h)
        uv_raw = bytearray(w * h // 2)
        renderer.menu_blur = False
        renderer.render_nv12((1.0, 0.0, 0.0, 0.0), 0.1, y_raw, uv_raw)
        raw_eye = np.frombuffer(y_raw, dtype=np.uint8).reshape(h, w)[:, : w // 2]

        def render_mask(rect: tuple[float, float, float, float], t_sec: float) -> np.ndarray:
            y_b = bytearray(w * h)
            uv_b = bytearray(w * h // 2)
            renderer.menu_blur = True
            renderer.menu_rect = rect
            renderer.render_nv12((1.0, 0.0, 0.0, 0.0), t_sec, y_b, uv_b)
            return np.frombuffer(y_b, dtype=np.uint8).reshape(h, w)[:, : w // 2]

        # Small panel centered near horizon vs Control Center tall panel vs high/low pitch shifts
        eye_a = render_mask((68.0, 42.0, -4.0, 3.2), 0.2)
        eye_b = render_mask((68.0, 47.0, -2.0, 3.2), 0.3)

        # Center inside panel is darkened by the frosted 0.85 blur tint, while far corner remains unblurred
        cx = w // 4
        cy = h // 2
        assert eye_a[cy, cx] < raw_eye[cy, cx] - 15
        assert abs(int(eye_a[10, 10]) - int(raw_eye[10, 10])) <= 2

        # Resizing/shifting from (42 deg @ -4 deg) to (47 deg @ -2 deg) extends the top edge upward
        top_edge_row = int(h * 0.25)  # ~ +27.5 deg above center (outside 42@-4 top=+17, wait: check mask diff)
        diff_mask_a = (raw_eye.astype(np.int16) - eye_a.astype(np.int16)) > 15
        diff_mask_b = (raw_eye.astype(np.int16) - eye_b.astype(np.int16)) > 15
        assert int(diff_mask_b.sum()) > int(diff_mask_a.sum())
        # Highest blurred row index (top of image = smaller y index) moves higher for rect_b
        top_a = int(np.where(diff_mask_a[:, cx])[0].min())
        top_b = int(np.where(diff_mask_b[:, cx])[0].min())
        assert top_b < top_a

        # Pitch shift +25 deg vs -25 deg moves the masked region between upper and lower halves
        eye_up = render_mask((40.0, 20.0, +25.0, 3.2), 0.4)
        eye_dn = render_mask((40.0, 20.0, -25.0, 3.2), 0.5)
        up_dark_rows = np.where((raw_eye[:, cx].astype(np.int16) - eye_up[:, cx].astype(np.int16)) > 15)[0]
        dn_dark_rows = np.where((raw_eye[:, cx].astype(np.int16) - eye_dn[:, cx].astype(np.int16)) > 15)[0]
        assert up_dark_rows.mean() < cy < dn_dark_rows.mean()
        assert top_edge_row >= 0
    finally:
        renderer.close()


def test_f3_window_yaw_sign_shadow_bezel_and_atlas_bleed_guard() -> None:
    w, h = 1024, 512
    renderer = StereoTestRenderer(width=w, height=h, fov_y_deg=110.0)
    try:
        # 512x512 2x2 BGRA atlas: slot 1 (top-right: x>=256, y<256) is pure dark green;
        # all other quadrants (0, 2, 3) are bright pure white/magenta to expose any bleed.
        atlas = np.zeros((512, 512, 4), dtype=np.uint8)
        atlas[:, :, :] = (255, 0, 255, 255)       # B=255, G=0, R=255 (magenta)
        atlas[:256, :256] = (0, 220, 0, 255)      # Slot 0 (x=0..0.5, y=0..0.5): bright green
        atlas[:256, 256:] = (0, 120, 0, 255)      # Slot 1 (x=0.5..1.0, y=0..0.5): dark green
        atlas[256:, :256] = (255, 80, 0, 255)     # Slot 2 (x=0..0.5, y=0.5..1.0): bright blue

        renderer.upload_bgra(512, 512, atlas.tobytes())
        renderer.content_mode = "windows"
        renderer.theater_mode = True
        renderer.menu_blur = False
        renderer.window_sizes = (256, 256, 256, 256, 256, 256)

        y_buf = bytearray(w * h)
        uv_buf = bytearray(w * h // 2)

        # 1) Yaw sign: slot 0 (-60 deg) renders on Left (-X) half of eye; slot 2 (+60 deg) renders on Right (+X) half
        renderer.window_slots = [
            {"slot": 0, "id": "w0", "title": "Left", "scale": 1.0, "curved": True},
            {"slot": 1, "id": "", "title": "", "scale": 1.0, "curved": True},
            {"slot": 2, "id": "", "title": "", "scale": 1.0, "curved": True},
        ]
        renderer.render_nv12((1.0, 0.0, 0.0, 0.0), 0.1, y_buf, uv_buf)
        eye_left_only = np.frombuffer(y_buf, dtype=np.uint8).reshape(h, w)[:, : w // 2]
        assert eye_left_only[:, : w // 4].max() > 80
        assert eye_left_only[:, w // 4 :].max() < 25

        renderer.window_slots = [
            {"slot": 0, "id": "", "title": "", "scale": 1.0, "curved": True},
            {"slot": 1, "id": "", "title": "", "scale": 1.0, "curved": True},
            {"slot": 2, "id": "w2", "title": "Right", "scale": 1.0, "curved": True},
        ]
        renderer.render_nv12((1.0, 0.0, 0.0, 0.0), 0.2, y_buf, uv_buf)
        eye_right_only = np.frombuffer(y_buf, dtype=np.uint8).reshape(h, w)[:, : w // 2]
        assert eye_right_only[:, w // 4 :].max() > 40
        assert eye_right_only[:, : w // 4].max() < 25

        # 2) Atlas bleed guard + rounded bezel with pc_sharpen = 1.0 on centered slot 1
        renderer.pc_sharpen = 1.0
        renderer.window_slots = [
            {"slot": 0, "id": "", "title": "", "scale": 1.0, "curved": True},
            {"slot": 1, "id": "w1", "title": "Center", "scale": 1.0, "curved": True},
            {"slot": 2, "id": "", "title": "", "scale": 1.0, "curved": True},
        ]
        renderer.render_nv12((1.0, 0.0, 0.0, 0.0), 0.3, y_buf, uv_buf)
        raw_rgba = np.frombuffer(renderer.color_tex.read(), dtype=np.uint8).reshape(h, w, 4)
        # Flip OpenGL bottom-up readback to top-down left eye
        left_rgba = raw_rgba[::-1, : w // 2, :]
        # Interior green pixels (where G > 90 and R < 20 and B < 20) must exist and never bleed magenta (R/B > 40)
        green_mask = (left_rgba[:, :, 1] > 90) & (left_rgba[:, :, 0] < 20) & (left_rgba[:, :, 2] < 20)
        assert int(green_mask.sum()) > 1000
        # Inside the window bounding box, zero pixels should contain magenta bleed (R>100 & B>100)
        ys, xs = np.where(green_mask)
        y0, y1, x0, x1 = int(ys.min()), int(ys.max()), int(xs.min()), int(xs.max())
        interior = left_rgba[y0 + 6 : y1 - 6, x0 + 6 : x1 - 6]
        bleed = (interior[:, :, 0] > 50) & (interior[:, :, 2] > 50)
        assert int(bleed.sum()) == 0

        # 3) Two-pass shadow (Pass 0) darkens below window on bright backdrop without obscuring window interior,
        #    and Pass 1 rounded bezel discards outside the corner radius.
        fbo_sz = 512
        fbo_tex = renderer.ctx.texture((fbo_sz, fbo_sz), 4)
        fbo = renderer.ctx.framebuffer([fbo_tex])
        fbo.use()
        renderer.ctx.viewport = (0, 0, fbo_sz, fbo_sz)
        renderer.ctx.clear(0.8, 0.8, 0.8, 1.0)
        renderer.ctx.disable(moderngl.CULL_FACE | moderngl.DEPTH_TEST)
        renderer.ctx.enable(moderngl.BLEND)
        renderer.ctx.blend_func = (moderngl.SRC_ALPHA, moderngl.ONE_MINUS_SRC_ALPHA)
        p = renderer.window_prog
        renderer._bind_media_textures(p)
        vp = renderer.proj @ np.eye(4, dtype=np.float32)
        p["u_vp"].write(vp.T.tobytes())
        p["u_sharpen"].value = 0.0
        p["u_radius"].value = 2.2
        p["u_center_y"].value = 0.0
        p["u_arc_rad"].value = math.radians(75.0)
        p["u_height_m"].value = math.radians(75.0) * 2.2
        p["u_yaw"].value = 0.0
        p["u_flat"].value = 1
        p["u_atlas"].value = (0.5, 0.0, 0.5, 0.5)
        p["u_gaze_uv"].value = (0.5, 0.5)
        p["u_gaze_active"].value = 0.0

        p["u_pass"].value = 0
        renderer.window_vao.render(moderngl.TRIANGLES)
        p["u_pass"].value = 1
        renderer.window_vao.render(moderngl.TRIANGLES)
        renderer.ctx.disable(moderngl.BLEND)

        pass_img = np.frombuffer(fbo_tex.read(), dtype=np.uint8).reshape(fbo_sz, fbo_sz, 4)[::-1]
        # Locate green window interior bounds
        win_ys, win_xs = np.where((pass_img[:, :, 1] > 90) & (pass_img[:, :, 0] < 30))
        top_win, bot_win = int(win_ys.min()), int(win_ys.max())
        left_win, right_win = int(win_xs.min()), int(win_xs.max())
        # Rounded corner: top-left/top-right extreme corners of bounding box are discarded by sdRoundBox
        assert pass_img[top_win, left_win, 0] > 100 and pass_img[top_win, right_win, 0] > 100
        # Just below bottom edge (shadow region): darkened below clear 0.8 (~204)
        below_shadow = pass_img[bot_win + 3 : bot_win + 9, fbo_sz // 2, :3].mean()
        above_clear = pass_img[max(0, top_win - 18) : max(1, top_win - 8), fbo_sz // 2, :3].mean()
        assert above_clear > 195
        assert below_shadow < above_clear - 20
        fbo.release()
        fbo_tex.release()
    finally:
        renderer.close()


def test_capture_rect_validation_and_local_keyboard(tmp_path: Path) -> None:
    svc, content, content_lock, _q, stop_ev = _make_menu_service(tmp_path)
    ch = _FakeChannel()
    try:
        svc.attach(ch)
        svc.receive(ch, CAPTURE, {"owner": "local_keyboard", "rect": [68, 45, -4, 3.2]})
        with content_lock:
            assert content.capture_owner == "local_keyboard"
            assert content.menu_active is True
            assert content.kb_active is False
            assert content.menu_rect == (68.0, 45.0, -4.0, 3.2)

        for bad_rect in (
            [19, 45, -4, 3.2],
            [111, 45, -4, 3.2],
            [68, 14, -4, 3.2],
            [68, 91, -4, 3.2],
            [68, 45, -46, 3.2],
            [68, 45, 46, 3.2],
            [68, 45, -4, -0.1],
            [68, 45, -4, 12.5],
            [68, 45],
            "bad",
            [True, 45, -4, 3.2],
            [float("nan"), 45, -4, 3.2],
        ):
            with pytest.raises(ValueError):
                svc.receive(ch, CAPTURE, {"owner": "menu", "rect": bad_rect})

        with content_lock:
            assert content.menu_rect == (68.0, 45.0, -4.0, 3.2)
    finally:
        stop_ev.set()
        svc.close()


def test_state_snapshot_luminance_utf8_truncation_and_1016b_guard(tmp_path: Path) -> None:
    long_id = "id_" + ("x" * 160)
    mb_title = "🎬" * 10 + "日本語タイトル" * 4
    stub_win = _StubWindows(
        slots=[
            {"slot": 0, "id": long_id, "title": mb_title, "scale": 1.0, "curved": True},
            {"slot": 1, "id": "slot1", "title": "äöü" * 12, "scale": 1.1, "curved": False},
            {"slot": 2, "id": "", "title": "🚀" * 20, "scale": 0.9, "curved": True},
        ]
    )
    svc, _content, _lock, quality, stop_ev = _make_menu_service(tmp_path, windows=stub_win)
    try:
        assert svc.snapshot()["sceneLuminance"] == pytest.approx(0.15)
        svc.publish_frame(scene_luminance=0.73456)
        assert svc.snapshot()["sceneLuminance"] == pytest.approx(0.735)
        svc.publish_frame(scene_luminance=-0.4)
        assert svc.snapshot()["sceneLuminance"] == pytest.approx(0.0)
        svc.publish_frame(scene_luminance=1.8)
        assert svc.snapshot()["sceneLuminance"] == pytest.approx(1.0)
        svc.publish_frame(scene_luminance=float("nan"))
        assert svc.snapshot()["sceneLuminance"] == pytest.approx(1.0)

        quality.reason = "Very long reason " * 40
        svc.frame_state["error"] = "Very long error " * 40
        snap = svc.snapshot()
        assert snap["windowSlots"][0]["id"] == long_id
        for s in snap["windowSlots"]:
            raw_title = s["title"].encode("utf-8")
            assert len(raw_title) <= 32
            assert raw_title.decode("utf-8") == s["title"]

        packed = pack_message(STATE, snap)
        assert len(packed) - 8 <= MAX_PAYLOAD
    finally:
        stop_ev.set()
        svc.close()


def test_immediate_state_push_on_mutating_commands_and_environment(tmp_path: Path) -> None:
    stub_win = _StubWindows()
    media_file = tmp_path / "demo_clip.mp4"
    media_file.write_bytes(b"")
    lib = MenuLibrary(config_path=tmp_path / "menu.json", cache=tmp_path / ".cache")
    lib.media["vid_demo"] = {"id": "vid_demo", "title": "demo_clip", "path": str(media_file), "format": "flat", "icon": ""}

    content_lock = threading.Lock()
    content = ContentState()
    calib_lock = threading.Lock()
    calib = CalibState()
    stop_ev = threading.Event()
    gaze = GazeMouseController(enabled=True)
    opentrack = OpenTrackSender(enabled=False)
    quality = AdaptiveQuality(base=30.0, wifi=False)
    svc = MenuService(
        content, content_lock, calib, calib_lock, lambda _c: None,
        gaze, opentrack, stop_ev, quality, windows=stub_win, library=lib,
    )
    ch = _FakeChannel()
    try:
        svc.attach(ch)
        states = ch.wait_for_count(STATE, 1, timeout=1.5)
        assert len(states) >= 1

        # Environment quick-switch toggles theater_mode = (env == "cinema")
        svc.receive(ch, COMMAND, {"id": 1, "action": "environment", "value": "cinema"})
        states = ch.wait_for_count(STATE, 2, timeout=0.45)
        assert len(states) >= 2
        assert states[-1]["environment"] == "cinema"
        assert states[-1]["theater"] is True

        svc.receive(ch, COMMAND, {"id": 2, "action": "environment", "value": "lounge"})
        states = ch.wait_for_count(STATE, 3, timeout=0.45)
        assert len(states) >= 3
        assert states[-1]["environment"] == "lounge"
        assert states[-1]["theater"] is False

        svc.receive(ch, COMMAND, {"id": 3, "action": "environment", "value": "studio"})
        states = ch.wait_for_count(STATE, 4, timeout=0.45)
        assert len(states) >= 4
        assert states[-1]["environment"] == "studio"
        assert states[-1]["theater"] is False

        svc.receive(ch, COMMAND, {"id": 4, "action": "environment", "value": "void"})
        results = ch.wait_for_count(RESULT, 4, timeout=0.5)
        assert any(r["id"] == 4 and r["ok"] is False for r in results)

        # Immediate STATE push after blur, mode, window, play_file
        count = len(ch.wait_for_count(STATE, 1, timeout=0.1))
        svc.receive(ch, COMMAND, {"id": 5, "action": "blur", "value": False})
        states = ch.wait_for_count(STATE, count + 1, timeout=0.45)
        assert len(states) >= count + 1 and states[-1]["blur"] is False

        count = len(states)
        svc.receive(ch, COMMAND, {"id": 6, "action": "mode", "value": "windows"})
        states = ch.wait_for_count(STATE, count + 1, timeout=0.45)
        assert len(states) >= count + 1
        with content_lock:
            assert content.mode == "windows"

        count = len(states)
        svc.receive(ch, COMMAND, {"id": 7, "action": "window", "slot": 0, "op": "scale", "value": 1.15})
        states = ch.wait_for_count(STATE, count + 1, timeout=0.45)
        assert len(states) >= count + 1
        assert stub_win.cmds[-1]["op"] == "scale"

        count = len(states)
        svc.receive(ch, COMMAND, {"id": 8, "action": "play_file", "value": "vid_demo"})
        results = ch.wait_for_count(RESULT, 8, timeout=0.5)
        assert any(r["id"] == 8 and r["ok"] is True for r in results)
        states = ch.wait_for_count(STATE, count + 1, timeout=0.45)
        assert len(states) >= count + 1
        with content_lock:
            assert content.mode == "media"
            assert content.media_path == str(media_file)
    finally:
        stop_ev.set()
        svc.close()


def test_window_manager_3_slot_ops_and_layout_resolution(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    layout_path = tmp_path / "window-layout.json"
    layout_path.write_text(
        json.dumps([
            {"slot": 0, "title": "Terminal", "scale": 1.1, "curved": False},
            {"slot": 1, "title": "Browser", "scale": 1.0, "curved": True},
            {"slot": 2, "title": "", "scale": 0.9, "curved": True},
        ]),
        encoding="utf-8",
    )
    fake_rows = [
        {"id": "win_term", "title": "Terminal", "hwnd": 1001, "pid": 42, "width": 1280, "height": 720},
        {"id": "win_brow", "title": "Browser", "hwnd": 1002, "pid": 43, "width": 1280, "height": 720},
        {"id": "win_edit", "title": "Editor", "hwnd": 1003, "pid": 44, "width": 1280, "height": 720},
    ]
    monkeypatch.setattr(window_capture, "list_windows", lambda: list(fake_rows))

    wm = WindowManager(layout_path=layout_path)
    focused: list[int] = []
    try:
        wm.available = True
        monkeypatch.setattr(wm, "_focus", lambda row: focused.append(row["hwnd"]) or True)

        # Saved titles should resolve on active = True transition even before manual catalog()
        wm.slots[0]["id"] = ""
        wm.slots[1]["id"] = ""
        wm.active = True
        snap = wm.snapshot()
        assert snap[0]["id"] == "win_term"
        assert snap[1]["id"] == "win_brow"

        wm.command({"slot": 2, "op": "assign", "value": "win_edit"})
        assert wm.snapshot()[2]["id"] == "win_edit"

        wm.command({"slot": 2, "op": "scale", "value": 0.75})
        wm.command({"slot": 2, "op": "scale", "value": 1.25})
        assert wm.snapshot()[2]["scale"] == 1.25
        for bad_scale in (0.74, 1.26, True, None, float("nan")):
            with pytest.raises(ValueError):
                wm.command({"slot": 2, "op": "scale", "value": bad_scale})

        wm.command({"slot": 2, "op": "curved", "value": False})
        assert wm.snapshot()[2]["curved"] is False
        with pytest.raises(ValueError):
            wm.command({"slot": 2, "op": "curved", "value": "false"})

        wm.command({"slot": 2, "op": "focus"})
        assert focused == [1003]

        wm.command({"slot": 0, "op": "swap", "value": 2})
        swapped = wm.snapshot()
        assert swapped[0]["id"] == "win_edit" and swapped[0]["slot"] == 0
        assert swapped[2]["id"] == "win_term" and swapped[2]["slot"] == 2

        wm.command({"slot": 0, "op": "remove"})
        assert wm.snapshot()[0]["id"] == "" and wm.snapshot()[0]["title"] == ""

        saved = json.loads(layout_path.read_text(encoding="utf-8"))
        assert len(saved) == 3
        assert saved[2]["id"] == "win_term"
    finally:
        wm.close()


def test_sync_media_subtitles_on_play_file_switch(tmp_path: Path) -> None:
    vid_a = tmp_path / "movie_a.mp4"
    srt_a = tmp_path / "movie_a.srt"
    vid_b = tmp_path / "movie_b.mp4"
    vid_a.write_bytes(b"")
    vid_b.write_bytes(b"")
    srt_a.write_text("1\n00:00:01,000 --> 00:00:04,000\nHello Phase 10\n", encoding="utf-8")

    cleared = [0]
    fake_renderer = SimpleNamespace(clear_subtitle=lambda: cleared.__setitem__(0, cleared[0] + 1))

    track, raster, key = sync_media_subtitles(str(vid_a), None, None, None, fake_renderer)
    try:
        assert track is not None
        assert len(track.cues) == 1
        assert raster is not None
        assert (raster.width, raster.height) == (1280, 180)
        assert key == -1

        # Explicit --srt override keeps existing track untouched
        t2, r2, k2 = sync_media_subtitles(str(vid_b), "custom.srt", track, raster, fake_renderer)
        assert t2 is track and r2 is raster and k2 is None

        # Switching to movie without adjacent .srt clears subtitles
        t3, r3, k3 = sync_media_subtitles(str(vid_b), None, track, raster, fake_renderer)
        assert t3 is None
        assert r3 is raster
        assert k3 == 0
        assert cleared[0] >= 2
    finally:
        if raster is not None:
            raster.close()


def test_phase10_baseline_defaults_preserved(monkeypatch: pytest.MonkeyPatch) -> None:
    content = ContentState()
    assert content.menu_blur is True
    assert content.menu_rect == (68.0, 42.0, -4.0, 3.2)

    calib = CalibState()
    assert calib.screen_ipd_mm == pytest.approx(71.5)
    assert calib.zoom == pytest.approx(0.87)
    assert calib.k1 == pytest.approx(0.55)
    assert calib.k2 == pytest.approx(-0.04)
    assert calib.ca_offset == pytest.approx(0.012)
    assert calib.render_fov_deg == pytest.approx(110.0)
    assert calib.view_fov_deg == pytest.approx(96.0)

    assert QUALITY_PRESETS["2k"] == (3840, 1776)
    assert AdaptiveQuality(base=30.0, wifi=False).current == pytest.approx(30.0)

    captured_kwargs: dict = {}
    monkeypatch.setattr(sys, "argv", ["server.py"])
    monkeypatch.setattr("server.run_server", lambda **kw: captured_kwargs.update(kw))
    server_main()
    assert captured_kwargs["fps"] == 60
    assert captured_kwargs["width"] == 3840
    assert captured_kwargs["height"] == 1776
    assert captured_kwargs["bitrate_mbps"] == pytest.approx(30.0)
    assert captured_kwargs["codec"] == "hevc"
