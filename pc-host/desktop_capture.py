"""Windows Desktop Duplication (ddagrab/gdigrab/BitBlt) capture with Optimus iGPU isolation."""

from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes as wt
import math
import multiprocessing.shared_memory as shm_mod
import os
import struct
import subprocess
import sys
import time
from typing import Any

import numpy as np

from proc_tree import NO_WINDOW, assign_kill_on_close_job, terminate_process_tree

# Shared-memory 32-byte header: seq(Q), active_slot(I), width(I), height(I), backend_code(I), flags(I), pad(I)
HEADER_STRUCT = struct.Struct("<QIIIIII")
HEADER_BYTES = HEADER_STRUCT.size

BACKEND_NAMES = {
    0: "waiting",
    1: "ddagrab",
    2: "gdigrab",
    3: "bitblt",
    4: "synthetic",
}


def _make_status_bgra(width: int, height: int, phase: float = 0.0, notice: str = "") -> bytes:
    """Create a dark cinema placeholder/synthetic test BGRA frame."""
    y = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, None]
    x = np.linspace(0.0, 1.0, width, dtype=np.float32)[None, :]
    img = np.zeros((height, width, 4), dtype=np.uint8)

    # Dark workspace backdrop + subtle window/grid cues for sharpness/aspect verification
    img[:, :, 0] = np.clip((26.0 + 18.0 * (1.0 - y)), 0, 255).astype(np.uint8)  # B
    img[:, :, 1] = np.clip((18.0 + 10.0 * (1.0 - y)), 0, 255).astype(np.uint8)  # G
    img[:, :, 2] = np.clip((14.0 + 8.0 * y), 0, 255).astype(np.uint8)           # R
    img[:, :, 3] = 255

    # Top title bar & sidebar blocks
    bar_h = max(24, height // 18)
    side_w = max(80, width // 6)
    img[:bar_h, :, :3] = (54, 42, 34)
    img[bar_h:, :side_w, :3] = (38, 30, 24)

    # Crisp 1-pixel UI grid inside main pane for curved monitor readability check
    step_x = max(32, width // 16)
    step_y = max(32, height // 10)
    img[bar_h::step_y, side_w:, :3] = (88, 72, 52)
    img[bar_h:, side_w::step_x, :3] = (88, 72, 52)

    # Bright border frame to verify curved screen edges and aspect ratio
    bw = 3
    img[:bw, :, :3] = (230, 195, 90)
    img[-bw:, :, :3] = (230, 195, 90)
    img[:, :bw, :3] = (230, 195, 90)
    img[:, -bw:, :3] = (230, 195, 90)

    # Animated glowing window card + moving cursor dot
    cx = int(side_w + (width - side_w) * (0.5 + 0.25 * math.sin(phase)))
    cy = int(bar_h + (height - bar_h) * (0.5 + 0.18 * math.cos(phase * 1.3)))
    card_w = max(80, width // 7)
    card_h = max(50, height // 8)
    x0, x1 = max(side_w + 8, cx - card_w), min(width - 8, cx + card_w)
    y0, y1 = max(bar_h + 8, cy - card_h), min(height - 8, cy + card_h)
    img[y0:y1, x0:x1, :3] = (92, 68, 40)
    img[y0 : min(y0 + 10, y1), x0:x1, :3] = (240, 175, 50)

    # Bright white cursor square
    cur_x = int(width * (0.5 + 0.35 * math.cos(phase * 0.9)))
    cur_y = int(height * (0.5 + 0.30 * math.sin(phase * 1.1)))
    img[max(0, cur_y - 5) : min(height, cur_y + 6), max(0, cur_x - 5) : min(width, cur_x + 6), :3] = (255, 255, 255)
    return img.tobytes()


def _find_window_hwnd(title_substr: str) -> int:
    """Find top-level visible HWND containing `title_substr` (case-insensitive)."""
    user32 = ctypes.windll.user32
    needle = title_substr.lower()
    matched: list[int] = []

    enum_cb_t = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

    def _cb(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        if needle in buf.value.lower():
            matched.append(hwnd)
            return False
        return True

    user32.EnumWindows(enum_cb_t(_cb), 0)
    return matched[0] if matched else 0


class _BitBltCapture:
    """GDI BitBlt / StretchBlt fallback capturer outputting scaled BGRA bytes."""

    def __init__(self, target_w: int, target_h: int, window_title: str | None = None) -> None:
        self.user32 = ctypes.windll.user32
        self.gdi32 = ctypes.windll.gdi32
        self._configure_win32_types()
        self.target_w = target_w
        self.target_h = target_h
        self.window_title = window_title
        self.memdc = 0
        self.bmp = 0
        self.old_obj = 0
        self.bits_ptr = ctypes.c_void_p()
        self._init_dib(target_w, target_h)

    def _configure_win32_types(self) -> None:
        self.user32.GetDC.argtypes = [wt.HWND]
        self.user32.GetDC.restype = wt.HDC
        self.user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
        self.user32.ReleaseDC.restype = ctypes.c_int
        self.user32.GetClientRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
        self.user32.GetClientRect.restype = wt.BOOL
        self.gdi32.CreateCompatibleDC.argtypes = [wt.HDC]
        self.gdi32.CreateCompatibleDC.restype = wt.HDC
        self.gdi32.CreateDIBSection.argtypes = [
            wt.HDC, ctypes.c_void_p, wt.UINT, ctypes.POINTER(ctypes.c_void_p), wt.HANDLE, wt.DWORD
        ]
        self.gdi32.CreateDIBSection.restype = wt.HBITMAP
        self.gdi32.SelectObject.argtypes = [wt.HDC, wt.HGDIOBJ]
        self.gdi32.SelectObject.restype = wt.HGDIOBJ
        self.gdi32.SetStretchBltMode.argtypes = [wt.HDC, ctypes.c_int]
        self.gdi32.SetStretchBltMode.restype = ctypes.c_int
        self.gdi32.DeleteObject.argtypes = [wt.HGDIOBJ]
        self.gdi32.DeleteDC.argtypes = [wt.HDC]
        self.gdi32.BitBlt.argtypes = [
            wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wt.HDC, ctypes.c_int, ctypes.c_int, wt.DWORD,
        ]
        self.gdi32.StretchBlt.argtypes = [
            wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.DWORD,
        ]

    def _init_dib(self, w: int, h: int) -> None:
        self.close()
        hdc = self.user32.GetDC(0)
        self.memdc = self.gdi32.CreateCompatibleDC(hdc)
        # 40-byte BITMAPINFOHEADER (negative height = top-down DIB)
        bmi = (ctypes.c_int32 * 11)(40, w, -h, (32 << 16) | 1, 0, 0, 0, 0, 0, 0, 0)
        self.bmp = self.gdi32.CreateDIBSection(self.memdc, bmi, 0, ctypes.byref(self.bits_ptr), None, 0)
        self.old_obj = self.gdi32.SelectObject(self.memdc, self.bmp)
        self.gdi32.SetStretchBltMode(self.memdc, 4)  # HALFTONE
        self.user32.ReleaseDC(0, hdc)
        self.out_w = w
        self.out_h = h

    def grab(self) -> tuple[int, int, bytes] | None:
        hwnd = _find_window_hwnd(self.window_title) if self.window_title else 0
        if self.window_title and not hwnd:
            return None

        src_dc = 0
        try:
            if hwnd:
                rect = wt.RECT()
                if not self.user32.GetClientRect(hwnd, ctypes.byref(rect)):
                    return None
                src_w = max(2, rect.right - rect.left)
                src_h = max(2, rect.bottom - rect.top)
                src_dc = self.user32.GetDC(hwnd)
            else:
                src_w = self.user32.GetSystemMetrics(0)
                src_h = self.user32.GetSystemMetrics(1)
                src_dc = self.user32.GetDC(0)

            if not src_dc:
                return None

            cap_w = min(self.target_w, src_w) & ~1
            cap_h = max(2, int(round(src_h * (cap_w / float(src_w)))) & ~1)
            if cap_w != self.out_w or cap_h != self.out_h:
                self._init_dib(cap_w, cap_h)

            if cap_w == src_w and cap_h == src_h:
                ok = self.gdi32.BitBlt(self.memdc, 0, 0, cap_w, cap_h, src_dc, 0, 0, 0x00CC0020)
            else:
                ok = self.gdi32.StretchBlt(
                    self.memdc, 0, 0, cap_w, cap_h, src_dc, 0, 0, src_w, src_h, 0x00CC0020
                )
            if not ok:
                return None

            raw = (ctypes.c_uint8 * (cap_w * cap_h * 4)).from_address(self.bits_ptr.value)
            data = bytes(raw)
            px = np.frombuffer(data, dtype=np.uint32)
            sample = px[:: max(1, px.size // 4096)]
            if int(sample.sum()) == 0:
                # Guard against isolated desktop black/empty zero capture returning bogus blank frame
                return None
            return (cap_w, cap_h, data)
        finally:
            if src_dc:
                self.user32.ReleaseDC(hwnd, src_dc)

    def close(self) -> None:
        if self.memdc:
            if self.old_obj:
                self.gdi32.SelectObject(self.memdc, self.old_obj)
            if self.bmp:
                self.gdi32.DeleteObject(self.bmp)
            self.gdi32.DeleteDC(self.memdc)
        self.memdc = 0
        self.bmp = 0
        self.old_obj = 0


def _write_shm_frame(
    buf: memoryview,
    slot_cap: int,
    seq: int,
    slot: int,
    w: int,
    h: int,
    backend_code: int,
    data: bytes,
) -> None:
    nbytes = w * h * 4
    if nbytes > slot_cap:
        return
    offset = HEADER_BYTES + slot * slot_cap
    buf[offset : offset + nbytes] = data
    HEADER_STRUCT.pack_into(buf, 0, seq, slot, w, h, backend_code, 0, 0)


def _scaled_size(src_w: int, src_h: int, max_width: int) -> tuple[int, int]:
    if src_w <= max_width:
        return (src_w & ~1, src_h & ~1)
    cap_w = max(64, max_width & ~1)
    cap_h = max(64, int(round(src_h * (cap_w / float(src_w)))) & ~1)
    return (cap_w, cap_h)


def _worker_main(shm_name: str, slot_cap: int, fps: int, max_width: int, window_title: str | None) -> None:
    """Capture desktop into double-buffered shared memory without RTX SHIM_MCCOMPAT bias."""
    import signal

    ctypes.windll.user32.SetProcessDPIAware()
    shm = shm_mod.SharedMemory(name=shm_name)
    buf = shm.buf
    stop_flag = [False]

    def _on_term(_signum: int, _frame: Any) -> None:
        stop_flag[0] = True

    signal.signal(signal.SIGTERM, _on_term)
    signal.signal(signal.SIGINT, _on_term)

    scr_w = max(640, ctypes.windll.user32.GetSystemMetrics(0))
    scr_h = max(360, ctypes.windll.user32.GetSystemMetrics(1))
    cap_w, cap_h = _scaled_size(scr_w, scr_h, max_width)
    seq = 0
    slot = 0

    try:
        import av
    except ImportError:
        av = None  # type: ignore[assignment]

    bitblt = _BitBltCapture(cap_w, cap_h, window_title=window_title)
    frame_period = 1.0 / max(1, fps)
    hold_t0 = time.perf_counter()

    logged_errs: set[str] = set()

    try:
        while not stop_flag[0]:
            # 1) Try DXGI Desktop Duplication (ddagrab) for full-monitor capture
            if av is not None and not window_title:
                for graph in (
                    f"ddagrab=framerate={fps}:draw_mouse=1:output_idx=0,scale_d3d11={cap_w}:{cap_h}:format=bgra,hwdownload,format=bgra",
                    f"ddagrab=framerate={fps}:draw_mouse=1:output_idx=0,hwdownload,format=bgra",
                ):
                    if stop_flag[0]:
                        break
                    container = None
                    try:
                        container = av.open(graph, format="lavfi")
                        first = True
                        for frame in container.decode(video=0):
                            if stop_flag[0]:
                                break
                            if first:
                                first = False
                                print(f"[capture] DXGI ddagrab active ({cap_w}x{cap_h}@{fps})", flush=True)
                            if frame.width != cap_w or frame.height != cap_h:
                                arr = frame.to_ndarray(width=cap_w, height=cap_h, format="bgra")
                            else:
                                arr = frame.to_ndarray(format="bgra")
                            seq += 1
                            slot ^= 1
                            _write_shm_frame(buf, slot_cap, seq, slot, arr.shape[1], arr.shape[0], 1, arr.tobytes())
                    except Exception as exc:
                        key = f"ddagrab:{type(exc).__name__}"
                        if key not in logged_errs:
                            logged_errs.add(key)
                            print(f"[capture] ddagrab fallback ({type(exc).__name__}: {exc})", flush=True)
                    finally:
                        if container is not None:
                            try:
                                container.close()
                            except Exception:
                                pass

            # 2) Try FFmpeg gdigrab (fullscreen or window)
            if av is not None and not stop_flag[0]:
                g_target = f"title={window_title}" if window_title else "desktop"
                container = None
                try:
                    container = av.open(g_target, format="gdigrab", options={"framerate": str(fps), "draw_mouse": "1"})
                    first = True
                    for frame in container.decode(video=0):
                        if stop_flag[0]:
                            break
                        if first:
                            first = False
                            print(f"[capture] gdigrab active on {g_target}", flush=True)
                        tw, th = _scaled_size(frame.width, frame.height, max_width)
                        arr = frame.to_ndarray(width=tw, height=th, format="bgra")
                        seq += 1
                        slot ^= 1
                        _write_shm_frame(buf, slot_cap, seq, slot, tw, th, 2, arr.tobytes())
                except Exception as exc:
                    key = f"gdigrab:{type(exc).__name__}"
                    if key not in logged_errs:
                        logged_errs.add(key)
                        print(f"[capture] gdigrab fallback ({type(exc).__name__}: {exc})", flush=True)
                finally:
                    if container is not None:
                        try:
                            container.close()
                        except Exception:
                            pass

            # 3) BitBlt loop while accessible, else hold frame on UAC / lock / isolated desktop
            last_t = time.perf_counter()
            bitblt_logged = False
            for _ in range(fps * 3):
                if stop_flag[0]:
                    break
                grabbed = bitblt.grab()
                if grabbed is not None:
                    gw, gh, raw = grabbed
                    if not bitblt_logged:
                        bitblt_logged = True
                        print(f"[capture] Win32 BitBlt active ({gw}x{gh})", flush=True)
                    seq += 1
                    slot ^= 1
                    _write_shm_frame(buf, slot_cap, seq, slot, gw, gh, 3, raw)
                else:
                    # Emit waiting status once per ~0.5s so VR screen stays responsive without spinning
                    if seq == 0 or (time.perf_counter() - hold_t0) >= 0.5:
                        hold_t0 = time.perf_counter()
                        ph = _make_status_bgra(960, 540, phase=hold_t0)
                        seq += 1
                        slot ^= 1
                        _write_shm_frame(buf, slot_cap, seq, slot, 960, 540, 0, ph)
                    time.sleep(0.5)
                    break

                elapsed = time.perf_counter() - last_t
                if elapsed < frame_period:
                    time.sleep(frame_period - elapsed)
                last_t = time.perf_counter()
    finally:
        bitblt.close()
        shm.close()


class DesktopCapturer:
    """Non-blocking desktop frame provider backed by a shared-memory Optimus-clean worker."""

    def __init__(
        self,
        fps: int = 60,
        max_width: int = 1920,
        window_title: str | None = None,
        synthetic: bool = False,
    ) -> None:
        self.fps = fps
        self.max_width = max(320, max_width & ~1)
        self.window_title = window_title
        self.synthetic = synthetic
        self._max_h = max(1440, self.max_width)
        self._slot_cap = self.max_width * self._max_h * 4
        self._shm: shm_mod.SharedMemory | None = None
        self._proc: subprocess.Popen[bytes] | None = None
        self._job_handle: int | None = None
        self._last_seq = 0
        self._cached_w = 1280
        self._cached_h = 720
        self._cached_bytes = _make_status_bgra(1280, 720, phase=0.0)
        self.backend = "synthetic" if synthetic else "waiting"
        self._synth_t0 = time.perf_counter()

    def start(self) -> None:
        if self.synthetic or self._shm is not None:
            return
        total_bytes = HEADER_BYTES + 2 * self._slot_cap
        self._shm = shm_mod.SharedMemory(create=True, size=total_bytes)
        HEADER_STRUCT.pack_into(self._shm.buf, 0, 0, 0, 960, 540, 0, 0, 0)

        # CRITICAL for Intel+NVIDIA Optimus laptops: strip SHIM_MCCOMPAT so DXGI sees iGPU display output!
        child_env = os.environ.copy()
        child_env.pop("SHIM_MCCOMPAT", None)

        cmd = [
            sys.executable,
            "-u",
            str(__file__),
            "--worker",
            "--shm",
            self._shm.name,
            "--slot-cap",
            str(self._slot_cap),
            "--fps",
            str(self.fps),
            "--max-width",
            str(self.max_width),
        ]
        if self.window_title:
            cmd.extend(["--window", self.window_title])

        self._proc = subprocess.Popen(cmd, env=child_env, creationflags=NO_WINDOW)
        self._job_handle = assign_kill_on_close_job(self._proc)

    def get_latest_frame(self) -> tuple[int, int, int, bytes]:
        """Return `(seq, width, height, bgra_bytes)` for the latest desktop frame."""
        if self.synthetic:
            dt = time.perf_counter() - self._synth_t0
            seq = max(1, int(dt * self.fps) + 1)
            if seq != self._last_seq:
                self._last_seq = seq
                w = min(1280, self.max_width)
                h = 720
                self._cached_w, self._cached_h = w, h
                self._cached_bytes = _make_status_bgra(w, h, phase=dt * 1.6)
            return (self._last_seq, self._cached_w, self._cached_h, self._cached_bytes)

        if self._shm is None:
            return (self._last_seq, self._cached_w, self._cached_h, self._cached_bytes)

        buf = self._shm.buf
        for _ in range(3):
            seq1, slot, w, h, bcode, _, _ = HEADER_STRUCT.unpack_from(buf, 0)
            if seq1 == self._last_seq or seq1 == 0 or w <= 0 or h <= 0:
                break
            nbytes = w * h * 4
            off = HEADER_BYTES + (slot & 1) * self._slot_cap
            if off + nbytes > len(buf):
                break
            data = bytes(buf[off : off + nbytes])
            seq2, _, _, _, _, _, _ = HEADER_STRUCT.unpack_from(buf, 0)
            if seq1 == seq2:
                self._last_seq = seq1
                self._cached_w = w
                self._cached_h = h
                self._cached_bytes = data
                self.backend = BACKEND_NAMES.get(bcode, "unknown")
                break
        return (self._last_seq, self._cached_w, self._cached_h, self._cached_bytes)

    def stop(self) -> None:
        if self._proc is not None or self._job_handle is not None:
            terminate_process_tree(self._proc, self._job_handle, timeout_sec=1.0)
            self._proc = None
            self._job_handle = None
        if self._shm is not None:
            try:
                self._shm.close()
                self._shm.unlink()
            except Exception:
                pass
            self._shm = None

    def __enter__(self) -> DesktopCapturer:
        self.start()
        return self

    def __exit__(self, *_args: object) -> None:
        self.stop()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--worker", action="store_true")
    parser.add_argument("--shm", required=True)
    parser.add_argument("--slot-cap", type=int, required=True)
    parser.add_argument("--fps", type=int, default=60)
    parser.add_argument("--max-width", type=int, default=1920)
    parser.add_argument("--window", default=None)
    args = parser.parse_args()
    if args.worker:
        _worker_main(args.shm, args.slot_cap, args.fps, args.max_width, args.window)


if __name__ == "__main__":
    main()
