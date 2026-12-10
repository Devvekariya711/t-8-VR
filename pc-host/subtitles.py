"""SubRip (.srt) parser and cached GDI RGBA subtitle overlay rasterizer."""

from __future__ import annotations

import bisect
import ctypes
import ctypes.wintypes as wt
import os
import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np

_TS_RE = re.compile(
    r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})\s*-->\s*(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})"
)
_TAG_RE = re.compile(r"<[^>]+>|\{[^}]+\}")

BI_RGB = 0
DIB_RGB_COLORS = 0
DT_CENTER = 0x00000001
DT_WORDBREAK = 0x00000010
DT_NOPREFIX = 0x00000800
TRANSPARENT = 1
ANTIALIASED_QUALITY = 4


@dataclass(frozen=True, slots=True)
class SubtitleCue:
    index: int
    start_sec: float
    end_sec: float
    text: str


def _hms_to_sec(h: str, m: str, s: str, ms: str) -> float:
    ms_padded = ms.ljust(3, "0")[:3]
    return int(h) * 3600.0 + int(m) * 60.0 + int(s) + int(ms_padded) / 1000.0


def parse_srt(raw_text: str) -> list[SubtitleCue]:
    """Parse SubRip `.srt` contents into time-sorted `SubtitleCue` objects."""
    normalized = (
        raw_text.lstrip("\ufeff")
        .replace("\r\r\n", "\n")
        .replace("\r\n", "\n")
        .replace("\r", "\n")
    )
    blocks = re.split(r"\n\s*\n+", normalized.strip())
    cues: list[SubtitleCue] = []
    for block in blocks:
        lines = [ln.strip() for ln in block.split("\n") if ln.strip()]
        if not lines:
            continue
        ts_idx = -1
        m = None
        for i, ln in enumerate(lines[:2]):
            m = _TS_RE.search(ln)
            if m is not None:
                ts_idx = i
                break
        if m is None or ts_idx < 0:
            continue
        start_s = _hms_to_sec(m.group(1), m.group(2), m.group(3), m.group(4))
        end_s = _hms_to_sec(m.group(5), m.group(6), m.group(7), m.group(8))
        if end_s <= start_s:
            continue
        body_lines = [_TAG_RE.sub("", ln).strip() for ln in lines[ts_idx + 1 :]]
        clean = "\n".join(ln for ln in body_lines if ln)
        if not clean:
            continue
        cues.append(SubtitleCue(index=len(cues) + 1, start_sec=start_s, end_sec=end_s, text=clean))
    cues.sort(key=lambda c: (c.start_sec, c.end_sec))
    return cues


def find_adjacent_srt(media_path: str | Path | None) -> Path | None:
    """Locate an adjacent `<video>.srt`, `<video>.en.srt`, or `<video>.eng.srt` file if present."""
    if not media_path:
        return None
    p = Path(media_path)
    if not p.name or "://" in str(media_path):
        return None
    parent = p.parent
    stem = p.stem
    for suffix in (".srt", ".en.srt", ".eng.srt"):
        cand = parent / f"{stem}{suffix}"
        if cand.is_file():
            return cand
    return None


class SrtSubtitleTrack:
    """Fast cue lookup table for an `.srt` subtitle track."""

    def __init__(self, cues: list[SubtitleCue] | None = None, source_path: str | Path | None = None) -> None:
        self.cues: list[SubtitleCue] = cues or []
        self.source_path = str(source_path) if source_path else ""
        self._starts = [c.start_sec for c in self.cues]
        self.enabled = bool(self.cues)

    @classmethod
    def from_file(cls, path: str | Path) -> SrtSubtitleTrack:
        p = Path(path)
        raw_bytes = p.read_bytes()
        text = ""
        for enc in ("utf-8-sig", "utf-16", "cp1252", "latin-1"):
            try:
                text = raw_bytes.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        return cls(parse_srt(text), source_path=p)

    def get_active(self, time_sec: float) -> tuple[int, str]:
        """Return `(cue_key, joined_text)` for `time_sec`, or `(0, '')` if silent."""
        if not self.enabled or not self.cues:
            return (0, "")
        idx = bisect.bisect_right(self._starts, time_sec)
        # Scan backwards slightly to support back-to-back or overlapping SRT cues.
        lo = max(0, idx - 4)
        active = [c for c in self.cues[lo:idx] if c.start_sec <= time_sec <= c.end_sec]
        if not active:
            return (0, "")
        return (active[-1].index, "\n".join(c.text for c in active))


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wt.DWORD),
        ("biWidth", wt.LONG),
        ("biHeight", wt.LONG),
        ("biPlanes", wt.WORD),
        ("biBitCount", wt.WORD),
        ("biCompression", wt.DWORD),
        ("biSizeImage", wt.DWORD),
        ("biXPelsPerMeter", wt.LONG),
        ("biYPelsPerMeter", wt.LONG),
        ("biClrUsed", wt.DWORD),
        ("biClrImportant", wt.DWORD),
    ]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [
        ("bmiHeader", _BITMAPINFOHEADER),
        ("bmiColors", wt.DWORD * 3),
    ]


