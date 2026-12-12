"""PyAV-powered local video, direct still image, and spherical VR180/VR360/SBS/OU media source."""

from __future__ import annotations

from collections import OrderedDict, deque
import ctypes
from dataclasses import dataclass
import hashlib
import math
import os
from pathlib import Path
import re
import struct
import threading
import time
from typing import Any, Callable
import uuid
import zlib

import av
import cv2
import numpy as np

MEDIA_LAYOUTS = ("flat", "sbs", "ou", "sbs_immersive", "vr180", "vr360", "vr360_tb")
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}

_ROOT = Path(__file__).resolve().parent
_DEFAULT_CACHE_DIR = _ROOT / ".menu-cache"
_STILL_LRU_LOCK = threading.Lock()
_STILL_LRU: OrderedDict[tuple[str, int, int, int], tuple[int, int, int, int, bytes]] = OrderedDict()
_STILL_LRU_MAX = 3


def _atomic_write_bytes(dest: Path, data: bytes) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".{dest.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, dest)
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


class _WAVEFORMATEX(ctypes.Structure):
    _fields_ = [
        ("wFormatTag", ctypes.c_uint16),
        ("nChannels", ctypes.c_uint16),
        ("nSamplesPerSec", ctypes.c_uint32),
        ("nAvgBytesPerSec", ctypes.c_uint32),
        ("nBlockAlign", ctypes.c_uint16),
        ("wBitsPerSample", ctypes.c_uint16),
        ("cbSize", ctypes.c_uint16),
    ]


class _WAVEHDR(ctypes.Structure):
    _fields_ = [
        ("lpData", ctypes.c_char_p),
        ("dwBufferLength", ctypes.c_uint32),
        ("dwBytesRecorded", ctypes.c_uint32),
        ("dwUser", ctypes.c_size_t),
        ("dwFlags", ctypes.c_uint32),
        ("dwLoops", ctypes.c_uint32),
        ("lpNext", ctypes.c_void_p),
        ("reserved", ctypes.c_size_t),
    ]


