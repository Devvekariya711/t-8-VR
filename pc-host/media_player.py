"""PyAV-powered local video & spherical VR180/VR360/SBS/OU media source."""

from __future__ import annotations

import math
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import av
import numpy as np

MEDIA_LAYOUTS = ("flat", "sbs", "ou", "vr180", "vr360", "vr360_tb")


@dataclass(slots=True)
class MediaFrame:
    """Decoded media frame uploaded either as planar YUV420p or BGRA."""

    seq: int
    layout: str
    width: int
    height: int
    is_yuv: bool
    y_bytes: bytes = b""
    u_bytes: bytes = b""
    v_bytes: bytes = b""
    bgra_bytes: bytes = b""
    pts_sec: float = 0.0
    duration_sec: float = 0.0


def detect_media_layout(path: str | Path, width: int = 0, height: int = 0) -> str:
    """Infer VR/3D projection layout from filename tags and dimensions."""
    name = Path(path).stem.lower()
    tokens = set(re.split(r"[^a-z0-9]+", name))

    is_360 = "360" in tokens or "vr360" in tokens or "360" in name
    is_180 = "180" in tokens or "vr180" in tokens or "180x180" in name
    is_tb = bool(tokens & {"tb", "ou", "ab", "3dv", "topbottom", "overunder"})
    is_sbs = bool(tokens & {"sbs", "lr", "3dh", "hsbs", "sidebyside", "3d"})

    if is_360 and is_tb:
        return "vr360_tb"
    if is_360:
        return "vr360_tb" if (width > 0 and height > 0 and abs(width / float(height) - 1.0) < 0.15) else "vr360"
    if is_180:
        return "vr180"
    if is_sbs:
        return "sbs"
    if is_tb:
        return "ou"
    if width > 0 and height > 0 and (width / float(height)) >= 2.8:
        return "sbs"
    return "flat"


def _plane_to_tight_bytes(plane: Any, width: int, height: int) -> bytes:
    """Extract tightly packed row bytes from a PyAV plane without stride padding."""
    if plane.line_size == width:
        return bytes(plane)
    arr = np.frombuffer(plane, dtype=np.uint8)
    expected = height * plane.line_size
    if arr.size < expected:
        return bytes(plane)
    return arr[:expected].reshape(height, plane.line_size)[:, :width].tobytes()