class SubtitleOverlayRasterizer:
    """Headless Win32 GDI subtitle rasterizer producing outlined RGBA overlays."""

    def __init__(self, width: int = 1280, height: int = 180) -> None:
        self.width = int(width)
        self.height = int(height)
        self._has_gdi = os.name == "nt"
        self._memdc = 0
        self._bmp = 0
        self._old_bmp = 0
        self._font = 0
        self._old_font = 0
        self._bits_ptr = ctypes.c_void_p()
        if self._has_gdi:
            self._init_gdi()

    def _init_gdi(self) -> None:
        u32 = ctypes.windll.user32
        g32 = ctypes.windll.gdi32
        g32.CreateCompatibleDC.argtypes = [wt.HDC]
        g32.CreateCompatibleDC.restype = wt.HDC
        g32.CreateDIBSection.argtypes = [
            wt.HDC, ctypes.POINTER(_BITMAPINFO), wt.UINT,
            ctypes.POINTER(ctypes.c_void_p), wt.HANDLE, wt.DWORD,
        ]
        g32.CreateDIBSection.restype = wt.HBITMAP
        g32.CreateFontW.argtypes = [
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ctypes.c_int, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD,
            wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.LPCWSTR,
        ]
        g32.CreateFontW.restype = wt.HFONT
        g32.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
        g32.SelectObject.restype = wt.HGDIOBJ
        g32.SetBkMode.argtypes = [wt.HDC, ctypes.c_int]
        g32.SetBkMode.restype = ctypes.c_int
        g32.SetTextColor.argtypes = [wt.HDC, wt.COLORREF]
        g32.SetTextColor.restype = wt.COLORREF
        g32.GdiFlush.argtypes = []
        g32.GdiFlush.restype = wt.BOOL
        g32.DeleteObject.argtypes = [wt.HGDIOBJ]
        g32.DeleteObject.restype = wt.BOOL
        g32.DeleteDC.argtypes = [wt.HDC]
        g32.DeleteDC.restype = wt.BOOL
        u32.DrawTextW.argtypes = [wt.HDC, wt.LPCWSTR, ctypes.c_int, ctypes.POINTER(wt.RECT), wt.UINT]
        u32.DrawTextW.restype = ctypes.c_int

        bmi = _BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = self.width
        bmi.bmiHeader.biHeight = -self.height  # Top-down
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = BI_RGB

        self._memdc = g32.CreateCompatibleDC(0)
        self._bmp = g32.CreateDIBSection(self._memdc, ctypes.byref(bmi), DIB_RGB_COLORS, ctypes.byref(self._bits_ptr), None, 0)
        self._old_bmp = g32.SelectObject(self._memdc, self._bmp)
        font_px = max(24, int(round(self.height * 0.25)))
        self._font = g32.CreateFontW(-font_px, 0, 0, 0, 700, 0, 0, 0, 1, 0, 0, ANTIALIASED_QUALITY, 0, "Segoe UI")
        self._old_font = g32.SelectObject(self._memdc, self._font)
        g32.SetBkMode(self._memdc, TRANSPARENT)
        g32.SetTextColor(self._memdc, 0x00FFFFFF)

    def rasterize(self, text: str) -> bytes:
        """Render centered outlined white subtitle text inside a dark translucent pill (RGBA)."""
        out = np.zeros((self.height, self.width, 4), dtype=np.uint8)
        if not text:
            return out.tobytes()

        if not self._has_gdi or not self._bits_ptr.value:
            return self._rasterize_fallback(text)

        u32 = ctypes.windll.user32
        g32 = ctypes.windll.gdi32
        n_bytes = self.width * self.height * 4
        ctypes.memset(self._bits_ptr, 0, n_bytes)

        rc = wt.RECT(28, 12, self.width - 28, self.height - 12)
        u32.DrawTextW(self._memdc, text, -1, ctypes.byref(rc), DT_CENTER | DT_WORDBREAK | DT_NOPREFIX)
        g32.GdiFlush()

        raw = np.ctypeslib.as_array((ctypes.c_ubyte * n_bytes).from_address(self._bits_ptr.value))
        bgra = raw.reshape((self.height, self.width, 4))
        glyph = bgra[:, :, 1].astype(np.float32) / 255.0

        ys, xs = np.nonzero(glyph > 0.05)
        if ys.size == 0:
            return out.tobytes()

        # Dilate 1-2px dark halo outline around anti-aliased glyph mask
        padded = np.pad(glyph, 2, mode="constant")
        outline = glyph.copy()
        for dy in range(-2, 3):
            for dx in range(-2, 3):
                if dx * dx + dy * dy <= 4:
                    outline = np.maximum(
                        outline,
                        padded[2 + dy : 2 + dy + self.height, 2 + dx : 2 + dx + self.width],
                    )

        y0 = max(0, int(ys.min()) - 10)
        y1 = min(self.height, int(ys.max()) + 11)
        x0 = max(0, int(xs.min()) - 22)
        x1 = min(self.width, int(xs.max()) + 23)

        # Dark translucent pill behind active subtitle lines only
        bg_alpha = np.zeros((self.height, self.width), dtype=np.float32)
        bg_alpha[y0:y1, x0:x1] = 0.68

        # Composite black outline then crisp white glyph over translucent dark pill
        # Pixel premul / straight color computation:
        # Pill base: (8, 12, 20) @ bg_alpha; Outline: (0, 0, 0) @ outline; Glyph: (255, 255, 246) @ glyph
        total_a = np.maximum(bg_alpha, outline)
        fg = glyph[:, :, None]
        out_rgb = np.zeros((self.height, self.width, 3), dtype=np.float32)
        pill_vis = bg_alpha[:, :, None] * (1.0 - outline[:, :, None])
        out_rgb += pill_vis * np.array([8.0, 12.0, 20.0], dtype=np.float32)
        out_rgb += fg * np.array([255.0, 255.0, 246.0], dtype=np.float32)
        # Straight alpha conversion so standard SRC_ALPHA blending renders cleanly
        safe_a = np.maximum(total_a[:, :, None], 1e-4)
        straight_rgb = np.clip(out_rgb / safe_a, 0.0, 255.0)
        out[:, :, :3] = np.where(total_a[:, :, None] > 0.01, straight_rgb, 0.0).astype(np.uint8)
        out[:, :, 3] = np.clip(total_a * 255.0, 0.0, 255.0).astype(np.uint8)
        return out.tobytes()

    def _rasterize_fallback(self, text: str) -> bytes:
        out = np.zeros((self.height, self.width, 4), dtype=np.uint8)
        w_box = min(self.width - 40, max(180, len(text) * 14))
        x0 = (self.width - w_box) // 2
        out[24 : self.height - 24, x0 : x0 + w_box, :] = (12, 16, 24, 185)
        return out.tobytes()

    def close(self) -> None:
        if self._has_gdi and self._memdc:
            g32 = ctypes.windll.gdi32
            if self._old_font:
                g32.SelectObject(self._memdc, self._old_font)
            if self._old_bmp:
                g32.SelectObject(self._memdc, self._old_bmp)
            if self._font:
                g32.DeleteObject(self._font)
            if self._bmp:
                g32.DeleteObject(self._bmp)
            g32.DeleteDC(self._memdc)
            self._memdc = 0