class WaveOutAudioSink:
    """Zero-dependency Windows `winmm.dll` PCM audio streamer for MediaPlayer."""

    WAVE_MAPPER = 0xFFFFFFFF
    WAVE_FORMAT_PCM = 1
    WHDR_DONE = 0x00000001
    WHDR_PREPARED = 0x00000002

    def __init__(self, sample_rate: int = 48000, channels: int = 2, max_queued: int = 24) -> None:
        self.sample_rate = sample_rate
        self.channels = channels
        self.max_queued = max_queued
        self._winmm = None
        self._hwo = ctypes.c_void_p()
        self._active = False
        self._pending: deque[tuple[_WAVEHDR, Any]] = deque()
        if os.name != "nt":
            return
        try:
            winmm = ctypes.windll.winmm
            wfx = _WAVEFORMATEX(
                wFormatTag=self.WAVE_FORMAT_PCM,
                nChannels=channels,
                nSamplesPerSec=sample_rate,
                nAvgBytesPerSec=sample_rate * channels * 2,
                nBlockAlign=channels * 2,
                wBitsPerSample=16,
                cbSize=0,
            )
            winmm.waveOutOpen.argtypes = [
                ctypes.POINTER(ctypes.c_void_p),
                ctypes.c_uint32,
                ctypes.POINTER(_WAVEFORMATEX),
                ctypes.c_size_t,
                ctypes.c_size_t,
                ctypes.c_uint32,
            ]
            winmm.waveOutOpen.restype = ctypes.c_uint32
            winmm.waveOutPrepareHeader.argtypes = [ctypes.c_void_p, ctypes.POINTER(_WAVEHDR), ctypes.c_uint32]
            winmm.waveOutUnprepareHeader.argtypes = [ctypes.c_void_p, ctypes.POINTER(_WAVEHDR), ctypes.c_uint32]
            winmm.waveOutWrite.argtypes = [ctypes.c_void_p, ctypes.POINTER(_WAVEHDR), ctypes.c_uint32]
            winmm.waveOutPause.argtypes = [ctypes.c_void_p]
            winmm.waveOutRestart.argtypes = [ctypes.c_void_p]
            winmm.waveOutReset.argtypes = [ctypes.c_void_p]
            winmm.waveOutClose.argtypes = [ctypes.c_void_p]
            rc = winmm.waveOutOpen(ctypes.byref(self._hwo), self.WAVE_MAPPER, ctypes.byref(wfx), 0, 0, 0)
            if rc == 0 and self._hwo.value:
                self._winmm = winmm
                self._active = True
        except Exception:
            self._winmm = None
            self._active = False

    def _reclaim_done(self) -> None:
        if not self._active or self._winmm is None:
            return
        hdr_sz = ctypes.sizeof(_WAVEHDR)
        while self._pending:
            hdr, _buf = self._pending[0]
            if (hdr.dwFlags & self.WHDR_DONE) == 0:
                break
            self._pending.popleft()
            if (hdr.dwFlags & self.WHDR_PREPARED) != 0:
                self._winmm.waveOutUnprepareHeader(self._hwo, ctypes.byref(hdr), hdr_sz)

    def write_pcm(self, pcm_bytes: bytes) -> bool:
        if not self._active or self._winmm is None or not pcm_bytes:
            return False
        self._reclaim_done()
        if len(self._pending) >= self.max_queued:
            return False
        buf = ctypes.create_string_buffer(pcm_bytes, len(pcm_bytes))
        hdr = _WAVEHDR(lpData=ctypes.cast(buf, ctypes.c_char_p), dwBufferLength=len(pcm_bytes))
        hdr_sz = ctypes.sizeof(_WAVEHDR)
        if self._winmm.waveOutPrepareHeader(self._hwo, ctypes.byref(hdr), hdr_sz) != 0:
            return False
        if self._winmm.waveOutWrite(self._hwo, ctypes.byref(hdr), hdr_sz) != 0:
            self._winmm.waveOutUnprepareHeader(self._hwo, ctypes.byref(hdr), hdr_sz)
            return False
        self._pending.append((hdr, buf))
        return True

    def pause(self, paused: bool) -> None:
        if not self._active or self._winmm is None:
            return
        if paused:
            self._winmm.waveOutPause(self._hwo)
        else:
            self._winmm.waveOutRestart(self._hwo)

    def flush(self) -> None:
        if not self._active or self._winmm is None:
            return
        self._winmm.waveOutReset(self._hwo)
        hdr_sz = ctypes.sizeof(_WAVEHDR)
        while self._pending:
            hdr, _buf = self._pending.popleft()
            if (hdr.dwFlags & self.WHDR_PREPARED) != 0:
                self._winmm.waveOutUnprepareHeader(self._hwo, ctypes.byref(hdr), hdr_sz)

    def close(self) -> None:
        if self._active and self._winmm is not None and self._hwo.value:
            try:
                self.flush()
                self._winmm.waveOutClose(self._hwo)
            except Exception:
                pass
        self._active = False
        self._hwo = ctypes.c_void_p()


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
    upload_seq: int = 0