def _make_procedural_vr_bgra(width: int, height: int, layout: str, phase: float) -> bytes:
    """Generate an interactive stereo/VR180/360 calibration & demo frame when no file is given."""
    img = np.zeros((height, width, 4), dtype=np.uint8)
    img[:, :, 3] = 255

    # Horizontal & vertical meridians
    step_x = max(24, width // 24)
    step_y = max(24, height // 12)
    img[::step_y, :, :3] = (90, 65, 35)
    img[:, ::step_x, :3] = (90, 65, 35)

    if layout in ("sbs", "vr180"):
        half = width // 2
        # Left eye: cyan marker bar shifted right slightly; Right eye: amber marker shifted left
        img[:, :half, 0] = np.clip(img[:, :half, 0].astype(np.int16) + 28, 0, 255).astype(np.uint8)
        img[:, half:, 2] = np.clip(img[:, half:, 2].astype(np.int16) + 28, 0, 255).astype(np.uint8)
        cx_off = int(half * 0.22 * math.sin(phase))
        cy = int(height * (0.5 + 0.12 * math.cos(phase * 1.4)))
        bh, bw = max(24, height // 10), max(24, half // 10)
        # Apply stereo disparity between Left and Right halves for real 3D pop
        disp = max(6, half // 28)
        for eye_i, (x_start, col) in enumerate(((0, (255, 220, 40)), (half, (40, 175, 255)))):
            cx = x_start + half // 2 + cx_off + (disp if eye_i == 0 else -disp)
            img[max(0, cy - bh) : min(height, cy + bh), max(x_start, cx - bw) : min(x_start + half, cx + bw), :3] = col
    elif layout in ("ou", "vr360_tb"):
        half_h = height // 2
        img[:half_h, :, 0] = np.clip(img[:half_h, :, 0].astype(np.int16) + 28, 0, 255).astype(np.uint8)
        img[half_h:, :, 2] = np.clip(img[half_h:, :, 2].astype(np.int16) + 28, 0, 255).astype(np.uint8)
        cx = int(width * (0.5 + 0.25 * math.sin(phase)))
        bh, bw = max(18, half_h // 8), max(24, width // 14)
        disp = max(8, width // 40)
        img[half_h // 2 - bh : half_h // 2 + bh, max(0, cx + disp - bw) : min(width, cx + disp + bw), :3] = (255, 220, 40)
        img[half_h + half_h // 2 - bh : half_h + half_h // 2 + bh, max(0, cx - disp - bw) : min(width, cx - disp + bw), :3] = (40, 175, 255)
    else:
        cx = int(width * (0.5 + 0.30 * math.sin(phase)))
        cy = int(height * (0.5 + 0.20 * math.cos(phase * 1.2)))
        img[max(0, cy - 40) : min(height, cy + 40), max(0, cx - 60) : min(width, cx + 60), :3] = (240, 200, 70)

    return img.tobytes()


class MediaPlayer:
    """Real-time video decoder and frame scheduler for 2D, 3D-SBS/OU, VR180, and VR360."""

    def __init__(
        self,
        source: str | Path | None = None,
        layout: str = "auto",
        loop: bool = True,
        max_edge: int = 3840,
    ) -> None:
        self.source = str(source) if source is not None else None
        self.requested_layout = layout
        self.loop = loop
        self.max_edge = max_edge

        self._container: av.container.InputContainer | None = None
        self._stream: av.video.stream.VideoStream | None = None
        self._decode_iter: Any = None
        self._seq = 0
        self.paused = False
        self.duration_sec = 0.0
        self.current_pts_sec = 0.0
        self._wall_origin = time.perf_counter()
        self._pts_origin: float | None = None
        self._latest: MediaFrame | None = None
        self._demo_t0 = time.perf_counter()

        if self.source is not None:
            self._open_file()
        else:
            init_layout = "vr180" if layout == "auto" else layout
            self.layout = init_layout
            self._latest = self._build_demo_frame(0.0)

    def _open_file(self) -> None:
        assert self.source is not None
        self._container = av.open(self.source)
        self._stream = self._container.streams.video[0]
        self._stream.thread_type = "AUTO"
        w = int(self._stream.width or 1920)
        h = int(self._stream.height or 1080)
        self.layout = detect_media_layout(self.source, w, h) if self.requested_layout == "auto" else self.requested_layout
        if self._stream.duration and self._stream.time_base:
            self.duration_sec = float(self._stream.duration * self._stream.time_base)
        self._decode_iter = self._container.decode(video=0)
        self._pts_origin = None
        self._pull_next_file_frame()

    def _build_demo_frame(self, phase: float) -> MediaFrame:
        self._seq += 1
        w, h = (1280, 640) if self.layout in ("sbs", "vr180", "vr360", "vr360_tb") else (1280, 720)
        return MediaFrame(
            seq=self._seq,
            layout=self.layout,
            width=w,
            height=h,
            is_yuv=False,
            bgra_bytes=_make_procedural_vr_bgra(w, h, self.layout, phase),
            pts_sec=phase,
        )

    def _pull_next_file_frame(self) -> bool:
        if self._container is None or self._stream is None:
            return False
        try:
            frame = next(self._decode_iter)
        except StopIteration:
            if not self.loop:
                return False
            self._container.seek(0)
            self._decode_iter = self._container.decode(video=0)
            self._pts_origin = None
            try:
                frame = next(self._decode_iter)
            except StopIteration:
                return False

        pts = float(frame.pts * frame.time_base) if (frame.pts is not None and frame.time_base) else (self.current_pts_sec + 1.0 / 60.0)
        self.current_pts_sec = pts

        w, h = frame.width, frame.height
        scale_w, scale_h = w, h
        if max(w, h) > self.max_edge:
            ratio = self.max_edge / float(max(w, h))
            scale_w = max(2, int(round(w * ratio)) & ~1)
            scale_h = max(2, int(round(h * ratio)) & ~1)

        if frame.format.name != "yuv420p" or scale_w != w or scale_h != h:
            frame = frame.reformat(width=scale_w, height=scale_h, format="yuv420p")

        cw = frame.width // 2
        ch = frame.height // 2
        self._seq += 1
        self._latest = MediaFrame(
            seq=self._seq,
            layout=self.layout,
            width=frame.width,
            height=frame.height,
            is_yuv=True,
            y_bytes=_plane_to_tight_bytes(frame.planes[0], frame.width, frame.height),
            u_bytes=_plane_to_tight_bytes(frame.planes[1], cw, ch),
            v_bytes=_plane_to_tight_bytes(frame.planes[2], cw, ch),
            pts_sec=pts,
            duration_sec=self.duration_sec,
        )
        return True

    def get_frame(self) -> MediaFrame:
        """Advance playback according to presentation timestamps and return the active frame."""
        if self.paused and self._latest is not None:
            return self._latest

        now = time.perf_counter()
        if self.source is None:
            self._latest = self._build_demo_frame((now - self._demo_t0) * 1.4)
            return self._latest

        assert self._latest is not None
        if self._pts_origin is None:
            self._pts_origin = self._latest.pts_sec
            self._wall_origin = now

        target_pts = self._pts_origin + (now - self._wall_origin)
        # Advance up to 4 frames per tick to stay synced without starving renderer
        steps = 0
        while self._latest.pts_sec < target_pts and steps < 4:
            if not self._pull_next_file_frame():
                break
            steps += 1
            if self._pts_origin is None:
                self._pts_origin = self._latest.pts_sec
                self._wall_origin = now
                break
        return self._latest

    def toggle_pause(self) -> bool:
        self.paused = not self.paused
        if not self.paused and self._latest is not None:
            self._pts_origin = self._latest.pts_sec
            self._wall_origin = time.perf_counter()
        return self.paused

    def seek(self, delta_sec: float) -> None:
        if self._container is None or self._stream is None:
            return
        target = max(0.0, self.current_pts_sec + delta_sec)
        if self.duration_sec > 0.0:
            target = min(target, max(0.0, self.duration_sec - 0.1))
        ts = int(target / float(self._stream.time_base))
        self._container.seek(ts, any_frame=False, backward=delta_sec < 0, stream=self._stream)
        self._decode_iter = self._container.decode(video=0)
        self._pts_origin = None
        self._pull_next_file_frame()

    def cycle_layout(self) -> str:
        idx = MEDIA_LAYOUTS.index(self.layout) if self.layout in MEDIA_LAYOUTS else 0
        self.layout = MEDIA_LAYOUTS[(idx + 1) % len(MEDIA_LAYOUTS)]
        if self._latest is not None:
            self._latest.layout = self.layout
        return self.layout

    def close(self) -> None:
        if self._container is not None:
            try:
                self._container.close()
            except Exception:
                pass
            self._container = None