def _probe_image_dimensions(path: Path) -> tuple[int, int]:
    """Read PNG/JPEG/WebP image dimensions from file headers without decoding pixels."""
    if not path.is_file():
        return 0, 0
    try:
        with path.open("rb") as f:
            head = f.read(65536)
    except OSError:
        return 0, 0
    if len(head) < 16:
        return 0, 0

    # PNG IHDR
    if head[:8] == b"\x89PNG\r\n\x1a\n" and len(head) >= 24 and head[12:16] == b"IHDR":
        w, h = struct.unpack(">II", head[16:24])
        return int(w), int(h)

    # WebP RIFF
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP" and len(head) >= 30:
        chunk = head[12:16]
        if chunk == b"VP8X" and len(head) >= 30:
            w = 1 + int.from_bytes(head[24:27], "little")
            h = 1 + int.from_bytes(head[27:30], "little")
            return w, h
        if chunk == b"VP8 " and len(head) >= 30 and head[23:26] == b"\x9d\x01\x2a":
            w, h = struct.unpack("<HH", head[26:30])
            return w & 0x3FFF, h & 0x3FFF
        if chunk == b"VP8L" and len(head) >= 25 and head[20] == 0x2F:
            b0, b1, b2, b3 = head[21:25]
            bits = b0 | (b1 << 8) | (b2 << 16) | (b3 << 24)
            w = (bits & 0x3FFF) + 1
            h = ((bits >> 14) & 0x3FFF) + 1
            return w, h

    # JPEG SOF scan
    if head[:2] == b"\xff\xd8":
        pos = 2
        n = len(head)
        while pos + 4 <= n:
            if head[pos] != 0xFF:
                pos += 1
                continue
            while pos < n and head[pos] == 0xFF:
                pos += 1
            if pos >= n:
                break
            marker = head[pos]
            pos += 1
            if marker in (0xD8, 0xD9, 0x01) or (0xD0 <= marker <= 0xD7):
                continue
            if pos + 2 > n:
                break
            seg_len = struct.unpack(">H", head[pos : pos + 2])[0]
            if seg_len < 2:
                break
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                if pos + 7 <= n:
                    h, w = struct.unpack(">HH", head[pos + 3 : pos + 7])
                    return int(w), int(h)
                break
            pos += seg_len

    return 0, 0


def _read_image_xmp_text(path: Path) -> str:
    """Scan initial header bytes / PNG text chunks for XMP GPano / VR180 metadata."""
    if not path.is_file():
        return ""
    try:
        with path.open("rb") as f:
            head = f.read(262144)
    except OSError:
        return ""

    chunks_text: list[str] = []
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        pos = 8
        n = len(head)
        while pos + 8 <= n:
            length = struct.unpack(">I", head[pos : pos + 4])[0]
            ctype = head[pos + 4 : pos + 8]
            data_start = pos + 8
            data_end = data_start + length
            if data_end > n:
                break
            if ctype in (b"tEXt", b"iTXt"):
                chunks_text.append(head[data_start:data_end].decode("utf-8", errors="ignore"))
            elif ctype == b"zTXt":
                raw = head[data_start:data_end]
                nul = raw.find(b"\x00")
                if nul >= 0 and nul + 2 < len(raw):
                    try:
                        chunks_text.append(zlib.decompress(raw[nul + 2 :]).decode("utf-8", errors="ignore"))
                    except Exception:
                        pass
            elif ctype == b"IDAT":
                break
            pos = data_end + 4

    raw_text = head.decode("latin-1", errors="ignore")
    if chunks_text:
        raw_text += "\n" + "\n".join(chunks_text)
    return raw_text


def _stereo_pair_correlation(half_a: np.ndarray, half_b: np.ndarray) -> float:
    """Compute max normalized Pearson correlation allowing +/-10% horizontal stereo disparity."""
    if half_a.size == 0 or half_b.size == 0 or half_a.shape != half_b.shape:
        return 0.0
    a = cv2.resize(half_a, (64, 32), interpolation=cv2.INTER_AREA).astype(np.float32)
    b = cv2.resize(half_b, (64, 32), interpolation=cv2.INTER_AREA).astype(np.float32)

    max_shift = 6  # ~10% of 64px width
    best_r = -1.0
    for shift in range(-max_shift, max_shift + 1):
        if shift == 0:
            sa, sb = a, b
        elif shift > 0:
            sa, sb = a[:, shift:], b[:, :-shift]
        else:
            k = -shift
            sa, sb = a[:, :-k], b[:, k:]
        va = sa - float(sa.mean())
        vb = sb - float(sb.mean())
        denom = float(np.sqrt(np.sum(va * va) * np.sum(vb * vb)))
        if denom <= 1e-6:
            # Uniform halves should not falsely trigger stereo correlation
            continue
        r = float(np.sum(va * vb) / denom)
        if r > best_r:
            best_r = r
    return best_r


def _load_fast_proxy_gray(path: Path) -> np.ndarray | None:
    """Load a small grayscale proxy for stereo structural probing."""
    if not path.is_file():
        return None
    try:
        ext = path.suffix.lower()
        if ext in (".jpg", ".jpeg"):
            raw = np.fromfile(str(path), dtype=np.uint8)
            bgr = cv2.imdecode(raw, cv2.IMREAD_REDUCED_GRAYSCALE_8)
            if bgr is not None and bgr.size > 0:
                return bgr
        raw = np.fromfile(str(path), dtype=np.uint8)
        gray = cv2.imdecode(raw, cv2.IMREAD_GRAYSCALE)
        if gray is None or gray.size == 0:
            return None
        return cv2.resize(gray, (128, 128), interpolation=cv2.INTER_AREA)
    except Exception:
        return None


def detect_media_layout(
    path: str | Path,
    width: int = 0,
    height: int = 0,
    img_bgr: np.ndarray | None = None,
) -> str:
    """Infer VR/3D projection layout from filename tags, XMP/GPano metadata, and stereo structure."""
    p = Path(path)
    name = p.stem.lower()
    tokens = set(re.split(r"[^a-z0-9]+", name))

    is_360 = "360" in tokens or "vr360" in tokens or "360" in name
    is_180 = "180" in tokens or "vr180" in tokens or "180x180" in name
    is_tb = bool(tokens & {"tb", "ou", "ab", "3dv", "topbottom", "overunder"})
    is_sbs = bool(tokens & {"sbs", "lr", "3dh", "hsbs", "sidebyside", "3d"})

    is_image = p.suffix.lower() in IMAGE_EXTENSIONS
    if is_image and (width <= 0 or height <= 0):
        if img_bgr is not None and img_bgr.size > 0:
            height, width = img_bgr.shape[:2]
        elif p.is_file():
            width, height = _probe_image_dimensions(p)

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

    if is_image:
        aspect = (width / float(height)) if (width > 0 and height > 0) else 0.0
        xmp = _read_image_xmp_text(p)
        if xmp:
            xmp_low = xmp.lower()
            has_equirect = "gpano:projectiontype" in xmp_low and "equirectangular" in xmp_low
            has_vr180 = "vr180" in xmp_low or ("gcamera:" in xmp_low and "stereomode" in xmp_low)
            if has_vr180:
                return "vr180"
            if has_equirect:
                if 0.92 <= aspect <= 1.08:
                    return "vr360_tb"
                if 1.85 <= aspect <= 2.15:
                    return "vr360"

        parent_low = p.parent.name.lower()
        parent_tokens = set(re.split(r"[^a-z0-9]+", parent_low))
        parent_is_360 = "360" in parent_low or bool(parent_tokens & {"vr", "vr360", "360"})
        parent_is_pano = parent_is_360 or "pano" in parent_low or "panorama" in parent_low

        # 1:1 Square high-res (e.g., 4K-16K VR360 TB stereo equirectangular renders)
        if width >= 2048 and 0.95 <= aspect <= 1.05:
            gray: np.ndarray | None = None
            if img_bgr is not None and img_bgr.size > 0:
                gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY) if img_bgr.ndim == 3 else img_bgr
            elif p.is_file():
                gray = _load_fast_proxy_gray(p)
            if gray is not None and gray.shape[0] >= 4:
                mid = gray.shape[0] // 2
                r = _stereo_pair_correlation(gray[:mid, :], gray[mid : mid * 2, :])
                if r >= 0.55:
                    return "vr360_tb"
            if parent_is_360:
                return "vr360_tb"
            return "flat"

        # 2:1 Panorama (VR180 SBS pair or mono VR360 equirectangular)
        if width >= 2048 and 1.92 <= aspect <= 2.08:
            gray = None
            if img_bgr is not None and img_bgr.size > 0:
                gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY) if img_bgr.ndim == 3 else img_bgr
            elif p.is_file():
                gray = _load_fast_proxy_gray(p)
            if gray is not None and gray.shape[1] >= 4:
                mid = gray.shape[1] // 2
                r = _stereo_pair_correlation(gray[:, :mid], gray[:, mid : mid * 2])
                if r >= 0.55:
                    return "vr180"
            if width >= 3840 or parent_is_pano:
                return "vr360"
            return "flat"

    if width > 0 and height > 0 and (width / float(height)) >= 2.8:
        return "sbs"
    return "flat"


def detect_image_layout(
    path: str | Path,
    width: int = 0,
    height: int = 0,
    img_bgr: np.ndarray | None = None,
) -> str:
    """Lightweight layout detection wrapper for image files."""
    return detect_media_layout(path, width=width, height=height, img_bgr=img_bgr)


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
        img[:, :half, 0] = np.clip(img[:, :half, 0].astype(np.int16) + 28, 0, 255).astype(np.uint8)
        img[:, half:, 2] = np.clip(img[:, half:, 2].astype(np.int16) + 28, 0, 255).astype(np.uint8)
        cx_off = int(half * 0.22 * math.sin(phase))
        cy = int(height * (0.5 + 0.12 * math.cos(phase * 1.4)))
        bh, bw = max(24, height // 10), max(24, half // 10)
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
    """Real-time video and direct still-image decoder for 2D, 3D-SBS/OU, VR180, and VR360."""

    def __init__(
        self,
        source: str | Path | None = None,
        layout: str = "auto",
        loop: bool = True,
        max_edge: int | None = None,
        enable_audio: bool = True,
        cache_dir: Path | None = None,
        audio_callback: Callable[[bytes], None] | None = None,
        audio_flush_callback: Callable[[], None] | None = None,
    ) -> None:
        self.source = str(source) if source is not None else None
        self.requested_layout = layout
        self.loop = loop
        self.is_image = bool(self.source is not None and Path(self.source).suffix.lower() in IMAGE_EXTENSIONS)
        if max_edge is None:
            self.max_edge = 4096 if self.is_image else 3840
        else:
            self.max_edge = max(64, int(max_edge))
        self.enable_audio = enable_audio
        self.cache_dir = Path(cache_dir) if cache_dir is not None else _DEFAULT_CACHE_DIR
        self._audio_callback = audio_callback
        self._audio_flush_callback = audio_flush_callback

        self._container: av.container.InputContainer | None = None
        self._stream: av.video.stream.VideoStream | None = None
        self._decode_iter: Any = None
        self._audio_container: av.container.InputContainer | None = None
        self._audio_stream: Any = None
        self._audio_iter: Any = None
        self._resampler: av.AudioResampler | None = None
        self._audio_sink: WaveOutAudioSink | None = None
        self._pending_audio: tuple[float, bytes] | None = None
        self.has_audio = False
        self.decoded_audio_bytes = 0
        self.audio_pts_sec = 0.0
        self._seq = 0
        self.paused = False
        self.duration_sec = 0.0
        self.current_pts_sec = 0.0
        self._wall_origin = time.perf_counter()
        self._pts_origin: float | None = None
        self._latest: MediaFrame | None = None
        self._latest_bgr: np.ndarray | None = None
        self._demo_t0 = time.perf_counter()

        if self.source is not None:
            if self.is_image:
                self._open_image()
            else:
                self._open_file()
        else:
            init_layout = "vr180" if layout == "auto" else layout
            self.layout = init_layout
            self._latest = self._build_demo_frame(0.0)

    def _open_image(self) -> None:
        assert self.source is not None
        p = Path(self.source)
        if not p.is_file():
            raise FileNotFoundError(f"Image file not found: {p}")

        resolved = p.resolve()
        st = resolved.stat()
        lru_key = (str(resolved), st.st_mtime_ns, st.st_size, self.max_edge)
        orig_w, orig_h = _probe_image_dimensions(resolved)

        with _STILL_LRU_LOCK:
            cached = _STILL_LRU.get(lru_key)
            if cached is not None:
                _STILL_LRU.move_to_end(lru_key)
                w, h, cw, ch, bgra_bytes = cached
                if self.requested_layout == "auto":
                    arr_bgra = np.frombuffer(bgra_bytes, dtype=np.uint8).reshape(h, w, 4)
                    self.layout = detect_media_layout(resolved, cw or w, ch or h, img_bgr=arr_bgra[:, :, :3])
                else:
                    self.layout = self.requested_layout
                self._seq = 1
                self._latest_bgr = None
                self._latest = MediaFrame(
                    seq=1,
                    upload_seq=1,
                    layout=self.layout,
                    width=w,
                    height=h,
                    is_yuv=False,
                    bgra_bytes=bgra_bytes,
                    pts_sec=0.0,
                    duration_sec=0.0,
                )
                return

        digest = hashlib.sha256(f"{resolved}|{st.st_mtime_ns}|{st.st_size}".encode("utf-8")).hexdigest()
        disk_cache = self.cache_dir / f"still_{digest}_{self.max_edge}.jpg"

        bgr: np.ndarray | None = None
        loaded_from_disk_cache = False
        if disk_cache.is_file():
            try:
                raw_c = np.fromfile(str(disk_cache), dtype=np.uint8)
                bgr = cv2.imdecode(raw_c, cv2.IMREAD_COLOR)
                if bgr is not None and bgr.size > 0:
                    loaded_from_disk_cache = True
            except Exception:
                bgr = None

        if bgr is None:
            raw = np.fromfile(str(resolved), dtype=np.uint8)
            bgr = cv2.imdecode(raw, cv2.IMREAD_COLOR)
            if bgr is None or bgr.size == 0:
                raise ValueError(f"Could not decode image: {resolved}")
            orig_h, orig_w = bgr.shape[:2]
            if max(orig_w, orig_h) > self.max_edge:
                ratio = self.max_edge / float(max(orig_w, orig_h))
                nw = max(2, int(round(orig_w * ratio)) & ~1)
                nh = max(2, int(round(orig_h * ratio)) & ~1)
                bgr = cv2.resize(bgr, (nw, nh), interpolation=cv2.INTER_AREA)
                try:
                    ok, encoded = cv2.imencode(".jpg", bgr, [cv2.IMWRITE_JPEG_QUALITY, 95])
                    if ok:
                        _atomic_write_bytes(disk_cache, encoded.tobytes())
                except Exception:
                    pass
        else:
            if orig_w <= 0 or orig_h <= 0:
                orig_h, orig_w = bgr.shape[:2]

        h, w = bgr.shape[:2]
        if max(w, h) > self.max_edge:
            ratio = self.max_edge / float(max(w, h))
            nw = max(2, int(round(w * ratio)) & ~1)
            nh = max(2, int(round(h * ratio)) & ~1)
            bgr = cv2.resize(bgr, (nw, nh), interpolation=cv2.INTER_AREA)
            h, w = bgr.shape[:2]
            if not loaded_from_disk_cache:
                try:
                    ok, encoded = cv2.imencode(".jpg", bgr, [cv2.IMWRITE_JPEG_QUALITY, 95])
                    if ok:
                        _atomic_write_bytes(disk_cache, encoded.tobytes())
                except Exception:
                    pass

        self.layout = (
            detect_media_layout(resolved, orig_w or w, orig_h or h, img_bgr=bgr)
            if self.requested_layout == "auto"
            else self.requested_layout
        )

        bgra = cv2.cvtColor(bgr, cv2.COLOR_BGR2BGRA)
        bgra_bytes = np.ascontiguousarray(bgra).tobytes()
        self._latest_bgr = bgr

        with _STILL_LRU_LOCK:
            _STILL_LRU[lru_key] = (w, h, orig_w or w, orig_h or h, bgra_bytes)
            _STILL_LRU.move_to_end(lru_key)
            while len(_STILL_LRU) > _STILL_LRU_MAX:
                _STILL_LRU.popitem(last=False)

        self._seq = 1
        self._latest = MediaFrame(
            seq=1,
            upload_seq=1,
            layout=self.layout,
            width=w,
            height=h,
            is_yuv=False,
            bgra_bytes=bgra_bytes,
            pts_sec=0.0,
            duration_sec=0.0,
        )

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

        if self._container.streams.audio:
            self._audio_container = av.open(self.source)
            self._audio_stream = self._audio_container.streams.audio[0]
            self._audio_stream.thread_type = "AUTO"
            self._audio_iter = self._audio_container.decode(audio=0)
            self._resampler = av.AudioResampler(format="s16", layout="stereo", rate=48000)
            use_direct_sink = self.enable_audio and (self._audio_callback is None)
            self._audio_sink = WaveOutAudioSink(sample_rate=48000, channels=2) if use_direct_sink else None
            self.has_audio = True
            if self.duration_sec <= 0.0 and self._audio_stream.duration and self._audio_stream.time_base:
                self.duration_sec = float(self._audio_stream.duration * self._audio_stream.time_base)
        self._decode_iter = self._container.decode(video=0)
        self._pts_origin = None
        self._pull_next_file_frame()

    def _pull_next_audio_chunk(self, allow_loop: bool = True) -> tuple[float, bytes] | None:
        if self._audio_container is None or self._audio_stream is None or self._resampler is None or self._audio_iter is None:
            return None
        while True:
            try:
                af = next(self._audio_iter)
            except StopIteration:
                if not allow_loop or not self.loop:
                    return None
                self._audio_container.seek(0)
                self._audio_iter = self._audio_container.decode(audio=0)
                try:
                    af = next(self._audio_iter)
                except StopIteration:
                    return None
            apts = (
                float(af.pts * af.time_base)
                if (af.pts is not None and af.time_base)
                else self.audio_pts_sec
            )
            resampled = self._resampler.resample(af)
            frames = resampled if isinstance(resampled, list) else [resampled]
            chunks: list[bytes] = []
            for rf in frames:
                if rf is not None and rf.samples > 0:
                    chunks.append(bytes(rf.planes[0])[: rf.samples * 4])
            pcm = b"".join(chunks)
            if pcm:
                return (apts, pcm)

    def _drain_audio_until(self, limit_pts: float) -> None:
        if not self.has_audio:
            return
        while True:
            item = self._pending_audio
            if item is None:
                item = self._pull_next_audio_chunk(allow_loop=True)
            if item is None:
                break
            apts, pcm = item
            if apts > limit_pts:
                self._pending_audio = item
                break
            self._pending_audio = None
            self.audio_pts_sec = apts
            self.decoded_audio_bytes += len(pcm)
            if not self.paused:
                if self._audio_callback is not None:
                    self._audio_callback(pcm)
                elif self._audio_sink is not None:
                    self._audio_sink.write_pcm(pcm)

    def _finalize_video_frame(self, frame: av.VideoFrame, pts: float) -> None:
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
            upload_seq=self._seq,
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

    def _build_demo_frame(self, phase: float) -> MediaFrame:
        self._seq += 1
        w, h = (1280, 640) if self.layout in ("sbs", "vr180", "vr360", "vr360_tb") else (1280, 720)
        return MediaFrame(
            seq=self._seq,
            upload_seq=self._seq,
            layout=self.layout,
            width=w,
            height=h,
            is_yuv=False,
            bgra_bytes=_make_procedural_vr_bgra(w, h, self.layout, phase),
            pts_sec=phase,
        )

    def _pull_next_file_frame(self, allow_loop: bool = True) -> bool:
        if self._container is None or self._stream is None or self._decode_iter is None:
            return False
        try:
            frame = next(self._decode_iter)
        except StopIteration:
            if not allow_loop or not self.loop:
                return False
            self._pending_audio = None
            if self._audio_sink is not None:
                self._audio_sink.flush()
            if self._audio_flush_callback is not None:
                self._audio_flush_callback()
            self._container.seek(0)
            self._decode_iter = self._container.decode(video=0)
            if self._audio_container is not None:
                self._audio_container.seek(0)
                self._audio_iter = self._audio_container.decode(audio=0)
            self._pts_origin = None
            try:
                frame = next(self._decode_iter)
            except StopIteration:
                return False

        pts = float(frame.pts * frame.time_base) if (frame.pts is not None and frame.time_base) else (self.current_pts_sec + 1.0 / 60.0)
        self._finalize_video_frame(frame, pts)
        return True

    def get_frame(self) -> MediaFrame:
        """Advance playback according to presentation timestamps and return the active frame."""
        if self.is_image:
            assert self._latest is not None
            return self._latest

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

        if self.has_audio:
            self._drain_audio_until(self._latest.pts_sec + 0.14)

        return self._latest

    def toggle_pause(self) -> bool:
        if self.is_image:
            self.paused = False
            return False
        self.paused = not self.paused
        if self._audio_sink is not None:
            self._audio_sink.pause(self.paused)
        if self.paused and self._audio_flush_callback is not None:
            self._audio_flush_callback()
        if not self.paused and self._latest is not None:
            self._pts_origin = self._latest.pts_sec
            self._wall_origin = time.perf_counter()
        return self.paused

    def seek(self, delta_sec: float) -> None:
        if self.is_image or self._container is None or self._stream is None:
            return
        target = max(0.0, self.current_pts_sec + delta_sec)
        if self.duration_sec > 0.0:
            target = min(target, max(0.0, self.duration_sec - 0.05))
        ts = int(target / float(self._stream.time_base))
        self._pending_audio = None
        if self._audio_sink is not None:
            self._audio_sink.flush()
        self._container.seek(ts, any_frame=False, backward=True, stream=self._stream)
        self._decode_iter = self._container.decode(video=0)
        self._pts_origin = None

        # Decode forward from preceding keyframe to reach target timestamp accurately
        chosen: tuple[float, av.VideoFrame] | None = None
        fallback: tuple[float, av.VideoFrame] | None = None
        for vf in self._decode_iter:
            vpts = (
                float(vf.pts * vf.time_base)
                if (vf.pts is not None and vf.time_base)
                else target
            )
            fallback = (vpts, vf)
            if vpts >= (target - 0.008):
                chosen = (vpts, vf)
                break

        win = chosen or fallback
        if win is not None:
            self._finalize_video_frame(win[1], win[0])
            if self._audio_container is not None and self._audio_stream is not None:
                ats = int(win[0] / float(self._audio_stream.time_base))
                self._audio_container.seek(ats, any_frame=False, backward=True, stream=self._audio_stream)
                self._audio_iter = self._audio_container.decode(audio=0)
                while True:
                    item = self._pull_next_audio_chunk(allow_loop=False)
                    if item is None:
                        break
                    if item[0] >= (win[0] - 0.02):
                        self._pending_audio = item
                        break
                self.audio_pts_sec = win[0]

    def cycle_layout(self) -> str:
        idx = MEDIA_LAYOUTS.index(self.layout) if self.layout in MEDIA_LAYOUTS else 0
        self.layout = MEDIA_LAYOUTS[(idx + 1) % len(MEDIA_LAYOUTS)]
        if self._latest is not None:
            self._latest.layout = self.layout
        return self.layout

    def close(self) -> None:
        if self._audio_sink is not None:
            self._audio_sink.close()
            self._audio_sink = None
        if self._audio_flush_callback is not None:
            self._audio_flush_callback()
        if self._audio_container is not None:
            try:
                self._audio_container.close()
            except Exception:
                pass
            self._audio_container = None
        if self._container is not None:
            try:
                self._container.close()
            except Exception:
                pass
            self._container = None
        self._latest_bgr = None
